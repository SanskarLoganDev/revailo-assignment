"""Per-page worker.

One invocation handles one page: reuse or measure it, commit the result and
page state, then publish progress. The scheduler may retry publication.
"""

from ..cache import memo
from ..config import flags
from ..services import vision_client
from ..storage import repo_jobs, repo_pages, repo_results
from ..util.logging import get_logger
from . import progress, render

log = get_logger("worker")


def _measure_page(ctx):
    job = ctx.job
    page = render.render_page(job, ctx.page_no)
    measurement = None
    key = None
    if flags.MEASUREMENT_CACHE:
        key = memo.key_for(job, page)
        measurement = memo.get(key)
    if measurement is None:
        measurement = vision_client.analyze(page, ctx.gate)
        if key is not None:
            memo.put(key, measurement)
    return measurement


def process_page(db, ctx):
    job = ctx.job
    repo_pages.bump_attempts(db, job.job_id, ctx.page_no)
    measurement = repo_results.get_measurement(db, job.job_id, ctx.page_no)
    if measurement is None:
        measurement = repo_results.record_completed_page(
            db, ctx.receipt, job.job_id, ctx.page_no, _measure_page(ctx)
        )
    row = repo_jobs.get(db, job.job_id)
    progress.publish(job.job_id, ctx.page_no, row["pages_done"], row["total_pages"])

    log.debug("page %s/%s done (attempt %s)", job.job_id, ctx.page_no, ctx.attempt)
    return measurement
