from unittest.mock import patch

import pytest

from scripts.run_job import main
from takeoff.api import app
from takeoff.config.loader import load
from takeoff.core.models import Measurement
from takeoff.scheduler import orchestrator


@pytest.fixture
def predictable_page_processing(monkeypatch):
    settings = load(environ={"TAKEOFF_SCHEDULER__COMPLETION_TIMEOUT_S": "0.6"})
    monkeypatch.setattr(orchestrator, "settings", settings)
    with patch(
        "takeoff.workers.page_worker.vision_client.analyze",
        return_value=Measurement(10.0),
    ), patch("takeoff.workers.page_worker.progress.publish"):
        yield


# Tests that the CLI exits successfully once all 97 pages are accounted for,
# while reporting one unreadable page and the area of the 96 measured pages.
def test_cli_settles_with_an_unreadable_page(predictable_page_processing, capsys):
    exit_code = main(["--pages", "97", "--job-id", "cli-unreadable-page"])
    output = capsys.readouterr().out

    assert "pages=97  done=96  failed=1" in output
    assert "total area: 960.00 sq ft over 96 measured pages" in output
    status = output.splitlines()[0].split()[2]
    assert (exit_code, status) == (0, "status=complete")


# Tests that the API reports the job as settled and preserves the failed-page
# count and partial measurement coverage in its totals response.
def test_api_settles_with_an_unreadable_page(predictable_page_processing, db):
    job_id = "api-unreadable-page"
    app.submit_job(db, {"job_id": job_id, "total_pages": 97})
    job = app.wait(db, job_id, timeout_s=5)
    result = app.get_totals(db, job_id)

    assert (job["total_pages"], job["pages_done"], job["pages_failed"]) == (97, 96, 1)
    assert (result["total_pages"], result["measured_pages"], result["failed_pages"]) == (97, 96, 1)
    assert result["total"] == pytest.approx(960.0)
    assert (job["status"], result["status"]) == ("complete", "complete")
