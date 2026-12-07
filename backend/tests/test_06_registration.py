"""Feature 5 tests: prerequisites vs co-requisites, semester registration.

Narrative order matters within this module (the seeded heyao A/B/C/X story
advances across tests), mirroring test_02's staged scenario style. A separate
test_07 covers the real-thread last-seat race.

Covered mandatory checks:
  * same course name + different stable code are different courses (DB301/DB302)
  * cross-term prerequisite evidence (MATH101 passed in 2024-1)
  * three-course co-requisite closed ring (LOOP_AB + LOOP_BC -> L301/2/3)
  * class time overlap (A101-01 Mon 1-2 vs C103-02 Mon 1-2)
  * exception approval / revocation "at the same moment" as re-registration
  * headline A/B/C sample: no-exception rejection -> approved exception ->
    grouped AB atomic success (6 credits planned/registered) + C pending;
    whole-basket rehearsal releases AB holds when the basket is not whole-ready
  * X in progress never counts; X later passed resolves evidence but does not
    auto-grab seats
  * hold / formal enrollment / real withdrawal are separate ledgers
  * withdrawing B forces the whole co-group out (or legal replacement / college
    release), never leaving A unqualified
  * prereq cycles are rule errors; co-req cycles are legal closed groups
  * three ledgers (pre-audit plan / formal roster / earned grades) stay apart
"""
from __future__ import annotations

import json

from sqlalchemy import select

from app.database import SessionLocal
from app.models import Enrollment, GroupSubmission, SeatHold, SubmitBatch, WithdrawalRecord


TERM = "2026-2"


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _precheck(client, headers, sid):
    r = client.post("/api/registration/basket/precheck", headers=headers,
                    json={"student_id": sid, "term": TERM})
    assert r.status_code == 200, r.text
    return r.json()


def _submit(client, headers, sid, key, day, consent_keys=None, consent=True):
    if consent_keys is None:
        report = _precheck(client, headers, sid)
        consent_keys = [g["key"] for g in report["groups"]]
    return client.post("/api/registration/submit", headers=headers, json={
        "student_id": sid, "term": TERM, "client_submit_id": key,
        "consent_partial": consent, "consent_group_keys": consent_keys, "day": day,
    })


def _group(batch, key):
    return next(g for g in batch["groups"] if g["group_key"] == key)


def _section_id(client, headers, section_no):
    sections = client.get(f"/api/registration/sections?term={TERM}", headers=headers).json()
    return next(s["id"] for s in sections if s["section_no"] == section_no)


def _basket_item_id(client, headers, sid, section_no):
    basket = client.get(f"/api/registration/students/{sid}/basket?term={TERM}",
                        headers=headers).json()["items"]
    return next(i["id"] for i in basket if i["section"]["section_no"] == section_no)


