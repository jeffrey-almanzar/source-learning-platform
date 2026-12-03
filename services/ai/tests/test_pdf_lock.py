"""PDFium is not thread-safe: our helpers must wait while Docling (or another stage) holds the
shared lock. Without it, two books parsing at once crashed the worker with SIGBUS."""

import threading
from pathlib import Path

from docling.utils.locks import pypdfium2_lock

from lp_ai.parsing.pdf import inspect_pdf

PDF = Path(__file__).parent / "fixtures/pdf/pom-strategic-planning-3p.pdf"


def test_pdf_helpers_wait_for_the_shared_pdfium_lock() -> None:
    done = threading.Event()

    def run() -> None:
        inspect_pdf(PDF)
        done.set()

    with pypdfium2_lock:
        worker = threading.Thread(target=run)
        worker.start()
        assert not done.wait(0.3)  # blocked while the lock is held
    worker.join(10)
    assert done.is_set()
