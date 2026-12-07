"""Requirement-reviewer routes: conditional approvals on explicit course sets,
and withdrawal. Reviewers only touch the requirement node they own."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import current_user, require_roles
from ..database import get_db
from ..models import (
    ClassificationCandidate,
    ConditionalApproval,
    RequirementNode,
    User,
)
from ..schemas import ApprovalOut, ApprovalWithdrawIn, ReviewDecisionIn
from ..workflow import decide_candidate, withdraw_approval

router = APIRouter(prefix="/api/review", tags=["reviewer"])


def _authorize_node(user: User, node_code: str, db: Session) -> RequirementNode:
    node = db.scalars(
        select(RequirementNode).where(RequirementNode.code == node_code)
    ).first()
    if node is None:
        raise HTTPException(404, f"要求项 {node_code} 不存在")
    # A reviewer assigned to a parent node may review its whole subtree.
    if user.reviewer_node_id is None:
        raise HTTPException(403, "当前账号未绑定负责的要求项")
    owned = db.get(RequirementNode, user.reviewer_node_id)
    if owned is None:
        raise HTTPException(403, "负责要求项不存在")
    cur = node
    while cur is not None:
        if cur.id == owned.id:
            return node
        cur = cur.parent
    raise HTTPException(403, f"您不是 {node_code} 的分要求审核员")


@router.get("/pending-candidates")
def pending(db: Session = Depends(get_db),
            reviewer: User = Depends(require_roles("requirement_reviewer"))):
    cands = list(db.scalars(
        select(ClassificationCandidate)
        .where(ClassificationCandidate.status.in_(["proposed", "conditionally_approved"]))
        .order_by(ClassificationCandidate.id)
    ).all())
    out = []
    for c in cands:
        try:
            _authorize_node(reviewer, c.node_code, db)
        except HTTPException:
            continue
        out.append({
            "id": c.id, "student_id": c.student_id, "program_id": c.program_id,
            "node_code": c.node_code, "course_code": c.course_code,
            "status": c.status, "submitted_day": c.submitted_day,
            "decision_note": c.decision_note,
        })
    return out


@router.post("/decide")
def decide(body: ReviewDecisionIn, db: Session = Depends(get_db),
           reviewer: User = Depends(require_roles("requirement_reviewer"))):
    cand = db.get(ClassificationCandidate, body.candidate_id)
    if cand is None:
        raise HTTPException(404, "候选不存在")
    _authorize_node(reviewer, cand.node_code, db)
    cand, problems = decide_candidate(
        db, reviewer, body.candidate_id, body.approve, body.note, body.day
    )
    if problems:
        db.rollback()
        raise HTTPException(400, "；".join(problems))
    db.commit()
    db.refresh(cand)
    return {"id": cand.id, "status": cand.status, "decision_note": cand.decision_note}


@router.get("/approvals", response_model=list[ApprovalOut])
def list_approvals(db: Session = Depends(get_db),
                   reviewer: User = Depends(require_roles("requirement_reviewer"))):
    rows = list(db.scalars(select(ConditionalApproval)).all())
    out = []
    for ap in rows:
        try:
            _authorize_node(reviewer, ap.node_code, db)
        except HTTPException:
            continue
        out.append(ap)
    return out


@router.post("/approvals/withdraw", response_model=ApprovalOut)
def withdraw(body: ApprovalWithdrawIn, db: Session = Depends(get_db),
             reviewer: User = Depends(require_roles("requirement_reviewer"))):
    ap = db.get(ConditionalApproval, body.approval_id)
    if ap is None:
        raise HTTPException(404, "认可单不存在")
    _authorize_node(reviewer, ap.node_code, db)
    ap, problems = withdraw_approval(db, reviewer, body.approval_id, body.day, body.note)
    if problems:
        db.rollback()
        raise HTTPException(400, "；".join(problems))
    db.commit()
    db.refresh(ap)
    return ap
