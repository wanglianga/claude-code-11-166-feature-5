"""Cross-role read-only routes: audit trail and directory."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import current_user, require_roles
from ..database import get_db
from ..models import AuditLog, Department, User
from ..schemas import AuditLogOut, UserOut

router = APIRouter(prefix="/api", tags=["common"])


@router.get("/departments")
def departments(db: Session = Depends(get_db), _: User = Depends(current_user)):
    return [{"id": d.id, "code": d.code, "name": d.name}
            for d in db.scalars(select(Department)).all()]


@router.get("/users", response_model=list[UserOut])
def users(role: str | None = None, db: Session = Depends(get_db),
          _: User = Depends(require_roles("counselor", "college_admin",
                                          "registrar", "requirement_reviewer"))):
    stmt = select(User).order_by(User.id)
    if role:
        stmt = stmt.where(User.role == role)
    return list(db.scalars(stmt).all())


@router.get("/audit-logs", response_model=list[AuditLogOut])
def audit_logs(student_id: int | None = None, db: Session = Depends(get_db),
               user: User = Depends(current_user)):
    # Students may only read their own trail.
    if user.role == "student":
        student_id = user.id
    stmt = select(AuditLog).order_by(AuditLog.id)
    if student_id is not None:
        stmt = stmt.where(AuditLog.student_id == student_id)
    return list(db.scalars(stmt).all())
