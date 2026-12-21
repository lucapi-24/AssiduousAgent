"""Deterministic PDF processing. No LLM calls live here."""

from docproc.highlight import highlighted_page, locate_quote, page_words
from docproc.numbers import Scale, find_amount, parse_amount
from docproc.pages import PageContent, Word, add_ocr_alternatives, extract_pages, render_page_png
from docproc.validate import InvalidPdfError, PdfInfo, inspect_pdf

__all__ = [
    "InvalidPdfError",
    "PageContent",
    "PdfInfo",
    "Scale",
    "Word",
    "add_ocr_alternatives",
    "extract_pages",
    "find_amount",
    "highlighted_page",
    "inspect_pdf",
    "locate_quote",
    "page_words",
    "parse_amount",
    "render_page_png",
]
