import shutil
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest

from docproc import (
    Scale,
    add_ocr_alternatives,
    extract_pages,
    find_amount,
    highlighted_page,
    locate_quote,
    page_words,
    render_page_png,
)


def test_text_pdf_uses_text_layer(senus_agm: bytes) -> None:
    pages = extract_pages(senus_agm)
    assert [p.page_number for p in pages] == [1, 2, 3]
    assert all(p.has_text_layer and not p.ocr_used for p in pages)
    assert "AGM Statement" in pages[0].text


def test_scanned_page_without_ocr_is_flagged(scanned_pnl: bytes) -> None:
    (page,) = extract_pages(scanned_pnl, ocr=False)
    assert not page.has_text_layer
    assert page.text == ""


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract not installed")
def test_scanned_page_is_ocrd_and_numbers_are_findable(scanned_pnl: bytes) -> None:
    progress: list[tuple[int, int]] = []
    (page,) = extract_pages(
        scanned_pnl, on_progress=lambda done, total: progress.append((done, total))
    )
    assert page.ocr_used
    assert "PROFIT AND LOSS" in page.text.upper()
    assert page.ocr_alternatives == ()  # extra passes only run on pages we extract from
    assert progress == [(1, 1)]
    (page,) = add_ocr_alternatives(scanned_pnl, [page], [1])
    assert len(page.ocr_alternatives) == 2
    # FY2026 turnover is read correctly; FY2026 cost of sales (178,355) is misread by the
    # first pass and only confirmed by another one.
    assert find_amount(Decimal(998002), page.text, Scale.UNITS)
    assert not find_amount(Decimal(178355), page.text, Scale.UNITS, lenient=True)
    assert find_amount(Decimal(178355), page.searchable_text, Scale.UNITS, lenient=True)


def test_render_page_png(senus_agm: bytes) -> None:
    png = render_page_png(senus_agm, 1, dpi=50)
    assert png.startswith(b"\x89PNG")


def test_ocr_alternatives_skip_pages_not_requested(scanned_pnl: bytes) -> None:
    (page,) = extract_pages(scanned_pnl, ocr=False)
    assert add_ocr_alternatives(scanned_pnl, [page], [1]) == [page]  # not OCR'd: nothing to add


def test_quote_is_located_on_a_text_page(senus_agm: bytes) -> None:
    words = page_words(senus_agm, 1)
    line = next(w.line for w in words if w.text == "AGM")
    quote = " ".join(w.text for w in words if w.line == line)
    marked = locate_quote(words, quote)
    assert {w.line for w in marked} >= {line}
    assert all(w.bottom is not None and w.bottom > w.top for w in marked)
    png, found = highlighted_page(senus_agm, 1, quote)
    assert found
    assert png.startswith(b"\x89PNG")


def test_unknown_quote_marks_nothing(senus_agm: bytes) -> None:
    assert locate_quote(page_words(senus_agm, 1), "zebra quokka 123456789") == []
    _, found = highlighted_page(senus_agm, 1, "")
    assert not found


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract not installed")
def test_quote_is_located_on_a_scanned_page(scanned_pnl: bytes) -> None:
    words = page_words(scanned_pnl, 1)
    marked = locate_quote(words, "Turnover 998,002 652,112")
    assert any(w.text.replace(",", "").startswith("998002") for w in marked)


def test_pages_render_safely_from_many_threads(senus_agm: bytes) -> None:
    # PDFium is not thread-safe; unguarded, this fails with "Failed to load page/document".
    with ThreadPoolExecutor(max_workers=8) as pool:
        images = list(pool.map(lambda _: render_page_png(senus_agm, 1, dpi=50), range(64)))
    assert len(set(images)) == 1
