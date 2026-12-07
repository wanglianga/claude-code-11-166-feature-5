"""Student-facing routes: grade facts, substitutions/exemptions, classification
candidates, gap analysis, candidate-stage overview, objections."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import current_user, require_roles
from ..database import get_db
from ..models import (
    ClassificationCandidate,
    ConditionalApproval,
    CorrectionTodo,
    Exemption,
    FormalReview,
    GradeFact,
    Objection,
    Substitution,
    User,
)
from ..schemas import (
    CandidateIn,
    CandidateOut,
    ExemptionIn,
    ExemptionOut,
    GradeCorrectionIn,
    GradeIn,
    GradeOut,
    ObjectionIn,
    ObjectionOut,
    SubstitutionIn,
    SubstitutionOut,
)
from ..services.rules import (
    all_grade_facts,
    candidate_status_overview,
    check_allocation,
    check_single_candidate,
    current_formal_allocation,
    effective_passed,
    in_progress_codes,
    node_map,
    root_nodes,
)
from ..workflow import correct_grade, submit_candidate

router = APIRouter(prefix="/api", tags=["student"])


def _resolve_student(db: Session, actor: User, student_id: int) -> User:
    if actor.role == "student":
        if student_id != actor.id:
            raise HTTPException(403, "学生只能查看/办理本人数据")
        return actor
    student = db.get(User, student_id)
    if student is None or student.role != "student":
        raise HTTPException(404, "学生不存在")
    return student


# --------------------------------------------------------------------------- grade facts
@router.get("/students/{student_id}/grades", response_model=list[GradeOut])
def get_grades(student_id: int, db: Session = Depends(get_db),
               actor: User = Depends(current_user)):
    _resolve_student(db, actor, student_id)
    return all_grade_facts(db, student_id)


@router.post("/grades", response_model=GradeOut)
def add_grade(body: GradeIn, db: Session = Depends(get_db),
              _: User = Depends(require_roles("college_admin", "counselor"))):
    if body.status not in ("passed", "failed", "in_progress", "unknown"):
        raise HTTPException(400, "成绩状态必须是 passed/failed/in_progress/unknown")
    fact = GradeFact(**body.model_dump())
    db.add(fact)
    db.commit()
    db.refresh(fact)
    return fact


@router.post("/grades/correct", response_model=GradeOut)
def correct_grade_route(body: GradeCorrectionIn, db: Session = Depends(get_db),
                        actor: User = Depends(require_roles("college_admin", "registrar"))):
    new_fact, problems = correct_grade(
        db, actor, body.grade_fact_id, body.new_status, 0, body.note
    )
    if problems:
        db.rollback()
        raise HTTPException(400, "；".join(problems))
    db.commit()
    db.refresh(new_fact)
    return new_fact


# --------------------------------------------------------------------------- substitutions / exemptions
@router.get("/students/{student_id}/substitutions", response_model=list[SubstitutionOut])
def get_substitutions(student_id: int, db: Session = Depends(get_db),
                      actor: User = Depends(current_user)):
    _resolve_student(db, actor, student_id)
    return list(db.scalars(
        select(Substitution).where(Substitution.student_id == student_id)
    ).all())


@router.post("/substitutions", response_model=SubstitutionOut)
def add_substitution(body: SubstitutionIn, db: Session = Depends(get_db),
                     _: User = Depends(require_roles("college_admin"))):
    student = db.get(User, body.student_id)
    if student is None or student.program_id is None:
        raise HTTPException(404, "学生或其培养方案不存在")
    sub = Substitution(
        student_id=body.student_id,
        program_id=student.program_id,
        target_node_code=body.target_node_code,
        source_course_code=body.source_course_code,
        reason=body.reason,
    )
    db.add(sub)
    db.commit()
    db.refresh(sub)
    return sub


@router.post("/substitutions/{sub_id}/revoke", response_model=SubstitutionOut)
def revoke_sub_route(sub_id: int, db: Session = Depends(get_db),
                     actor: User = Depends(require_roles("college_admin"))):
    from ..workflow import revoke_substitution
    sub, problems = revoke_substitution(db, actor, sub_id, 0, "学院撤回替代")
    if problems:
        db.rollback()
        raise HTTPException(404, "；".join(problems))
    db.commit()
    db.refresh(sub)
    return sub


@router.get("/students/{student_id}/exemptions", response_model=list[ExemptionOut])
def get_exemptions(student_id: int, db: Session = Depends(get_db),
                   actor: User = Depends(current_user)):
    _resolve_student(db, actor, student_id)
    return list(db.scalars(
        select(Exemption).where(Exemption.student_id == student_id)
    ).all())


@router.post("/exemptions", response_model=ExemptionOut)
def add_exemption(body: ExemptionIn, db: Session = Depends(get_db),
                  _: User = Depends(require_roles("college_admin"))):
    student = db.get(User, body.student_id)
    if student is None or student.program_id is None:
        raise HTTPException(404, "学生或其培养方案不存在")
    ex = Exemption(
        student_id=body.student_id,
        program_id=student.program_id,
        node_code=body.node_code,
        reason=body.reason,
    )
    db.add(ex)
    db.commit()
    db.refresh(ex)
    return ex


@router.post("/exemptions/{ex_id}/revoke", response_model=ExemptionOut)
def revoke_ex_route(ex_id: int, db: Session = Depends(get_db),
                    actor: User = Depends(require_roles("college_admin"))):
    from ..workflow import revoke_exemption
    ex, problems = revoke_exemption(db, actor, ex_id, 0, "学院撤回免修")
    if problems:
        db.rollback()
        raise HTTPException(404, "；".join(problems))
    db.commit()
    db.refresh(ex)
    return ex


# --------------------------------------------------------------------------- candidates
@router.get("/students/{student_id}/candidates", response_model=list[CandidateOut])
def get_candidates(student_id: int, db: Session = Depends(get_db),
                   actor: User = Depends(current_user)):
    _resolve_student(db, actor, student_id)
    return list(db.scalars(
        select(ClassificationCandidate)
        .where(ClassificationCandidate.student_id == student_id)
        .order_by(ClassificationCandidate.id)
    ).all())


@router.post("/candidates", response_model=CandidateOut)
def post_candidate(body: CandidateIn, db: Session = Depends(get_db),
                   actor: User = Depends(require_roles("student", "counselor"))):
    student = _resolve_student(db, actor, body.student_id)
    if student.program_id is None:
        raise HTTPException(400, "该学生尚未绑定培养方案")
    cand, _problems = submit_candidate(
        db, actor, student.id, student.program_id,
        body.node_code, body.course_code, body.day,
    )
    db.commit()
    db.refresh(cand)
    return cand


@router.get("/students/{student_id}/candidate-stages")
def candidate_stages(student_id: int, db: Session = Depends(get_db),
                     actor: User = Depends(current_user)):
    _resolve_student(db, actor, student_id)
    student = db.get(User, student_id)
    return candidate_status_overview(db, student_id, student.program_id)


# --------------------------------------------------------------------------- gap / audit state
@router.get("/students/{student_id}/audit-state")
def audit_state(student_id: int, db: Session = Depends(get_db),
                actor: User = Depends(current_user)):
    student = _resolve_student(db, actor, student_id)
    program_id = student.program_id
    passed = effective_passed(db, student_id)
    ip = in_progress_codes(db, student_id)
    formal = current_formal_allocation(db, student_id, program_id)
    # Check the formal allocation if one exists, otherwise check an empty one
    # so gaps are reported against the full tree.
    check = check_allocation(db, student_id, program_id, formal,
                             require_approvals=False)
    reviews = list(db.scalars(
        select(FormalReview)
        .where(FormalReview.student_id == student_id)
        .order_by(FormalReview.id.desc())
    ).all())
    todos = list(db.scalars(
        select(CorrectionTodo)
        .where(CorrectionTodo.student_id == student_id)
        .order_by(CorrectionTodo.id.desc())
    ).all())

    # Conditional-approval coverage per leaf, so the registrar can see which
    # concrete courses each requirement post has conditionally approved.
    approvals = list(db.scalars(
        select(ConditionalApproval).where(
            ConditionalApproval.student_id == student_id,
            ConditionalApproval.program_id == program_id,
            ConditionalApproval.status == "active",
        )
    ).all())
    coverage: dict[str, list[str]] = {}
    for ap in approvals:
        coverage.setdefault(ap.node_code, []).extend(
            c.strip() for c in ap.course_codes.split(",") if c.strip()
        )
    subs_rows = list(db.scalars(
        select(Substitution).where(
            Substitution.student_id == student_id,
            Substitution.program_id == program_id,
            Substitution.status == "approved",
        )
    ).all())
    leaves_info = []
    all_nodes = list(node_map(db, program_id).values())
    for n in all_nodes:
        if n.node_type != "leaf":
            continue
        allowed = [c.strip() for c in (n.allowed_course_codes or "").split(",") if c.strip()]
        substituted = [s.source_course_code for s in subs_rows if s.target_node_code == n.code]
        leaves_info.append({
            "code": n.code,
            "title": n.title,
            "allowed_codes": allowed,
            "substituted_codes": substituted,
            "approved_codes": sorted(set(coverage.get(n.code, []))),
        })

    def walk(results):
        return [{
            "code": r.code, "title": r.title, "node_type": r.node_type,
            "satisfied": r.satisfied, "half_credits": r.half_credits,
            "half_credit_gap": max(
                0, (r.min_half_credits or 0) - r.half_credits
            ) if r.node_type == "credits" else None,
            "reason": r.reason, "exempted": r.exempted,
            "courses": r.courses, "children": walk(r.children),
        } for r in results]

    return {
        "student_id": student_id,
        "program_id": program_id,
        "passed_courses": [
            {"course_code": c, "half_credits": f.half_credits,
             "attempt": f.attempt, "term": f.term}
            for c, f in sorted(passed.items())
        ],
        "in_progress_courses": sorted(ip),
        "formal_allocation": formal,
        "tree_results": walk(check.roots),
        "leaves_info": leaves_info,
        "problems": check.problems,
        "formal_reviews": [
            {
                "id": rv.id, "status": rv.status,
                "created_day": rv.created_day,
                "confirmed_day": rv.confirmed_day,
                "basis_voided_day": rv.basis_voided_day,
                "result_note": rv.result_note,
                "allocation_json": rv.allocation_json,
            } for rv in reviews
        ],
        "correction_todos": [
            {"id": t.id, "kind": t.kind, "detail": t.detail,
             "status": t.status, "created_day": t.created_day}
            for t in todos
        ],
    }


# --------------------------------------------------------------------------- objections
@router.get("/students/{student_id}/objections", response_model=list[ObjectionOut])
def get_objections(student_id: int, db: Session = Depends(get_db),
                   actor: User = Depends(current_user)):
    _resolve_student(db, actor, student_id)
    return list(db.scalars(
        select(Objection).where(Objection.student_id == student_id)
    ).all())


@router.post("/objections", response_model=ObjectionOut)
def post_objection(body: ObjectionIn, db: Session = Depends(get_db),
                   actor: User = Depends(require_roles("student", "counselor"))):
    student_id = actor.id if actor.role == "student" else _objection_student(db, body)
    obj = Objection(
        student_id=student_id,
        review_id=body.review_id,
        content=body.content,
        created_day=body.day,
    )
    db.add(obj)
    from ..models import AuditLog
    db.add(AuditLog(actor_id=actor.id, student_id=student_id, day=body.day,
                    action="raise_objection", detail=body.content))
    db.commit()
    db.refresh(obj)
    return obj


def _objection_student(db: Session, body: ObjectionIn) -> int:
    # counselors must reference a review to identify the student
    if body.review_id is None:
        raise HTTPException(400, "辅导员代提异议需关联一份预审")
    rv = db.get(FormalReview, body.review_id)
    if rv is None:
        raise HTTPException(404, "预审不存在")
    return rv.student_id
