"""Upload validation: is this a readable PDF within our limits?"""

import hashlib
from dataclasses import dataclass

from docproc import _pdfium

PDF_MAGIC = b"%PDF-"


class InvalidPdfError(ValueError):
    """The file is not a PDF we accept (wrong type, corrupt, encrypted or too large)."""


@dataclass(frozen=True, slots=True)
class PdfInfo:
    page_count: int
    sha256: str
    size_bytes: int


def inspect_pdf(data: bytes, *, max_bytes: int, max_pages: int) -> PdfInfo:
    if not data.startswith(PDF_MAGIC):
        msg = "File is not a PDF"
        raise InvalidPdfError(msg)
    if len(data) > max_bytes:
        msg = f"File exceeds the {max_bytes // (1024 * 1024)} MB limit"
        raise InvalidPdfError(msg)
    try:
        pages = _pdfium.page_count(data)
    except _pdfium.PdfiumError as exc:
        msg = "PDF is corrupt or password protected"
        raise InvalidPdfError(msg) from exc
    if pages == 0:
        msg = "PDF has no pages"
        raise InvalidPdfError(msg)
    if pages > max_pages:
        msg = f"PDF has {pages} pages; the limit is {max_pages}"
        raise InvalidPdfError(msg)
    return PdfInfo(page_count=pages, sha256=hashlib.sha256(data).hexdigest(), size_bytes=len(data))
