"""Feature 5 routes: local academic registration simulation.

Covers the whole task surface:
  * college-defined prerequisite rules (all/any, confirmed-pass evidence only)
  * co-requisite closed groups (union-find closure; cycles are legal)
  * actual sections with time slots + finite seats
  * personal basket (saved plan) + precheck of slot/eligibility/quota
  * the platform's single formal protocol: grouped per closed component with
    explicit partial-registration consent, idempotent by client submit id and
    queryable by batch number
  * separate hold / enrollment / withdrawal ledgers
  * scoped prerequisite exceptions (apply / approve / revoke) and college
    co-requisite group releases
  * the local "registration simulation console" for college / registrar
"""
from __future__ import annotations

import json
import secrets

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import current_user, require_roles
from ..database import get_db
from ..models import (
    AuditLog,
    BasketItem,
    ClassSection,
    CoReqGroup,
    Course,
    Enrollment,
    GroupRelease,
    PrereqException,
    PrereqRule,
    SeatHold,
    SubmitBatch,
    User,
    WithdrawalRecord,
)
from ..schemas import (
    BasketAddIn,
    BasketGroupAddIn,
    BasketPrecheckIn,
    CoReqGroupIn,
    ExceptionApplyIn,
    ExceptionDecisionIn,
    ExceptionRevokeIn,
    GroupReleaseIn,
    GroupReleaseRevokeIn,
    PrereqRuleIn,
    RegistrationSubmitIn,
    SectionIn,
    WholeRehearsalIn,
    WithdrawIn,
)
from ..services import registration as reg

router = APIRouter(prefix="/api/registration", tags=["registration"])


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _resolve_student(db: Session, actor: User, student_id: int) -> User:
    if actor.role == "student":
        if student_id != actor.id:
            raise HTTPException(403, "学生只能操作本人的课篮与登记")
        return actor
    student = db.get(User, student_id)
    if student is None or student.role != "student":
        raise HTTPException(404, "学生不存在")
    return student


def _reg_error(exc: reg.RegistrationError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.message)


def _rule_dict(r: PrereqRule) -> dict:
    return {
        "id": r.id, "course_code": r.course_code, "term": r.term,
        "mode": r.mode, "prereq_course_codes": reg._split_codes(r.prereq_codes),
        "active": r.active, "note": r.note, "created_day": r.created_day,
    }


def _group_dict(g: CoReqGroup) -> dict:
    return {
        "id": g.id, "code": g.code, "title": g.title, "term": g.term,
        "member_codes": reg._split_codes(g.member_codes),
        "active": g.active, "note": g.note, "created_day": g.created_day,
    }


def _exception_dict(e: PrereqException) -> dict:
    return {
        "id": e.id, "student_id": e.student_id, "course_code": e.course_code,
        "term": e.term, "status": e.status, "reason": e.reason,
        "requested_by": e.requested_by, "created_day": e.created_day,
        "decided_by": e.decided_by, "decided_day": e.decided_day,
        "decision_note": e.decision_note,
        "revoked_by": e.revoked_by, "revoked_day": e.revoked_day,
        "revoke_note": e.revoke_note,
    }


def _release_dict(r: GroupRelease) -> dict:
    return {
        "id": r.id, "student_id": r.student_id, "term": r.term,
        "group_key": r.group_key, "group_title": r.group_title,
        "status": r.status, "reason": r.reason,
        "created_by": r.created_by, "created_day": r.created_day,
        "revoked_by": r.revoked_by, "revoked_day": r.revoked_day,
        "revoke_note": r.revoke_note,
    }


def _basket_item_dict(db: Session, it: BasketItem, courses: dict[str, Course]) -> dict:
    s = db.get(ClassSection, it.section_id)
    return {
        "id": it.id, "student_id": it.student_id, "term": it.term,
        "section_id": it.section_id, "added_day": it.added_day, "note": it.note,
        "section": reg.section_dict(db, s, courses) if s else None,
    }


