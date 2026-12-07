"""The task's headline X/Y/Z scenario on the candidate route.

Day 0: foundation reviewer confirms both X and Y meet foundation conditions;
       student initially asks for X -> foundation. Candidate route keeps a
       conditional approval covering {X, Y}, no formal occupation exists.
Day 1: student changes request: Y -> foundation, X -> elective (within the
       already-approved X/Y scope for foundation; X for elective needs review).
Day 2: elective reviewer conditionally approves X.
Day 2: registrar can formally confirm Y->foundation + X->elective in ONE whole
       allocation; each course appears exactly once.
Also: two reviewers cannot both formally occupy X; Z in progress can't fill the
elective gap; two approval slips can't make 6 credits out of one 3-credit course.
"""
from __future__ import annotations


def _propose(client, headers, student_id, node, course, day):
    return client.post("/api/candidates", headers=headers, json={
        "student_id": student_id, "node_code": node,
        "course_code": course, "day": day,
    })


def _formal(client, headers, student_id, allocation, day):
    return client.post("/api/registrar/formal-reviews", headers=headers, json={
        "student_id": student_id,
        "allocation": [{"node_code": n, "course_codes": cs} for n, cs in allocation],
        "day": day,
    })


def test_day0_conditional_approval_creates_no_formal_usage(client, auth, ids):
    lin = ids["linxiao"]
    # Day 0: student proposes X for the foundation leaf.
    r = _propose(client, auth["linxiao"], lin, "FOUNDATION_LEAF", "X101", 0)
    assert r.status_code == 200
    cand_x = r.json()
    # And Y as an alternative, also meeting foundation conditions.
    r = _propose(client, auth["linxiao"], lin, "FOUNDATION_LEAF", "Y102", 0)
    assert r.status_code == 200
    cand_y = r.json()

    # Foundation reviewer conditionally approves both explicit courses.
    for cand in (cand_x, cand_y):
        r = client.post("/api/review/decide", headers=auth["found_reviewer"], json={
            "candidate_id": cand["id"], "approve": True,
            "note": "合基础条件（有条件认可，非正式占用）", "day": 0,
        })
        assert r.status_code == 200
        assert r.json()["status"] == "conditionally_approved"

    # No formal usage exists yet — a conditional approval is not a formal use.
    state = client.get(f"/api/students/{lin}/audit-state",
                       headers=auth["linxiao"]).json()
    assert state["formal_allocation"] == {}
    stages = client.get(f"/api/students/{lin}/candidate-stages",
                        headers=auth["linxiao"]).json()
    stages_by = {(s["node_code"], s["course_code"]): s for s in stages}
    assert stages_by[("FOUNDATION_LEAF", "X101")]["stage"] == "有条件认可"
    assert "教务" in stages_by[("FOUNDATION_LEAF", "X101")]["next_step"]

    # The approval covers exactly {X101, Y102} — not an open-ended permission.
    approvals = client.get("/api/review/approvals",
                           headers=auth["found_reviewer"]).json()
    foundation_ap = next(a for a in approvals if a["node_code"] == "FOUNDATION_LEAF")
    assert set(foundation_ap["course_codes"].split(",")) == {"X101", "Y102"}


def test_registrar_cannot_formalise_before_elective_approval(client, auth, ids):
    lin = ids["linxiao"]
    # Day 1: student re-requests Y for foundation, X for elective.
    r = _propose(client, auth["linxiao"], lin, "ELECTIVE_LEAF", "X101", 1)
    assert r.status_code == 200
    # Whole allocation attempt before the elective reviewer acts: must block.
    r = _formal(client, auth["registrar"], lin, [
        ("FOUNDATION_LEAF", ["Y102"]),
        ("ELECTIVE_LEAF", ["X101"]),
    ], 1)
    body = r.json()
    assert body["review"]["status"] == "draft"
    assert any("有条件认可" in p for p in body["problems"])
    # Nothing formal was created.
    state = client.get(f"/api/students/{lin}/audit-state",
                       headers=auth["linxiao"]).json()
    assert state["formal_allocation"] == {}


