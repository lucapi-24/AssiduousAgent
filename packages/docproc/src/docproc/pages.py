"""Per-page text and table extraction with an OCR fallback for scanned pages."""

import io
from dataclasses import dataclass, field

import pdfplumber
import pypdfium2 as pdfium
import pytesseract
from PIL import ImageFilter

# Below this many characters a page is treated as scanned and OCR'd.
MIN_TEXT_CHARS = 40
# OCR passes (dpi, blur radius, tesseract page segmentation mode). Low-quality 1-bit scans
# misread different digits in different passes, so we keep every pass for verification.
OCR_PASSES: tuple[tuple[int, float, int], ...] = ((300, 0, 4), (300, 1, 6), (400, 1, 6))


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


def _ocr_page(pdf: pdfium.PdfDocument, index: int) -> list[str]:
    texts = []
    for dpi, blur, psm in OCR_PASSES:
        image = pdf[index].render(scale=dpi / 72, grayscale=True).to_pil()
        if blur:
            image = image.filter(ImageFilter.GaussianBlur(blur))
        texts.append(str(pytesseract.image_to_string(image, config=f"--psm {psm}")).strip())
    return texts


def extract_pages(data: bytes, *, ocr: bool = True) -> list[PageContent]:
    """Extract every page. Layout-preserving text keeps table columns aligned for the LLM."""
    pages: list[PageContent] = []
    rendered = pdfium.PdfDocument(data)
    try:
        with pdfplumber.open(io.BytesIO(data)) as plumber:
            for index, page in enumerate(plumber.pages):
                text = (page.extract_text(layout=True) or "").rstrip()
                has_text = len(text.strip()) >= MIN_TEXT_CHARS
                if has_text:
                    tables = [
                        [list(row) for row in table] for table in page.extract_tables() if table
                    ]
                    pages.append(PageContent(index + 1, text, tables))
                elif ocr:
                    first, *others = _ocr_page(rendered, index)
                    pages.append(
                        PageContent(
                            index + 1,
                            first,
                            has_text_layer=False,
                            ocr_used=True,
                            ocr_alternatives=tuple(others),
                        )
                    )
                else:
                    pages.append(PageContent(index + 1, text.strip(), has_text_layer=False))
    finally:
        rendered.close()
    return pages
