"""Controlled tree evaluation, exemptions (no credits granted), substitutions
(per-student, name similarity never enough), counselor assistance."""
from __future__ import annotations


def test_tree_structure_types(client, auth, ids):
    tree = client.get("/api/programs/1/tree", headers=auth["linxiao"]).json()
    types = {n["code"]: n["node_type"] for n in tree}
    assert types["ROOT"] == "all"
    assert types["FOUNDATION"] == "credits"
    assert types["AT_LEAST"] == "at_least"
    assert types["FOUNDATION_LEAF"] == "leaf"
    foundation = next(n for n in tree if n["code"] == "FOUNDATION")
    assert foundation["min_half_credits"] == 6  # 3 credits


def test_substitution_is_student_specific_and_approved(client, auth, ids):
    wang = ids["wangmian"]
    # wangmian has an approved substitution S401 -> FOUNDATION_LEAF.
    subs = client.get(f"/api/students/{wang}/substitutions",
                      headers=auth["wangmian"]).json()
    assert any(s["source_course_code"] == "S401"
               and s["target_node_code"] == "FOUNDATION_LEAF"
               and s["status"] == "approved" for s in subs)

    from app.database import SessionLocal
    from app.services.rules import check_single_candidate
    db = SessionLocal()
    try:
        # S401 works for wangmian due to the approved substitution...
        assert check_single_candidate(db, wang, 1, "FOUNDATION_LEAF", "S401") == []
        # ...but not for linxiao, who has no such substitution.
        assert any("不在叶子" in p
                   for p in check_single_candidate(db, ids["linxiao"], 1,
                                                   "FOUNDATION_LEAF", "S401"))
    finally:
        db.close()


def test_unapproved_name_similarity_never_passes(client, auth, ids):
    lin = ids["linxiao"]
    resp = client.post("/api/candidates", headers=auth["linxiao"], json={
        "student_id": lin, "node_code": "FOUNDATION_LEAF",
        "course_code": "N301", "day": 1,
    })
    assert resp.status_code == 200  # candidate is recorded as a suggestion
    from app.database import SessionLocal
    from app.services.rules import check_single_candidate
    db = SessionLocal()
    try:
        probs = check_single_candidate(db, lin, 1, "FOUNDATION_LEAF", "N301")
    finally:
        db.close()
    assert any("不在叶子" in p for p in probs)
    # reviewer cannot approve an unviable candidate
    cands = client.get("/api/review/pending-candidates",
                       headers=auth["found_reviewer"]).json()
    n301 = next(c for c in cands if c["course_code"] == "N301")
    r = client.post("/api/review/decide", headers=auth["found_reviewer"], json={
        "candidate_id": n301["id"], "approve": True, "day": 1,
    })
    assert r.status_code == 400


def test_exemption_removes_item_but_grants_no_credits(client, auth, ids):
    wang = ids["wangmian"]
    # Exempt GROUP_A_LEAF for wangmian.
    r = client.post("/api/exemptions", headers=auth["college"], json={
        "student_id": wang, "node_code": "GROUP_A_LEAF",
        "reason": "转学免修该必修项",
    })
    assert r.status_code == 200
    from app.database import SessionLocal
    from app.services.rules import (
        active_exemptions, evaluate_node, node_map,
        effective_passed, active_substitutions,
    )
    db = SessionLocal()
    try:
        idx = node_map(db, 1)
        passed = effective_passed(db, wang)
        subs = active_substitutions(db, wang, 1)
        ex = active_exemptions(db, wang, 1)
        assert "GROUP_A_LEAF" in ex
        leaf = idx["GROUP_A_LEAF"]
        result = evaluate_node(db, wang, 1, leaf, {}, passed, subs, ex)
        assert result.satisfied is True
        assert result.exempted is True
        assert result.half_credits == 0  # exemption grants no credits
        # The at_least parent counts the exempted leaf as a satisfied subgroup
        # while still carrying zero credits.
        atleast = idx["AT_LEAST"]
        result_at = evaluate_node(db, wang, 1, atleast, {}, passed, subs, ex)
        assert result_at.satisfied is True
        assert result_at.half_credits == 0
    finally:
        db.close()


def test_at_least_group_needs_only_one_subgroup(client, auth, ids):
    wang = ids["wangmian"]
    # Revoke the exemption created in the previous test so the at_least
    # behaviour is observed without it (DB state accumulates across tests).
    exemptions = client.get(f"/api/students/{wang}/exemptions",
                            headers=auth["wangmian"]).json()
    for ex in exemptions:
        if ex["status"] == "approved":
            client.post(f"/api/exemptions/{ex['id']}/revoke", headers=auth["college"])
    from app.database import SessionLocal
    from app.services.rules import check_allocation
    db = SessionLocal()
    try:
        # Satisfy only GROUP_B (H051) plus foundation/elective; at_least(1) holds.
        alloc = {
            "FOUNDATION_LEAF": ["S401", "R201"],
            "ELECTIVE_LEAF": ["Z103"],
            "GROUP_B_LEAF": ["H051"],
        }
        check = check_allocation(db, wang, 1, alloc, require_approvals=False)
        root = check.roots[0]
        atleast = _find(root, "AT_LEAST")
        assert atleast.satisfied is True
        # and with neither subgroup satisfied it fails naming the concrete gap
        check2 = check_allocation(db, wang, 1, {
            "FOUNDATION_LEAF": ["S401", "R201"], "ELECTIVE_LEAF": ["Z103"],
        }, require_approvals=False)
        at = _find(check2.roots[0], "AT_LEAST")
        assert at.satisfied is False
        assert "1" in at.reason
    finally:
        db.close()


def _find(result, code):
    if result.code == code:
        return result
    for ch in result.children:
        found = _find(ch, code)
        if found:
            return found
    return None


def test_counselor_may_submit_candidate_for_student(client, auth, ids):
    wang = ids["wangmian"]
    r = client.post("/api/candidates", headers=auth["counselor"], json={
        "student_id": wang, "node_code": "FOUNDATION_LEAF",
        "course_code": "S401", "day": 2,
    })
    assert r.status_code == 200
    assert r.json()["status"] == "proposed"