# --------------------------------------------------------------------------- #
# meta / rules / catalog read models
# --------------------------------------------------------------------------- #
@router.get("/meta")
def meta(_: User = Depends(current_user)):
    return {
        "term": reg.REG_TERM,
        "terms": ["2025-2", "2026-1", reg.REG_TERM],
        "protocol": "grouped_partial",
        "protocol_note": (
            "平台唯一正式提交协议：按不可分联修闭合组逐组正式登记；学生提交前必须"
            "明确允许部分登记并确认各组；任何路径都不拆联修组。课篮仅为拟修计划，"
            "不增加已获学分。"),
    }


@router.get("/rules")
def get_rules(term: str = reg.REG_TERM, db: Session = Depends(get_db),
              _: User = Depends(current_user)):
    rules = list(db.scalars(select(PrereqRule).where(PrereqRule.term == term)
                            .order_by(PrereqRule.course_code)).all())
    groups = reg.load_coreq_groups(db, term)
    components = []
    comp_map = reg.build_components(groups)
    seen_keys: set[str] = set()
    for comp in comp_map.values():
        if comp.key in seen_keys:
            continue
        seen_keys.add(comp.key)
        components.append({
            "key": comp.key, "title": comp.title, "members": comp.members,
            "group_codes": comp.group_codes, "is_coreq": comp.is_coreq,
        })
    cycles = reg.all_prereq_cycles(db, term)
    return {
        "term": term,
        "prereq_rules": [_rule_dict(r) for r in rules],
        "coreq_groups": [_group_dict(g) for g in groups],
        "components": components,
        "prereq_cycles": cycles,
        "cycle_error": bool(cycles),
    }


@router.get("/sections")
def list_sections(term: str = reg.REG_TERM, db: Session = Depends(get_db),
                  _: User = Depends(current_user)):
    courses = {c.code: c for c in db.scalars(select(Course)).all()}
    sections = list(db.scalars(
        select(ClassSection).where(ClassSection.term == term)
        .order_by(ClassSection.course_code, ClassSection.section_no)).all())
    return [reg.section_dict(db, s, courses) for s in sections]


@router.get("/students/{student_id}/prereq-evidence")
def prereq_evidence(student_id: int, term: str = reg.REG_TERM,
                    db: Session = Depends(get_db), actor: User = Depends(current_user)):
    _resolve_student(db, actor, student_id)
    rules = list(db.scalars(select(PrereqRule).where(
        PrereqRule.term == term, PrereqRule.active.is_(True))).all())
    return {
        "term": term,
        "evidence": [reg.prereq_evidence(db, student_id, r.course_code, term) for r in rules],
        "cycles": reg.all_prereq_cycles(db, term),
    }


@router.get("/students/{student_id}/overview")
def student_overview(student_id: int, term: str = reg.REG_TERM,
                     db: Session = Depends(get_db), actor: User = Depends(current_user)):
    _resolve_student(db, actor, student_id)
    courses = {c.code: c for c in db.scalars(select(Course)).all()}
    items = reg.load_basket(db, student_id, term)
    report = reg.evaluate_basket(db, student_id, term)
    enrollments = list(db.scalars(select(Enrollment).where(
        Enrollment.student_id == student_id, Enrollment.term == term)
        .order_by(Enrollment.id.desc())).all())
    withdrawals = list(db.scalars(select(WithdrawalRecord).where(
        WithdrawalRecord.student_id == student_id).order_by(WithdrawalRecord.id.desc())).all())
    exceptions = list(db.scalars(select(PrereqException).where(
        PrereqException.student_id == student_id, PrereqException.term == term)
        .order_by(PrereqException.id.desc())).all())
    releases = list(db.scalars(select(GroupRelease).where(
        GroupRelease.student_id == student_id, GroupRelease.term == term)
        .order_by(GroupRelease.id.desc())).all())
    batches = list(db.scalars(select(SubmitBatch).where(
        SubmitBatch.student_id == student_id).order_by(SubmitBatch.id.desc())).all())
    holds = list(db.scalars(select(SeatHold).where(
        SeatHold.student_id == student_id).order_by(SeatHold.id.desc())).all())
    return {
        "term": term,
        "basket": [_basket_item_dict(db, it, courses) for it in items],
        "precheck": report,
        "enrollments": [reg.enrollment_dict(db, e, courses) for e in enrollments],
        "withdrawals": [reg.withdrawal_dict(w) for w in withdrawals],
        "exceptions": [_exception_dict(e) for e in exceptions],
        "group_releases": [_release_dict(r) for r in releases],
        "batches": [reg.batch_dict(b) for b in batches],
        "holds": [{
            "id": h.id, "section_id": h.section_id, "group_key": h.group_key,
            "purpose": h.purpose, "status": h.status, "reason": h.reason,
            "batch_id": h.batch_id, "created_day": h.created_day,
            "resolved_day": h.resolved_day,
        } for h in holds],
    }


