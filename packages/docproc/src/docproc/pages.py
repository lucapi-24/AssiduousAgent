"""Per-page text and table extraction with an OCR fallback for scanned pages."""

import io
import logging
import os
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field, replace
from typing import Any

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


# Words whose tops differ by less than this (points) are on the same printed line.
LINE_TOLERANCE = 3.0


@dataclass(frozen=True, slots=True)
class Word:
    """A word and its position in PDF points, so code can tell which column a number is in."""

    text: str
    x0: float
    x1: float
    top: float
    line: int  # words on the same printed line share it, numbered top to bottom
    bottom: float | None = None  # lower edge, to draw a box around the word


@dataclass(frozen=True, slots=True)
class PageContent:
    page_number: int  # 1-based, as printed by PDF viewers
    text: str
    tables: list[list[list[str | None]]] = field(default_factory=list)
    has_text_layer: bool = True
    ocr_used: bool = False
    ocr_alternatives: tuple[str, ...] = ()  # other OCR passes, used only to verify numbers
    words: tuple[Word, ...] = ()  # positions from the text layer or the first OCR pass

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


def _render(data: bytes, index: int, dpi: int, blur: float) -> Any:
    # One PdfDocument per call: pdfium handles must not be shared between threads.
    pdf = pdfium.PdfDocument(data)
    try:
        image = pdf[index].render(scale=dpi / 72, grayscale=True).to_pil()
    finally:
        pdf.close()
    return image.filter(ImageFilter.GaussianBlur(blur)) if blur else image


def _ocr_pass(data: bytes, index: int, ocr_pass: tuple[int, float, int]) -> str:
    dpi, blur, psm = ocr_pass
    image = _render(data, index, dpi, blur)
    return str(pytesseract.image_to_string(image, config=f"--psm {psm}")).strip()


def _ocr_with_words(
    data: bytes, index: int, ocr_pass: tuple[int, float, int]
) -> tuple[str, tuple[Word, ...]]:
    """First OCR pass: the text and every word's box (in PDF points), from one Tesseract run."""
    dpi, blur, psm = ocr_pass
    image = _render(data, index, dpi, blur)
    raw = pytesseract.image_to_data(
        image, config=f"--psm {psm}", output_type=pytesseract.Output.DICT
    )
    to_points = 72 / dpi
    lines: dict[tuple[int, int, int], list[int]] = {}
    for i, text in enumerate(raw["text"]):
        if str(text).strip():
            key = (raw["block_num"][i], raw["par_num"][i], raw["line_num"][i])
            lines.setdefault(key, []).append(i)
    words: list[Word] = []
    out: list[str] = []
    previous_block = None
    for number, (key, indexes) in enumerate(lines.items()):
        if previous_block is not None and key[0] != previous_block:
            out.append("")
        previous_block = key[0]
        out.append(" ".join(str(raw["text"][i]).strip() for i in indexes))
        for i in indexes:
            left, width = raw["left"][i] * to_points, raw["width"][i] * to_points
            words.append(
                Word(
                    str(raw["text"][i]).strip(),
                    left,
                    left + width,
                    raw["top"][i] * to_points,
                    number,
                    (raw["top"][i] + raw["height"][i]) * to_points,
                )
            )
    return "\n".join(out).strip(), tuple(words)


def _text_layer_words(page: Any) -> tuple[Word, ...]:
    words: list[Word] = []
    line, line_top = -1, None
    for w in sorted(page.extract_words(), key=lambda w: (round(w["top"]), w["x0"])):
        if line_top is None or w["top"] - line_top > LINE_TOLERANCE:
            line, line_top = line + 1, w["top"]
        words.append(Word(w["text"], w["x0"], w["x1"], w["top"], line, w["bottom"]))
    return tuple(sorted(words, key=lambda w: (w.line, w.x0)))


def _run_ocr[T](
    data: bytes,
    jobs: Sequence[tuple[int, tuple[int, float, int]]],
    run: Callable[[bytes, int, tuple[int, float, int]], T],
    on_progress: ProgressCallback | None,
) -> list[T]:
    """Run OCR jobs (page index, pass) in parallel; tesseract is a subprocess, so threads scale."""
    _single_threaded_tesseract()
    results: dict[int, T] = {}
    with ThreadPoolExecutor(max_workers=_ocr_workers()) as pool:
        futures = {pool.submit(run, data, i, p): n for n, (i, p) in enumerate(jobs)}
        for done, future in enumerate(as_completed(futures), start=1):
            results[futures[future]] = future.result()
            if on_progress:
                on_progress(done, len(jobs))
    return [results[n] for n in range(len(jobs))]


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
                pages[index] = PageContent(index + 1, text, tables, words=_text_layer_words(page))
            elif ocr:
                scanned.append(index)
            else:
                pages[index] = PageContent(index + 1, text.strip(), has_text_layer=False)

    if scanned:
        logger.info("OCR of %d scanned pages with %d workers", len(scanned), _ocr_workers())
        results = _run_ocr(
            data, [(i, OCR_PASSES[0]) for i in scanned], _ocr_with_words, on_progress
        )
        for index, (text, words) in zip(scanned, results, strict=True):
            pages[index] = PageContent(
                index + 1, text, has_text_layer=False, ocr_used=True, words=words
            )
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
    texts = iter(_run_ocr(data, jobs, _ocr_pass, on_progress))
    extra = {p.page_number: tuple(next(texts) for _ in OCR_PASSES[1:]) for p in targets}
    return [
        replace(p, ocr_alternatives=extra[p.page_number]) if p.page_number in extra else p
        for p in pages
    ]
