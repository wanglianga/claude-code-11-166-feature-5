"""Feature 5 race test: two students in different windows race for the LAST
seats of the same co-requisite group RACE_AB (each section capacity 1).

The local simulation must let exactly ONE legal closed group succeed; the
loser's two courses must both stay unregistered (atomic group). A lost/unknown
reply is recovered by querying the batch number, and replaying the same
idempotency key must not occupy seats a second time.
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import select

from app.database import SessionLocal
from app.models import Enrollment
from app.services import registration as reg

TERM = "2026-2"


def _race_worker(sid: int, client_key: str, barrier: threading.Barrier):
    """Run one full submission in a real thread with its own DB session."""
    db = SessionLocal()
    try:
        barrier.wait(timeout=15)
        batch, replay = reg.process_submission(
            db, student_id=sid, term=TERM, client_submit_id=client_key,
            consent_partial=True, consent_group_keys=["RACE_AB"],
            day=30, actor_id=sid)
        g = next(x for x in batch["groups"] if x["group_key"] == "RACE_AB")
        return {
            "sid": sid, "batch_id": batch["id"], "batch_no": batch["batch_no"],
            "status": g["status"], "reasons": g["reasons"], "replay": replay,
        }
    finally:
        db.close()


def test_two_windows_race_last_seats_only_one_group_wins(client, auth, ids):
    gf, sl = ids["gaofei"], ids["sulin"]
    barrier = threading.Barrier(2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_gf = pool.submit(_race_worker, gf, "race-gaofei-key", barrier)
        fut_sl = pool.submit(_race_worker, sl, "race-sulin-key", barrier)
        res_gf = fut_gf.result(timeout=60)
        res_sl = fut_sl.result(timeout=60)

    results = [res_gf, res_sl]
    winners = [r for r in results if r["status"] == "succeeded"]
    losers = [r for r in results if r["status"] == "failed"]
    assert len(winners) == 1, results
    assert len(losers) == 1, results
    loser = losers[0]
    assert any("名额" in reason or "竞争失败" in reason for reason in loser["reasons"]), loser

    # Exactly two live R-group enrollments exist, both for the winner and both
    # courses of the closed group (atomic success).
    db = SessionLocal()
    try:
        rows = db.scalars(select(Enrollment).where(
            Enrollment.term == TERM, Enrollment.group_key == "RACE_AB",
            Enrollment.status == "enrolled")).all()
        assert len(rows) == 2
        winner_sid = winners[0]["sid"]
        assert {e.student_id for e in rows} == {winner_sid}
        assert {e.course_code for e in rows} == {"R101", "R102"}

        # The loser has NOTHING registered in either course (no half-group).
        loser_rows = db.scalars(select(Enrollment).where(
            Enrollment.student_id == loser["sid"],
            Enrollment.course_code.in_(["R101", "R102"]),
            Enrollment.status == "enrolled")).all()
        assert loser_rows == []
    finally:
        db.close()

    # The winner can recover an unknown reply by the batch number ("按组号查").
    winner_headers = auth["gaofei"] if winners[0]["sid"] == gf else auth["sulin"]
    q = client.get(f"/api/registration/submit-batches/{winners[0]['batch_no']}",
                   headers=winner_headers)
    assert q.status_code == 200, q.text
    assert q.json()["id"] == winners[0]["batch_id"]
    qg = next(g for g in q.json()["groups"] if g["group_key"] == "RACE_AB")
    assert qg["status"] == "succeeded" and len(qg["enrollment_ids"]) == 2

    # Replaying the same client key over HTTP is idempotent: same ticket,
    # replay flag, and no additional seat occupation.
    replay = client.post("/api/registration/submit", headers=winner_headers, json={
        "student_id": winners[0]["sid"], "term": TERM,
        "client_submit_id": "race-gaofei-key" if winners[0]["sid"] == gf else "race-sulin-key",
        "consent_partial": True, "consent_group_keys": ["RACE_AB"], "day": 30})
    assert replay.status_code == 200, replay.text
    body = replay.json()
    assert body["replay"] is True
    assert body["batch"]["id"] == winners[0]["batch_id"]
    db = SessionLocal()
    try:
        rows = db.scalars(select(Enrollment).where(
            Enrollment.term == TERM, Enrollment.group_key == "RACE_AB",
            Enrollment.status == "enrolled")).all()
        assert len(rows) == 2
    finally:
        db.close()

    # The loser's ticket is also queryable and keeps the failure basis.
    loser_headers = auth["gaofei"] if loser["sid"] == gf else auth["sulin"]
    ql = client.get(f"/api/registration/submit-batches/{loser['batch_no']}",
                    headers=loser_headers)
    assert ql.status_code == 200
    lg = next(g for g in ql.json()["groups"] if g["group_key"] == "RACE_AB")
    assert lg["status"] == "failed"
