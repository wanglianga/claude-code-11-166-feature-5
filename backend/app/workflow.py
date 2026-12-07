"""Workflow services: candidates, conditional approvals, formal whole reviews,
and basis-correction handling.

Candidate-route protocol (the one protocol this platform implements end to end):
  1. Student/counselor submits a concrete course -> leaf candidate.
  2. The requirement reviewer checks the node's own conditions on that explicit
     course and grants/withdraws a CONDITIONAL approval scoped to that course.
     No course is formally occupied at this stage.
  3. The registrar asks for a whole allocation. The engine checks the whole
     combination (exclusivity, grade basis, acceptance, tree, approval
     coverage). Only when everything holds at once are formal usages created,
     each course appearing exactly once.
  4. Later grade corrections / program changes / substitution withdrawals
     invalidate the basis of unconfirmed reviews; for already-confirmed reviews
     the original allocation is preserved and a correction todo is opened —
     old orders are never rewritten to pretend the new basis applied back then.
"""
from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import (
    AuditLog,
    ClassificationCandidate,
    ConditionalApproval,
    CorrectionTodo,
    Exemption,
    FormalReview,
    FormalUsage,
    GradeFact,
    Substitution,
    User,
)
from .services.rules import (
    check_allocation,
    check_single_candidate,
    effective_passed,
    node_map,
)


def _log(db: Session, actor_id: int, action: str, detail: str,
         student_id: int | None = None, day: int = 0) -> None:
    db.add(AuditLog(actor_id=actor_id, action=action, detail=detail,
                    student_id=student_id, day=day))


# --------------------------------------------------------------------------- #
# Candidates
# --------------------------------------------------------------------------- #
def submit_candidate(
    db: Session, actor: User, student_id: int, program_id: int,
    node_code: str, course_code: str, day: int,
) -> tuple[ClassificationCandidate | None, list[str]]:
    problems = check_single_candidate(db, student_id, program_id, node_code, course_code)
    # A re-grade conflict is informational in candidate route: still allow the
    # proposal to be recorded, but surface the problem; hard-block only on
    # structural/grade problems.
    hard = [p for p in problems if not p.startswith("课程 ") or "正式用途" not in p]
    existing = db.scalars(
        select(ClassificationCandidate).where(
            ClassificationCandidate.student_id == student_id,
            ClassificationCandidate.program_id == program_id,
            ClassificationCandidate.node_code == node_code,
            ClassificationCandidate.course_code == course_code,
        )
    ).first()
    if existing is not None and existing.status in ("proposed", "conditionally_approved"):
        return existing, [f"候选已存在（状态：{existing.status}）"] + problems
    if existing is not None:
        # Terminal state (rejected / superseded / formalized): re-open the
        # triple as a fresh proposal. History is preserved in audit_logs.
        existing.status = "proposed"
        existing.submitted_by = actor.id
        existing.submitted_day = day
        existing.decided_day = None
        existing.decided_by = None
        existing.formal_review_id = None
        existing.decision_note = "重新发起候选" + (
            f"；提示：{'；'.join(problems)}" if problems else ""
        )
        _log(db, actor.id, "resubmit_candidate",
             f"重新发起候选 {course_code} → {node_code}（原状态已留痕）",
             student_id, day)
        db.flush()
        return existing, problems

    cand = ClassificationCandidate(
        student_id=student_id,
        program_id=program_id,
        node_code=node_code,
        course_code=course_code,
        status="proposed",
        submitted_by=actor.id,
        submitted_day=day,
        decision_note="；".join(problems) if problems else None,
    )
    db.add(cand)
    _log(db, actor.id, "submit_candidate",
         f"提交候选 {course_code} → {node_code}" + (f"；提示：{'；'.join(problems)}" if problems else ""),
         student_id, day)
    db.flush()
    return cand, problems