# --------------------------------------------------------------------------- #
# Basket plan
# --------------------------------------------------------------------------- #
@router.get("/students/{student_id}/basket")
def get_basket(student_id: int, term: str = reg.REG_TERM,
               db: Session = Depends(get_db), actor: User = Depends(current_user)):
    _resolve_student(db, actor, student_id)
    courses = {c.code: c for c in db.scalars(select(Course)).all()}
    items = reg.load_basket(db, student_id, term)
    return {"term": term, "items": [_basket_item_dict(db, it, courses) for it in items]}


@router.post("/basket/items")
def add_basket_item(body: BasketAddIn, db: Session = Depends(get_db),
                    actor: User = Depends(require_roles("student", "counselor"))):
    _resolve_student(db, actor, body.student_id)
    section = db.get(ClassSection, body.section_id)
    if section is None or not section.active:
        raise HTTPException(404, "教学班不存在或已停开")
    exists = db.scalar(select(BasketItem).where(
        BasketItem.student_id == body.student_id,
        BasketItem.section_id == body.section_id))
    if exists is not None:
        return _basket_item_dict(db, exists, {c.code: c for c in db.scalars(select(Course)).all()})
    item = BasketItem(student_id=body.student_id, term=section.term,
                      section_id=body.section_id, added_day=body.day)
    db.add(item)
    db.add(AuditLog(
        actor_id=actor.id, student_id=body.student_id, day=body.day,
        action="basket_add", detail=f"课篮加入 {section.section_no}（{section.course_code}，拟修计划）"))
    db.commit()
    db.refresh(item)
    return _basket_item_dict(db, item, {c.code: c for c in db.scalars(select(Course)).all()})


@router.delete("/basket/items/{item_id}")
def remove_basket_item(item_id: int, db: Session = Depends(get_db),
                       actor: User = Depends(require_roles("student", "counselor"))):
    item = db.get(BasketItem, item_id)
    if item is None:
        raise HTTPException(404, "课篮条目不存在")
    if actor.role == "student" and item.student_id != actor.id:
        raise HTTPException(403, "只能操作本人课篮")
    db.delete(item)
    from ..models import AuditLog
    db.add(AuditLog(actor_id=actor.id, student_id=item.student_id, day=0,
                    action="basket_remove", detail=f"课篮移除条目 #{item_id}"))
    db.commit()
    return {"ok": True}


