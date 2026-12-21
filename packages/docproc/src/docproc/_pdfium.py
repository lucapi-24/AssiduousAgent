"""The one place that calls pdfium.

PDFium is not thread-safe, not even across separate documents: two threads rendering at
once fail at random ("Failed to load page", "Data format error"). OCR runs in a thread pool
and the API renders previews from request threads, so every call goes through one lock.
Rendering is fast next to Tesseract, so serialising it costs little.
"""

import threading
from typing import Any

import pypdfium2 as pdfium

PdfiumError = pdfium.PdfiumError

_LOCK = threading.Lock()


def render(data: bytes, index: int, *, dpi: float, grayscale: bool = False) -> Any:
    """Render page ``index`` (0-based) to a PIL image."""
    with _LOCK:
        pdf = pdfium.PdfDocument(data)
        try:
            return pdf[index].render(scale=dpi / 72, grayscale=grayscale).to_pil()
        finally:
            pdf.close()


def page_count(data: bytes) -> int:
    """Number of pages; raises PdfiumError for a corrupt or protected file."""
    with _LOCK:
        pdf = pdfium.PdfDocument(data)
        try:
            return len(pdf)
        finally:
            pdf.close()