def _live_enrollments(sid):
    db = SessionLocal()
    try:
        return db.scalars(select(Enrollment).where(
            Enrollment.student_id == sid, Enrollment.status == "enrolled")).all()
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# 1. rules / evidence: same-name, cross-term, all/any, cycles
# --------------------------------------------------------------------------- #
def test_01_rules_evidence_samename_crossterm_and_cycle(client, auth, ids):
    heyao = ids["heyao"]
    rules = client.get("/api/registration/rules", headers=auth["heyao"]).json()

    # Prereq cycle is detected as a RULE error.
    assert ["CY101", "CY102", "CY101"] in rules["prereq_cycles"]
    assert rules["cycle_error"] is True

    # Co-req closure: the A/B pair keeps its group key; overlapping groups
    # merge into the three-course ring key.
    comp_keys = {c["key"]: c for c in rules["components"]}
    assert comp_keys["CORE_AB"]["members"] == ["A101", "B102"]
    ring = comp_keys["CMP:L301+L302+L303"]
    assert ring["members"] == ["L301", "L302", "L303"]
    assert set(ring["group_codes"]) == {"LOOP_AB", "LOOP_BC"}

    # Same name + different code = different courses with different rules.
    courses = client.get("/api/courses", headers=auth["heyao"]).json()
    same_name = [c for c in courses if c["name"] == "数据库系统"]
    assert {c["code"] for c in same_name} == {"DB301", "DB302"}

    ev = client.get(f"/api/registration/students/{heyao}/prereq-evidence",
                    headers=auth["heyao"]).json()["evidence"]
    by_course = {e["course_code"]: e for e in ev}

    # A101 requires X104 all-of; X is in progress -> not passed evidence.
    a = by_course["A101"]
    assert a["mode"] == "all"
    x = next(i for i in a["items"] if i["code"] == "X104")
    assert x["satisfied"] is False and x["state"] == "in_progress"
    assert "在修" in x["detail"]
    assert a["ok"] is False and "在修" in a["reason"]

    # Cross-term: MATH101 passed in 2024-1 still satisfies MATH201.
    m201 = by_course["MATH201"]
    m101 = next(i for i in m201["items"] if i["code"] == "MATH101")
    assert m101["satisfied"] is True and m101["term"] == "2024-1"
    assert m201["ok"] is True

    # any-of: MATH202 is satisfied by the old MATH101 pass even though X pending.
    assert by_course["MATH202"]["mode"] == "any"
    assert by_course["MATH202"]["ok"] is True

    # Same-name pair diverges by code: DB301 ok via MATH101, DB302 blocked by X.
    assert by_course["DB301"]["ok"] is True
    assert by_course["DB302"]["ok"] is False
    assert any(i["code"] == "X104" and not i["satisfied"]
               for i in by_course["DB302"]["items"])