@router.post("/basket/add-group")
def add_basket_group(body: BasketGroupAddIn, db: Session = Depends(get_db),
                     actor: User = Depends(require_roles("student", "counselor"))):
    _resolve_student(db, actor, body.student_id)
    group = db.scalar(select(CoReqGroup).where(
        CoReqGroup.code == body.group_code, CoReqGroup.term == body.term,
        CoReqGroup.active.is_(True)))
    if group is None:
        raise HTTPException(404, f"联修组 {body.group_code} 不存在或本学期未开放")
    codes = reg._split_codes(group.member_codes)
    added, skipped = [], []
    courses = {c.code: c for c in db.scalars(select(Course)).all()}
    for code in codes:
        section = db.scalars(select(ClassSection).where(
            ClassSection.course_code == code, ClassSection.term == body.term,
            ClassSection.active.is_(True)).order_by(ClassSection.section_no)).first()
        if section is None:
            skipped.append({"course_code": code, "reason": "本学期无开放教学班"})
            continue
        exists = db.scalar(select(BasketItem).where(
            BasketItem.student_id == body.student_id,
            BasketItem.section_id == section.id))
        if exists:
            skipped.append({"course_code": code, "reason": f"{section.section_no} 已在课篮"})
            continue
        item = BasketItem(student_id=body.student_id, term=body.term,
                          section_id=section.id, added_day=body.day,
                          note=f"随联修组 {group.code} 整组加入")
        db.add(item)
        added.append({"course_code": code, "section_no": section.section_no})
    from ..models import AuditLog
    db.add(AuditLog(actor_id=actor.id, student_id=body.student_id, day=body.day,
                    action="basket_add_group",
                    detail=f"按联修组 {group.code} 整组加入课篮：{', '.join(a['section_no'] for a in added) or '无新条目'}"))
    db.commit()
    return {"group": _group_dict(group), "added": added, "skipped": skipped}


@router.post("/basket/precheck")
def precheck_basket(body: BasketPrecheckIn, db: Session = Depends(get_db),
                    actor: User = Depends(current_user)):
    _resolve_student(db, actor, body.student_id)
    return reg.evaluate_basket(db, body.student_id, body.term)


@router.post("/basket/whole-rehearsal")
def whole_rehearsal(body: WholeRehearsalIn, db: Session = Depends(get_db),
                    actor: User = Depends(require_roles("student", "counselor"))):
    _resolve_student(db, actor, body.student_id)
    try:
        return reg.whole_basket_rehearsal(db, body.student_id, body.term,
                                           body.day, actor.id)
    except reg.RegistrationError as exc:
        raise _reg_error(exc)


# --------------------------------------------------------------------------- #
# Formal grouped submission + idempotent batch query
# --------------------------------------------------------------------------- #
@router.post("/submit")
def submit_registration(body: RegistrationSubmitIn, db: Session = Depends(get_db),
                        actor: User = Depends(require_roles("student", "counselor"))):
    student = _resolve_student(db, actor, body.student_id)
    client_id = body.client_submit_id or f"auto-{secrets.token_hex(12)}"
    try:
        batch, replay = reg.process_submission(
            db, student_id=student.id, term=body.term,
            client_submit_id=client_id, consent_partial=body.consent_partial,
            consent_group_keys=body.consent_group_keys, day=body.day,
            actor_id=actor.id)
    except reg.RegistrationError as exc:
        db.rollback()
        raise _reg_error(exc)
    return {"batch": batch, "replay": replay, "protocol": "grouped_partial"}


@router.get("/submit-batches")
def list_batches(student_id: int | None = None, db: Session = Depends(get_db),
                 actor: User = Depends(current_user)):
    stmt = select(SubmitBatch).order_by(SubmitBatch.id.desc())
    if actor.role == "student":
        student_id = actor.id
    if student_id is not None:
        stmt = stmt.where(SubmitBatch.student_id == student_id)
    batches = list(db.scalars(stmt).all())
    return [reg.batch_dict(b) for b in batches]


@router.get("/submit-batches/{batch_no}")
def get_batch(batch_no: str, db: Session = Depends(get_db),
              actor: User = Depends(current_user)):
    batch = db.scalar(select(SubmitBatch).where(SubmitBatch.batch_no == batch_no))
    if batch is None:
        raise HTTPException(404, f"提交组号 {batch_no} 不存在；请用提交时返回的组号查询")
    if actor.role == "student" and batch.student_id != actor.id:
        raise HTTPException(403, "只能查询本人的提交单")
    return reg.batch_dict(batch)


# --------------------------------------------------------------------------- #
# Enrollments + real withdrawal
# --------------------------------------------------------------------------- #
@router.get("/students/{student_id}/enrollments")
def list_enrollments(student_id: int, term: str = reg.REG_TERM,
                     db: Session = Depends(get_db), actor: User = Depends(current_user)):
    _resolve_student(db, actor, student_id)
    courses = {c.code: c for c in db.scalars(select(Course)).all()}
    rows = list(db.scalars(select(Enrollment).where(
        Enrollment.student_id == student_id, Enrollment.term == term)
        .order_by(Enrollment.id.desc())).all())
    return [reg.enrollment_dict(db, e, courses) for e in rows]


