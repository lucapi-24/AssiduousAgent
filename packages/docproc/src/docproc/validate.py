"""Upload validation: is this a readable PDF within our limits?"""

import hashlib
from dataclasses import dataclass

import pypdfium2 as pdfium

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
        pdf = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as exc:
        msg = "PDF is corrupt or password protected"
        raise InvalidPdfError(msg) from exc
    try:
        pages = len(pdf)
    finally:
        pdf.close()
    if pages == 0:
        msg = "PDF has no pages"
        raise InvalidPdfError(msg)
    if pages > max_pages:
        msg = f"PDF has {pages} pages; the limit is {max_pages}"
        raise InvalidPdfError(msg)
    return PdfInfo(page_count=pages, sha256=hashlib.sha256(data).hexdigest(), size_bytes=len(data))
