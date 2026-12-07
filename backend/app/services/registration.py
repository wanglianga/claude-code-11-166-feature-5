"""Registration simulation engine — feature 5.

Two arrow types are never conflated:
  * Prerequisite (先修): directional, cross-term, judged ONLY by confirmed
    passed grade facts (in_progress / pending / failed / unknown do not count);
    college exceptions are narrow (student + course + term) and grant no credit;
    a prereq graph cycle is a RULE ERROR.
  * Co-requisite (联修): same-term, all-or-together; college groups are merged
    with union-find into indivisible closed components. A<->B / A-B-C cycles are
    legal and become one closed group, never an unsolvable dead end.

The platform implements ONE formal submission protocol:
  grouped per closed component with explicit partial-registration consent.
Each component is committed atomically (both courses' section states succeed
together or fail together). A whole-basket rehearsal additionally exercises
the all-or-nothing boundary: temporary holds are taken for every seat-available
section and released as soon as the basket is not whole-ready.

Three ledgers stay separated: GradeFact (earned), BasketItem (plan),
Enrollment (formal in-term registration); SeatHold and WithdrawalRecord are
the separate reservation / withdrawal ledgers.
"""
from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    AuditLog,
    BasketItem,
    ClassSection,
    CoReqGroup,
    Course,
    Enrollment,
    GradeFact,
    GroupRelease,
    GroupSubmission,
    PrereqException,
    PrereqRule,
    SeatHold,
    SubmitBatch,
    User,
    WithdrawalRecord,
)
from .rules import effective_passed

REG_TERM = "2026-2"

# Serialises the check-seats-and-commit critical section process-wide so the
# local simulation's last-seat races are linearisable in one uvicorn process.
_GROUP_LOCK = threading.RLock()


class RegistrationError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


# --------------------------------------------------------------------------- #
# Time slots
# --------------------------------------------------------------------------- #
def slots_conflict(a: ClassSection, b: ClassSection) -> bool:
    """Inclusive period ranges on the same weekday overlap."""
    if a.day_of_week != b.day_of_week:
        return False
    return max(a.start_period, b.start_period) <= min(a.end_period, b.end_period)


