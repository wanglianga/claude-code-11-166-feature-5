"""Degree audit rule engine.

Implements the *candidate-route* protocol:
  students/counselors propose concrete course->leaf candidates;
  requirement reviewers grant conditional approvals on explicit course sets;
  the registrar confirms one whole allocation at a time and formal usages are
  created exclusively (one course -> one requirement in the current allocation).

The engine never enumerates all combinations or searches for an optimum. It
only evaluates the concrete allocation it is given and reports which concrete
condition fails. It never claims a student can never graduate.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    ClassificationCandidate,
    ConditionalApproval,
    Exemption,
    FormalUsage,
    GradeFact,
    RequirementNode,
    Substitution,
)

PASS = "passed"
IN_PROGRESS = "in_progress"


# --------------------------------------------------------------------------- #
# Grade facts
# --------------------------------------------------------------------------- #
def effective_passed(db: Session, student_id: int) -> dict[str, GradeFact]:
    """One effective passing fact per course code.

    Repeats: per program rule exactly one effective pass counts. Among
    non-voided passed attempts the latest attempt (max attempt number) is the
    effective one. In-progress / failed / unknown never count as earned.
    """
    rows = db.scalars(
        select(GradeFact).where(
            GradeFact.student_id == student_id,
            GradeFact.status == PASS,
            GradeFact.voided.is_(False),
        )
    ).all()
    out: dict[str, GradeFact] = {}
    for fact in rows:
        cur = out.get(fact.course_code)
        if cur is None or fact.attempt > cur.attempt:
            out[fact.course_code] = fact
    return out


def in_progress_codes(db: Session, student_id: int) -> set[str]:
    rows = db.scalars(
        select(GradeFact).where(
            GradeFact.student_id == student_id,
            GradeFact.status == IN_PROGRESS,
            GradeFact.voided.is_(False),
        )
    ).all()
    return {r.course_code for r in rows}


def all_grade_facts(db: Session, student_id: int) -> list[GradeFact]:
    return list(
        db.scalars(
            select(GradeFact)
            .where(GradeFact.student_id == student_id)
            .order_by(GradeFact.course_code, GradeFact.attempt)
        ).all()
    )


# --------------------------------------------------------------------------- #
# Tree helpers
# --------------------------------------------------------------------------- #
def node_map(db: Session, program_id: int) -> dict[str, RequirementNode]:
    nodes = db.scalars(
        select(RequirementNode).where(RequirementNode.program_id == program_id)
    ).all()
    return {n.code: n for n in nodes}


def root_nodes(db: Session, program_id: int) -> list[RequirementNode]:
    nodes = db.scalars(
        select(RequirementNode)
        .where(RequirementNode.program_id == program_id, RequirementNode.parent_id.is_(None))
        .order_by(RequirementNode.sort_order)
    ).all()
    return list(nodes)


def descendant_leaves(node: RequirementNode, idx: dict[str, RequirementNode]) -> list[RequirementNode]:
    if node.node_type == "leaf":
        return [node]
    out: list[RequirementNode] = []
    for child in node.children:
        out.extend(descendant_leaves(child, idx))
    return out


def _allowed_set(node: RequirementNode) -> set[str]:
    if not node.allowed_course_codes:
        return set()
    return {c.strip() for c in node.allowed_course_codes.split(",") if c.strip()}


def active_substitutions(db: Session, student_id: int, program_id: int) -> list[Substitution]:
    return list(
        db.scalars(
            select(Substitution).where(
                Substitution.student_id == student_id,
                Substitution.program_id == program_id,
                Substitution.status == "approved",
            )
        ).all()
    )


def active_exemptions(db: Session, student_id: int, program_id: int) -> set[str]:
    rows = db.scalars(
        select(Exemption).where(
            Exemption.student_id == student_id,
            Exemption.program_id == program_id,
            Exemption.status == "approved",
        )
    ).all()
    return {r.node_code for r in rows}


def is_accepted_for_leaf(
    node: RequirementNode,
    course_code: str,
    substitutions: list[Substitution],
) -> bool:
    """Accepted = stable course code on the leaf's allow list OR an approved
    per-student substitution targeting this exact leaf. Same name / different
    code is never accepted, and unapproved name similarity is never enough."""
    if course_code in _allowed_set(node):
        return True
    return any(
        s.target_node_code == node.code and s.source_course_code == course_code
        for s in substitutions
    )


# --------------------------------------------------------------------------- #
# Allocation evaluation
# --------------------------------------------------------------------------- #
@dataclass
class NodeResult:
    code: str
    title: str
    node_type: str
    satisfied: bool
    half_credits: int = 0
    reason: str = ""
    children: list["NodeResult"] = field(default_factory=list)
    exempted: bool = False
    courses: list[str] = field(default_factory=list)
    min_half_credits: int | None = None


def _allocation_for_node(
    node: RequirementNode, allocation: dict[str, list[str]]
) -> list[str]:
    return list(allocation.get(node.code, []))


def evaluate_node(
    db: Session,
    student_id: int,
    program_id: int,
    node: RequirementNode,
    allocation: dict[str, list[str]],
    passed: dict[str, GradeFact],
    subs: list[Substitution],
    exempted_nodes: set[str],
) -> NodeResult:
    courses = _allocation_for_node(node, allocation)

    if node.node_type == "leaf":
        if node.code in exempted_nodes:
            return NodeResult(
                node.code, node.title, "leaf", True, 0,
                "免修：仅免除该必修项，不增加学分", exempted=True, courses=[]
            )
        bad = [c for c in courses if not is_accepted_for_leaf(node, c, subs)]
        if bad:
            return NodeResult(
                node.code, node.title, "leaf", False, 0,
                f"课号 {','.join(bad)} 不在该叶子允许范围且无批准替代", courses=courses
            )
        earned = sum(passed[c].half_credits for c in courses if c in passed)
        if not courses:
            return NodeResult(
                node.code, node.title, "leaf", False, 0,
                "尚无分配到该要求项的已通过课程", courses=[]
            )
        return NodeResult(
            node.code, node.title, "leaf", True, earned,
            "条件满足", courses=courses
        )

    child_results = [
        evaluate_node(db, student_id, program_id, ch, allocation, passed, subs, exempted_nodes)
        for ch in node.children
    ]

    if node.node_type == "credits":
        total = sum(r.half_credits for r in child_results)
        need = node.min_half_credits or 0
        ok = total >= need
        reason = (
            f"已满足 {total / 2:g} / {need / 2:g} 学分"
            if ok else f"半学分为 {total}，要求至少 {need}（{need / 2:g} 学分）"
        )
        return NodeResult(node.code, node.title, "credits", ok, total, reason,
                          child_results, min_half_credits=need)

    if node.node_type == "all":
        ok = all(r.satisfied for r in child_results)
        reason = "全部子项满足" if ok else "存在未满足子项"
        return NodeResult(
            node.code, node.title, "all", ok,
            sum(r.half_credits for r in child_results), reason, child_results
        )

    if node.node_type == "at_least":
        n_ok = sum(1 for r in child_results if r.satisfied)
        need = node.min_groups or 0
        ok = n_ok >= need
        reason = f"满足子组 {n_ok} / 要求至少 {need}"
        return NodeResult(
            node.code, node.title, "at_least", ok,
            sum(r.half_credits for r in child_results), reason, child_results
        )

    return NodeResult(node.code, node.title, node.node_type, False, 0, "未知节点类型")


@dataclass
class AllocationCheck:
    ok: bool
    problems: list[str]
    roots: list[NodeResult]
    used_courses: list[str]
    total_half_credits: int


def check_allocation(
    db: Session,
    student_id: int,
    program_id: int,
    allocation: dict[str, list[str]],
    require_approvals: bool = True,
) -> AllocationCheck:
    """Full combination check for a candidate *whole* allocation.

    Validates: effective-passed basis (in-progress never counts), exclusivity
    (one course at most once in this allocation), leaf acceptance, the whole
    requirement tree as a combination, and — when formalising — that every
    node/course pair is covered by an active conditional approval on exactly
    that course.
    """
    problems: list[str] = []
    passed = effective_passed(db, student_id)
    ip = in_progress_codes(db, student_id)
    subs = active_substitutions(db, student_id, program_id)
    exemptions = active_exemptions(db, student_id, program_id)
    idx = node_map(db, program_id)

    # 1. flatten and check exclusivity + grade basis
    seen: dict[str, str] = {}
    flat: list[tuple[str, str]] = []
    for node_code, codes in allocation.items():
        if node_code not in idx:
            problems.append(f"要求项 {node_code} 不属于当前方案")
            continue
        for code in codes:
            flat.append((node_code, code))
            if code in seen:
                problems.append(
                    f"课程 {code} 被同时分配给 {seen[code]} 与 {node_code}，"
                    "同一课程在整份正式分配内只能出现一次"
                )
            else:
                seen[code] = node_code
            if code not in passed:
                if code in ip:
                    problems.append(f"课程 {code} 尚在修，不能计为已得学分")
                else:
                    problems.append(f"课程 {code} 无有效通过成绩（未通过/未知/缺成绩）")

    # 2. leaf acceptance (allowed code or approved substitution)
    for node_code, code in flat:
        node = idx.get(node_code)
        if node and node.node_type == "leaf" and code in passed:
            if not is_accepted_for_leaf(node, code, subs):
                problems.append(
                    f"课程 {code} 不被叶子 {node.title}（{node.code}）认可："
                    "既不在允许课号表，也无针对本生的批准替代"
                )

    # 3. conditional approval coverage (explicit course sets only)
    if require_approvals:
        approvals = db.scalars(
            select(ConditionalApproval).where(
                ConditionalApproval.student_id == student_id,
                ConditionalApproval.program_id == program_id,
                ConditionalApproval.status == "active",
            )
        ).all()
        cover: dict[str, set[str]] = {}
        for ap in approvals:
            cover.setdefault(ap.node_code, set()).update(
                c.strip() for c in ap.course_codes.split(",") if c.strip()
            )
        for node_code, code in flat:
            if code not in cover.get(node_code, set()):
                problems.append(
                    f"分配 {code} → {node_code} 缺少该要求岗对该具体课程的有效有条件认可"
                )

    # 4. evaluate the whole tree combination
    roots = root_nodes(db, program_id)
    root_results = [
        evaluate_node(db, student_id, program_id, r, allocation, passed, subs, exemptions)
        for r in roots
    ]
    for r in root_results:
        if not r.satisfied:
            problems.append(f"要求树未整体满足：{r.title} —— {_first_fail(r)}")

    total = sum(r.half_credits for r in root_results)
    return AllocationCheck(
        ok=not problems,
        problems=problems,
        roots=root_results,
        used_courses=sorted(seen.keys()),
        total_half_credits=total,
    )


def _first_fail(result: NodeResult) -> str:
    if result.satisfied:
        return ""
    if not result.children:
        return f"{result.title}：{result.reason}"
    for ch in result.children:
        if not ch.satisfied:
            return _first_fail(ch)
    return result.reason


# --------------------------------------------------------------------------- #
# Candidate-level checks (submission / reviewer decision)
# --------------------------------------------------------------------------- #
def check_single_candidate(
    db: Session, student_id: int, program_id: int, node_code: str, course_code: str
) -> list[str]:
    """Conditions for one concrete candidate. Returns a list of unmet
    conditions (empty = the candidate itself is viable)."""
    problems: list[str] = []
    idx = node_map(db, program_id)
    node = idx.get(node_code)
    if node is None:
        return [f"要求项 {node_code} 不存在于当前方案"]
    if node.node_type != "leaf":
        problems.append(f"{node_code} 不是叶子要求项，课程只能归类到叶子")
    passed = effective_passed(db, student_id)
    ip = in_progress_codes(db, student_id)
    if course_code in ip:
        problems.append(f"课程 {course_code} 在修，在修课程不能计为已得学分")
    elif course_code not in passed:
        problems.append(f"课程 {course_code} 无有效通过成绩")
    if node.node_type == "leaf":
        subs = active_substitutions(db, student_id, program_id)
        if not is_accepted_for_leaf(node, course_code, subs):
            problems.append(
                f"课号 {course_code} 不在叶子 {node.title} 的允许课号内，且无批准替代；"
                "同名不同课号不等价"
            )
    # conflict with an existing *current formal usage*
    existing = db.scalars(
        select(FormalUsage).where(
            FormalUsage.student_id == student_id,
            FormalUsage.program_id == program_id,
            FormalUsage.course_code == course_code,
        )
    ).first()
    if existing is not None and existing.node_code != node_code:
        problems.append(
            f"课程 {course_code} 当前已有正式用途（{existing.node_code}）；"
            "候选路线下需由教务在新的整份预审中重新确认，不能由其他岗直接占用"
        )
    return problems


def current_formal_allocation(db: Session, student_id: int, program_id: int) -> dict[str, list[str]]:
    rows = db.scalars(
        select(FormalUsage).where(
            FormalUsage.student_id == student_id,
            FormalUsage.program_id == program_id,
        )
    ).all()
    alloc: dict[str, list[str]] = {}
    for r in rows:
        alloc.setdefault(r.node_code, []).append(r.course_code)
    return alloc


def candidate_status_overview(db: Session, student_id: int, program_id: int) -> list[dict]:
    """Per candidate: suggestion / conditional / formal, plus next step."""
    cands = db.scalars(
        select(ClassificationCandidate).where(
            ClassificationCandidate.student_id == student_id,
            ClassificationCandidate.program_id == program_id,
        )
    ).all()
    formal = {
        (u.node_code, u.course_code)
        for u in db.scalars(
            select(FormalUsage).where(
                FormalUsage.student_id == student_id,
                FormalUsage.program_id == program_id,
            )
        ).all()
    }
    approvals = db.scalars(
        select(ConditionalApproval).where(
            ConditionalApproval.student_id == student_id,
            ConditionalApproval.program_id == program_id,
            ConditionalApproval.status == "active",
        )
    ).all()
    cover: dict[str, set[str]] = {}
    for ap in approvals:
        cover.setdefault(ap.node_code, set()).update(
            c.strip() for c in ap.course_codes.split(",") if c.strip()
        )
    out = []
    for c in cands:
        if c.status == "formalized" or (c.node_code, c.course_code) in formal:
            stage = "正式用途"
            next_step = "已由教务整份确认；如需改用途须重新提交候选并经整份确认"
        elif c.status == "conditionally_approved" and c.course_code in cover.get(c.node_code, set()):
            stage = "有条件认可"
            next_step = "本要求岗已对该具体课程有条件认可；待教务对整份分配一次正式确认"
        elif c.status == "rejected":
            stage = "建议（已驳回）"
            next_step = f"驳回原因：{c.decision_note or '无'}；可调整后重新提交"
        elif c.status == "superseded":
            stage = "建议（已被新候选替代）"
            next_step = "该候选已被后续归类调整替代"
        else:
            stage = "建议"
            next_step = "等待对应分要求审核员进行有条件认可"
        out.append(
            {
                "candidate_id": c.id,
                "node_code": c.node_code,
                "course_code": c.course_code,
                "status": c.status,
                "stage": stage,
                "next_step": next_step,
                "submitted_day": c.submitted_day,
                "decided_day": c.decided_day,
                "note": c.decision_note,
            }
        )
    return out