@router.get("/students/{student_id}/withdrawals")
def list_withdrawals(student_id: int, db: Session = Depends(get_db),
                     actor: User = Depends(current_user)):
    _resolve_student(db, actor, student_id)
    rows = list(db.scalars(select(WithdrawalRecord).where(
        WithdrawalRecord.student_id == student_id).order_by(WithdrawalRecord.id.desc())).all())
    return [reg.withdrawal_dict(w) for w in rows]


@router.post("/enrollments/{enrollment_id}/withdraw")
def withdraw(enrollment_id: int, body: WithdrawIn, db: Session = Depends(get_db),
             actor: User = Depends(require_roles("student", "counselor"))):
    try:
        result = reg.withdraw_enrollment(
            db, actor=actor, enrollment_id=enrollment_id, reason=body.reason,
            resolution=body.resolution, new_section_id=body.new_section_id, day=body.day)
    except reg.RegistrationError as exc:
        db.rollback()
        raise _reg_error(exc)
    return result


# --------------------------------------------------------------------------- #
# Scoped prerequisite exceptions
# --------------------------------------------------------------------------- #
@router.get("/students/{student_id}/exceptions")
def list_exceptions(student_id: int, term: str = reg.REG_TERM,
                    db: Session = Depends(get_db), actor: User = Depends(current_user)):
    _resolve_student(db, actor, student_id)
    rows = list(db.scalars(select(PrereqException).where(
        PrereqException.student_id == student_id, PrereqException.term == term)
        .order_by(PrereqException.id.desc())).all())
    return [_exception_dict(e) for e in rows]


@router.post("/exceptions")
def apply_exception(body: ExceptionApplyIn, db: Session = Depends(get_db),
                    actor: User = Depends(require_roles("student", "counselor"))):
    student = _resolve_student(db, actor, body.student_id)
    course = db.scalar(select(Course).where(Course.code == body.course_code))
    if course is None:
        raise HTTPException(404, f"课程 {body.course_code} 不存在")
    pending = db.scalar(select(PrereqException).where(
        PrereqException.student_id == student.id,
        PrereqException.course_code == body.course_code,
        PrereqException.term == body.term,
        PrereqException.status.in_(["pending", "approved"])))
    if pending is not None:
        raise HTTPException(409, f"该生 {body.course_code} 本学期已有 {pending.status} 的例外单 #{pending.id}，"
                                 "不能重复申请；旧单与决定均留痕")
    ex = PrereqException(
        student_id=student.id, course_code=body.course_code, term=body.term,
        status="pending", reason=body.reason or "学生申请先修例外（仅限本人本课本学期）",
        requested_by=actor.id, created_day=body.day)
    db.add(ex)
    from ..models import AuditLog
    db.add(AuditLog(actor_id=actor.id, student_id=student.id, day=body.day,
                     action="exception_apply",
                     detail=f"申请 {body.course_code} 先修例外（范围：本人+本课+{body.term}，不增学分）"))
    db.commit()
    db.refresh(ex)
    return _exception_dict(ex)


@router.get("/exceptions")
def all_exceptions(status: str | None = None, db: Session = Depends(get_db),
                   _: User = Depends(require_roles("college_admin", "registrar", "counselor"))):
    stmt = select(PrereqException).order_by(PrereqException.id.desc())
    if status:
        stmt = stmt.where(PrereqException.status == status)
    return [_exception_dict(e) for e in db.scalars(stmt).all()]


