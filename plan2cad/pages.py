"""The pages of a PDF through PDFium, which must not be used by two threads at the same time."""

import threading
from collections.abc import Iterator
from contextlib import contextmanager

import pypdfium2 as pdfium

_LOCK = threading.RLock()
BROKEN = pdfium.PdfiumError


@contextmanager
def opened(content: bytes) -> Iterator[pdfium.PdfDocument]:
    with _LOCK:
        document = pdfium.PdfDocument(content)
        try:
            yield document
        finally:
            document.close()
