"""Grade corrections, substitution withdrawal and the basis-void rules:
unconfirmed reviews lose their basis; confirmed reviews keep the original
allocation and get a correction todo — old orders are never rewritten."""
from __future__ import annotations


def _formal(client, headers, student_id, allocation, day):
    return client.post("/api/registrar/formal-reviews", headers=headers, json={
        "student_id": student_id,
        "allocation": [{"node_code": n, "course_codes": cs} for n, cs in allocation],
        "day": day,
    })


def test_grade_correction_after_confirmation_preserves_allocation(client, auth, ids):
    wang = ids["wangmian"]
    # Build approvals for a fully satisfiable allocation for wangmian.
    plan = [
        ("FOUNDATION_LEAF", "S401", "found_reviewer"),
        ("FOUNDATION_LEAF", "R201", "found_reviewer"),
        ("ELECTIVE_LEAF", "Z103", "elec_reviewer"),
        ("GROUP_B_LEAF", "H051", "sub_reviewer"),
    ]
    for node, course, reviewer in plan:
        r = client.post("/api/candidates", headers=auth["counselor"], json={
            "student_id": wang, "node_code": node, "course_code": course, "day": 2,
        })
        cid = r.json()["id"]
        r = client.post("/api/review/decide", headers=auth[reviewer], json={
            "candidate_id": cid, "approve": True, "day": 2,
        })
        assert r.status_code == 200, (node, r.text)

    # Registrar confirms the whole allocation.
    r = _formal(client, auth["registrar"], wang, [
        ("FOUNDATION_LEAF", ["S401", "R201"]),
        ("ELECTIVE_LEAF", ["Z103"]),
        ("GROUP_B_LEAF", ["H051"]),
    ], 2)
    assert r.json()["problems"] == []
    review_id = r.json()["review"]["id"]

    # Day 4: the Z103 pass is corrected to failed (grade withdrawn mid-process).
    grades = client.get(f"/api/students/{wang}/grades",
                        headers=auth["wangmian"]).json()
    z = next(g for g in grades if g["course_code"] == "Z103" and g["status"] == "passed")
    r = client.post("/api/grades/correct", headers=auth["registrar"], json={
        "grade_fact_id": z["id"], "new_status": "failed",
        "note": "教务复核撤销该成绩",
    })
    assert r.status_code == 200
    new_fact = r.json()
    assert new_fact["status"] == "failed"

    # Confirmed review: original allocation preserved, status flagged, todo opened.
    rv = client.get(f"/api/registrar/formal-reviews/{review_id}",
                    headers=auth["registrar"]).json()
    assert rv["review"]["status"] == "issued_basis_void"
    assert {u["course_code"] for u in rv["usages"]} == {
        "S401", "R201", "Z103", "H051"
    }

    todos = client.get("/api/registrar/correction-todos",
                       headers=auth["registrar"]).json()
    z_todos = [t for t in todos if t["kind"] == "grade_correction"
               and "Z103" in t["detail"]]
    assert z_todos and z_todos[0]["status"] == "open"

    # The old fact is voided and the new fact is a separate row (no rewrite).
    grades2 = client.get(f"/api/students/{wang}/grades",
                         headers=auth["wangmian"]).json()
    old = next(g for g in grades2 if g["id"] == z["id"])
    assert old["voided"] is True
    assert any(g["course_code"] == "Z103" and g["status"] == "failed"
               and g["voided"] is False for g in grades2)

    # Re-confirming now must fail on the concrete Z103 condition.
    r = _formal(client, auth["registrar"], wang, [
        ("FOUNDATION_LEAF", ["S401", "R201"]),
        ("ELECTIVE_LEAF", ["Z103"]),
        ("GROUP_B_LEAF", ["H051"]),
    ], 4)
    assert any("无有效通过成绩" in p for p in r.json()["problems"])


