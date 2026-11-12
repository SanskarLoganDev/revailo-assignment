import sqlite3

from ..core import clock
from ..core.models import Measurement


_INSERT = "INSERT INTO results (receipt, job_id, page_no, area_sqft, source) VALUES (?, ?, ?, ?, ?) "
_MEASUREMENT = "SELECT area_sqft, source FROM results WHERE job_id = ? AND page_no = ?"


def record(db, receipt, job_id, page_no, area_sqft, source="vision"):
    """Store a measurement and return whether a new result was inserted."""
    try:
        db.execute(_INSERT, (receipt, job_id, page_no, area_sqft, source))
        return True
    except sqlite3.IntegrityError:
        return False


def get_measurement(db, job_id, page_no):
    row = db.query_one(_MEASUREMENT, (job_id, page_no))
    return Measurement(*row) if row is not None else None


def record_completed_page(db, receipt, job_id, page_no, measurement):
    """Save the first measurement and account for the page in one transaction."""
    with db.tx() as cur:
        cur.execute(
            _INSERT + "ON CONFLICT(job_id, page_no) DO NOTHING",
            (receipt, job_id, page_no, measurement.area_sqft, measurement.source),
        )
        if cur.rowcount == 0:
            return Measurement(*cur.execute(_MEASUREMENT, (job_id, page_no)).fetchone())

        # A valid result supersedes a failure from another delivery of this page.
        (previous_status,) = cur.execute(
            "SELECT status FROM pages WHERE job_id = ? AND page_no = ?",
            (job_id, page_no),
        ).fetchone()
        cur.execute(
            "UPDATE pages SET status = 'done' WHERE job_id = ? AND page_no = ?",
            (job_id, page_no),
        )
        cur.execute(
            "UPDATE jobs SET pages_done = pages_done + 1, pages_failed = pages_failed - ?, updated_at = ? "
            "WHERE job_id = ?",
            (int(previous_status == "failed"), clock.stamp(), job_id),
        )
        return measurement


def rows(db, job_id):
    return db.query(
        "SELECT page_no, area_sqft FROM results WHERE job_id = ? ORDER BY page_no", (job_id,)
    )


def count(db, job_id):
    return db.query_one("SELECT COUNT(*) FROM results WHERE job_id = ?", (job_id,))[0]


def sum_area(db, job_id):
    return db.query_one(
        "SELECT COALESCE(SUM(area_sqft), 0) FROM results WHERE job_id = ?", (job_id,)
    )[0]
