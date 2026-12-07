"""Grade-fact rules: half credits, four grade states, repeats = one effective
pass, in-progress never counts, same name different code not equivalent."""
from __future__ import annotations


def test_grade_facts_present(client, auth, ids):
    lin = ids["linxiao"]
    grades = client.get(f"/api/students/{lin}/grades", headers=auth["linxiao"]).json()
    by = {(g["course_code"], g["attempt"]): g for g in grades}
    assert by[("X101", 1)]["status"] == "passed"
    assert by[("Z103", 1)]["status"] == "in_progress"
    assert by[("H050", 1)]["status"] == "unknown"
    # integer half credits
    assert by[("X101", 1)]["half_credits"] == 6


def test_effective_passed_and_in_progress(client, auth, ids):
    wang = ids["wangmian"]
    state = client.get(f"/api/students/{wang}/audit-state",
                       headers=auth["wangmian"]).json()
    passed = {p["course_code"]: p for p in state["passed_courses"]}
    # R201 failed then passed on repeat: exactly one effective pass, attempt 2
    assert "R201" in passed
    assert passed["R201"]["attempt"] == 2
    # in-progress X101 is not in passed list, appears in in_progress list
    assert "X101" not in passed
    assert "X101" in state["in_progress_courses"]


def test_same_name_different_code_not_equivalent(client, auth, ids):
    wang = ids["wangmian"]
    # GROUP_B_LEAF allows H051,N301 — N302 has the same course NAME as N301 but
    # a different code; proposing N302 there must be blocked.
    resp = client.post("/api/candidates", headers=auth["wangmian"], json={
        "student_id": wang, "node_code": "GROUP_B_LEAF",
        "course_code": "N302", "day": 1,
    })
    assert resp.status_code == 200
    state = client.get(f"/api/students/{wang}/audit-state",
                       headers=auth["wangmian"]).json()
    # and the engine itself rejects the pair
    problems = state["problems"]
    # empty formal allocation -> tree fails anyway; use a direct candidate check
    from app.database import SessionLocal
    from app.services.rules import check_single_candidate
    db = SessionLocal()
    try:
        probs = check_single_candidate(db, wang, 1, "GROUP_B_LEAF", "N302")
    finally:
        db.close()
    assert any("不在叶子" in p for p in probs)
    assert any("N302" in p for p in probs)


def test_student_cannot_access_other_student(client, auth, ids):
    resp = client.get(f"/api/students/{ids['wangmian']}/grades",
                      headers=auth["linxiao"])
    assert resp.status_code == 403


def test_half_credit_course_carries_one_half_credit(client, auth, ids):
    wang = ids["wangmian"]
    grades = client.get(f"/api/students/{wang}/grades",
                        headers=auth["wangmian"]).json()
    h050 = next(g for g in grades if g["course_code"] == "H050")
    assert h050["half_credits"] == 1  # 0.5 credit