@router.post("/exceptions/{exception_id}/decide")
def decide_exception(exception_id: int, body: ExceptionDecisionIn,
                    db: Session = Depends(get_db),
                    actor: User = Depends(require_roles("college_admin"))):
    ex = db.get(PrereqException, exception_id)
    if ex is None:
        raise HTTPException(404, "例外单不存在")
    if ex.status != "pending":
        raise HTTPException(409, f"例外单当前状态为 {ex.status}，不能重复审批")
    ex.status = "approved" if body.approve else "rejected"
    ex.decided_by = actor.id
    ex.decided_day = body.day
    ex.decision_note = body.note or ("学院批准：仅限本人本课程本学期，不增加已获学分"
                                     if body.approve else "学院不予批准")
    from ..models import AuditLog
    db.add(AuditLog(actor_id=actor.id, student_id=ex.student_id, day=body.day,
                    action="exception_decide",
                    detail=f"例外单 #{ex.id}（{ex.course_code} {ex.term}）"
                           f"{'批准' if body.approve else '驳回'}：{ex.decision_note}"))
    db.commit()
    db.refresh(ex)
    return _exception_dict(ex)


@router.post("/exceptions/{exception_id}/revoke")
def revoke_exception(exception_id: int, body: ExceptionRevokeIn,
                      db: Session = Depends(get_db),
                      actor: User = Depends(require_roles("college_admin"))):
    ex = db.get(PrereqException, exception_id)
    if ex is None:
        raise HTTPException(404, "例外单不存在")
    if ex.status != "approved":
        raise HTTPException(409, f"仅已批准的例外可撤回（当前 {ex.status}）")
    ex.status = "revoked"
    ex.revoked_by = actor.id
    ex.revoked_day = body.day
    ex.revoke_note = body.note or "学院撤回该先修例外；后续登记按当前先修依据重新校验"
    from ..models import AuditLog
    db.add(AuditLog(actor_id=actor.id, student_id=ex.student_id, day=body.day,
                    action="exception_revoke",
                    detail=f"撤回例外单 #{ex.id}（{ex.course_code}）：{ex.revoke_note}；"
                           "已正式在册记录不溯及，但新登记不再享受例外"))
    db.commit()
    db.refresh(ex)
    return _exception_dict(ex)


# --------------------------------------------------------------------------- #
# College co-requisite group releases
# --------------------------------------------------------------------------- #
@router.get("/group-releases")
def list_group_releases(student_id: int | None = None, db: Session = Depends(get_db),
                        _: User = Depends(require_roles("college_admin", "registrar", "counselor"))):
    stmt = select(GroupRelease).order_by(GroupRelease.id.desc())
    if student_id is not None:
        stmt = stmt.where(GroupRelease.student_id == student_id)
    return [_release_dict(r) for r in db.scalars(stmt).all()]


@router.post("/group-releases")
def create_group_release(body: GroupReleaseIn, db: Session = Depends(get_db),
                         actor: User = Depends(require_roles("college_admin"))):
    student = db.get(User, body.student_id)
    if student is None or student.role != "student":
        raise HTTPException(404, "学生不存在")
    rel = GroupRelease(
        student_id=body.student_id, term=body.term, group_key=body.group_key,
        group_title=body.group_title, status="approved", reason=body.reason,
        created_by=actor.id, created_day=body.day)
    db.add(rel)
    from ..models import AuditLog
    db.add(AuditLog(actor_id=actor.id, student_id=body.student_id, day=body.day,
                    action="group_release_grant",
                    detail=f"学院确认解除联修绑定 {body.group_key}：{body.reason}"))
    db.commit()
    db.refresh(rel)
    return _release_dict(rel)


@router.post("/group-releases/{release_id}/revoke")
def revoke_group_release(release_id: int, body: GroupReleaseRevokeIn,
                         db: Session = Depends(get_db),
                         actor: User = Depends(require_roles("college_admin"))):
    rel = db.get(GroupRelease, release_id)
    if rel is None:
        raise HTTPException(404, "解除记录不存在")
    if rel.status != "approved":
        raise HTTPException(409, "该解除已撤回")
    rel.status = "revoked"
    rel.revoked_by = actor.id
    rel.revoked_day = body.day
    rel.revoke_note = body.note or "学院撤回联修解除确认"
    from ..models import AuditLog
    db.add(AuditLog(actor_id=actor.id, student_id=rel.student_id, day=body.day,
                    action="group_release_revoke", detail=f"撤回联修解除 {rel.group_key}"))
    db.commit()
    db.refresh(rel)
    return _release_dict(rel)