def test_day2_whole_confirmation_and_exclusivity(client, auth, ids):
    lin = ids["linxiao"]
    # Elective reviewer approves X on day 2.
    cands = client.get(f"/api/students/{lin}/candidates",
                       headers=auth["elec_reviewer"]).json()
    x_elec = next(c for c in cands
                  if c["node_code"] == "ELECTIVE_LEAF" and c["course_code"] == "X101")
    r = client.post("/api/review/decide", headers=auth["elec_reviewer"], json={
        "candidate_id": x_elec["id"], "approve": True,
        "note": "合选修条件", "day": 2,
    })
    assert r.status_code == 200

    # The at_least group also needs one satisfied subgroup: student proposes
    # the passed half-credit H051 for GROUP_B_LEAF, subgroup reviewer approves.
    r = _propose(client, auth["linxiao"], lin, "GROUP_B_LEAF", "H051", 2)
    hb_cand = r.json()
    r = client.post("/api/review/decide", headers=auth["sub_reviewer"], json={
        "candidate_id": hb_cand["id"], "approve": True,
        "note": "合子组B条件", "day": 2,
    })
    assert r.status_code == 200

    # Attempt to occupy X for BOTH leaves at once: must be rejected.
    r = _formal(client, auth["registrar"], lin, [
        ("FOUNDATION_LEAF", ["X101"]),
        ("ELECTIVE_LEAF", ["X101"]),
        ("GROUP_B_LEAF", ["H051"]),
    ], 2)
    body = r.json()
    assert body["review"]["status"] == "draft"
    assert any("只能出现一次" in p for p in body["problems"])

    # The valid whole allocation Y->foundation, X->elective, H051->subgroup B
    # confirms in one go.
    r = _formal(client, auth["registrar"], lin, [
        ("FOUNDATION_LEAF", ["Y102"]),
        ("ELECTIVE_LEAF", ["X101"]),
        ("GROUP_B_LEAF", ["H051"]),
    ], 2)
    body = r.json()
    assert body["problems"] == []
    assert body["review"]["status"] == "confirmed"
    assert body["review"]["confirmed_day"] == 2
    state = client.get(f"/api/students/{lin}/audit-state",
                       headers=auth["linxiao"]).json()
    assert state["formal_allocation"] == {
        "FOUNDATION_LEAF": ["Y102"],
        "ELECTIVE_LEAF": ["X101"],
        "GROUP_B_LEAF": ["H051"],
    }
    # Candidates now show formal stage.
    stages = client.get(f"/api/students/{lin}/candidate-stages",
                        headers=auth["linxiao"]).json()
    by = {(s["node_code"], s["course_code"]): s for s in stages}
    assert by[("ELECTIVE_LEAF", "X101")]["stage"] == "正式用途"


def test_in_progress_z_cannot_fill_gap_and_no_double_count(client, auth, ids):
    lin = ids["linxiao"]
    # A different allocation trying to use in-progress Z for the elective:
    # blocked because in-progress never counts as earned.
    r = _formal(client, auth["registrar"], lin, [
        ("FOUNDATION_LEAF", ["Y102"]),
        ("ELECTIVE_LEAF", ["Z103"]),
        ("GROUP_B_LEAF", ["H051"]),
    ], 2)
    body = r.json()
    assert body["review"]["status"] == "draft"
    assert any("在修" in p for p in body["problems"])

    # Two conditional approval slips on one 3-credit course cannot make 6:
    # propose+approve X for foundation again and try counting X twice via the
    # credits node — exclusivity stops it before credits are summed.
    r = _formal(client, auth["registrar"], lin, [
        ("FOUNDATION_LEAF", ["X101", "Y102"]),
        ("ELECTIVE_LEAF", ["X101"]),
        ("GROUP_B_LEAF", ["H051"]),
    ], 2)
    body = r.json()
    assert any("只能出现一次" in p for p in body["problems"])


def test_new_course_outside_approved_scope_needs_new_review(client, auth, ids):
    lin = ids["linxiao"]
    # Z103 is on the elective leaf's allow list but has NO approval for linxiao
    # (and is in progress anyway). Once it hypothetically passes, using it
    # still requires a fresh conditional approval — scope is explicit.
    r = _formal(client, auth["registrar"], lin, [
        ("FOUNDATION_LEAF", ["Y102"]),
        ("ELECTIVE_LEAF", ["X101", "Z103"]),
        ("GROUP_B_LEAF", ["H051"]),
    ], 3)
    body = r.json()
    problems = body["problems"]
    assert any("在修" in p or "有条件认可" in p for p in problems)
    # The failure never claims the student can never graduate — it names the
    # concrete unmet condition only.
    assert all("永远无法毕业" not in p for p in problems)
