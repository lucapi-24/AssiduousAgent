"""Per-page text and table extraction with an OCR fallback for scanned pages."""

import io
import logging
import os
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field, replace

import pdfplumber
import pypdfium2 as pdfium
import pytesseract
from PIL import ImageFilter

logger = logging.getLogger(__name__)

# Below this many characters a page is treated as scanned and OCR'd.
MIN_TEXT_CHARS = 40
# OCR passes (dpi, blur radius, tesseract page segmentation mode). Low-quality 1-bit scans
# misread different digits in different passes, so we keep every pass for verification.
# The first pass is the page text; the others only run on pages we extract figures from
# (see ``add_ocr_alternatives``), because each one costs as much as the first.
OCR_PASSES: tuple[tuple[int, float, int], ...] = ((300, 0, 4), (300, 1, 6), (400, 1, 6))

ProgressCallback = Callable[[int, int], None]  # (pages done, pages total)


def _ocr_workers() -> int:
    return max(1, min(8, os.cpu_count() or 1))


def _single_threaded_tesseract() -> None:
    # Tesseract's own OpenMP threads fight each other when pages run in parallel (and are
    # very slow on Windows builds); one thread per process with one process per core wins.
    os.environ.setdefault("OMP_THREAD_LIMIT", "1")


@dataclass(frozen=True, slots=True)
class PageContent:
    page_number: int  # 1-based, as printed by PDF viewers
    text: str
    tables: list[list[list[str | None]]] = field(default_factory=list)
    has_text_layer: bool = True
    ocr_used: bool = False
    ocr_alternatives: tuple[str, ...] = ()  # other OCR passes, used only to verify numbers

    @property
    def searchable_text(self) -> str:
        return "\n".join((self.text, *self.ocr_alternatives))

    @property
    def char_count(self) -> int:
        return len(self.text)


def render_page_png(data: bytes, page_number: int, *, dpi: int = 150) -> bytes:
    """Render one page (1-based) to PNG, e.g. to show a scanned page to a vision model."""
    pdf = pdfium.PdfDocument(data)
    try:
        image = pdf[page_number - 1].render(scale=dpi / 72).to_pil()
    finally:
        pdf.close()
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def _ocr_pass(data: bytes, index: int, ocr_pass: tuple[int, float, int]) -> str:
    dpi, blur, psm = ocr_pass
    # One PdfDocument per call: pdfium handles must not be shared between threads.
    pdf = pdfium.PdfDocument(data)
    try:
        image = pdf[index].render(scale=dpi / 72, grayscale=True).to_pil()
    finally:
        pdf.close()
    if blur:
        image = image.filter(ImageFilter.GaussianBlur(blur))
    return str(pytesseract.image_to_string(image, config=f"--psm {psm}")).strip()


def _run_ocr(
    data: bytes,
    jobs: Sequence[tuple[int, tuple[int, float, int]]],
    on_progress: ProgressCallback | None,
) -> list[str]:
    """Run OCR jobs (page index, pass) in parallel; tesseract is a subprocess, so threads scale."""
    _single_threaded_tesseract()
    results: list[str] = [""] * len(jobs)
    with ThreadPoolExecutor(max_workers=_ocr_workers()) as pool:
        futures = {pool.submit(_ocr_pass, data, i, p): n for n, (i, p) in enumerate(jobs)}
        for done, future in enumerate(as_completed(futures), start=1):
            results[futures[future]] = future.result()
            if on_progress:
                on_progress(done, len(jobs))
    return results


def extract_pages(
    data: bytes, *, ocr: bool = True, on_progress: ProgressCallback | None = None
) -> list[PageContent]:
    """Extract every page. Layout-preserving text keeps table columns aligned for the LLM.

    Scanned pages get one OCR pass here; ``add_ocr_alternatives`` adds the rest for the pages
    whose figures are extracted.
    """
    pages: dict[int, PageContent] = {}
    scanned: list[int] = []
    with pdfplumber.open(io.BytesIO(data)) as plumber:
        for index, page in enumerate(plumber.pages):
            text = (page.extract_text(layout=True) or "").rstrip()
            if len(text.strip()) >= MIN_TEXT_CHARS:
                tables = [[list(row) for row in table] for table in page.extract_tables() if table]
                pages[index] = PageContent(index + 1, text, tables)
            elif ocr:
                scanned.append(index)
            else:
                pages[index] = PageContent(index + 1, text.strip(), has_text_layer=False)

    if scanned:
        logger.info("OCR of %d scanned pages with %d workers", len(scanned), _ocr_workers())
        texts = _run_ocr(data, [(i, OCR_PASSES[0]) for i in scanned], on_progress)
        for index, text in zip(scanned, texts, strict=True):
            pages[index] = PageContent(index + 1, text, has_text_layer=False, ocr_used=True)
    return [pages[i] for i in sorted(pages)]


def add_ocr_alternatives(
    data: bytes,
    pages: Sequence[PageContent],
    page_numbers: Iterable[int],
    *,
    on_progress: ProgressCallback | None = None,
) -> list[PageContent]:
    """Add the extra OCR passes to the given scanned pages (used only to verify numbers).

    Low-quality 1-bit scans misread different digits in different passes, so a figure read by
    the model from the image is accepted if any pass agrees with it.
    """
    wanted = set(page_numbers)
    targets = [
        p for p in pages if p.page_number in wanted and p.ocr_used and not p.ocr_alternatives
    ]
    jobs = [(p.page_number - 1, ocr_pass) for p in targets for ocr_pass in OCR_PASSES[1:]]
    if not jobs:
        return list(pages)
    logger.info("Extra OCR passes on %d pages (%d jobs)", len(targets), len(jobs))
    texts = iter(_run_ocr(data, jobs, on_progress))
    extra = {p.page_number: tuple(next(texts) for _ in OCR_PASSES[1:]) for p in targets}
    return [
        replace(p, ocr_alternatives=extra[p.page_number]) if p.page_number in extra else p
        for p in pages
    ]
