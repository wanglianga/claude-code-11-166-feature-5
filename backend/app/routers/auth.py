"""Auth + account routes."""
from __future__ import annotations

import secrets

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import current_user, issue_token
from ..database import get_db
from ..models import User
from ..schemas import LoginIn, UserOut

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/login", response_model=dict)
def login(body: LoginIn, db: Session = Depends(get_db)):
    user = db.scalars(select(User).where(User.username == body.username)).first()
    if user is None or user.password != body.password:
        raise HTTPException(status_code=401, detail="账号或密码错误（本地虚构账号）")
    token = secrets.token_hex(16)
    issue_token(token, user.id)
    return {"token": token, "user": UserOut.model_validate(user).model_dump()}


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)):
    return user