# --------------------------------------------------------------------------- #
# 2. seeded basket precheck + whole-basket rehearsal (protocol A boundary)
# --------------------------------------------------------------------------- #
def test_02_seeded_basket_precheck_and_whole_rehearsal_releases_holds(client, auth, ids):
    heyao = ids["heyao"]
    ov = client.get(f"/api/registration/students/{heyao}/overview",
                    headers=auth["heyao"]).json()
    assert {i["section"]["section_no"] for i in ov["basket"]} == {
        "A101-01", "B102-01", "C103-01"}

    report = _precheck(client, auth["heyao"], heyao)
    by_key = {g["key"]: g for g in report["groups"]}
    assert set(by_key) == {"CORE_AB", "IND:C103"}

    ab = by_key["CORE_AB"]
    assert ab["eligible"] is False
    assert any("X104" in r and "在修" in r for r in ab["reasons"])
    c = by_key["IND:C103"]
    assert c["eligible"] is False
    assert any("名额不足" in r and "C103-01" in r for r in c["reasons"])
    # The three headline slots do not overlap.
    assert report["conflicts"] == []
    # Plan credits are 9 (A/B/C each 3); earned ledger is only MATH101 = 4.
    assert report["ledger"]["basket_credits"] == 9
    assert report["ledger"]["earned_credits"] == 4

    # Whole-basket rehearsal: C has no seat -> not whole-ready; the AB holds
    # (seat-available) are taken then released together; nothing formal.
    r = client.post("/api/registration/basket/whole-rehearsal",
                    headers=auth["heyao"], json={"student_id": heyao, "term": TERM, "day": 10})
    assert r.status_code == 200, r.text
    rehearsed = r.json()
    assert rehearsed["whole_ready"] is False
    assert any("C103-01" in b for b in rehearsed["blockers"])
    assert len(rehearsed["released_hold_ids"]) == 2  # A101-01 + B102-01
    db = SessionLocal()
    try:
        holds = db.scalars(select(SeatHold).where(
            SeatHold.student_id == heyao, SeatHold.purpose == "whole_rehearsal")).all()
        assert len(holds) == 2
        assert {h.status for h in holds} == {"released"}
        assert {h.section_id for h in holds} == {
            _section_id(client, auth["heyao"], "A101-01"),
            _section_id(client, auth["heyao"], "B102-01"),
        }
        assert db.scalars(select(Enrollment).where(
            Enrollment.student_id == heyao)).first() is None
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# 3. first formal submit: no exception -> AB blocked by X, C blocked by seats;
#    old rejection retained; idempotent by client key; query by batch number
# --------------------------------------------------------------------------- #
def test_03_first_submit_all_groups_failed_idempotent_and_batch_query(client, auth, ids):
    heyao = ids["heyao"]
    r = _submit(client, auth["heyao"], heyao, "heyao-attempt-1", day=10)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["replay"] is False
    batch = body["batch"]
    assert batch["protocol"] == "grouped_partial"
    assert batch["consent_partial"] is True
    assert batch["status"] == "all_failed"
    ab = _group(batch, "CORE_AB")
    cg = _group(batch, "IND:C103")
    assert ab["status"] == "failed"
    assert any("X104" in reason for reason in ab["reasons"])
    assert cg["status"] == "failed"
    assert any("名额" in reason for reason in cg["reasons"])

    db = SessionLocal()
    try:
        assert db.scalars(select(Enrollment).where(
            Enrollment.student_id == heyao, Enrollment.status == "enrolled")).first() is None
        n_batches = len(db.scalars(select(SubmitBatch).where(
            SubmitBatch.student_id == heyao,
            SubmitBatch.client_submit_id == "heyao-attempt-1")).all())
        assert n_batches == 1
        n_results = len(db.scalars(select(GroupSubmission).where(
            GroupSubmission.batch_id == batch["id"])).all())
        assert n_results == 2
    finally:
        db.close()

    # Unknown-reply recovery: query by the human batch number, no new occupation.
    q = client.get(f"/api/registration/submit-batches/{batch['batch_no']}",
                   headers=auth["heyao"])
    assert q.status_code == 200
    assert q.json()["id"] == batch["id"]
    assert client.get("/api/registration/submit-batches/SB999999",
                      headers=auth["heyao"]).status_code == 404

    # Replaying the same idempotency key returns the original ticket.
    r2 = _submit(client, auth["heyao"], heyao, "heyao-attempt-1", day=10)
    assert r2.json()["replay"] is True
    assert r2.json()["batch"]["id"] == batch["id"]
    db = SessionLocal()
    try:
        assert len(db.scalars(select(SubmitBatch).where(
            SubmitBatch.student_id == heyao,
            SubmitBatch.client_submit_id == "heyao-attempt-1")).all()) == 1
    finally:
        db.close()

    # Consent is mandatory and must name the actual groups.
    r = client.post("/api/registration/submit", headers=auth["heyao"], json={
        "student_id": heyao, "client_submit_id": "heyao-no-consent",
        "consent_partial": False, "consent_group_keys": [], "day": 10})
    assert r.status_code == 400 and "部分登记" in r.json()["detail"]
    r = client.post("/api/registration/submit", headers=auth["heyao"], json={
        "student_id": heyao, "client_submit_id": "heyao-missing-keys",
        "consent_partial": True, "consent_group_keys": ["CORE_AB"], "day": 10})
    assert r.status_code == 400 and "知情确认" in r.json()["detail"]

    # Student cannot read another student's overview.
    r = client.get(f"/api/registration/students/{ids['tuiyu']}/overview",
                   headers=auth["heyao"])
    assert r.status_code == 403


