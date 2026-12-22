"""The board deck as data: what each slide shows, already computed and formatted.

The report stage stores this spec as its output; ``agents.report.render`` turns it into a
PowerPoint file on demand. Keeping the content separate from the drawing means a person
reviews (and can edit) the words before the file exists, the file is always rebuilt from the
approved content, and a change of visual style never touches the numbers.
"""

from datetime import date
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

MAX_SLIDES = 4  # the brief asks for fewer than 5 pages


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Tone(StrEnum):
    """How a figure reads for the business, so the renderer can colour it."""

    NEUTRAL = "neutral"
    GOOD = "good"
    BAD = "bad"


class Tile(_Frozen):
    """One headline figure."""

    label: str
    value: str
    note: str = ""
    tone: Tone = Tone.NEUTRAL


class Row(_Frozen):
    label: str
    cells: list[str]
    bold: bool = False


class Table(_Frozen):
    columns: list[str]  # first one heads the row labels
    rows: list[Row]
    first_forecast_column: int | None = None  # index into ``columns`` (shaded by the renderer)
    unit_note: str = ""  # e.g. "€k; FY2027 is the budget year"
    column_weights: list[float] | None = None  # relative widths; equal value columns if unset
    right_aligned: bool | None = None  # value columns; by default only without column_weights


class ChartKind(StrEnum):
    COLUMNS = "columns"
    LINES = "lines"


class Series(_Frozen):
    name: str
    values: list[float | None]


class Chart(_Frozen):
    kind: ChartKind
    title: str
    categories: list[str]
    series: list[Series]
    number_format: str = "#,##0"  # Excel number format of the value axis
    unit_note: str = ""


class Layout(StrEnum):
    STACKED = "stacked"  # table above the chart
    SIDE_BY_SIDE = "side_by_side"  # table on the left, chart on the right, full height


class Slide(_Frozen):
    title: str
    takeaway: str = Field(description="One sentence: what the board should read from the slide")
    tiles: list[Tile] = Field(default_factory=list)
    table: Table | None = None
    chart: Chart | None = None
    bullets: list[str] = Field(default_factory=list)
    bullets_title: str = ""
    footnote: str = ""
    layout: Layout = Layout.STACKED


class Deck(_Frozen):
    company: str
    title: str
    subtitle: str
    currency: str | None
    prepared_on: date
    slides: list[Slide] = Field(min_length=1, max_length=MAX_SLIDES)