def decide_candidate(
    db: Session, reviewer: User, candidate_id: int, approve: bool,
    note: str | None, day: int,
) -> tuple[ClassificationCandidate | None, list[str]]:
    cand = db.get(ClassificationCandidate, candidate_id)
    if cand is None:
        return None, ["候选不存在"]
    problems = check_single_candidate(
        db, cand.student_id, cand.program_id, cand.node_code, cand.course_code
    )
    hard = [p for p in problems if "正式用途" not in p]
    if approve and hard:
        return cand, ["不能认可：" + "；".join(hard)]

    cand.decided_by = reviewer.id
    cand.decided_day = day
    cand.decision_note = note
    if not approve:
        cand.status = "rejected"
        _log(db, reviewer.id, "reject_candidate",
             f"驳回候选 {cand.course_code} → {cand.node_code}：{note or ''}",
             cand.student_id, day)
        db.flush()
        return cand, []

    cand.status = "conditionally_approved"
    # Merge into an approval scoped to the explicit course set for this node.
    ap = db.scalars(
        select(ConditionalApproval).where(
            ConditionalApproval.student_id == cand.student_id,
            ConditionalApproval.program_id == cand.program_id,
            ConditionalApproval.node_code == cand.node_code,
            ConditionalApproval.status == "active",
        )
    ).first()
    if ap is None:
        ap = ConditionalApproval(
            student_id=cand.student_id,
            program_id=cand.program_id,
            node_code=cand.node_code,
            course_codes=cand.course_code,
            reviewer_id=reviewer.id,
            created_day=day,
            note=note,
        )
        db.add(ap)
    else:
        codes = {c.strip() for c in ap.course_codes.split(",") if c.strip()}
        codes.add(cand.course_code)
        ap.course_codes = ",".join(sorted(codes))
    _log(db, reviewer.id, "conditional_approve",
         f"对 {cand.node_code} 有条件认可课程集合（含 {cand.course_code}）：{note or ''}",
         cand.student_id, day)
    db.flush()
    return cand, []


def withdraw_approval(
    db: Session, reviewer: User, approval_id: int, day: int, note: str | None
) -> tuple[ConditionalApproval | None, list[str]]:
    ap = db.get(ConditionalApproval, approval_id)
    if ap is None:
        return None, ["认可单不存在"]
    ap.status = "withdrawn"
    ap.withdrawn_day = day
    if note:
        ap.note = (ap.note or "") + f" | 撤回：{note}"
    _log(db, reviewer.id, "withdraw_approval",
         f"撤回 {ap.node_code} 的有条件认可（课程 {ap.course_codes}）：{note or ''}",
         ap.student_id, day)
    db.flush()
    return ap, []


# --------------------------------------------------------------------------- #
# Formal whole review
# --------------------------------------------------------------------------- #
def create_formal_review(
    db: Session, registrar: User, student_id: int, program_id: int,
    allocation_list: list[dict], day: int,
) -> tuple[FormalReview | None, list[str], dict]:
    allocation: dict[str, list[str]] = {}
    for entry in allocation_list:
        allocation.setdefault(entry["node_code"], []).extend(entry["course_codes"])

    check = check_allocation(db, student_id, program_id, allocation,
                             require_approvals=True)
    review = FormalReview(
        student_id=student_id,
        program_id=program_id,
        created_by=registrar.id,
        created_day=day,
        allocation_json=json.dumps(
            [{"node_code": k, "course_codes": v} for k, v in allocation.items()],
            ensure_ascii=False,
        ),
    )
    if not check.ok:
        review.status = "draft"
        review.result_note = "整份组合不成立：" + "；".join(check.problems)
        db.add(review)
        _log(db, registrar.id, "formal_review_blocked",
             f"整份预审未通过：{'；'.join(check.problems)}", student_id, day)
        db.flush()
        return review, check.problems, _check_summary(check)

    # Whole combination holds -> formalise atomically.
    review.status = "confirmed"
    review.confirmed_day = day
    review.result_note = (
        f"整份分配同时满足全部条件，正式确认；共 {check.total_half_credits / 2:g} 学分"
    )
    db.add(review)
    db.flush()

    # Replace any previous formal usages for this student+program (the new
    # whole allocation supersedes the previous one within this degree).
    old = db.scalars(
        select(FormalUsage).where(
            FormalUsage.student_id == student_id,
            FormalUsage.program_id == program_id,
        )
    ).all()
    for u in old:
        db.delete(u)
    passed = effective_passed(db, student_id)
    for node_code, codes in allocation.items():
        for code in codes:
            db.add(FormalUsage(
                review_id=review.id,
                student_id=student_id,
                program_id=program_id,
                node_code=node_code,
                course_code=code,
                half_credits=passed[code].half_credits,
            ))
    # Mark every candidate covered by this allocation as formalized.
    cands = db.scalars(
        select(ClassificationCandidate).where(
            ClassificationCandidate.student_id == student_id,
            ClassificationCandidate.program_id == program_id,
        )
    ).all()
    for c in cands:
        if c.course_code in allocation.get(c.node_code, []):
            c.status = "formalized"
            c.formal_review_id = review.id
    _log(db, registrar.id, "formal_review_confirmed",
         f"整份预审正式确认，正式用途 {len(check.used_courses)} 门："
         + "；".join(f"{c}→{n}" for n, cs in allocation.items() for c in cs),
         student_id, day)
    db.flush()
    return review, [], _check_summary(check)