def slot_text(s: ClassSection) -> str:
    days = ["", "周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    return f"{days[s.day_of_week]} 第{s.start_period}-{s.end_period}节"


# --------------------------------------------------------------------------- #
# Co-requisite closed components (union-find over college groups)
# --------------------------------------------------------------------------- #
@dataclass
class Component:
    key: str
    title: str
    members: list[str] = field(default_factory=list)
    group_codes: list[str] = field(default_factory=list)
    is_coreq: bool = True


def _split_codes(raw: str | None) -> list[str]:
    return [c.strip() for c in (raw or "").split(",") if c.strip()]


def build_components(groups: list[CoReqGroup]) -> dict[str, Component]:
    """Merge overlapping co-requirement groups into closed components."""
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    parsed: list[tuple[CoReqGroup, list[str]]] = []
    for g in groups:
        codes = _split_codes(g.member_codes)
        parsed.append((g, codes))
        for c in codes:
            find(c)
        for c in codes[1:]:
            union(codes[0], c)

    buckets: dict[str, list[tuple[CoReqGroup, str]]] = {}
    for g, codes in parsed:
        for c in codes:
            buckets.setdefault(find(c), []).append((g, c))

    comps: dict[str, Component] = {}
    for entries in buckets.values():
        members = sorted({c for _, c in entries})
        gcodes = sorted({g.code for g, _ in entries})
        titles = [g.title for g, _ in entries]
        # A component that is exactly one defined group keeps that group's code
        # as its stable key (the headline CORE_AB / RACE_AB ... cases).
        key = None
        for g, codes in parsed:
            if sorted(codes) == members:
                key = g.code
                break
        if key is None:
            key = "CMP:" + "+".join(members)
        comp = Component(
            key=key,
            title=" ／ ".join(dict.fromkeys(titles)),
            members=members,
            group_codes=gcodes,
            is_coreq=True,
        )
        for c in members:
            comps[c] = comp
    return comps


def singleton_component(course_code: str, course_name: str) -> Component:
    return Component(
        key=f"IND:{course_code}", title=f"独立课程 · {course_name}",
        members=[course_code], group_codes=[], is_coreq=False,
    )


def load_coreq_groups(db: Session, term: str = REG_TERM) -> list[CoReqGroup]:
    return list(db.scalars(
        select(CoReqGroup).where(CoReqGroup.term == term, CoReqGroup.active.is_(True))
        .order_by(CoReqGroup.id)
    ).all())


# --------------------------------------------------------------------------- #
# Prerequisite evidence + cycle detection
# --------------------------------------------------------------------------- #
def prereq_graph(db: Session, term: str = REG_TERM,
                 rules: list[PrereqRule] | None = None) -> dict[str, list[str]]:
    if rules is None:
        rules = list(db.scalars(select(PrereqRule).where(
            PrereqRule.term == term, PrereqRule.active.is_(True))).all())
    return {r.course_code: _split_codes(r.prereq_codes) for r in rules}


def find_cycle_path(graph: dict[str, list[str]], start: str) -> list[str] | None:
    """Return a cycle path (repeated node at end) reachable from ``start``."""
    visited_done: set[str] = set()

    def dfs(node: str, path: list[str]) -> list[str] | None:
        for nxt in graph.get(node, []):
            if nxt in path:
                return path[path.index(nxt):] + [nxt]
            if nxt in visited_done:
                continue
            cyc = dfs(nxt, path + [nxt])
            if cyc is not None:
                return cyc
        visited_done.add(node)
        return None

    return dfs(start, [start])


def all_prereq_cycles(db: Session, term: str = REG_TERM) -> list[list[str]]:
    graph = prereq_graph(db, term)
    cycles: list[list[str]] = []
    seen_keys: set[str] = set()
    for code in graph:
        cyc = find_cycle_path(graph, code)
        if cyc:
            key = "+".join(cyc[:-1])
            if key not in seen_keys:
                seen_keys.add(key)
                cycles.append(cyc)
    return cycles


def active_exception(db: Session, student_id: int, course_code: str,
                     term: str = REG_TERM) -> PrereqException | None:
    return db.scalars(
        select(PrereqException)
        .where(
            PrereqException.student_id == student_id,
            PrereqException.course_code == course_code,
            PrereqException.term == term,
            PrereqException.status == "approved",
        )
        .order_by(PrereqException.id.desc())
    ).first()


def active_group_release(db: Session, student_id: int, group_key: str,
                         term: str = REG_TERM) -> GroupRelease | None:
    return db.scalars(
        select(GroupRelease)
        .where(
            GroupRelease.student_id == student_id,
            GroupRelease.term == term,
            GroupRelease.group_key == group_key,
            GroupRelease.status == "approved",
        )
        .order_by(GroupRelease.id.desc())
    ).first()


def prereq_evidence(db: Session, student_id: int, course_code: str,
                    term: str = REG_TERM) -> dict:
    """Concrete confirmed-pass evidence for every prerequisite of one course."""
    rule = db.scalar(select(PrereqRule).where(
        PrereqRule.course_code == course_code,
        PrereqRule.term == term,
        PrereqRule.active.is_(True),
    ))
    cycle = find_cycle_path(prereq_graph(db, term), course_code)
    waived = active_exception(db, student_id, course_code, term)
    passed = effective_passed(db, student_id)

    items: list[dict] = []
    if rule is not None:
        for code in _split_codes(rule.prereq_codes):
            fact = passed.get(code)
            if fact is not None:
                items.append({
                    "code": code, "satisfied": True, "state": "passed",
                    "fact_id": fact.id, "term": fact.term, "attempt": fact.attempt,
                    "recorded_day": fact.recorded_day,
                    "detail": f"已确认通过课次 #{fact.id}（{fact.term} 学期，第{fact.attempt}次修读，第{fact.recorded_day}日确认）",
                })
                continue
            live = db.scalars(
                select(GradeFact)
                .where(
                    GradeFact.student_id == student_id,
                    GradeFact.course_code == code,
                    GradeFact.voided.is_(False),
                )
                .order_by(GradeFact.id.desc())
            ).all()
            state = "missing"
            detail = "无任何成绩事实"
            if live:
                statuses = {f.status for f in live}
                latest = live[0]
                if "in_progress" in statuses:
                    state = "in_progress"
                    detail = f"{code} 尚在修（{latest.term}），在修不能当通过"
                elif "failed" in statuses:
                    state = "failed"
                    detail = f"{code} 有未通过记录，无有效通过"
                elif "unknown" in statuses:
                    state = "unknown"
                    detail = f"{code} 成绩待核/未知，不能当通过"
                else:
                    state = "missing"
                    detail = "无有效通过记录"
            items.append({
                "code": code, "satisfied": False, "state": state,
                "fact_id": live[0].id if live else None,
                "term": live[0].term if live else None,
                "attempt": live[0].attempt if live else None,
                "recorded_day": live[0].recorded_day if live else None,
                "detail": detail,
            })

    if rule is None:
        ok, reason = True, "该课程无先修规则"
    elif cycle is not None:
        ok, reason = False, "先修规则存在循环（规则错误）：" + " → ".join(cycle)
    elif waived is not None:
        ok = True
        reason = (f"学院已批准本生本课本学期先修例外（例外单 #{waived.id}）："
                  "仅限本人/本课程/本学期，不增加已获学分")
    elif rule.mode == "all":
        bad = [i for i in items if not i["satisfied"]]
        ok = not bad
        reason = "全部先修均已确认通过" if ok else "全部关系要求以下先修均通过：" + "；".join(
            f"{i['code']}（{i['detail']}）" for i in bad)
    else:
        good = [i for i in items if i["satisfied"]]
        ok = bool(good)
        reason = "任选关系：至少一门先修已确认通过" if ok else "任选关系要求至少一门先修通过，但均无确认通过证据"

    return {
        "course_code": course_code,
        "mode": rule.mode if rule else None,
        "rule_cycle": cycle,
        "items": items,
        "waived_by_exception_id": waived.id if waived else None,
        "ok": ok,
        "reason": reason,
    }


# --------------------------------------------------------------------------- #
# Seat / section serialization
# --------------------------------------------------------------------------- #
def section_counts(db: Session, section_id: int) -> tuple[int, int]:
    enrolled = db.scalar(select(func.count(Enrollment.id)).where(
        Enrollment.section_id == section_id, Enrollment.status == "enrolled")) or 0
    holding = db.scalar(select(func.count(SeatHold.id)).where(
        SeatHold.section_id == section_id, SeatHold.status == "holding")) or 0
    return int(enrolled), int(holding)


def section_dict(db: Session, s: ClassSection, course_map: dict[str, Course],
                 student_live_sections: set[int] | None = None) -> dict:
    enrolled, holding = section_counts(db, s.id)
    remaining = max(0, s.capacity - enrolled - holding)
    c = course_map.get(s.course_code)
    return {
        "id": s.id,
        "section_no": s.section_no,
        "course_code": s.course_code,
        "course_name": c.name if c else s.course_code,
        "half_credits": c.half_credits if c else None,
        "credits": (c.half_credits / 2) if c else None,
        "term": s.term,
        "teacher": s.teacher,
        "day_of_week": s.day_of_week,
        "start_period": s.start_period,
        "end_period": s.end_period,
        "slot_text": slot_text(s),
        "room": s.room,
        "capacity": s.capacity,
        "enrolled": enrolled,
        "holding": holding,
        "remaining": remaining,
        "active": s.active,
        "already_enrolled": s.id in (student_live_sections or set()),
    }


def live_enrollment_map(db: Session, student_id: int, term: str) -> dict[int, Enrollment]:
    rows = db.scalars(select(Enrollment).where(
        Enrollment.student_id == student_id, Enrollment.term == term,
        Enrollment.status == "enrolled")).all()
    return {e.section_id: e for e in rows}


# --------------------------------------------------------------------------- #
# Full basket evaluation (precheck + re-validation at commit time)
# --------------------------------------------------------------------------- #
def load_basket(db: Session, student_id: int, term: str) -> list[BasketItem]:
    return list(db.scalars(
        select(BasketItem).where(BasketItem.student_id == student_id,
                                 BasketItem.term == term)
        .order_by(BasketItem.id)
    ).all())


def evaluate_basket(db: Session, student_id: int, term: str = REG_TERM) -> dict:
    courses = {c.code: c for c in db.scalars(select(Course)).all()}
    groups = load_coreq_groups(db, term)
    comp_by_course = build_components(groups)
    items = load_basket(db, student_id, term)
    live_map = live_enrollment_map(db, student_id, term)
    live_sections = set(live_map)

    section_cache: dict[int, ClassSection] = {}
    selected: list[tuple[BasketItem, ClassSection]] = []
    for it in items:
        s = db.get(ClassSection, it.section_id)
        if s is None or not s.active or s.term != term:
            continue
        section_cache[s.id] = s
        selected.append((it, s))

    # ---- global time conflicts across the whole basket + existing enrolments
    conflict_pairs: list[dict] = []
    all_slots: list[tuple[dict, ClassSection, str]] = []
    for _it, s in selected:
        all_slots.append((section_dict(db, s, courses, live_sections), s, "课篮"))
    for sid, enr in live_map.items():
        s = section_cache.get(sid) or db.get(ClassSection, sid)
        if s is not None:
            section_cache[sid] = s
            all_slots.append((section_dict(db, s, courses, live_sections), s, "已在册"))
    for i in range(len(all_slots)):
        for j in range(i + 1, len(all_slots)):
            d1, s1, src1 = all_slots[i]
            d2, s2, src2 = all_slots[j]
            if s1.id == s2.id:
                continue
            if slots_conflict(s1, s2):
                conflict_pairs.append({
                    "a": {"section_no": d1["section_no"], "course_code": d1["course_code"],
                          "slot_text": d1["slot_text"], "source": src1},
                    "b": {"section_no": d2["section_no"], "course_code": d2["course_code"],
                          "slot_text": d2["slot_text"], "source": src2},
                    "reason": f"时间重叠：{d1['section_no']}（{d1['slot_text']}）与 "
                              f"{d2['section_no']}（{d2['slot_text']}）",
                })

    # ---- partition selected sections into closed components
    buckets: dict[str, dict] = {}
    order: list[str] = []
    for it, s in selected:
        comp = comp_by_course.get(s.course_code) or singleton_component(
            s.course_code, courses[s.course_code].name if s.course_code in courses else s.course_code)
        if comp.key not in buckets:
            buckets[comp.key] = {
                "key": comp.key, "title": comp.title, "is_coreq": comp.is_coreq,
                "members": comp.members, "group_codes": comp.group_codes,
                "entries": [],
            }
            order.append(comp.key)
        buckets[comp.key]["entries"].append((it, s))

    report_groups: list[dict] = []
    flat_problems: list[str] = list({c["reason"] for c in conflict_pairs})

    for key in sorted(order):
        b = buckets[key]
        entries = b["entries"]
        sec_dicts = [section_dict(db, s, courses, live_sections) for _it, s in entries]
        selected_codes = [s.course_code for _it, s in entries]

        reasons: list[str] = []
        # duplicate section-of-same-course choice
        code_count: dict[str, int] = {}
        for code in selected_codes:
            code_count[code] = code_count.get(code, 0) + 1
        for code, n in code_count.items():
            if n > 1:
                reasons.append(f"课程 {code} 在课篮中选了 {n} 个教学班，同一课程本学期只能登记一个教学班")

        missing = [m for m in b["members"] if m not in code_count]
        if missing:
            reasons.append(
                f"联修闭合组 {key} 不可拆分：还缺成员课程 {', '.join(missing)}"
                f"（{b['title']}）；必须整组同时登记")

        # prereq evidence per selected member course
        prereq_map: dict[str, dict] = {}
        for code in sorted(set(selected_codes)):
            pc = prereq_evidence(db, student_id, code, term)
            prereq_map[code] = pc
            if not pc["ok"]:
                reasons.append(f"[{code}] {pc['reason']}")

        # seat issues (own already-enrolled section does not need a seat)
        for d in sec_dicts:
            if d["already_enrolled"]:
                continue
            if d["remaining"] < 1:
                reasons.append(
                    f"名额不足：{d['section_no']}（{d['course_code']} {d['course_name']}）"
                    f"容量 {d['capacity']}，已选/在册 {d['enrolled']}，余 {d['remaining']}")

        # time conflicts touching this component's sections
        key_sec_ids = {d["id"] for d in sec_dicts}
        g_conflicts = [c for c in conflict_pairs
                       if any(c["a"]["section_no"] == d["section_no"] for d in sec_dicts)
                       or any(c["b"]["section_no"] == d["section_no"] for d in sec_dicts)]
        for c in g_conflicts:
            reasons.append(c["reason"])

        eligible = not reasons
        report_groups.append({
            "key": key,
            "title": b["title"],
            "is_coreq": b["is_coreq"],
            "group_codes": b["group_codes"],
            "members": b["members"],
            "selected_codes": sorted(set(selected_codes)),
            "missing_members": missing,
            "sections": sec_dicts,
            "prereq": prereq_map,
            "conflicts": g_conflicts,
            "reasons": reasons,
            "eligible": eligible,
            "already_enrolled_all": all(d["already_enrolled"] for d in sec_dicts) and bool(sec_dicts),
        })
        for r in reasons:
            if r not in flat_problems:
                flat_problems.append(r)

    # ---- three-ledger credit summary
    passed = effective_passed(db, student_id)
    earned_half = sum(f.half_credits for f in passed.values())
    enrolled_half = 0
    for e in live_map.values():
        c = courses.get(e.course_code)
        if c:
            enrolled_half += c.half_credits
    basket_half = 0
    for _it, s in selected:
        c = courses.get(s.course_code)
        if c:
            basket_half += c.half_credits

    return {
        "student_id": student_id,
        "term": term,
        "groups": report_groups,
        "conflicts": conflict_pairs,
        "problems": flat_problems,
        "eligible_all": all(g["eligible"] for g in report_groups) and bool(report_groups),
        "ledger": {
            "earned_half_credits": earned_half,
            "earned_credits": earned_half / 2,
            "enrolled_half_credits": enrolled_half,
            "enrolled_credits": enrolled_half / 2,
            "basket_half_credits": basket_half,
            "basket_credits": basket_half / 2,
        },
        "basket_count": len(items),
    }


# --------------------------------------------------------------------------- #
# Serialization
# --------------------------------------------------------------------------- #
def group_outcome_dict(g: GroupSubmission) -> dict:
    return {
        "id": g.id,
        "group_key": g.group_key,
        "group_title": g.group_title,
        "course_codes": json.loads(g.course_codes_json or "[]"),
        "section_ids": json.loads(g.section_ids_json or "[]"),
        "status": g.status,
        "reasons": json.loads(g.reasons_json or "[]"),
        "enrollment_ids": json.loads(g.enrollment_ids_json or "[]"),
        "hold_ids": json.loads(g.hold_ids_json or "[]"),
        "created_day": g.created_day,
    }


def batch_dict(b: SubmitBatch) -> dict:
    return {
        "id": b.id,
        "batch_no": b.batch_no,
        "student_id": b.student_id,
        "term": b.term,
        "protocol": b.protocol,
        "client_submit_id": b.client_submit_id,
        "consent_partial": b.consent_partial,
        "consent_group_keys": json.loads(b.consent_groups_json or "[]"),
        "status": b.status,
        "summary": json.loads(b.summary_json or "{}"),
        "created_day": b.created_day,
        "created_at": b.created_at.isoformat() if b.created_at else None,
        "groups": [group_outcome_dict(g) for g in sorted(b.group_results, key=lambda x: x.id)],
    }


def enrollment_dict(db: Session, e: Enrollment, courses: dict[str, Course] | None = None) -> dict:
    s = db.get(ClassSection, e.section_id)
    if courses is None:
        courses = {c.code: c for c in db.scalars(select(Course)).all()}
    c = courses.get(e.course_code)
    return {
        "id": e.id,
        "student_id": e.student_id,
        "section_id": e.section_id,
        "section_no": s.section_no if s else None,
        "course_code": e.course_code,
        "course_name": c.name if c else e.course_code,
        "credits": (c.half_credits / 2) if c else None,
        "half_credits": c.half_credits if c else None,
        "term": e.term,
        "slot_text": slot_text(s) if s else None,
        "room": s.room if s else None,
        "teacher": s.teacher if s else None,
        "group_key": e.group_key,
        "batch_id": e.batch_id,
        "status": e.status,
        "created_day": e.created_day,
        "withdrawn_day": e.withdrawn_day,
        "withdraw_kind": e.withdraw_kind,
    }


def withdrawal_dict(w: WithdrawalRecord) -> dict:
    return {
        "id": w.id,
        "enrollment_id": w.enrollment_id,
        "student_id": w.student_id,
        "section_id": w.section_id,
        "course_code": w.course_code,
        "term": w.term,
        "kind": w.kind,
        "reason": w.reason,
        "day": w.day,
        "actor_id": w.actor_id,
        "created_at": w.created_at.isoformat() if w.created_at else None,
    }


# --------------------------------------------------------------------------- #
# Formal grouped submission (the platform's chosen protocol)
# --------------------------------------------------------------------------- #
def _audit(db: Session, actor_id: int, student_id: int | None, action: str,
           detail: str, day: int) -> None:
    db.add(AuditLog(actor_id=actor_id, student_id=student_id, day=day,
                    action=action, detail=detail))


def process_submission(
    db: Session,
    *,
    student_id: int,
    term: str,
    client_submit_id: str,
    consent_partial: bool,
    consent_group_keys: list[str],
    day: int = 0,
    actor_id: int | None = None,
) -> tuple[dict, bool]:
    """Run the grouped-partial protocol. Returns (batch_dict, replay).

    Each closed component is one atomic unit; groups commit independently so
    eligible groups can succeed while unrelated groups fail (partial success),
    and co-requisite groups are never split.
    """
    actor_id = actor_id or student_id

    existing = db.scalars(select(SubmitBatch).where(
        SubmitBatch.student_id == student_id,
        SubmitBatch.client_submit_id == client_submit_id,
    )).first()
    if existing is not None:
        return batch_dict(existing), True

    if not consent_partial:
        raise RegistrationError(
            "本平台采用「按联修闭合组逐组登记、允许部分登记」协议：提交前必须明确勾选"
            "“我已知晓各组并同意部分登记”", 400)

    report = evaluate_basket(db, student_id, term)
    plan_keys = [g["key"] for g in report["groups"]]
    missing_consent = [k for k in plan_keys if k not in set(consent_group_keys or [])]
    if missing_consent:
        raise RegistrationError(
            "提交确认缺少对以下联修组的知情确认：" + "、".join(missing_consent), 400)

    batch = SubmitBatch(
        batch_no="PENDING", student_id=student_id, term=term,
        protocol="grouped_partial", client_submit_id=client_submit_id,
        consent_partial=True,
        consent_groups_json=json.dumps(plan_keys, ensure_ascii=False),
        status="completed", created_day=day,
        summary_json=json.dumps({"planned_groups": len(plan_keys)}, ensure_ascii=False),
    )
    db.add(batch)
    db.flush()
    batch.batch_no = f"SB{batch.id:06d}"
    db.commit()  # persist the ticket and release any read snapshot before racing

    for gplan in report["groups"]:
        register_one_group(db, batch, student_id, term, gplan["key"], day, actor_id)

    db.refresh(batch)
    outcomes = batch.group_results
    n_ok = sum(1 for g in outcomes if g.status == "succeeded")
    n_again = sum(1 for g in outcomes if g.status == "already_enrolled")
    n_fail = sum(1 for g in outcomes if g.status == "failed")
    enrolled_half = 0
    for g in outcomes:
        if g.status in ("succeeded", "already_enrolled"):
            for code in json.loads(g.course_codes_json or "[]"):
                course = db.scalars(select(Course).where(Course.code == code)).first()
                if course:
                    enrolled_half += course.half_credits
    batch.status = "all_failed" if n_fail and not (n_ok or n_again) else "completed"
    batch.summary_json = json.dumps({
        "planned_groups": len(outcomes),
        "succeeded": n_ok, "already_enrolled": n_again, "failed": n_fail,
        "enrolled_half_credits": enrolled_half,
        "enrolled_credits": enrolled_half / 2,
    }, ensure_ascii=False)
    _audit(db, actor_id, student_id, "registration_submitted",
           f"提交单 {batch.batch_no}：成功组 {n_ok}，已在册组 {n_again}，失败组 {n_fail}",
           day)
    db.commit()
    return batch_dict(batch), False


def register_one_group(db: Session, batch: SubmitBatch, student_id: int,
                       term: str, group_key: str, day: int, actor_id: int) -> dict:
    """Atomically register one closed component. The global lock makes the
    last-seat race deterministic in this single-process simulation; the real
    atomicity guarantee is the single transaction that inserts ALL of the
    group's enrollments together."""
    with _GROUP_LOCK:
        # End any snapshot/transaction opened before waiting on the lock so a
        # concurrent winner's committed seats are visible and no read lock
        # blocks the writer.
        db.rollback()
        batch = db.get(SubmitBatch, batch.id)
        report = evaluate_basket(db, student_id, term)
        g = next((x for x in report["groups"] if x["key"] == group_key), None)
        if g is None:
            gs = GroupSubmission(
                batch_id=batch.id, student_id=student_id, group_key=group_key,
                group_title="（课篮已变更）", course_codes_json="[]",
                section_ids_json="[]", status="failed",
                reasons_json=json.dumps(["该组在最新课篮中不存在，可能已被移除"], ensure_ascii=False),
                created_day=day)
            db.add(gs)
            db.commit()
            return group_outcome_dict(gs)

        if not g["eligible"]:
            gs = GroupSubmission(
                batch_id=batch.id, student_id=student_id, group_key=g["key"],
                group_title=g["title"],
                course_codes_json=json.dumps(g["members"], ensure_ascii=False),
                section_ids_json=json.dumps([s["id"] for s in g["sections"]]),
                status="failed",
                reasons_json=json.dumps(g["reasons"], ensure_ascii=False),
                created_day=day)
            db.add(gs)
            _audit(db, actor_id, student_id, "registration_group_failed",
                   f"组 {g['key']} 未正式登记：" + "；".join(g["reasons"]), day)
            db.commit()
            return group_outcome_dict(gs)

        live_map = live_enrollment_map(db, student_id, term)
        new_sections = [s for s in g["sections"] if s["id"] not in live_map]
        already = [s for s in g["sections"] if s["id"] in live_map]

        # Fresh seat re-check inside the critical section.
        for s in new_sections:
            enrolled, holding = section_counts(db, s["id"])
            remaining = s["capacity"] - enrolled - holding
            if remaining < 1:
                reason = (f"名额竞争失败：{s['section_no']}（{s['course_code']}）"
                          f"最后座位已被其他登记占用（余 {remaining}）；本联修组整体不成，"
                          "两课均未登记")
                gs = GroupSubmission(
                    batch_id=batch.id, student_id=student_id, group_key=g["key"],
                    group_title=g["title"],
                    course_codes_json=json.dumps(g["members"], ensure_ascii=False),
                    section_ids_json=json.dumps([x["id"] for x in g["sections"]]),
                    status="failed", reasons_json=json.dumps([reason], ensure_ascii=False),
                    created_day=day)
                db.add(gs)
                _audit(db, actor_id, student_id, "registration_group_failed",
                       f"组 {g['key']} 抢座失败（原子回滚，无任何一课入册）", day)
                db.commit()
                return group_outcome_dict(gs)

        status = "already_enrolled" if not new_sections else "succeeded"
        gs = GroupSubmission(
            batch_id=batch.id, student_id=student_id, group_key=g["key"],
            group_title=g["title"],
            course_codes_json=json.dumps(g["members"], ensure_ascii=False),
            section_ids_json=json.dumps([s["id"] for s in g["sections"]]),
            status=status, reasons_json=json.dumps([]),
            enrollment_ids_json=None, hold_ids_json=None, created_day=day)
        db.add(gs)
        db.flush()

        hold_ids: list[int] = []
        holds: list[SeatHold] = []
        for s in new_sections:
            h = SeatHold(student_id=student_id, section_id=s["id"], batch_id=batch.id,
                         group_key=g["key"], purpose="submit", status="holding",
                         created_day=day)
            db.add(h)
            db.flush()
            holds.append(h)
            hold_ids.append(h.id)

        enrollment_ids: list[int] = []
        for s in new_sections:
            enr = Enrollment(
                student_id=student_id, section_id=s["id"], course_code=s["course_code"],
                term=term, group_key=g["key"], batch_id=batch.id,
                group_submission_id=gs.id, status="enrolled", created_day=day)
            db.add(enr)
            db.flush()
            enrollment_ids.append(enr.id)

        for h in holds:
            h.status = "converted"
            h.resolved_day = day
        gs.enrollment_ids_json = json.dumps(enrollment_ids)
        gs.hold_ids_json = json.dumps(hold_ids)
        msg = (f"联修组 {g['key']} 原子登记成功：{', '.join(s['section_no'] for s in new_sections)}"
               f" 同时正式在册（{len(enrollment_ids)} 个教学班，同成同败）")
        if already:
            msg += f"；{', '.join(s['section_no'] for s in already)} 此前已在册"
        _audit(db, actor_id, student_id, "registration_group_succeeded", msg, day)
        db.commit()
        return group_outcome_dict(gs)


# --------------------------------------------------------------------------- #
# Whole-basket rehearsal (the alternative all-or-nothing boundary, simulated
# with real temporary holds that are always released here)
# --------------------------------------------------------------------------- #
def whole_basket_rehearsal(db: Session, student_id: int, term: str,
                           day: int = 0, actor_id: int | None = None) -> dict:
    actor_id = actor_id or student_id
    with _GROUP_LOCK:
        db.rollback()
        report = evaluate_basket(db, student_id, term)
        section_ids: list[int] = []
        seen: set[int] = set()
        for g in report["groups"]:
            for s in g["sections"]:
                if s["id"] not in seen:
                    seen.add(s["id"])
                    section_ids.append(s["id"])

        seat_blockers: list[str] = []
        holds: list[SeatHold] = []
        for sid in section_ids:
            s = db.get(ClassSection, sid)
            enrolled, holding = section_counts(db, sid)
            remaining = s.capacity - enrolled - holding
            if remaining >= 1:
                h = SeatHold(student_id=student_id, section_id=sid,
                             group_key=next((g["key"] for g in report["groups"]
                                             if any(x["id"] == sid for x in g["sections"])), None),
                             purpose="whole_rehearsal", status="holding", created_day=day)
                db.add(h)
                db.flush()
                holds.append(h)
            else:
                seat_blockers.append(
                    f"{s.section_no}（{s.course_code}）名额不足：容量 {s.capacity}，余 {remaining}")

        blockers = list(report["problems"]) + seat_blockers
        ready = not blockers and bool(section_ids)
        if ready:
            release_reason = ("整篮资格与名额均齐备；本平台正式协议为分组登记，"
                              "此次整篮预演的临时保位全部释放，不产生正式登记")
        else:
            release_reason = ("整篮未齐，按「整篮一次登记」边界，已取得的临时保位"
                              "（含联修组 AB 的保位）一并释放，全篮不正式登记。阻断："
                              + "；".join(blockers))
        for h in holds:
            h.status = "released"
            h.resolved_day = day
            h.reason = release_reason
        _audit(db, actor_id, student_id, "whole_basket_rehearsal",
               f"整篮预演 ready={ready}，临保 {len(holds)} 条全部释放；"
               f"阻断 {len(blockers)} 项", day)
        db.commit()
        return {
            "whole_ready": ready,
            "blockers": blockers,
            "released_hold_ids": [h.id for h in holds],
            "hold_count": len(holds),
            "report": report,
        }


# --------------------------------------------------------------------------- #
# Withdrawal with co-requisite integrity
# --------------------------------------------------------------------------- #
def withdraw_enrollment(
    db: Session,
    *,
    actor: User,
    enrollment_id: int,
    reason: str | None,
    resolution: str,          # cascade / replace
    new_section_id: int | None,
    day: int = 0,
) -> dict:
    e = db.get(Enrollment, enrollment_id)
    if e is None or e.status != "enrolled":
        raise RegistrationError("在册登记不存在或已退选", 404)
    if actor.role == "student" and e.student_id != actor.id:
        raise RegistrationError("只能办理本人的退选", 403)

    student_id = e.student_id
    term = e.term
    with _GROUP_LOCK:
        db.rollback()
        e = db.get(Enrollment, enrollment_id)
        group_rows = [x for x in live_enrollment_map(db, student_id, term).values()
                      if x.group_key == e.group_key]
        release = active_group_release(db, student_id, e.group_key, term)

        if resolution == "replace":
            if not new_section_id:
                raise RegistrationError("补合法联修必须指定顶替的新教学班", 400)
            new_sec = db.get(ClassSection, new_section_id)
            old_sec = db.get(ClassSection, e.section_id)
            if new_sec is None or not new_sec.active:
                raise RegistrationError("新教学班不存在或已停开", 404)
            if new_sec.course_code != e.course_code:
                raise RegistrationError(
                    f"补位教学班必须属于同一课程 {e.course_code}（联修关系按课程组成立，"
                    "不能用别的课程顶替联修成员）", 400)
            if new_sec.id == e.section_id:
                raise RegistrationError("新教学班与原教学班相同，无需补位", 400)
            # prerequisites must still hold under current evidence/exception
            pc = prereq_evidence(db, student_id, e.course_code, term)
            if not pc["ok"]:
                raise RegistrationError(f"补位登记资格不满足：{pc['reason']}", 400)
            # time conflict against the remaining group members + other enrolments
            others = [x for x in live_enrollment_map(db, student_id, term).values()
                      if x.id != e.id]
            for oe in others:
                os_ = db.get(ClassSection, oe.section_id)
                if os_ and slots_conflict(new_sec, os_):
                    raise RegistrationError(
                        f"新教学班 {new_sec.section_no} 与已在册的 {os_.section_no} "
                        f"时段重叠（{slot_text(new_sec)} vs {slot_text(os_)}）", 400)
            enrolled, holding = section_counts(db, new_sec.id)
            if new_sec.capacity - enrolled - holding < 1:
                raise RegistrationError(
                    f"新教学班 {new_sec.section_no} 名额已满，无法补位", 409)

            w = WithdrawalRecord(
                enrollment_id=e.id, student_id=student_id, section_id=e.section_id,
                course_code=e.course_code, term=term, kind="replacement",
                reason=reason or f"退旧班 {old_sec.section_no}，补合法联修班 {new_sec.section_no}",
                day=day, actor_id=actor.id)
            db.add(w)
            e.status = "withdrawn"
            e.withdrawn_day = day
            e.withdraw_kind = "replacement"
            new_e = Enrollment(
                student_id=student_id, section_id=new_sec.id, course_code=e.course_code,
                term=term, group_key=e.group_key, status="enrolled", created_day=day)
            db.add(new_e)
            _audit(db, actor.id, student_id, "withdraw_replace",
                   f"退 {old_sec.section_no} 并补位 {new_sec.section_no}（同课程合法联修补位），"
                   f"组 {e.group_key} 其余成员保留", day)
            db.commit()
            return {"mode": "replace", "withdrawn": [withdrawal_dict(w)],
                    "enrolled": [enrollment_dict(db, new_e)]}

        # Default / cascade: without a college release the whole closed group
        # must come out together — never leave A registered while B is deleted.
        if len(group_rows) > 1 and release is None:
            withdrawn = []
            for ge in group_rows:
                sec = db.get(ClassSection, ge.section_id)
                kind = "student_withdraw" if ge.id == e.id else "cascade_withdraw"
                w = WithdrawalRecord(
                    enrollment_id=ge.id, student_id=student_id, section_id=ge.section_id,
                    course_code=ge.course_code, term=term, kind=kind,
                    reason=(reason or "学生退选") + (
                        "" if kind == "student_withdraw"
                        else f"；联修组 {e.group_key} 不可拆分，连带同时退选"),
                    day=day, actor_id=actor.id)
                db.add(w)
                ge.status = "withdrawn"
                ge.withdrawn_day = day
                ge.withdraw_kind = kind
                withdrawn.append(w)
            _audit(db, actor.id, student_id, "withdraw_group_cascade",
                   f"学生退 {e.course_code} 触发联修闭合组 {e.group_key} 整组同退 "
                   f"{len(group_rows)} 个教学班（不能先删 B 留下无资格 A）", day)
            db.commit()
            return {"mode": "cascade",
                    "withdrawn": [withdrawal_dict(w) for w in withdrawn],
                    "enrolled": []}

        # Singleton group OR college-confirmed release: solo withdrawal allowed.
        kind = "college_release" if release is not None and len(group_rows) > 1 else "student_withdraw"
        w = WithdrawalRecord(
            enrollment_id=e.id, student_id=student_id, section_id=e.section_id,
            course_code=e.course_code, term=term, kind=kind,
            reason=reason or ("经学院确认解除联修绑定，可单退" if kind == "college_release" else "学生退选"),
            day=day, actor_id=actor.id)
        db.add(w)
        e.status = "withdrawn"
        e.withdrawn_day = day
        e.withdraw_kind = kind
        _audit(db, actor.id, student_id, "withdraw_single",
               f"单退 {e.course_code}（{e.group_key}，方式 {kind}）", day)
        db.commit()
        return {"mode": "single", "withdrawn": [withdrawal_dict(w)], "enrolled": []}
