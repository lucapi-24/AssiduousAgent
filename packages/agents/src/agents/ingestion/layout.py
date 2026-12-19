"""Deterministic check of where the model's numbers sit on the page.

The model says "row X, column FY2025 is 1,234". This module finds row X on the page by its
label, finds the value columns by their headings (or by how the numbers line up), and reads
which number is in which column from the word positions of the text layer or the OCR. If the
page agrees, the fact is confirmed by position; if the number is printed in another column of
that row, the model put it in the wrong period. No LLM is involved.
"""

import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from enum import StrEnum

from agents.ingestion.schemas import StatementTable
from docproc import PageContent, Word

LABEL_MATCH = 0.6  # minimum line_score for a printed line to be the row
FUZZY_MIN_LEN = 5
FUZZY_RATIO = 0.75
COLUMN_TOLERANCE = 40.0  # points between a number's right edge and its column's
CLUSTER_GAP = 25.0  # points between right edges that start a new column
OCR_DIGIT_SLACK = 2  # digits a scan may misread and still be "the same number"

_WORD = re.compile(r"[a-z0-9]+")
_NUMBER = re.compile(r"^[(\[]?[-\u2013\u2014]?[€£$]?\d[\d,.\s]*[)\]]?%?$")
_DASHES = {"-", "\u2013", "\u2014"}  # hyphen, en dash, em dash
_YEAR = re.compile(r"(?:19|20)\d{2}")


def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def _close(a: str, b: str) -> bool:
    # OCR garbles letters ("Dvustrbution coste"); long words may differ by a letter or two.
    # Same first letter and length within one, so "tangible" never passes for "intangible".
    return a == b or (
        min(len(a), len(b)) >= FUZZY_MIN_LEN
        and a[0] == b[0]
        and abs(len(a) - len(b)) <= 1
        and ratio(a, b) >= FUZZY_RATIO
    )


def _overlap(want: list[str], have: list[str]) -> int:
    pool = list(have)
    hits = 0
    for word in want:
        match = next((i for i, w in enumerate(pool) if _close(word, w)), None)
        if match is not None:
            hits += 1
            pool.pop(match)
    return hits


def label_score(label: str, text: str) -> float:
    """Share of ``label``'s words (with repeats) that appear in ``text``, OCR-tolerant."""
    want = _words(label)
    return _overlap(want, _words(text)) / len(want) if want else 0.0


def line_score(label: str, text: str) -> float:
    """How well a printed line matches a label: F1 of shared words, so a line with extra words
    ("Net current liabilities/assets") scores below an exact one for "Current assets"."""
    want, have = _words(label), _words(text)
    if not want or not have:
        return 0.0
    hits = _overlap(want, have)
    if not hits:
        return 0.0
    recall, precision = hits / len(want), hits / len(have)
    return 2 * recall * precision / (recall + precision)


def _is_number(token: str) -> bool:
    return token in _DASHES or _NUMBER.match(token) is not None


def signed_digits(raw: str) -> tuple[bool, str] | None:
    """``(negative, digits)`` of a printed number; ``None`` for a dash or no digits."""
    text = raw.strip()
    if text in _DASHES:
        return None
    negative = text.startswith(("(", "[", *_DASHES)) or text.endswith((")", "]"))
    # Separators are dropped: scans turn "4,998" into "4.998", and statement figures are
    # whole numbers in their printed scale.
    digits = re.sub(r"\D", "", text).lstrip("0") or "0"
    return (negative, digits) if any(ch.isdigit() for ch in text) else None


class CellCheck(StrEnum):
    MATCH = "match"  # same number in the column the model gave
    SIMILAR = "similar"  # that column holds a number that differs only by OCR-like misreads
    OTHER_COLUMN = "other_column"  # the number is in a different column of that row
    UNKNOWN = "unknown"  # row or columns not found; the position cannot be checked


def _same(a: tuple[bool, str], b: tuple[bool, str]) -> bool:
    return a == b


def _similar(a: tuple[bool, str], b: tuple[bool, str]) -> bool:
    if a[0] != b[0] or len(a[1]) != len(b[1]) or len(a[1]) < 4:  # noqa: PLR2004
        return False
    return sum(x != y for x, y in zip(a[1], b[1], strict=True)) <= OCR_DIGIT_SLACK