# --------------------------------------------------------------------------- #
# 4. college approves the scoped A exception -> retry: AB atomic success (6
#    credits), C still pending; three ledgers stay separated; old rejection kept
# --------------------------------------------------------------------------- #
def test_04_exception_approved_retry_ab_succeeds_c_pending_three_ledgers(client, auth, ids):
    heyao = ids["heyao"]
    r = client.post("/api/registration/exceptions", headers=auth["heyao"], json={
        "student_id": heyao, "course_code": "A101", "term": TERM,
        "reason": "X104 考核中，预计本学期可通过，申请 A101 先修例外", "day": 11})
    assert r.status_code == 200, r.text
    ex = r.json()
    assert ex["status"] == "pending"

    # Duplicate pending application is rejected.
    r = client.post("/api/registration/exceptions", headers=auth["heyao"], json={
        "student_id": heyao, "course_code": "A101", "term": TERM, "reason": "重复申请", "day": 11})
    assert r.status_code == 409

    r = client.post(f"/api/registration/exceptions/{ex['id']}/decide",
                    headers=auth["college"], json={
                        "approve": True,
                        "note": "学院批准：仅限何瑶本人、A101、2026-2 学期；不增加已获学分",
                        "day": 11})
    assert r.status_code == 200 and r.json()["status"] == "approved"

    # Student role cannot approve exceptions.
    r = client.post(f"/api/registration/exceptions/{ex['id']}/decide",
                    headers=auth["heyao"], json={"approve": False, "day": 11})
    assert r.status_code == 403

    report = _precheck(client, auth["heyao"], heyao)
    ab = next(g for g in report["groups"] if g["key"] == "CORE_AB")
    assert ab["eligible"] is True
    assert ab["prereq"]["A101"]["waived_by_exception_id"] == ex["id"]

    r = _submit(client, auth["heyao"], heyao, "heyao-attempt-2", day=11)
    assert r.status_code == 200, r.text
    batch = r.json()["batch"]
    assert batch["status"] == "completed"
    ab = _group(batch, "CORE_AB")
    cg = _group(batch, "IND:C103")
    assert ab["status"] == "succeeded"
    assert len(ab["enrollment_ids"]) == 2          # both course sections atomically
    assert cg["status"] == "failed"
    assert any("名额" in x for x in cg["reasons"])

    # Formal roster: exactly A+B, never C; both group rows share CORE_AB.
    live = _live_enrollments(heyao)
    assert {e.course_code for e in live} == {"A101", "B102"}
    assert {e.group_key for e in live} == {"CORE_AB"}

    # Seats are now exhausted for A/B (chenmo + heyao) and C was already full.
    sections = {s["section_no"]: s for s in
                client.get(f"/api/registration/sections?term={TERM}",
                           headers=auth["heyao"]).json()}
    assert sections["A101-01"]["remaining"] == 0
    assert sections["B102-01"]["remaining"] == 0
    assert sections["C103-01"]["remaining"] == 0

    # Three ledgers separated: earned stays 4 credits (MATH101 only); the AB
    # registration is 6 credits 在册 but no GradeFact for A101/B102 exists.
    ov = client.get(f"/api/registration/students/{heyao}/overview",
                    headers=auth["heyao"]).json()
    led = ov["precheck"]["ledger"]
    assert led["earned_credits"] == 4
    assert led["enrolled_credits"] == 6
    assert led["basket_credits"] == 9
    grades = client.get(f"/api/students/{heyao}/grades", headers=auth["heyao"]).json()
    assert not any(g["course_code"] in ("A101", "B102", "C103") and g["status"] == "passed"
                   for g in grades)

    # Temporary holds were converted (separate ledger), not left holding.
    db = SessionLocal()
    try:
        holds = db.scalars(select(SeatHold).where(
            SeatHold.student_id == heyao, SeatHold.purpose == "submit")).all()
        assert len(holds) == 2 and {h.status for h in holds} == {"converted"}
        # The old failed ticket is still queryable with its rejection basis.
        old = db.scalars(select(SubmitBatch).where(
            SubmitBatch.client_submit_id == "heyao-attempt-1")).first()
        old_groups = db.scalars(select(GroupSubmission).where(
            GroupSubmission.batch_id == old.id)).all()
        assert all(g.status == "failed" for g in old_groups)
    finally:
        db.close()

    # The batch list shows both tickets and the page-level "not all green"
    # truth: C has no enrollment.
    batches = client.get(f"/api/registration/submit-batches?student_id={heyao}",
                         headers=auth["heyao"]).json()
    keys = {b["client_submit_id"]: b for b in batches}
    assert "heyao-attempt-1" in keys and "heyao-attempt-2" in keys
    assert _group(keys["heyao-attempt-2"], "IND:C103")["status"] == "failed"


