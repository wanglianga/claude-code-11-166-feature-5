"""Registrar routes: whole-program formal pre-audit and correction-todo
resolution. The registrar never pieces together green ticks; the engine always
re-checks the entire allocation combination."""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import require_roles
from ..database import get_db
from ..models import (
    AuditLog,
    CorrectionTodo,
    FormalReview,
    FormalUsage,
    Objection,
    User,
)
from ..schemas import CorrectionOut, FormalReviewIn, FormalReviewOut, ObjectionOut
from ..workflow import create_formal_review

router = APIRouter(prefix="/api/registrar", tags=["registrar"])


@router.post("/formal-reviews")
def submit_formal_review(body: FormalReviewIn, db: Session = Depends(get_db),
                         registrar: User = Depends(require_roles("registrar"))):
    student = db.get(User, body.student_id)
    if student is None or student.program_id is None:
        raise HTTPException(404, "学生或其培养方案不存在")
    allocation = [e.model_dump() for e in body.allocation]
    review, problems, summary = create_formal_review(
        db, registrar, body.student_id, student.program_id, allocation, body.day
    )
    db.commit()
    db.refresh(review)
    return {
        "review": FormalReviewOut.model_validate(review).model_dump(),
        "problems": problems,
        "check": summary,
    }


@router.get("/formal-reviews", response_model=list[FormalReviewOut])
def list_formal_reviews(student_id: int | None = None, db: Session = Depends(get_db),
                        _: User = Depends(require_roles("registrar", "counselor",
                                                        "requirement_reviewer",
                                                        "college_admin"))):
    stmt = select(FormalReview).order_by(FormalReview.id.desc())
    if student_id is not None:
        stmt = stmt.where(FormalReview.student_id == student_id)
    return list(db.scalars(stmt).all())


@router.get("/formal-reviews/{review_id}")
def get_formal_review(review_id: int, db: Session = Depends(get_db),
                      _: User = Depends(require_roles("registrar", "counselor",
                                                      "requirement_reviewer",
                                                      "college_admin"))):
    rv = db.get(FormalReview, review_id)
    if rv is None:
        raise HTTPException(404, "预审不存在")
    usages = list(db.scalars(
        select(FormalUsage).where(FormalUsage.review_id == review_id)
    ).all())
    return {
        "review": FormalReviewOut.model_validate(rv).model_dump(),
        "usages": [
            {"node_code": u.node_code, "course_code": u.course_code,
             "half_credits": u.half_credits}
            for u in usages
        ],
    }


@router.get("/correction-todos", response_model=list[CorrectionOut])
def list_todos(student_id: int | None = None, db: Session = Depends(get_db),
               _: User = Depends(require_roles("registrar", "college_admin", "counselor"))):
    stmt = select(CorrectionTodo).order_by(CorrectionTodo.id.desc())
    if student_id is not None:
        stmt = stmt.where(CorrectionTodo.student_id == student_id)
    return list(db.scalars(stmt).all())


@router.post("/correction-todos/{todo_id}/resolve", response_model=CorrectionOut)
def resolve_todo(todo_id: int, note: str = "已按新依据重新办理",
                 db: Session = Depends(get_db),
                 registrar: User = Depends(require_roles("registrar"))):
    todo = db.get(CorrectionTodo, todo_id)
    if todo is None:
        raise HTTPException(404, "更正待办不存在")
    todo.status = "resolved"
    todo.resolved_day = 0
    todo.resolved_note = note
    db.add(AuditLog(actor_id=registrar.id, student_id=todo.student_id, day=0,
                    action="resolve_correction_todo",
                    detail=f"更正待办 #{todo.id} 处理完毕：{note}"))
    db.commit()
    db.refresh(todo)
    return todo


@router.get("/objections", response_model=list[ObjectionOut])
def list_objections(db: Session = Depends(get_db),
                    _: User = Depends(require_roles("registrar", "college_admin"))):
    return list(db.scalars(select(Objection).order_by(Objection.id.desc())).all())


@router.post("/objections/{objection_id}/answer", response_model=ObjectionOut)
def answer_objection(objection_id: int, answer: str, db: Session = Depends(get_db),
                     registrar: User = Depends(require_roles("registrar"))):
    obj = db.get(Objection, objection_id)
    if obj is None:
        raise HTTPException(404, "异议不存在")
    obj.status = "answered"
    obj.answer = answer
    obj.answered_by = registrar.id
    db.add(AuditLog(actor_id=registrar.id, student_id=obj.student_id, day=0,
                    action="answer_objection", detail=answer))
    db.commit()
    db.refresh(obj)
    return obj