@dataclass(frozen=True, slots=True)
class TableLayout:
    columns_x: tuple[float, ...]  # right edge of each value column, left to right
    rows: dict[int, dict[int, str]]  # table row → {column → printed token}

    def check(self, row: int, column: int, value: str) -> CellCheck:
        cells = self.rows.get(row)
        wanted = signed_digits(value)
        if cells is None or wanted is None:
            return CellCheck.UNKNOWN
        printed = {c: signed_digits(t) for c, t in cells.items()}
        here = printed.get(column)
        if here is not None and _same(here, wanted):
            return CellCheck.MATCH
        if any(p is not None and _same(p, wanted) for c, p in printed.items() if c != column):
            return CellCheck.OTHER_COLUMN
        if here is not None and _similar(here, wanted):
            return CellCheck.SIMILAR
        if any(p is not None and _similar(p, wanted) for c, p in printed.items() if c != column):
            return CellCheck.OTHER_COLUMN
        return CellCheck.UNKNOWN


def _lines(page: PageContent) -> list[list[Word]]:
    grouped: dict[int, list[Word]] = defaultdict(list)
    for word in page.words:
        grouped[word.line].append(word)
    return [sorted(grouped[n], key=lambda w: w.x0) for n in sorted(grouped)]


def _header_columns(table: StatementTable, lines: Sequence[list[Word]]) -> list[float] | None:
    keys = []
    for column in table.columns:
        years = _YEAR.findall(column.header)
        words = column.header.split()
        if not years and not words:
            return None
        keys.append(years[-1] if years else words[-1])
    for line in lines:
        found: list[float] = []
        start = 0
        for key in keys:
            hit = next(
                (i for i in range(start, len(line)) if line[i].text.strip(",.") == key), None
            )
            if hit is None:
                break
            found.append(line[hit].x1)
            start = hit + 1
        if len(found) == len(keys):
            return found
    return None


def _cluster_columns(rights: Sequence[float], count: int) -> list[float] | None:
    if not rights:
        return None
    ordered = sorted(rights)
    clusters: list[list[float]] = [[ordered[0]]]
    for x in ordered[1:]:
        if x - clusters[-1][-1] > CLUSTER_GAP:
            clusters.append([])
        clusters[-1].append(x)
    if len(clusters) < count:
        return None
    return [sum(c) / len(c) for c in clusters[-count:]]


def _split(line: Sequence[Word]) -> tuple[str, list[Word]]:
    """A line's label text and the number tokens to the right of it."""
    label = [w for w in line if not _is_number(w.text)]
    after = label[-1].x1 if label else float("-inf")
    numbers = [w for w in line if _is_number(w.text) and w.x0 > after]
    return " ".join(w.text for w in label), numbers


def _match_rows(table: StatementTable, split: Sequence[tuple[str, list[Word]]]) -> dict[int, int]:
    """Table row → page line, best pairs first, each line used once.

    Only lines with numbers are candidates. A long label wraps, with its numbers on the second
    line, so a line is also scored together with the line above it.
    """
    pairs: list[tuple[float, int, int]] = []
    for r, row in enumerate(table.rows):
        for n, (text, numbers) in enumerate(split):
            if not numbers:
                continue
            score = line_score(row.label, text)
            if n > 0:
                score = max(score, line_score(row.label, f"{split[n - 1][0]} {text}"))
            if score >= LABEL_MATCH:
                pairs.append((score, r, n))
    matched: dict[int, int] = {}
    taken: set[int] = set()
    # Best score first; on ties (a label printed twice) earlier rows take earlier lines.
    for _score, r, n in sorted(pairs, key=lambda p: (-p[0], p[1], p[2])):
        if r not in matched and n not in taken:
            matched[r] = n
            taken.add(n)
    return matched


def locate(table: StatementTable, page: PageContent) -> TableLayout | None:
    """Find the table's rows and value columns on the page, or ``None`` if it cannot."""
    if not page.words or not table.columns:
        return None
    lines = _lines(page)
    split = [_split(line) for line in lines]

    matched = _match_rows(table, split)

    columns = _header_columns(table, lines)
    if columns is None:
        rights = [w.x1 for n in matched.values() for w in split[n][1]]
        columns = _cluster_columns(rights, len(table.columns))
    if columns is None:
        return None

    rows: dict[int, dict[int, str]] = {}
    for r, n in matched.items():
        cells: dict[int, str] = {}
        for word in split[n][1]:
            distance, column = min((abs(word.x1 - x), c) for c, x in enumerate(columns))
            if distance <= COLUMN_TOLERANCE and column not in cells:
                cells[column] = word.text
        rows[r] = cells
    return TableLayout(tuple(columns), rows)