# --------------------------------------------------------------------------- #
# 5. exception revoked + dropping B cascades to A -> re-register blocked again
# --------------------------------------------------------------------------- #
def test_05_exception_revoked_and_drop_b_cascades_group(client, auth, ids):
    heyao = ids["heyao"]
    ex = client.get(f"/api/registration/students/{heyao}/exceptions",
                    headers=auth["heyao"]).json()[0]
    r = client.post(f"/api/registration/exceptions/{ex['id']}/revoke",
                    headers=auth["college"],
                    json={"note": "学院撤回 A101 例外（演示撤回与登记同刻的再校验）", "day": 12})
    assert r.status_code == 200 and r.json()["status"] == "revoked"

    # Student drops B102: the CORE_AB group has no college release -> the whole
    # closed group (A + B) is withdrawn atomically.
    ov = client.get(f"/api/registration/students/{heyao}/overview",
                    headers=auth["heyao"]).json()
    b_enr = next(e for e in ov["enrollments"]
                 if e["section_no"] == "B102-01" and e["status"] == "enrolled")
    r = client.post(f"/api/registration/enrollments/{b_enr['id']}/withdraw",
                    headers=auth["heyao"],
                    json={"reason": "学生退掉 B102", "resolution": "cascade", "day": 12})
    assert r.status_code == 200, r.text
    result = r.json()
    assert result["mode"] == "cascade"
    kinds = {w["kind"] for w in result["withdrawn"]}
    assert kinds == {"student_withdraw", "cascade_withdraw"}
    assert {w["course_code"] for w in result["withdrawn"]} == {"A101", "B102"}

    db = SessionLocal()
    try:
        live = db.scalars(select(Enrollment).where(
            Enrollment.student_id == heyao, Enrollment.status == "enrolled")).all()
        assert live == []
        records = db.scalars(select(WithdrawalRecord).where(
            WithdrawalRecord.student_id == heyao)).all()
        assert len(records) == 2
        assert any(w.kind == "cascade_withdraw" and w.course_code == "A101" for w in records)
    finally:
        db.close()

    # Same-moment re-registration after revocation: X still in progress and the
    # exception is gone -> CORE_AB blocked again; the earlier success stays history.
    r = _submit(client, auth["heyao"], heyao, "heyao-attempt-3", day=12)
    assert r.status_code == 200
    ab = _group(r.json()["batch"], "CORE_AB")
    assert ab["status"] == "failed"
    assert any("X104" in reason for reason in ab["reasons"])
    assert _live_enrollments(heyao) == []


