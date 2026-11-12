from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier, BrokenBarrierError
from unittest.mock import patch

import pytest

from takeoff.api import app, schemas
from takeoff.cache.ttl import TTLCache
from takeoff.core import clock
from takeoff.core.errors import NotFound, ValidationError
from takeoff.core.models import Measurement
from takeoff.storage import repo_jobs
from takeoff.storage.db import Database


def test_submit_then_poll_to_completion(db):
    with patch("takeoff.workers.page_worker.vision_client.analyze", return_value=Measurement(12.5)), patch(
        "takeoff.workers.page_worker.progress.publish"
    ):
        body = app.submit_job(db, {"job_id": "api-1", "total_pages": 6})
        assert body["status"] == "running"
        assert body["created_at"].endswith("Z")
        final = app.wait(db, "api-1")
    assert final["status"] == "complete"
    assert final["progress_pct"] == 100.0
    totals = app.get_totals(db, "api-1")
    assert totals["measured_pages"] == 6
    assert totals["total"] == pytest.approx(75.0)


def test_submit_is_idempotent_per_job_id(db):
    with patch("takeoff.workers.page_worker.vision_client.analyze", return_value=Measurement(1.0)), patch(
        "takeoff.workers.page_worker.progress.publish"
    ):
        first = app.submit_job(db, {"job_id": "api-2", "total_pages": 3})
        second = app.submit_job(db, {"job_id": "api-2", "total_pages": 3})
        app.wait(db, "api-2")
    assert first["job_id"] == second["job_id"]


def test_unknown_job_is_not_found(db):
    with pytest.raises(NotFound):
        app.get_job(db, "nope")


def test_bad_scale_is_rejected(db):
    with pytest.raises(ValidationError):
        app.submit_job(db, {"job_id": "api-3", "total_pages": 3, "scale": 50})


# Tests that job timestamps identify the same instant in UTC, including
# when the deployment clock has a different seasonal offset.
@pytest.mark.parametrize("month, offset_hours", [(1, -6), (7, -5)])
def test_job_timestamps_report_the_actual_utc_instant(db, monkeypatch, month, offset_hours):
    instant = datetime(2026, month, 15, 14, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "REGION_TZ", timezone(timedelta(hours=offset_hours)))
    job_id = "utc-clock-{}".format(month)
    with patch.object(clock, "datetime", wraps=datetime) as frozen_clock:
        frozen_clock.now.side_effect = lambda tz: instant.astimezone(tz)
        repo_jobs.create(db, schemas.build_job(job_id, 1))
        repo_jobs.set_status(db, job_id, "complete")

    body = app.get_job(db, job_id)
    expected = instant.strftime("%Y-%m-%dT%H:%M:%SZ")
    assert (body["created_at"], body["updated_at"]) == (expected, expected)


# Tests that a cached status belongs to the database that supplied it, even
# when another database contains a job with the same ID.
def test_job_status_cache_is_scoped_to_the_database(db, monkeypatch):
    monkeypatch.setattr(app, "_status_cache", TTLCache(ttl_s=1, clock=lambda: 0))
    job_id = "shared-id"
    other_db = Database()
    try:
        repo_jobs.create(db, schemas.build_job(job_id, 1))
        repo_jobs.create(other_db, schemas.build_job(job_id, 2))

        assert app.get_job(db, job_id)["total_pages"] == 1
        assert app.get_job(other_db, job_id)["total_pages"] == 2
    finally:
        other_db.close()


# Tests that invalid integer fields are rejected through schema validation
# instead of silently truncating a fraction or leaking an OverflowError.
@pytest.mark.parametrize(
    "payload",
    [
        {"total_pages": 3.9},
        {"total_pages": 3, "scale": 48.9},
        {"total_pages": float("inf")},
    ],
    ids=["fractional-page-count", "fractional-scale", "infinite-page-count"],
)
def test_submit_rejects_invalid_integer_fields(payload):
    with pytest.raises(ValidationError):
        schemas.parse_submit(payload)


# Tests that simultaneous submissions of the same job ID both succeed and
# start only one run, even if both requests initially see no existing row.
def test_concurrent_submissions_of_same_id_are_idempotent(db):
    job_id = "concurrent-submit"
    submit_together = Barrier(2, timeout=5)
    both_checked = Barrier(2, timeout=1)
    exists = repo_jobs.exists

    def check_exists(database, requested_id):
        found = exists(database, requested_id)
        if not found:
            try:
                both_checked.wait()
            except BrokenBarrierError:
                # A fixed implementation may serialize the check and create.
                pass
        return found

    def submit():
        submit_together.wait()
        return app.submit_job(db, {"job_id": job_id, "total_pages": 1})

    with patch.object(repo_jobs, "exists", check_exists), patch.object(app, "_run") as run:
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(submit)
            second = pool.submit(submit)
            responses = [first.result(), second.result()]
        app.wait(db, job_id, timeout_s=5)

    assert [body["job_id"] for body in responses] == [job_id, job_id]
    assert run.call_count == 1
