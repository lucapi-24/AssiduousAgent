"""Find financial amounts in page text so every extracted number can be checked against its page.

Reports print the same amount in many ways: ``1,234``, ``(1,234)`` for negatives, ``1.2m``,
``€837k``, ``837,412``. We normalise both sides to a ``Decimal`` in units and compare with a
tolerance that depends on how many digits the page shows.
"""

import re
from decimal import Decimal, InvalidOperation
from enum import StrEnum


class Scale(StrEnum):
    UNITS = "units"
    THOUSANDS = "thousands"
    MILLIONS = "millions"
    BILLIONS = "billions"


SCALE_FACTOR = {
    Scale.UNITS: Decimal(1),
    Scale.THOUSANDS: Decimal(1_000),
    Scale.MILLIONS: Decimal(1_000_000),
    Scale.BILLIONS: Decimal(1_000_000_000),
}
_SUFFIX = {"k": Scale.THOUSANDS, "m": Scale.MILLIONS, "bn": Scale.BILLIONS, "b": Scale.BILLIONS}

# A number token: optional bracket/minus, digits with thousands separators, optional decimals,
# optional k/m/bn suffix. OCR sometimes inserts a space after the thousands comma.
_NUMBER = re.compile(
    r"(?P<neg>\(|-|\u2013)?\s?[€£$]?\s?"
    r"(?P<num>\d{1,3}(?:,\s?\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"\s?(?P<suffix>bn|k|m|b)?(?![a-z])",
    re.IGNORECASE,
)


def parse_amount(raw: str) -> Decimal:
    """Parse a single amount string such as ``(1,234)``, ``€837k`` or ``20.7m`` into units."""
    match = _NUMBER.search(raw.strip())
    if not match:
        msg = f"No amount in {raw!r}"
        raise ValueError(msg)
    return _to_decimal(match)


def _to_decimal(match: re.Match[str]) -> Decimal:
    try:
        value = Decimal(re.sub(r"[,\s]", "", match["num"]))
    except InvalidOperation as exc:  # pragma: no cover - regex guarantees digits
        raise ValueError(match["num"]) from exc
    suffix = (match["suffix"] or "").lower()
    if suffix:
        value *= SCALE_FACTOR[_SUFFIX[suffix]]
    return -value if match["neg"] else value


def amounts_in(text: str) -> list[tuple[Decimal, Decimal, bool]]:
    """Amounts on a page as ``(value, rounding_step, has_suffix)``, value and step in printed units.

    A suffixed amount (``20.7m``) is already converted to units; its step is ``0.1m``.
    """
    found = []
    for match in _NUMBER.finditer(text):
        decimals = len(match["num"].split(".")[1]) if "." in match["num"] else 0
        step = Decimal(1).scaleb(-decimals)
        suffix = (match["suffix"] or "").lower()
        if suffix:
            step *= SCALE_FACTOR[_SUFFIX[suffix]]
        found.append((_to_decimal(match), step, bool(suffix)))
    return found


def _digits_present(value: Decimal, text: str, scale: Scale) -> bool:
    """OCR fallback: compare digit sequences, ignoring separators OCR tends to garble."""
    printed = abs(value) / SCALE_FACTOR[scale]
    if printed != printed.to_integral_value() or printed < 1000:  # noqa: PLR2004
        return False  # too short to match safely by digits alone
    digits = str(int(printed))
    head, rest = len(digits) % 3 or 3, digits[len(digits) % 3 or 3 :]
    groups = [digits[:head]] + [rest[i : i + 3] for i in range(0, len(rest), 3)]
    pattern = r"(?<!\d)(?<!\d[,.])" + r"[,.\s]?".join(groups) + r"(?![\d])(?![,.]\d)"
    return re.search(pattern, text) is not None


def find_amount(value: Decimal, text: str, scale: Scale, *, lenient: bool = False) -> bool:
    """True if ``value`` (in units) appears on the page, printed in ``scale`` or with a suffix.

    Sign is ignored because statements show costs both as negatives and as positives under a
    "costs" heading; the sign is checked later by the statement-level checks. ``lenient`` adds a
    digit-sequence match for OCR text, where separators are often misread.
    """
    if lenient and _digits_present(value, text, scale):
        return True
    target = abs(value)
    factor = SCALE_FACTOR[scale]
    for amount, step, has_suffix in amounts_in(text):
        candidates = [(abs(amount), step)]
        if not has_suffix:
            candidates.append((abs(amount) * factor, step * factor))
        for candidate, tolerance in candidates:
            if abs(candidate - target) <= tolerance / 2:
                return True
    return False