def _check_summary(check) -> dict:
    def walk(results):
        out = []
        for r in results:
            out.append({
                "code": r.code, "title": r.title, "node_type": r.node_type,
                "satisfied": r.satisfied, "half_credits": r.half_credits,
                "reason": r.reason, "exempted": r.exempted,
                "courses": r.courses, "children": walk(r.children),
            })
        return out
    return {
        "ok": check.ok,
        "problems": check.problems,
        "used_courses": check.used_courses,
        "total_half_credits": check.total_half_credits,
        "tree": walk(check.roots),
    }


# --------------------------------------------------------------------------- #
# Basis corrections
# --------------------------------------------------------------------------- #
def correct_grade(
    db: Session, actor: User, grade_fact_id: int, new_status: str,
    day: int, note: str | None,
) -> tuple[GradeFact | None, list[str]]:
    fact = db.get(GradeFact, grade_fact_id)
    if fact is None:
        return None, ["成绩事实不存在"]
    if new_status not in ("passed", "failed", "in_progress", "unknown"):
        return None, ["非法成绩状态"]
    old_status = fact.status
    fact.voided = True
    fact.note = (fact.note or "") + f" | 第{day}日成绩更正：{old_status}→{new_status}（{note or ''}）"
    # New corrected fact row: history is preserved, old row is never rewritten.
    new_fact = GradeFact(
        student_id=fact.student_id,
        course_code=fact.course_code,
        status=new_status,
        half_credits=fact.half_credits,
        attempt=fact.attempt,
        term=fact.term,
        recorded_day=day,
        note=f"更正后事实（原事实 #{fact.id}）",
    )
    db.add(new_fact)
    _log(db, actor.id, "grade_correction",
         f"{fact.course_code} 成绩更正 {old_status}→{new_status}，原事实标记失效",
         fact.student_id, day)
    _invalidate_for_course(db, actor, fact.student_id, fact.course_code,
                           "grade_correction", day,
                           f"课程 {fact.course_code} 成绩由 {old_status} 更正为 {new_status}")
    db.flush()
    return new_fact, []


def revoke_substitution(
    db: Session, actor: User, substitution_id: int, day: int, note: str | None
) -> tuple[Substitution | None, list[str]]:
    sub = db.get(Substitution, substitution_id)
    if sub is None:
        return None, ["替代不存在"]
    sub.status = "revoked"
    sub.revoked_day = day
    sub.reason = (sub.reason or "") + f" | 第{day}日撤回：{note or ''}"
    _log(db, actor.id, "substitution_revoked",
         f"撤回替代 {sub.source_course_code} → {sub.target_node_code}",
         sub.student_id, day)
    _invalidate_for_course(db, actor, sub.student_id, sub.source_course_code,
                           "substitution_revoked", day,
                           f"替代 {sub.source_course_code}→{sub.target_node_code} 被撤回",
                           node_code=sub.target_node_code)
    db.flush()
    return sub, []