# --------------------------------------------------------------------------- #
# 6. X actually passes later -> evidence resolved, but no auto seat grabbing
# --------------------------------------------------------------------------- #
def test_06_x_passes_later_resolves_evidence_without_auto_registration(client, auth, ids):
    heyao = ids["heyao"]
    grades = client.get(f"/api/students/{heyao}/grades", headers=auth["heyao"]).json()
    x_fact = next(g for g in grades if g["course_code"] == "X104" and g["status"] == "in_progress")

    r = client.post("/api/grades/correct", headers=auth["college"], json={
        "grade_fact_id": x_fact["id"], "new_status": "passed",
        "note": "X104 期末考核通过，确认已通过课次"})
    assert r.status_code == 200, r.text

    ev = client.get(f"/api/registration/students/{heyao}/prereq-evidence",
                    headers=auth["heyao"]).json()["evidence"]
    a = next(e for e in ev if e["course_code"] == "A101")
    assert a["ok"] is True
    x = next(i for i in a["items"] if i["code"] == "X104")
    assert x["satisfied"] is True and x["state"] == "passed"

    # The grade change must NOT create any registration or hold by itself.
    assert _live_enrollments(heyao) == []
    db = SessionLocal()
    try:
        assert db.scalars(select(SeatHold).where(
            SeatHold.student_id == heyao, SeatHold.status == "holding")).first() is None
    finally:
        db.close()

    # A fresh explicit grouped submission now succeeds on real evidence (the
    # revoked exception is not used); C remains the unrelated failed group.
    r = _submit(client, auth["heyao"], heyao, "heyao-attempt-4", day=13)
    assert r.status_code == 200, r.text
    batch = r.json()["batch"]
    ab = _group(batch, "CORE_AB")
    assert ab["status"] == "succeeded"
    assert _group(batch, "IND:C103")["status"] == "failed"
    assert {e.course_code for e in _live_enrollments(heyao)} == {"A101", "B102"}


# --------------------------------------------------------------------------- #
# 7. withdrawal resolutions: legal replacement section + college release
# --------------------------------------------------------------------------- #
def test_07_withdraw_replace_and_college_release(client, auth, ids):
    tuiyu = ids["tuiyu"]
    r = _submit(client, auth["tuiyu"], tuiyu, "tuiyu-1", day=14)
    assert r.status_code == 200, r.text
    batch = r.json()["batch"]
    wd = _group(batch, "WD_AB")
    assert wd["status"] == "succeeded" and len(wd["enrollment_ids"]) == 2

    ov = client.get(f"/api/registration/students/{tuiyu}/overview",
                    headers=auth["tuiyu"]).json()
    w102 = next(e for e in ov["enrollments"] if e["section_no"] == "W102-01"
                and e["status"] == "enrolled")
    w101 = next(e for e in ov["enrollments"] if e["section_no"] == "W101-01"
                and e["status"] == "enrolled")
    w102_02 = _section_id(client, auth["tuiyu"], "W102-02")

    # Replace B's section with the legal alternative of the SAME course:
    # A (W101) stays registered; old B section withdrawn as replacement.
    r = client.post(f"/api/registration/enrollments/{w102['id']}/withdraw",
                    headers=auth["tuiyu"], json={
                        "reason": "W102-01 时间不合适，补 W102-02",
                        "resolution": "replace", "new_section_id": w102_02, "day": 15})
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["mode"] == "replace"
    assert rep["withdrawn"][0]["kind"] == "replacement"
    assert rep["enrolled"][0]["section_no"] == "W102-02"

    live = {e["section_no"]: e for e in
            client.get(f"/api/registration/students/{tuiyu}/enrollments",
                       headers=auth["tuiyu"]).json() if e["status"] == "enrolled"}
    assert set(live) == {"W101-01", "W102-02"}
    assert live["W101-01"]["group_key"] == "WD_AB"

    # Replacing with a different course is rejected (co-requirement is course-level).
    other = _section_id(client, auth["tuiyu"], "W101-01")  # same course as A, not B
    r = client.post(f"/api/registration/enrollments/{live['W102-02']['id']}/withdraw",
                    headers=auth["tuiyu"], json={
                        "resolution": "replace", "new_section_id": other, "day": 15})
    assert r.status_code == 400 and "同一课程" in r.json()["detail"]

    # College confirms release of the WD_AB binding -> W101 may be withdrawn solo.
    r = client.post("/api/registration/group-releases", headers=auth["college"], json={
        "student_id": tuiyu, "term": TERM, "group_key": "WD_AB",
        "group_title": "退补选演练联修组",
        "reason": "学院确认屠宇以 W102-02 补位后可单退 W101", "day": 16})
    assert r.status_code == 200 and r.json()["status"] == "approved"
    rel_id = r.json()["id"]

    r = client.post(f"/api/registration/enrollments/{w101['id']}/withdraw",
                    headers=auth["tuiyu"],
                    json={"reason": "学院已确认解除", "resolution": "cascade", "day": 16})
    assert r.status_code == 200, r.text
    single = r.json()
    assert single["mode"] == "single"
    assert single["withdrawn"][0]["kind"] == "college_release"
    live_after = [e for e in
                  client.get(f"/api/registration/students/{tuiyu}/enrollments",
                             headers=auth["tuiyu"]).json() if e["status"] == "enrolled"]
    assert {e["section_no"] for e in live_after} == {"W102-02"}

    # Release can be revoked by the college.
    r = client.post(f"/api/registration/group-releases/{rel_id}/revoke",
                    headers=auth["college"], json={"note": "演练结束撤回", "day": 17})
    assert r.status_code == 200 and r.json()["status"] == "revoked"


