import pytest

from docproc import InvalidPdfError, inspect_pdf

MB = 1024 * 1024


def test_valid_pdf(senus_agm: bytes) -> None:
    info = inspect_pdf(senus_agm, max_bytes=25 * MB, max_pages=500)
    assert info.page_count == 3
    assert len(info.sha256) == 64


def test_rejects_non_pdf() -> None:
    with pytest.raises(InvalidPdfError, match="not a PDF"):
        inspect_pdf(b"<html>hello</html>", max_bytes=MB, max_pages=10)


def test_rejects_corrupt_pdf() -> None:
    with pytest.raises(InvalidPdfError, match="corrupt"):
        inspect_pdf(b"%PDF-1.7 garbage", max_bytes=MB, max_pages=10)


def test_rejects_too_large(senus_agm: bytes) -> None:
    with pytest.raises(InvalidPdfError, match="limit"):
        inspect_pdf(senus_agm, max_bytes=1000, max_pages=10)


def test_rejects_too_many_pages(senus_agm: bytes) -> None:
    with pytest.raises(InvalidPdfError, match="limit is 2"):
        inspect_pdf(senus_agm, max_bytes=MB, max_pages=2)