def revoke_exemption(
    db: Session, actor: User, exemption_id: int, day: int, note: str | None
) -> tuple[Exemption | None, list[str]]:
    ex = db.get(Exemption, exemption_id)
    if ex is None:
        return None, ["免修不存在"]
    ex.status = "revoked"
    ex.revoked_day = day
    ex.reason = (ex.reason or "") + f" | 第{day}日撤回：{note or ''}"
    _log(db, actor.id, "exemption_revoked",
         f"撤回免修 {ex.node_code}", ex.student_id, day)
    _invalidate_for_node(db, actor, ex.student_id, ex.node_code,
                         "exemption_revoked", day,
                         f"叶子 {ex.node_code} 的免修被撤回")
    db.flush()
    return ex, []


def _invalidate_for_course(db: Session, actor: User, student_id: int,
                           course_code: str, kind: str, day: int,
                           detail: str, node_code: str | None = None) -> None:
    reviews = db.scalars(
        select(FormalReview).where(FormalReview.student_id == student_id)
    ).all()
    for rv in reviews:
        if rv.status == "draft":
            # Unconfirmed: its basis is simply no longer valid.
            rv.result_note = (rv.result_note or "") + f" | 第{day}日依据失效：{detail}"
            db.add(CorrectionTodo(
                student_id=student_id, review_id=rv.id, kind=kind,
                detail=f"未确认预审 #{rv.id}：{detail}", created_day=day,
            ))
        elif rv.status == "confirmed" and _review_uses(rv, course_code, node_code):
            # Confirmed: preserve the original allocation, open a correction todo.
            rv.status = "issued_basis_void"
            rv.basis_voided_day = day
            db.add(CorrectionTodo(
                student_id=student_id, review_id=rv.id, kind=kind,
                detail=f"已发正式预审 #{rv.id} 保留原分配；{detail}，须重新整份确认",
                created_day=day,
            ))


def _invalidate_for_node(db: Session, actor: User, student_id: int,
                         node_code: str, kind: str, day: int, detail: str) -> None:
    reviews = db.scalars(
        select(FormalReview).where(FormalReview.student_id == student_id)
    ).all()
    for rv in reviews:
        if rv.status == "draft":
            rv.result_note = (rv.result_note or "") + f" | 第{day}日依据失效：{detail}"
            db.add(CorrectionTodo(student_id=student_id, review_id=rv.id,
                                  kind=kind, detail=f"未确认预审 #{rv.id}：{detail}",
                                  created_day=day))
        elif rv.status == "confirmed" and _review_uses(rv, None, node_code):
            rv.status = "issued_basis_void"
            rv.basis_voided_day = day
            db.add(CorrectionTodo(
                student_id=student_id, review_id=rv.id, kind=kind,
                detail=f"已发正式预审 #{rv.id} 保留原分配；{detail}，须重新整份确认",
                created_day=day,
            ))


def _review_uses(review: FormalReview, course_code: str | None,
                 node_code: str | None) -> bool:
    if not review.allocation_json:
        return False
    data = json.loads(review.allocation_json)
    for entry in data:
        if node_code and entry["node_code"] == node_code:
            if course_code is None or course_code in entry["course_codes"]:
                return True
        if course_code and not node_code and course_code in entry["course_codes"]:
            return True
    return False


def program_change_basis_todo(db: Session, actor: User, student_id: int,
                              program_id: int, day: int, detail: str) -> None:
    """College edits a program: open basis todos; old formal reviews keep their
    snapshot and are flagged rather than silently recomputed."""
    reviews = db.scalars(
        select(FormalReview).where(
            FormalReview.student_id == student_id,
            FormalReview.program_id == program_id,
        )
    ).all()
    for rv in reviews:
        if rv.status == "confirmed":
            rv.status = "issued_basis_void"
            rv.basis_voided_day = day
        db.add(CorrectionTodo(
            student_id=student_id, review_id=rv.id,
            kind="program_change",
            detail=f"方案变动：{detail}；预审 #{rv.id} 原结论保留待复核",
            created_day=day,
        ))
    _log(db, actor.id, "program_change", detail, student_id, day)
