"""Show where a cited figure sits on its page: the page image with the quoted row marked.

Lets a reviewer check any extracted number against the document in one click. The row is
found the same way for text and scanned pages, from word positions (text layer or OCR).
"""

import io
import re
from collections import defaultdict
from collections.abc import Sequence

import pdfplumber
import pypdfium2 as pdfium
from PIL import Image, ImageDraw

from docproc.pages import (
    MIN_TEXT_CHARS,
    OCR_PASSES,
    Word,
    _ocr_with_words,
    _single_threaded_tesseract,
    _text_layer_words,
)

_TOKEN = re.compile(r"[a-z]+|\d[\d,.]*")
_MIN_SCORE = 2  # tokens a line must share with the quote to be marked
_PAD = 2.0  # points around the marked row
_FALLBACK_HEIGHT = 10.0  # points, when a word has no lower edge
_MARK = (250, 204, 21, 90)  # translucent yellow
_EDGE = (202, 138, 4, 255)


def page_words(data: bytes, page_number: int) -> tuple[Word, ...]:
    """Word positions of one page (1-based): the text layer, or one OCR pass on a scan."""
    with pdfplumber.open(io.BytesIO(data)) as plumber:
        page = plumber.pages[page_number - 1]
        if len((page.extract_text() or "").strip()) >= MIN_TEXT_CHARS:
            return _text_layer_words(page)
    _single_threaded_tesseract()
    return _ocr_with_words(data, page_number - 1, OCR_PASSES[0])[1]


def _tokens(text: str) -> list[str]:
    return [t.replace(",", "").rstrip(".") for t in _TOKEN.findall(text.lower())]


def locate_quote(words: Sequence[Word], quote: str) -> list[Word]:
    """Words of the printed line that best matches ``quote`` (plus the line above when the
    label wraps onto two lines); empty when no line shares enough of it."""
    wanted = set(_tokens(quote))
    lines: dict[int, list[Word]] = defaultdict(list)
    for word in words:
        lines[word.line].append(word)

    def score(line: int) -> int:
        return sum(t in wanted for w in lines.get(line, []) for t in _tokens(w.text))

    if not lines:
        return []
    best = max(lines, key=lambda n: (score(n), -n))
    if score(best) < _MIN_SCORE:
        return []
    marked = list(lines[best])
    above = best - 1
    above_tokens = [t for w in lines.get(above, []) for t in _tokens(w.text)]
    if above_tokens and all(t in wanted for t in above_tokens) and score(above) >= _MIN_SCORE:
        marked = lines[above] + marked
    return marked


def render_highlight(
    data: bytes, page_number: int, marked: Sequence[Word], *, dpi: int = 110
) -> bytes:
    """PNG of the page with one box around each marked line."""
    pdf = pdfium.PdfDocument(data)
    try:
        image = pdf[page_number - 1].render(scale=dpi / 72).to_pil().convert("RGBA")
    finally:
        pdf.close()
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    scale = dpi / 72
    by_line: dict[int, list[Word]] = defaultdict(list)
    for word in marked:
        by_line[word.line].append(word)
    for line in by_line.values():
        top = min(w.top for w in line) - _PAD
        bottom = max(w.bottom or w.top + _FALLBACK_HEIGHT for w in line) + _PAD
        box = (
            (min(w.x0 for w in line) - _PAD) * scale,
            top * scale,
            (max(w.x1 for w in line) + _PAD) * scale,
            bottom * scale,
        )
        draw.rectangle(box, fill=_MARK, outline=_EDGE, width=2)
    buffer = io.BytesIO()
    Image.alpha_composite(image, overlay).convert("RGB").save(buffer, format="PNG")
    return buffer.getvalue()


def highlighted_page(data: bytes, page_number: int, quote: str) -> tuple[bytes, bool]:
    """The page image with ``quote`` marked, and whether it was found on the page."""
    marked = locate_quote(page_words(data, page_number), quote) if quote.strip() else []
    return render_highlight(data, page_number, marked), bool(marked)
