import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

from takeoff.api import app
from takeoff.services import limiter, metrics, vision


def test_shared_returns_the_same_gate_for_the_same_name():
    limiter.reset_registry()
    a = limiter.shared("x", 3)
    b = limiter.shared("x", 99)
    assert a is b
    assert a.capacity == 3


def test_gate_bounds_concurrency():
    gate = limiter.local(3)

    def work():
        with gate:
            time.sleep(0.01)

    threads = [threading.Thread(target=work) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert gate.peak == 3


# Tests that two overlapping jobs using the default settings share the ten
# vision slots, so all twelve pages finish without throttling or retrying.
def test_overlapping_jobs_share_vision_capacity(db):
    release_calls = threading.Event()
    excess_calls = threading.Semaphore(0)
    acquire = limiter.Gate.acquire
    analyze_page = vision.analyze_page

    def observe_gate_wait(gate, timeout=None):
        if acquire(gate, timeout=0):
            return True
        excess_calls.release()
        return acquire(gate, timeout=timeout)

    def observe_throttle(page_bytes):
        try:
            return analyze_page(page_bytes)
        except vision.Throttled:
            excess_calls.release()
            release_calls.wait()
            raise

    job_ids = []
    with patch.object(limiter.Gate, "acquire", observe_gate_wait), patch.object(
        vision, "analyze_page", observe_throttle
    ), patch.object(
        vision, "time", SimpleNamespace(sleep=lambda _: release_calls.wait())
    ), patch.object(vision.random, "random", return_value=0.5):
        try:
            for job_id, sheet_size in (("overlap-d", "ARCH_D"), ("overlap-e", "ARCH_E")):
                app.submit_job(db, {"job_id": job_id, "total_pages": 6, "sheet_size": sheet_size})
                job_ids.append(job_id)
            # Keep the accepted calls in flight until both excess callers have
            # either queued at the gate or been throttled by the service.
            for _ in range(2):
                assert excess_calls.acquire(timeout=5), "expected twelve overlapping vision calls"
        finally:
            release_calls.set()
            for job_id in job_ids:
                app.wait(db, job_id, timeout_s=5)

    for job_id in job_ids:
        result = app.get_totals(db, job_id)
        assert (result["status"], result["measured_pages"]) == ("complete", 6)

    assert vision.SERVICE.peak_in_flight == 10
    assert metrics.counter("vision.ok") == 12
    assert (vision.SERVICE.throttled_count, metrics.counter("page.retry")) == (0, 0)
