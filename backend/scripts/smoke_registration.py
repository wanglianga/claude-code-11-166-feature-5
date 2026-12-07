"""Feature 5 end-to-end smoke against a RUNNING server (real HTTP).

Walks the full registration story on a freshly seeded database:
  1. rule graph: prereq cycle flagged as rule error; co-req closure CORE_AB
     and the L301+L302+L303 ring; same-name DB301/DB302 different rules
  2. heyao's seeded basket A101-01/B102-01/C103-01: precheck blocks A (X104
     in progress) and C (no seat); whole-basket rehearsal releases AB holds
  3. first grouped submit (no exception): all groups fail; batch number query
     + idempotent replay do not re-occupy seats
  4. college approves the narrow A101 exception -> retry: CORE_AB atomically
     succeeds (6 credits registered), C stays pending; three ledgers separate
  5. college revokes the exception; dropping B cascades A out; re-submit blocked
  6. X104 is confirmed passed later -> evidence resolves, but no auto seat grab;
     explicit re-submit succeeds on real evidence
  7. tuiyu: legal section replacement + college group release solo withdrawal
  8. gaofei/sulin race the last RACE_AB seats over real concurrent HTTP:
     exactly one group wins; batch query + idempotent replay
  9. simulation console roster truth

Usage: python scripts/smoke_registration.py [base_url]
Requires a freshly seeded database (delete the SQLite file / use a fresh
APP_DB_PATH before starting the server).
"""
from __future__ import annotations

import sys
import threading
from concurrent.futures import ThreadPoolExecutor

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
PW = "123456"
TERM = "2026-2"


def login(c: httpx.Client, username: str) -> dict:
    r = c.post("/api/auth/login", json={"username": username, "password": PW})
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['token']}"}


def jget(c, path, headers):
    r = c.get(path, headers=headers)
    assert r.status_code == 200, f"GET {path} -> {r.status_code} {r.text}"
    return r.json()


def jpost(c, path, headers, body):
    r = c.post(path, headers=headers, json=body)
    assert r.status_code < 400, f"POST {path} -> {r.status_code} {r.text}"
    return r.json()


def precheck(c, h, sid):
    return jpost(c, "/api/registration/basket/precheck", h,
                 {"student_id": sid, "term": TERM})


def submit(c, h, sid, key, day, keys=None, consent=True):
    if keys is None:
        keys = [g["key"] for g in precheck(c, h, sid)["groups"]]
    return jpost(c, "/api/registration/submit", h, {
        "student_id": sid, "term": TERM, "client_submit_id": key,
        "consent_partial": consent, "consent_group_keys": keys, "day": day})


def group(batch, key):
    return next(g for g in batch["groups"] if g["group_key"] == key)


def section_id(c, h, no):
    return next(s["id"] for s in jget(c, f"/api/registration/sections?term={TERM}", h)
                if s["section_no"] == no)