def test_substitution_withdrawal_at_confirmation_moment(client, auth, ids):
    wang = ids["wangmian"]
    # Restore a pass for Z103 first (re-correct back) so only the substitution
    # failure is exercised below.
    grades = client.get(f"/api/students/{wang}/grades",
                        headers=auth["wangmian"]).json()
    failed_z = next(g for g in grades if g["course_code"] == "Z103"
                    and g["status"] == "failed" and not g["voided"])
    client.post("/api/grades/correct", headers=auth["college"], json={
        "grade_fact_id": failed_z["id"], "new_status": "passed",
        "note": "成绩恢复",
    })
    subs = client.get(f"/api/students/{wang}/substitutions",
                      headers=auth["wangmian"]).json()
    sub = next(s for s in subs if s["source_course_code"] == "S401")
    # Withdraw the substitution at the same moment a new formal review is made.
    r = client.post(f"/api/substitutions/{sub['id']}/revoke",
                    headers=auth["college"])
    assert r.status_code == 200
    r = _formal(client, auth["registrar"], wang, [
        ("FOUNDATION_LEAF", ["S401", "R201"]),
        ("ELECTIVE_LEAF", ["Z103"]),
        ("GROUP_B_LEAF", ["H051"]),
    ], 5)
    problems = r.json()["problems"]
    # S401 no longer accepted at the foundation leaf without its substitution.
    assert any("S401" in p and "FOUNDATION_LEAF" in p for p in problems)
    todos = client.get("/api/registrar/correction-todos",
                       headers=auth["registrar"]).json()
    assert any(t["kind"] == "substitution_revoked" for t in todos)


def test_unconfirmed_draft_review_gets_basis_todo(client, auth, ids):
    lin = ids["linxiao"]
    # linxiao currently has a confirmed review; create a draft by submitting an
    # allocation using in-progress Z, then correct an unrelated passed grade.
    r = _formal(client, auth["registrar"], lin, [
        ("FOUNDATION_LEAF", ["Y102"]),
        ("ELECTIVE_LEAF", ["Z103"]),
    ], 3)
    assert r.json()["review"]["status"] == "draft"
    draft_id = r.json()["review"]["id"]
    grades = client.get(f"/api/students/{lin}/grades",
                        headers=auth["linxiao"]).json()
    y = next(g for g in grades if g["course_code"] == "Y102" and g["status"] == "passed")
    client.post("/api/grades/correct", headers=auth["registrar"], json={
        "grade_fact_id": y["id"], "new_status": "unknown",
        "note": "成绩录入争议",
    })
    todos = client.get("/api/registrar/correction-todos",
                       headers=auth["registrar"]).json()
    assert any(t["review_id"] == draft_id and t["kind"] == "grade_correction"
               for t in todos)


def test_objection_and_answer_flow(client, auth, ids):
    lin = ids["linxiao"]
    r = client.post("/api/objections", headers=auth["linxiao"], json={
        "content": "我认为选修缺口计算有误，请求复核", "day": 4,
    })
    assert r.status_code == 200
    obj_id = r.json()["id"]
    r = client.post(f"/api/registrar/objections/{obj_id}/answer",
                    headers=auth["registrar"],
                    params={"answer": "已复核：Z103 在修不计学分，结论无误"})
    assert r.status_code == 200
    assert r.json()["status"] == "answered"
    listed = client.get(f"/api/students/{lin}/objections",
                        headers=auth["linxiao"]).json()
    assert any(o["id"] == obj_id and o["answer"] for o in listed)


def test_audit_trail_records_real_timeline(client, auth, ids):
    lin = ids["linxiao"]
    logs = client.get("/api/audit-logs", headers=auth["linxiao"],
                      params={"student_id": lin}).json()
    actions = [l["action"] for l in logs]
    assert "submit_candidate" in actions
    assert "conditional_approve" in actions
    assert "formal_review_confirmed" in actions
    assert "grade_correction" in actions
    # days are recorded truthfully, never back-filled
    day0 = [l for l in logs if l["action"] == "conditional_approve" and l["day"] == 0]
    assert day0
