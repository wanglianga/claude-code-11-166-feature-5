"""End-to-end smoke test against a running server (real HTTP, not TestClient).

Reproduces the headline X/Y/Z timeline on the candidate route:
  day 0  student proposes X & Y for foundation -> reviewer conditional approvals
  day 1  student re-requests Y->foundation, X->elective
  day 2  elective + subgroup reviewers approve; registrar confirms the whole
         allocation in one shot; double-occupation and in-progress attempts blocked

Usage: python scripts/smoke_e2e.py [base_url]
"""
from __future__ import annotations

import sys

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
PW = "123456"


def login(client: httpx.Client, username: str) -> dict:
    r = client.post("/api/auth/login", json={"username": username, "password": PW})
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['token']}"}


def main() -> None:
    with httpx.Client(base_url=BASE, timeout=10) as c:
        lin = login(c, "linxiao")
        found = login(c, "zhoufj")
        elec = login(c, "wuxx")
        sub = login(c, "sunqt")
        reg = login(c, "zhengjw")

        # The scenario asserts specific day-by-day states, so it requires a
        # freshly seeded database.
        existing = c.get(
            "/api/registrar/formal-reviews?student_id=1", headers=reg
        ).json()
        if existing:
            print("检测到既有正式预审，冒烟剧本需要干净数据库。")
            print("请重置：删除 SQLite 文件后重启后端（如 rm data/dev.db）。")
            sys.exit(2)

        # Day 0: X & Y candidates for the foundation leaf.
        for course in ("X101", "Y102"):
            r = c.post("/api/candidates", headers=lin, json={
                "student_id": 1, "node_code": "FOUNDATION_LEAF",
                "course_code": course, "day": 0,
            })
            r.raise_for_status()

        pending = c.get("/api/review/pending-candidates", headers=found).json()
        assert len(pending) == 2, pending
        for cand in pending:
            r = c.post("/api/review/decide", headers=found, json={
                "candidate_id": cand["id"], "approve": True,
                "note": "合基础条件", "day": 0,
            })
            r.raise_for_status()
        print("[day 0] 基础岗对 X101、Y102 形成有条件认可；无正式用途")

        state = c.get("/api/students/1/audit-state", headers=lin).json()
        assert state["formal_allocation"] == {}
        stages = c.get("/api/students/1/candidate-stages", headers=lin).json()
        assert all(s["stage"] == "有条件认可" for s in stages)

        # Day 1: X for the elective leaf.
        c.post("/api/candidates", headers=lin, json={
            "student_id": 1, "node_code": "ELECTIVE_LEAF",
            "course_code": "X101", "day": 1,
        }).raise_for_status()
        # Registrar blocked before elective approval exists.
        r = c.post("/api/registrar/formal-reviews", headers=reg, json={
            "student_id": 1, "day": 1,
            "allocation": [
                {"node_code": "FOUNDATION_LEAF", "course_codes": ["Y102"]},
                {"node_code": "ELECTIVE_LEAF", "course_codes": ["X101"]},
                {"node_code": "GROUP_B_LEAF", "course_codes": ["H051"]},
            ],
        })
        assert r.json()["review"]["status"] == "draft"
        assert any("有条件认可" in p for p in r.json()["problems"])
        print("[day 1] 选修岗未认可前，教务整份确认被拦截")

        # Day 2: elective reviewer approves X; subgroup reviewer approves H051.
        c.post("/api/candidates", headers=lin, json={
            "student_id": 1, "node_code": "GROUP_B_LEAF",
            "course_code": "H051", "day": 2,
        }).raise_for_status()
        for headers, node in ((elec, "ELECTIVE_LEAF"), (sub, "GROUP_B_LEAF")):
            cands = c.get("/api/review/pending-candidates", headers=headers).json()
            target = next(x for x in cands if x["node_code"] == node)
            c.post("/api/review/decide", headers=headers, json={
                "candidate_id": target["id"], "approve": True, "day": 2,
            }).raise_for_status()
        print("[day 2] 选修岗认可 X101、子组岗认可 H051")

        # Double occupation of X must fail.
        r = c.post("/api/registrar/formal-reviews", headers=reg, json={
            "student_id": 1, "day": 2,
            "allocation": [
                {"node_code": "FOUNDATION_LEAF", "course_codes": ["X101"]},
                {"node_code": "ELECTIVE_LEAF", "course_codes": ["X101"]},
                {"node_code": "GROUP_B_LEAF", "course_codes": ["H051"]},
            ],
        })
        assert any("只能出现一次" in p for p in r.json()["problems"])
        print("[day 2] 双岗位同时占 X101 被拦截（同一课程只能出现一次）")

        # In-progress Z cannot count.
        r = c.post("/api/registrar/formal-reviews", headers=reg, json={
            "student_id": 1, "day": 2,
            "allocation": [
                {"node_code": "FOUNDATION_LEAF", "course_codes": ["Y102"]},
                {"node_code": "ELECTIVE_LEAF", "course_codes": ["Z103"]},
                {"node_code": "GROUP_B_LEAF", "course_codes": ["H051"]},
            ],
        })
        assert any("在修" in p for p in r.json()["problems"])
        print("[day 2] 在修 Z103 计学分被拦截（在修不当已得）")

        # Valid whole allocation confirms.
        r = c.post("/api/registrar/formal-reviews", headers=reg, json={
            "student_id": 1, "day": 2,
            "allocation": [
                {"node_code": "FOUNDATION_LEAF", "course_codes": ["Y102"]},
                {"node_code": "ELECTIVE_LEAF", "course_codes": ["X101"]},
                {"node_code": "GROUP_B_LEAF", "course_codes": ["H051"]},
            ],
        })
        body = r.json()
        assert body["problems"] == [], body["problems"]
        assert body["review"]["status"] == "confirmed"
        print("[day 2] 整份分配正式确认：Y102→基础，X101→选修，H051→子组B")

        state = c.get("/api/students/1/audit-state", headers=lin).json()
        assert state["formal_allocation"]["ELECTIVE_LEAF"] == ["X101"]
        logs = c.get("/api/audit-logs", headers=lin, params={"student_id": 1}).json()
        actions = {l["action"] for l in logs}
        assert {"submit_candidate", "conditional_approve",
                "formal_review_confirmed"} <= actions
        print(f"[timeline] 办理记录 {len(logs)} 条，动作：{sorted(actions)}")

    print("\nSMOKE E2E OK")


if __name__ == "__main__":
    main()
