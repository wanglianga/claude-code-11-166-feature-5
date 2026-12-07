"""Regression: re-submitting a candidate triple after it reached a terminal
state (rejected / formalized) re-opens it instead of crashing on the unique
constraint; the audit trail keeps the history."""
from __future__ import annotations


def test_resubmit_after_formalized_reopens_candidate(client, auth, ids):
    lin = ids["linxiao"]
    # Y102 -> foundation was formalized in the day-2 scenario tests.
    r = client.post("/api/candidates", headers=auth["linxiao"], json={
        "student_id": lin, "node_code": "FOUNDATION_LEAF",
        "course_code": "Y102", "day": 3,
    })
    assert r.status_code == 200
    assert r.json()["status"] == "proposed"

    # The history of the earlier decisions is still on the audit trail.
    logs = client.get("/api/audit-logs", headers=auth["linxiao"],
                      params={"student_id": lin}).json()
    actions = [l["action"] for l in logs]
    assert "resubmit_candidate" in actions
    assert "conditional_approve" in actions


def test_duplicate_active_candidate_is_idempotent(client, auth, ids):
    lin = ids["linxiao"]
    # Proposing the same active triple twice does not create a second row.
    r1 = client.post("/api/candidates", headers=auth["linxiao"], json={
        "student_id": lin, "node_code": "FOUNDATION_LEAF",
        "course_code": "X101", "day": 3,
    })
    first_id = r1.json()["id"]
    r2 = client.post("/api/candidates", headers=auth["linxiao"], json={
        "student_id": lin, "node_code": "FOUNDATION_LEAF",
        "course_code": "X101", "day": 3,
    })
    assert r2.status_code == 200
    assert r2.json()["id"] == first_id
