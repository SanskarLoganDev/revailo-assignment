from unittest.mock import patch

import pytest

from takeoff.api.schemas import build_job
from takeoff.cache import memo
from takeoff.cache.ttl import TTLCache
from takeoff.core.models import Measurement
from takeoff.reporting import totals
from takeoff.scheduler.orchestrator import run_job
from takeoff.services import metrics, vision
from takeoff.workers import render


def test_ttl_cache_expires():
    now = [100.0]
    cache = TTLCache(ttl_s=1.0, clock=lambda: now[0])
    cache.put("k", "v")
    assert cache.get("k") == "v"
    now[0] += 1.5
    assert cache.get("k") is None


def test_memo_round_trip():
    job = build_job("c-1", 10)
    page = render.render_page(job, 3)
    key = memo.key_for(job, page)
    assert memo.get(key) is None
    memo.put(key, Measurement(42.0))
    assert memo.get(key).area_sqft == 42.0
    assert memo.stats() == {"hits": 1, "misses": 1, "size": 1}


def test_memo_key_is_stable_for_a_re_upload():
    first = build_job("c-2", 10)
    again = build_job("c-3", 10)
    page = render.render_page(first, 7)
    assert memo.key_for(first, page) == memo.key_for(again, page)


# Tests that jobs with the same page count and sheet size measure their own
# pages when their drawing scales differ, even with a warm memo.
def test_jobs_at_different_scales_use_their_own_measurements(db):
    with patch.object(vision.random, "random", return_value=0.5):
        run_job(db, "scale-48", 1, scale=48, sheet_size="ARCH_D")
        run_job(db, "scale-96", 1, scale=96, sheet_size="ARCH_D")

    assert totals.job_total(db, "scale-48") == pytest.approx(191.30)
    assert totals.job_total(db, "scale-96") == pytest.approx(28.67)
    assert metrics.counter("vision.ok") == 2
    assert memo.stats() == {"hits": 0, "misses": 2, "size": 2}