def main() -> None:
    with httpx.Client(base_url=BASE, timeout=30) as c:
        he = login(c, "heyao")
        college = login(c, "chenadmin")
        tui = login(c, "tuiyu")
        gf_h = login(c, "gaofei")
        sl_h = login(c, "sulin")
        reg_h = login(c, "zhengjw")
        me = jget(c, "/api/auth/me", he)
        he_id = me["id"]
        tui_id = jget(c, "/api/auth/me", tui)["id"]
        gf_id = jget(c, "/api/auth/me", gf_h)["id"]
        sl_id = jget(c, "/api/auth/me", sl_h)["id"]

        # 1. rule graph -------------------------------------------------------
        rules = jget(c, "/api/registration/rules", he)
        assert ["CY101", "CY102", "CY101"] in rules["prereq_cycles"]
        comps = {x["key"]: x for x in rules["components"]}
        assert comps["CORE_AB"]["members"] == ["A101", "B102"]
        assert comps["CMP:L301+L302+L303"]["members"] == ["L301", "L302", "L303"]
        courses = jget(c, "/api/courses", he)
        assert {x["code"] for x in courses if x["name"] == "数据库系统"} == {"DB301", "DB302"}
        ev = {e["course_code"]: e for e in jget(
            c, f"/api/registration/students/{he_id}/prereq-evidence", he)["evidence"]}
        assert ev["A101"]["ok"] is False and ev["MATH201"]["ok"] is True
        assert ev["DB301"]["ok"] is True and ev["DB302"]["ok"] is False
        print("[1] 规则图：先修循环报错、联修闭合(AB/三课环)、同名 DB301/DB302 分流")

        # 2. seeded basket + precheck + whole rehearsal ----------------------
        ov = jget(c, f"/api/registration/students/{he_id}/overview", he)
        assert {i["section"]["section_no"] for i in ov["basket"]} == {
            "A101-01", "B102-01", "C103-01"}
        rep = precheck(c, he, he_id)
        gk = {g["key"]: g for g in rep["groups"]}
        assert not gk["CORE_AB"]["eligible"] and any("X104" in r for r in gk["CORE_AB"]["reasons"])
        assert not gk["IND:C103"]["eligible"] and any("C103-01" in r for r in gk["IND:C103"]["reasons"])
        assert rep["conflicts"] == []
        rehe = jpost(c, "/api/registration/basket/whole-rehearsal", he,
                     {"student_id": he_id, "term": TERM, "day": 10})
        assert rehe["whole_ready"] is False and len(rehe["released_hold_ids"]) == 2
        print("[2] 课篮预查：A 被在修 X 拦截、C 无座；整篮预演 AB 临保 2 条释放、全篮未正式")

        # 3. first submit fails; batch query + idempotency -------------------
        b1 = submit(c, he, he_id, "smoke-he-1", 10)["batch"]
        assert b1["status"] == "all_failed"
        assert group(b1, "CORE_AB")["status"] == "failed"
        assert group(b1, "IND:C103")["status"] == "failed"
        q = jget(c, f"/api/registration/submit-batches/{b1['batch_no']}", he)
        assert q["id"] == b1["id"]
        replay = submit(c, he, he_id, "smoke-he-1", 10)
        assert replay["replay"] is True and replay["batch"]["id"] == b1["id"]
        print(f"[3] 首次提交全部未成（旧拒绝留依据）；按组号 {b1['batch_no']} 查询；同键重放不另占座")

        # 4. exception approved -> grouped AB success, C pending ---------------
        ex = jpost(c, "/api/registration/exceptions", he, {
            "student_id": he_id, "course_code": "A101", "term": TERM,
            "reason": "冒烟：学院批准本学期 A101 例外", "day": 11})
        dec = jpost(c, f"/api/registration/exceptions/{ex['id']}/decide", college,
                    {"approve": True, "note": "仅限何瑶本人/A101/2026-2，不增学分", "day": 11})
        assert dec["status"] == "approved"
        b2 = submit(c, he, he_id, "smoke-he-2", 11)["batch"]
        ab = group(b2, "CORE_AB")
        cg = group(b2, "IND:C103")
        assert ab["status"] == "succeeded" and len(ab["enrollment_ids"]) == 2
        assert cg["status"] == "failed"
        secs = {s["section_no"]: s for s in jget(c, f"/api/registration/sections?term={TERM}", he)}
        assert secs["A101-01"]["remaining"] == 0 and secs["B102-01"]["remaining"] == 0
        ov = jget(c, f"/api/registration/students/{he_id}/overview", he)
        assert ov["precheck"]["ledger"]["earned_credits"] == 4
        assert ov["precheck"]["ledger"]["enrolled_credits"] == 6
        assert len([e for e in ov["enrollments"] if e["status"] == "enrolled"]) == 2
        print("[4] 学院批准 A 例外后重试：AB 原子登记成功共 6 学分在册，C 待补；已得分仍为 4 学分")

        # 5. revoke exception + cascade withdraw B -> blocked again ------------
        jpost(c, f"/api/registration/exceptions/{ex['id']}/revoke", college,
              {"note": "冒烟撤回", "day": 12})
        ov = jget(c, f"/api/registration/students/{he_id}/overview", he)
        b_enr = next(e for e in ov["enrollments"] if e["section_no"] == "B102-01"
                     and e["status"] == "enrolled")
        wd = jpost(c, f"/api/registration/enrollments/{b_enr['id']}/withdraw", he,
                   {"reason": "冒烟退 B", "resolution": "cascade", "day": 12})
        assert wd["mode"] == "cascade" and len(wd["withdrawn"]) == 2
        b3 = submit(c, he, he_id, "smoke-he-3", 12)["batch"]
        assert group(b3, "CORE_AB")["status"] == "failed"
        print("[5] 撤回例外后同刻再校验；退 B 触发 AB 整组同退（不留无资格 A）；重试被拦")

        # 6. X actually passes -> evidence resolves, explicit resubmit wins ---
        grades = jget(c, f"/api/students/{he_id}/grades", he)
        x_fact = next(g for g in grades if g["course_code"] == "X104"
                      and g["status"] == "in_progress")
        jpost(c, "/api/grades/correct", college,
              {"grade_fact_id": x_fact["id"], "new_status": "passed",
               "note": "冒烟：X104 通过"})
        ev2 = {e["course_code"]: e for e in jget(
            c, f"/api/registration/students/{he_id}/prereq-evidence", he)["evidence"]}
        assert ev2["A101"]["ok"] is True
        b4 = submit(c, he, he_id, "smoke-he-4", 13)["batch"]
        assert group(b4, "CORE_AB")["status"] == "succeeded"
        assert group(b4, "IND:C103")["status"] == "failed"
        print("[6] X 实际通过解除先修待核（未自动抢座）；显式提交 AB 凭真实通过证据再次成组，C 仍待补")

        # 7. tuiyu replacement + college release -------------------------------
        bt = submit(c, tui, tui_id, "smoke-tui-1", 14)["batch"]
        assert group(bt, "WD_AB")["status"] == "succeeded"
        ovt = jget(c, f"/api/registration/students/{tui_id}/overview", tui)
        w102 = next(e for e in ovt["enrollments"] if e["section_no"] == "W102-01"
                    and e["status"] == "enrolled")
        w101 = next(e for e in ovt["enrollments"] if e["section_no"] == "W101-01"
                    and e["status"] == "enrolled")
        w102_02 = section_id(c, tui, "W102-02")
        rep = jpost(c, f"/api/registration/enrollments/{w102['id']}/withdraw", tui,
                    {"resolution": "replace", "new_section_id": w102_02, "day": 15})
        assert rep["mode"] == "replace" and rep["enrolled"][0]["section_no"] == "W102-02"
        rel = jpost(c, "/api/registration/group-releases", college, {
            "student_id": tui_id, "term": TERM, "group_key": "WD_AB",
            "reason": "冒烟：补位后学院确认可单退 W101", "day": 16})
        single = jpost(c, f"/api/registration/enrollments/{w101['id']}/withdraw", tui,
                       {"resolution": "cascade", "day": 16})
        assert single["mode"] == "single" and single["withdrawn"][0]["kind"] == "college_release"
        print("[7] 退补选：W102 合法换班补位（W101 保留）；学院解除联修后 W101 可单退")

        # 8. real HTTP race for the last RACE_AB seats ------------------------
        barrier = threading.Barrier(2)
        race_results: list[dict] = []

        def race(username: str, headers: dict, sid: int, key: str) -> None:
            with httpx.Client(base_url=BASE, timeout=30) as rc:
                barrier.wait(timeout=20)
                r = rc.post("/api/registration/submit", headers=headers, json={
                    "student_id": sid, "term": TERM, "client_submit_id": key,
                    "consent_partial": True, "consent_group_keys": ["RACE_AB"], "day": 30})
                race_results.append(r.json()["batch"])

        with ThreadPoolExecutor(max_workers=2) as pool:
            pool.submit(race, "gaofei", gf_h, gf_id, "smoke-race-gf")
            pool.submit(race, "sulin", sl_h, sl_id, "smoke-race-sl")
        wins = [b for b in race_results if group(b, "RACE_AB")["status"] == "succeeded"]
        fails = [b for b in race_results if group(b, "RACE_AB")["status"] == "failed"]
        assert len(wins) == 1 and len(fails) == 1, race_results
        winner = wins[0]
        wq = jget(c, f"/api/registration/submit-batches/{winner['batch_no']}",
                  gf_h if winner["student_id"] == gf_id else sl_h)
        assert group(wq, "RACE_AB")["status"] == "succeeded"
        replay_r = c.post("/api/registration/submit",
                          headers=gf_h if winner["student_id"] == gf_id else sl_h, json={
                              "student_id": winner["student_id"], "term": TERM,
                              "client_submit_id": "smoke-race-gf" if winner["student_id"] == gf_id else "smoke-race-sl",
                              "consent_partial": True, "consent_group_keys": ["RACE_AB"], "day": 30})
        assert replay_r.status_code == 200, replay_r.text
        assert replay_r.json()["replay"] is True
        roster = jget(c, f"/api/registration/sections/{section_id(c, reg_h, 'R101-01')}/roster", reg_h)
        assert len(roster["roster"]) == 1 and roster["roster"][0]["group_key"] == "RACE_AB"
        print(f"[8] 双窗口抢最后座：仅组号 {winner['batch_no']} 合法组成功（两课同成），"
              "另一组两课同不成；按组号查询与幂等重放不另占座")

        # 9. console truth -----------------------------------------------------
        sim = jget(c, f"/api/registration/sim/overview?term={TERM}", reg_h)
        a_roster = jget(c, f"/api/registration/sections/{section_id(c, reg_h, 'A101-01')}/roster", reg_h)
        assert {r["username"] for r in a_roster["roster"]} == {"chenmo", "heyao"}
        assert any(h["purpose"] == "whole_rehearsal" and h["status"] == "released"
                   for h in sim["holds"])
        print("[9] 模拟端总览/花名册可查：A101-01 在册 chenmo+heyao；临保/正式/退选三类记录齐备")

    print("\nSMOKE REGISTRATION OK")


if __name__ == "__main__":
    main()
