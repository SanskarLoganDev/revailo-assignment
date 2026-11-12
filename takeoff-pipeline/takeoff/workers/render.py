"""Page renderer.

Production rasterises the uploaded PDF page by page. Locally there is no
PDF: the page count defines which positions exist. A page's bytes encode
its sheet size, drawing scale, and synthetic sheet label.

Pages whose number is a multiple of CORRUPT_EVERY cannot be rendered. That
models the corrupt pages real plan sets contain.

The harness assigns sheet labels by position because it has no actual
drawings or metadata to identify sheets across insertions or reordering.
"""

from ..core.errors import RenderError
from ..core.models import PageImage

CORRUPT_EVERY = 97
SHEETS_PER_SERIES = 100


def render_page(job, page_no):
    if page_no < 1 or page_no > job.total_pages:
        raise RenderError("page {} is outside the set".format(page_no))
    if page_no % CORRUPT_EVERY == 0:
        raise RenderError("page {} is corrupt and cannot be rendered".format(page_no))
    label = sheet_label(page_no)
    data = "{}|{}|{}".format(job.sheet_size, job.scale, label).encode("ascii")
    return PageImage(
        page_no=page_no, sheet_size=job.sheet_size, scale=job.scale, data=data, label=label
    )


def sheet_label(page_no):
    """Label pages 1–100 as A-01 through A-100, then start at B-01.

    The series letter advances every SHEETS_PER_SERIES sheets and the number
    is the sheet's position within its series.
    """
    series, position = divmod(page_no - 1, SHEETS_PER_SERIES)
    return "{}-{:02d}".format(chr(ord("A") + series), position + 1)
