"""Course catalog and training-program administration (college role)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import current_user, require_roles
from ..database import get_db
from ..models import Course, Program, RequirementNode, User
from ..schemas import CourseIn, CourseOut, NodeIn, NodeOut, ProgramIn, ProgramOut
from ..workflow import program_change_basis_todo

router = APIRouter(prefix="/api", tags=["catalog"])


# --------------------------------------------------------------------------- courses
@router.get("/courses", response_model=list[CourseOut])
def list_courses(db: Session = Depends(get_db), _: User = Depends(current_user)):
    return list(db.scalars(select(Course).order_by(Course.code)).all())


@router.post("/courses", response_model=CourseOut)
def create_course(body: CourseIn, db: Session = Depends(get_db),
                  _: User = Depends(require_roles("college_admin"))):
    if db.scalars(select(Course).where(Course.code == body.code)).first():
        raise HTTPException(409, f"课号 {body.code} 已存在；同名不同课号是不同课程")
    course = Course(**body.model_dump())
    db.add(course)
    db.commit()
    db.refresh(course)
    return course


# --------------------------------------------------------------------------- programs
@router.get("/programs", response_model=list[ProgramOut])
def list_programs(db: Session = Depends(get_db), _: User = Depends(current_user)):
    return list(db.scalars(select(Program).order_by(Program.id)).all())


@router.post("/programs", response_model=ProgramOut)
def create_program(body: ProgramIn, db: Session = Depends(get_db),
                   _: User = Depends(require_roles("college_admin"))):
    prog = Program(**body.model_dump())
    db.add(prog)
    db.commit()
    db.refresh(prog)
    return prog


@router.get("/programs/{program_id}/tree")
def get_tree(program_id: int, db: Session = Depends(get_db),
             _: User = Depends(current_user)):
    nodes = db.scalars(
        select(RequirementNode)
        .where(RequirementNode.program_id == program_id)
        .order_by(RequirementNode.sort_order, RequirementNode.id)
    ).all()
    return [NodeOut.model_validate(n).model_dump() for n in nodes]


@router.post("/programs/{program_id}/nodes", response_model=NodeOut)
def upsert_node(program_id: int, body: NodeIn, db: Session = Depends(get_db),
                actor: User = Depends(require_roles("college_admin"))):
    if body.node_type not in ("all", "at_least", "credits", "leaf"):
        raise HTTPException(400, "节点类型必须是 all/at_least/credits/leaf")
    node = db.scalars(
        select(RequirementNode).where(
            RequirementNode.program_id == program_id,
            RequirementNode.code == body.code,
        )
    ).first()
    parent = None
    if body.parent_code:
        parent = db.scalars(
            select(RequirementNode).where(
                RequirementNode.program_id == program_id,
                RequirementNode.code == body.parent_code,
            )
        ).first()
        if parent is None:
            raise HTTPException(404, f"父节点 {body.parent_code} 不存在")
    if node is None:
        node = RequirementNode(program_id=program_id)
        db.add(node)
    node.code = body.code
    node.title = body.title
    node.node_type = body.node_type
    node.parent_id = parent.id if parent else None
    node.min_groups = body.min_groups
    node.min_half_credits = body.min_half_credits
    node.allowed_course_codes = body.allowed_course_codes
    node.sort_order = body.sort_order
    # Program edit -> existing audits rely on the old basis; open correction todos.
    students = db.scalars(
        select(User).where(User.program_id == program_id, User.role == "student")
    ).all()
    db.flush()
    for st in students:
        program_change_basis_todo(
            db, actor, st.id, program_id, 0,
            f"培养要求节点 {body.code}（{body.title}）被编辑",
        )
    db.commit()
    db.refresh(node)
    return node


@router.delete("/programs/{program_id}/nodes/{code}")
def delete_node(program_id: int, code: str, db: Session = Depends(get_db),
                actor: User = Depends(require_roles("college_admin"))):
    node = db.scalars(
        select(RequirementNode).where(
            RequirementNode.program_id == program_id, RequirementNode.code == code
        )
    ).first()
    if node is None:
        raise HTTPException(404, "节点不存在")
    if node.children:
        raise HTTPException(400, "请先删除其子节点")
    db.delete(node)
    students = db.scalars(
        select(User).where(User.program_id == program_id, User.role == "student")
    ).all()
    for st in students:
        program_change_basis_todo(db, actor, st.id, program_id, 0,
                                  f"培养要求节点 {code} 被删除")
    db.commit()
    return {"ok": True}