# --------------------------------------------------------------------------- #
# College rule / section maintenance
# --------------------------------------------------------------------------- #
@router.post("/prereq-rules")
def upsert_prereq_rule(body: PrereqRuleIn, db: Session = Depends(get_db),
                       actor: User = Depends(require_roles("college_admin"))):
    if body.mode not in ("all", "any"):
        raise HTTPException(400, "先修关系模式必须是 all（全部）或 any（任选）")
    target = db.scalar(select(Course).where(Course.code == body.course_code))
    if target is None:
        raise HTTPException(404, f"目标课程 {body.course_code} 不存在")
    for code in body.prereq_course_codes:
        if db.scalar(select(Course).where(Course.code == code)) is None:
            raise HTTPException(404, f"先修课程 {code} 不存在（同名不同课号须使用稳定课号）")
    rule = db.scalar(select(PrereqRule).where(
        PrereqRule.course_code == body.course_code, PrereqRule.term == body.term))
    graph = reg.prereq_graph(db, body.term)
    graph[body.course_code] = body.prereq_course_codes
    cycle = reg.find_cycle_path(graph, body.course_code)
    if cycle is not None:
        raise HTTPException(400, "先修循环属于规则错误，禁止保存：" + " → ".join(cycle)
                            + "（联修循环才允许形成闭合组）")
    if rule is None:
        rule = PrereqRule(course_code=body.course_code, term=body.term, created_day=body.day)
        db.add(rule)
    rule.mode = body.mode
    rule.prereq_codes = ",".join(dict.fromkeys(body.prereq_course_codes))
    rule.note = body.note
    rule.active = True
    rule.updated_day = body.day
    from ..models import AuditLog
    db.add(AuditLog(actor_id=actor.id, action="prereq_rule_upsert", day=body.day,
                    detail=f"维护先修规则 {body.course_code} {body.mode}：{rule.prereq_codes}"))
    db.commit()
    db.refresh(rule)
    return _rule_dict(rule)


@router.post("/coreq-groups")
def upsert_coreq_group(body: CoReqGroupIn, db: Session = Depends(get_db),
                       actor: User = Depends(require_roles("college_admin"))):
    if len(set(body.member_codes)) < 2:
        raise HTTPException(400, "联修组至少包含两门不同课程")
    for code in body.member_codes:
        if db.scalar(select(Course).where(Course.code == code)) is None:
            raise HTTPException(404, f"成员课程 {code} 不存在")
    group = db.scalar(select(CoReqGroup).where(CoReqGroup.code == body.code))
    if group is None:
        group = CoReqGroup(code=body.code, term=body.term, created_day=body.day)
        db.add(group)
    group.title = body.title
    group.term = body.term
    group.member_codes = ",".join(dict.fromkeys(body.member_codes))
    group.note = body.note
    group.active = True
    from ..models import AuditLog
    db.add(AuditLog(actor_id=actor.id, action="coreq_group_upsert", day=body.day,
                    detail=f"维护联修组 {body.code}：{group.member_codes}（循环重叠会合并为闭合组）"))
    db.commit()
    db.refresh(group)
    return _group_dict(group)