# --------------------------------------------------------------------------- #
# 8. three-course closed ring cannot be split; restore via group add
# --------------------------------------------------------------------------- #
def test_08_three_course_closed_ring_cannot_split(client, auth, ids):
    luyao = ids["luyao"]
    report = _precheck(client, auth["luyao"], luyao)
    assert len(report["groups"]) == 1
    ring = report["groups"][0]
    assert ring["key"] == "CMP:L301+L302+L303"
    assert ring["members"] == ["L301", "L302", "L303"]
    assert ring["eligible"] is True

    r = _submit(client, auth["luyao"], luyao, "luyao-1", day=18)
    assert r.status_code == 200, r.text
    g = _group(r.json()["batch"], ring["key"])
    assert g["status"] == "succeeded" and len(g["enrollment_ids"]) == 3

    # Remove two members from the basket -> the ring is incomplete and a split
    # submission is rejected with the missing members named.
    for no in ("L302-01", "L303-01"):
        item_id = _basket_item_id(client, auth["luyao"], luyao, no)
        assert client.delete(f"/api/registration/basket/items/{item_id}",
                             headers=auth["luyao"]).status_code == 200
    report = _precheck(client, auth["luyao"], luyao)
    g0 = report["groups"][0]
    assert g0["missing_members"] == ["L302", "L303"]
    assert g0["eligible"] is False
    r = _submit(client, auth["luyao"], luyao, "luyao-split", day=18)
    assert r.status_code == 200
    sg = _group(r.json()["batch"], ring["key"])
    assert sg["status"] == "failed"
    assert any("不可拆分" in x and "L302" in x for x in sg["reasons"])
    # The earlier atomic ring registration is untouched (still 3 live).
    assert len(_live_enrollments(luyao)) == 3

    # Restore the basket by adding the overlapping groups back.
    for code in ("LOOP_AB", "LOOP_BC"):
        r = client.post("/api/registration/basket/add-group", headers=auth["luyao"],
                         json={"student_id": luyao, "group_code": code, "term": TERM, "day": 18})
        assert r.status_code == 200, r.text
    basket = client.get(f"/api/registration/students/{luyao}/basket?term={TERM}",
                       headers=auth["luyao"]).json()["items"]
    assert {i["section"]["section_no"] for i in basket} == {
        "L301-01", "L302-01", "L303-01"}


# --------------------------------------------------------------------------- #
# 9. time overlap between sections is detected in precheck
# --------------------------------------------------------------------------- #
def test_09_time_overlap_detected(client, auth, ids):
    heyao = ids["heyao"]
    c02 = _section_id(client, auth["heyao"], "C103-02")  # Mon 1-2, overlaps A101-01
    r = client.post("/api/registration/basket/items", headers=auth["heyao"],
                    json={"student_id": heyao, "section_id": c02, "day": 19})
    assert r.status_code == 200, r.text

    report = _precheck(client, auth["heyao"], heyao)
    assert report["conflicts"], "应检出时间重叠"
    texts = [c["reason"] for c in report["conflicts"]]
    assert any("A101-01" in t and "C103-02" in t for t in texts)
    # The conflicting component is not eligible in the whole-basket precheck.
    ab = next(g for g in report["groups"] if g["key"] == "CORE_AB")
    assert any("时间重叠" in r for r in ab["reasons"])

    # Clean up the extra section so later state stays as the narrative left it.
    item_id = _basket_item_id(client, auth["heyao"], heyao, "C103-02")
    client.delete(f"/api/registration/basket/items/{item_id}", headers=auth["heyao"])