@router.post("/sections")
def create_section(body: SectionIn, db: Session = Depends(get_db),
                   actor: User = Depends(require_roles("college_admin"))):
    course = db.scalar(select(Course).where(Course.code == body.course_code))
    if course is None:
        raise HTTPException(404, f"课程 {body.course_code} 不存在")
    if db.scalar(select(ClassSection).where(ClassSection.section_no == body.section_no)):
        raise HTTPException(409, f"教学班号 {body.section_no} 已存在")
    if body.end_period < body.start_period:
        raise HTTPException(400, "节次范围非法")
    s = ClassSection(
        section_no=body.section_no, course_code=body.course_code, term=body.term,
        teacher=body.teacher, day_of_week=body.day_of_week,
        start_period=body.start_period, end_period=body.end_period,
        room=body.room, capacity=body.capacity, active=True, created_day=body.day)
    db.add(s)
    from ..models import AuditLog
    db.add(AuditLog(actor_id=actor.id, action="section_create", day=body.day,
                    detail=f"开设教学班 {body.section_no}（{body.course_code}）容量 {body.capacity}"))
    db.commit()
    db.refresh(s)
    courses = {c.code: c for c in db.scalars(select(Course)).all()}
    return reg.section_dict(db, s, courses)


# --------------------------------------------------------------------------- #
# Local simulation console (college / registrar)
# --------------------------------------------------------------------------- #
@router.get("/sim/overview")
def sim_overview(term: str = reg.REG_TERM, db: Session = Depends(get_db),
                 _: User = Depends(require_roles("college_admin", "registrar"))):
    courses = {c.code: c for c in db.scalars(select(Course)).all()}
    sections = list(db.scalars(
        select(ClassSection).where(ClassSection.term == term)
        .order_by(ClassSection.course_code, ClassSection.section_no)).all())
    section_rows = [reg.section_dict(db, s, courses) for s in sections]
    batches = list(db.scalars(select(SubmitBatch).order_by(SubmitBatch.id.desc()).limit(30)).all())
    holds = list(db.scalars(select(SeatHold).order_by(SeatHold.id.desc()).limit(50)).all())
    withdrawals = list(db.scalars(select(WithdrawalRecord).order_by(
        WithdrawalRecord.id.desc()).limit(50)).all())
    exceptions_pending = list(db.scalars(select(PrereqException).where(
        PrereqException.status == "pending").order_by(PrereqException.id.desc())).all())
    releases = list(db.scalars(select(GroupRelease).order_by(GroupRelease.id.desc()).limit(30)).all())
    students = {u.id: u.display_name for u in db.scalars(
        select(User).where(User.role == "student")).all()}
    return {
        "term": term,
        "sections": section_rows,
        "cycles": reg.all_prereq_cycles(db, term),
        "batches": [reg.batch_dict(b) for b in batches],
        "holds": [{
            "id": h.id, "student_id": h.student_id, "student_name": students.get(h.student_id),
            "section_id": h.section_id,
            "section_no": db.get(ClassSection, h.section_id).section_no if db.get(ClassSection, h.section_id) else None,
            "group_key": h.group_key, "purpose": h.purpose, "status": h.status,
            "reason": h.reason, "batch_id": h.batch_id, "created_day": h.created_day,
            "resolved_day": h.resolved_day,
        } for h in holds],
        "withdrawals": [reg.withdrawal_dict(w) | {"student_name": students.get(w.student_id)}
                        for w in withdrawals],
        "exceptions_pending": [_exception_dict(e) for e in exceptions_pending],
        "group_releases": [_release_dict(r) for r in releases],
    }


@router.get("/sections/{section_id}/roster")
def section_roster(section_id: int, db: Session = Depends(get_db),
                   _: User = Depends(require_roles("college_admin", "registrar", "counselor"))):
    s = db.get(ClassSection, section_id)
    if s is None:
        raise HTTPException(404, "教学班不存在")
    rows = list(db.scalars(select(Enrollment).where(
        Enrollment.section_id == section_id, Enrollment.status == "enrolled")
        .order_by(Enrollment.id)).all())
    students = {u.id: u for u in db.scalars(select(User).where(User.role == "student")).all()}
    return {
        "section": reg.section_dict(db, s, {c.code: c for c in db.scalars(select(Course)).all()}),
        "roster": [{
            "enrollment_id": e.id, "student_id": e.student_id,
            "username": students[e.student_id].username if e.student_id in students else None,
            "display_name": students[e.student_id].display_name if e.student_id in students else str(e.student_id),
            "group_key": e.group_key, "batch_id": e.batch_id, "created_day": e.created_day,
        } for e in rows],
    }