# --------------------------------------------------------------------------- #
# 10. atomic failure when the second group section has zero seats; admin rules
# --------------------------------------------------------------------------- #
def test_10_atomic_group_fails_when_second_section_full(client, auth, ids):
    anqing = ids["anqing"]
    report = _precheck(client, auth["anqing"], anqing)
    g = report["groups"][0]
    assert g["key"] == "ATOM_AB"
    assert g["eligible"] is False
    assert any("AT102-01" in r and "名额不足" in r for r in g["reasons"])

    r = _submit(client, auth["anqing"], anqing, "anqing-1", day=20)
    assert r.status_code == 200
    og = _group(r.json()["batch"], "ATOM_AB")
    assert og["status"] == "failed"
    # Neither course's section is registered: the group is all-or-nothing.
    assert _live_enrollments(anqing) == []
    db = SessionLocal()
    try:
        assert db.scalars(select(SeatHold).where(
            SeatHold.student_id == anqing, SeatHold.status == "holding")).first() is None
    finally:
        db.close()


def test_11_admin_rule_maintenance_and_permissions(client, auth):
    # A self-cycle prereq rule is rejected as a rule error.
    r = client.post("/api/registration/prereq-rules", headers=auth["college"], json={
        "course_code": "MATH201", "mode": "all",
        "prereq_course_codes": ["MATH201"], "term": TERM, "day": 21})
    assert r.status_code == 400 and "循环" in r.json()["detail"]

    # Students cannot maintain rules or sections.
    r = client.post("/api/registration/prereq-rules", headers=auth["heyao"], json={
        "course_code": "MATH201", "mode": "all", "prereq_course_codes": ["MATH101"]})
    assert r.status_code == 403
    r = client.post("/api/registration/sections", headers=auth["heyao"], json={
        "section_no": "TMP-1", "course_code": "MATH201",
        "day_of_week": 7, "start_period": 1, "end_period": 2, "capacity": 10})
    assert r.status_code == 403

    # College can add a legal co-req group and a new section.
    r = client.post("/api/registration/coreq-groups", headers=auth["college"], json={
        "code": "NEW_G", "title": "临时新增联修组",
        "member_codes": ["MATH201", "MATH202"], "term": TERM, "day": 21})
    assert r.status_code == 200 and r.json()["code"] == "NEW_G"
    r = client.post("/api/registration/sections", headers=auth["college"], json={
        "section_no": "TMP-1", "course_code": "MATH201", "term": TERM,
        "teacher": "测试教师", "day_of_week": 7, "start_period": 1,
        "end_period": 2, "room": "T-1", "capacity": 10, "day": 21})
    assert r.status_code == 200 and r.json()["remaining"] == 10

    # Console overview is college/registrar only and exposes the simulation.
    assert client.get("/api/registration/sim/overview",
                      headers=auth["heyao"]).status_code == 403
    ov = client.get("/api/registration/sim/overview", headers=auth["registrar"])
    assert ov.status_code == 200
    body = ov.json()
    assert any(s["section_no"] == "R101-01" for s in body["sections"])
    roster = client.get(f"/api/registration/sections/"
                        f"{_section_id(client, auth['college'], 'A101-01')}/roster",
                        headers=auth["college"]).json()
    assert {r["username"] for r in roster["roster"]} == {"chenmo", "heyao"}
