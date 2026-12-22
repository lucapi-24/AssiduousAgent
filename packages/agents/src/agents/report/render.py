"""Draw a ``Deck`` as a PowerPoint file (16:9), with native, editable charts and tables.

Only layout and style live here; every word and number comes from the deck. Colours and fonts
are in ``Theme`` so the look can change without touching the content.
"""

from dataclasses import dataclass
from io import BytesIO
from typing import Any

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION, XL_TICK_LABEL_POSITION
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.slide import Slide as PptxSlide
from pptx.util import Emu, Inches, Pt

from agents.report.spec import Chart, ChartKind, Deck, Layout, Slide, Table, Tile, Tone

WIDTH, HEIGHT = Inches(13.333), Inches(7.5)
MARGIN = Inches(0.5)
CONTENT_WIDTH = WIDTH - 2 * MARGIN
GAP = Inches(0.25)


@dataclass(frozen=True, slots=True)
class Theme:
    """Assiduous brand colours (assiduous.tech): navy ink, slate blue, teal-green and red.

    The brand typeface is Manrope, but a deck must look the same on any machine, so the
    text uses Calibri, which every PowerPoint has.
    """

    font: str = "Calibri"
    ink: str = "121926"  # navy
    muted: str = "4B5565"
    primary: str = "154E76"  # slate blue
    accent: str = "1D6497"
    good: str = "0E7049"
    bad: str = "B42335"  # brand red, darkened for text
    panel: str = "F6F8FA"
    shade: str = "EEF2F6"  # forecast columns
    white: str = "FFFFFF"
    series: tuple[str, ...] = (
        "154E76",  # base
        "128A5C",  # upside
        "EA3546",  # downside
    )


DEFAULT_THEME = Theme()


def render(deck: Deck, theme: Theme = DEFAULT_THEME) -> bytes:
    """The deck as the bytes of a .pptx file."""
    prs = Presentation()
    prs.slide_width, prs.slide_height = WIDTH, HEIGHT
    prs.core_properties.title = deck.title
    prs.core_properties.subject = deck.subtitle
    prs.core_properties.author = deck.company
    blank = prs.slide_layouts[6]
    for number, spec in enumerate(deck.slides, start=1):
        _Painter(prs.slides.add_slide(blank), theme).slide(deck, spec, number)
    out = BytesIO()
    prs.save(out)
    return out.getvalue()


WIDE_TABLE = 4  # columns beyond which the label column gets a fixed width


class _Painter:
    def __init__(self, slide: PptxSlide, theme: Theme) -> None:
        self.s = slide
        self.t = theme

    # --- text helpers --------------------------------------------------------------------

    def text(
        self,
        left: int,
        top: int,
        width: int,
        height: int,
        text: str,
        *,
        size: float,
        bold: bool = False,
        color: str | None = None,
        align: PP_ALIGN = PP_ALIGN.LEFT,
        anchor: MSO_ANCHOR = MSO_ANCHOR.TOP,
    ) -> None:
        box = self.s.shapes.add_textbox(left, top, width, height)
        frame = box.text_frame
        frame.word_wrap = True
        frame.vertical_anchor = anchor
        frame.margin_left = frame.margin_right = 0
        frame.margin_top = frame.margin_bottom = 0
        para = frame.paragraphs[0]
        para.alignment = align
        run = para.add_run()
        run.text = text
        self._font(run.font, size, bold=bold, color=color or self.t.ink)

    def _font(self, font: Any, size: float, *, bold: bool = False, color: str) -> None:
        font.name = self.t.font
        font.size = Pt(size)
        font.bold = bold
        font.color.rgb = RGBColor.from_string(color)

    # --- slide ---------------------------------------------------------------------------

    def slide(self, deck: Deck, spec: Slide, number: int) -> None:
        t = self.t
        bar = self.s.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, WIDTH, Inches(0.12))
        bar.fill.solid()
        bar.fill.fore_color.rgb = RGBColor.from_string(t.primary)
        bar.line.fill.background()
        _flat(bar)
        self.text(
            MARGIN,
            Inches(0.35),
            CONTENT_WIDTH,
            Inches(0.6),
            spec.title,
            size=26,
            bold=True,
            color=t.primary,
        )
        self.text(
            MARGIN, Inches(0.98), CONTENT_WIDTH, Inches(0.5), spec.takeaway, size=15, color=t.accent
        )
        footer = (
            f"{deck.company} · {deck.subtitle.split(' · ')[1] if ' · ' in deck.subtitle else ''}"
        )
        self.text(
            MARGIN,
            HEIGHT - Inches(0.4),
            Inches(6),
            Inches(0.25),
            footer.strip(" ·"),
            size=9,
            color=t.muted,
        )
        self.text(
            WIDTH - MARGIN - Inches(1),
            HEIGHT - Inches(0.4),
            Inches(1),
            Inches(0.25),
            f"{number} / {len(deck.slides)}",
            size=9,
            color=t.muted,
            align=PP_ALIGN.RIGHT,
        )
        if spec.footnote:
            self.text(
                MARGIN,
                HEIGHT - Inches(0.9),
                CONTENT_WIDTH,
                Inches(0.45),
                spec.footnote,
                size=9,
                color=t.muted,
            )
        self.body(spec)

    def body(self, spec: Slide) -> None:
        top = Inches(1.6)
        bottom = HEIGHT - Inches(0.85)
        if spec.tiles:
            self.tiles(spec.tiles, top)
            top += Inches(1.45) + GAP
        if spec.footnote:
            bottom -= Inches(0.2)  # a footnote may take two lines
        side = Inches(4.4)  # bullets column when it shares the row
        # Without points, the table or chart takes the full width.
        width = CONTENT_WIDTH - side - GAP if spec.bullets else CONTENT_WIDTH
        if spec.table and spec.chart and spec.layout is Layout.SIDE_BY_SIDE:
            table_width = int(CONTENT_WIDTH * 0.52)
            self.table(spec.table, MARGIN, top, table_width)
            left = MARGIN + table_width + GAP
            self.chart(spec.chart, left, top, CONTENT_WIDTH - table_width - GAP, bottom - top)
        elif spec.table and spec.chart:
            height = self.table(spec.table, MARGIN, top, CONTENT_WIDTH)
            top += height + GAP
            self.chart(spec.chart, MARGIN, top, width, bottom - top)
            self.bullets(spec, MARGIN + CONTENT_WIDTH - side, top, side, bottom - top)
        elif spec.table:
            self.table(spec.table, MARGIN, top, width, size=10.5 if spec.bullets else 12.5)
            self.bullets(spec, MARGIN + CONTENT_WIDTH - side, top, side, bottom - top)
        elif spec.chart:
            self.chart(spec.chart, MARGIN, top, width, bottom - top)
            self.bullets(spec, MARGIN + CONTENT_WIDTH - side, top, side, bottom - top)
        else:
            self.bullets(spec, MARGIN, top, CONTENT_WIDTH, bottom - top, size=15)

    # --- parts ---------------------------------------------------------------------------

    def tiles(self, tiles: list[Tile], top: int) -> None:
        t = self.t
        width = int((CONTENT_WIDTH - GAP * (len(tiles) - 1)) / len(tiles))
        tone = {Tone.NEUTRAL: t.ink, Tone.GOOD: t.good, Tone.BAD: t.bad}
        for i, tile in enumerate(tiles):
            left = MARGIN + i * (width + GAP)
            box = self.s.shapes.add_shape(MSO_SHAPE.RECTANGLE, left, top, width, Inches(1.45))
            box.fill.solid()
            box.fill.fore_color.rgb = RGBColor.from_string(t.panel)
            box.line.fill.background()
            _flat(box)
            pad = Inches(0.18)
            inner = width - 2 * pad
            self.text(
                left + pad,
                top + Inches(0.14),
                inner,
                Inches(0.3),
                tile.label,
                size=11,
                color=t.muted,
            )
            self.text(
                left + pad,
                top + Inches(0.42),
                inner,
                Inches(0.5),
                tile.value,
                size=24,
                bold=True,
                color=tone[tile.tone],
            )
            self.text(
                left + pad,
                top + Inches(0.98),
                inner,
                Inches(0.4),
                tile.note,
                size=10,
                color=t.muted,
            )

    def table(self, spec: Table, left: int, top: int, width: int, *, size: float = 10.5) -> int:
        t = self.t
        row_height = Inches(0.27 * size / 10.5)
        rows, cols = len(spec.rows) + 1, len(spec.columns)
        height = row_height * rows
        shape = self.s.shapes.add_table(rows, cols, left, top, width, height)
        table = shape.table
        # Plain style: no banding from the default theme.
        tbl_pr = shape._element.graphic.graphicData.tbl.tblPr
        tbl_pr.set("bandRow", "0")
        tbl_pr.set("firstRow", "0")
        if spec.column_weights and len(spec.column_weights) == cols:
            total = sum(spec.column_weights)
            widths = [int(width * w / total) for w in spec.column_weights]
        else:
            label = Inches(2.3) if cols > WIDE_TABLE else int(width * 0.3)
            widths = [label, *[int((width - label) / (cols - 1))] * (cols - 1)]
        for c, column_width in enumerate(widths):
            table.columns[c].width = column_width
        forecast = spec.first_forecast_column

        def fill(cell: Any, color: str | None) -> None:
            if color is None:
                cell.fill.background()
            else:
                cell.fill.solid()
                cell.fill.fore_color.rgb = RGBColor.from_string(color)

        for r in range(rows):
            table.rows[r].height = row_height
            for c in range(cols):
                cell = table.cell(r, c)
                cell.margin_left = cell.margin_right = Inches(0.06)
                cell.margin_top = cell.margin_bottom = Inches(0.02)
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                if r == 0:
                    text, bold, color = spec.columns[c], True, t.white
                    fill(cell, t.primary)
                else:
                    row = spec.rows[r - 1]
                    text = row.label if c == 0 else row.cells[c - 1]
                    bold, color = row.bold, t.ink
                    shaded = forecast is not None and c >= forecast
                    fill(cell, t.shade if shaded else None)
                para = cell.text_frame.paragraphs[0]
                numeric = (
                    spec.right_aligned
                    if spec.right_aligned is not None
                    else spec.column_weights is None
                )
                para.alignment = PP_ALIGN.RIGHT if c and numeric else PP_ALIGN.LEFT
                run = para.add_run()
                run.text = text
                self._font(run.font, size, bold=bold, color=color)
        if spec.unit_note:
            self.text(
                left,
                top + height + Inches(0.04),
                width,
                Inches(0.22),
                spec.unit_note,
                size=8.5,
                color=t.muted,
            )
            return int(height + Inches(0.26))
        return int(height)

    def chart(self, spec: Chart, left: int, top: int, width: int, height: int) -> None:
        t = self.t
        data = CategoryChartData(number_format=spec.number_format)
        data.categories = spec.categories
        for series in spec.series:
            data.add_series(series.name, series.values)
        kind = (
            XL_CHART_TYPE.COLUMN_CLUSTERED
            if spec.kind is ChartKind.COLUMNS
            else XL_CHART_TYPE.LINE_MARKERS
        )
        note = Inches(0.25) if spec.unit_note else 0
        frame = self.s.shapes.add_chart(kind, left, top, width, height - note, data)
        chart = frame.chart
        chart.has_title = True
        chart.chart_title.text_frame.text = spec.title
        self._font(
            chart.chart_title.text_frame.paragraphs[0].runs[0].font, 12, bold=True, color=t.ink
        )
        chart.has_legend = True
        chart.legend.position = XL_LEGEND_POSITION.BOTTOM
        chart.legend.include_in_layout = False
        chart.legend.font.size = Pt(11)
        chart.font.name = t.font
        chart.font.size = Pt(11)
        chart.font.color.rgb = RGBColor.from_string(t.muted)
        value_axis = chart.value_axis
        value_axis.has_major_gridlines = True
        value_axis.major_gridlines.format.line.color.rgb = RGBColor.from_string(t.panel)
        value_axis.tick_labels.number_format = spec.number_format
        value_axis.tick_labels.number_format_is_linked = False
        value_axis.format.line.fill.background()
        category_axis = chart.category_axis
        category_axis.format.line.color.rgb = RGBColor.from_string(t.muted)
        # Labels at the bottom even when values are negative.
        category_axis.tick_label_position = XL_TICK_LABEL_POSITION.LOW
        for i, series in enumerate(chart.plots[0].series):
            color = t.series[i % len(t.series)]
            if spec.kind is ChartKind.COLUMNS:
                series.format.fill.solid()
                series.format.fill.fore_color.rgb = RGBColor.from_string(color)
            else:
                series.format.line.color.rgb = RGBColor.from_string(color)
                series.format.line.width = Pt(2.25)
                series.smooth = False
                series.marker.format.fill.solid()
                series.marker.format.fill.fore_color.rgb = RGBColor.from_string(color)
                series.marker.format.line.color.rgb = RGBColor.from_string(color)
        if spec.kind is ChartKind.COLUMNS:
            chart.plots[0].gap_width = 60
            chart.plots[0].overlap = -10
        if spec.unit_note:
            self.text(
                left,
                top + height - note + Inches(0.03),
                width,
                Inches(0.22),
                spec.unit_note,
                size=8.5,
                color=t.muted,
            )

    def bullets(
        self, spec: Slide, left: int, top: int, width: int, height: int, *, size: float = 12
    ) -> None:
        if not spec.bullets:
            return
        t = self.t
        box = self.s.shapes.add_textbox(left, top, width, height)
        frame = box.text_frame
        frame.word_wrap = True
        frame.margin_left = frame.margin_right = 0
        first = True
        if spec.bullets_title:
            para = frame.paragraphs[0]
            run = para.add_run()
            run.text = spec.bullets_title
            self._font(run.font, size, bold=True, color=t.primary)
            para.space_after = Pt(6)
            first = False
        for text in spec.bullets:
            para = frame.paragraphs[0] if first else frame.add_paragraph()
            first = False
            _bullet(para, Emu(Inches(0.2)))
            para.space_after = Pt(8)
            run = para.add_run()
            run.text = text
            self._font(run.font, size, color=t.ink)


def _flat(shape: Any) -> None:
    """No outline or shadow from the template's shape style."""
    shape.line.fill.background()
    shape.shadow.inherit = False
    style = shape._element.find(qn("p:style"))
    if style is not None:
        shape._element.remove(style)


def _bullet(paragraph: Any, indent: int) -> None:
    """A round bullet with a hanging indent (python-pptx has no API for it)."""
    p_pr = paragraph._p.get_or_add_pPr()
    p_pr.set("marL", str(indent))
    p_pr.set("indent", str(-indent))
    for tag in ("a:buNone", "a:buChar", "a:buAutoNum"):
        for old in p_pr.findall(qn(tag)):
            p_pr.remove(old)
    char = p_pr.makeelement(qn("a:buChar"), {"char": "•"})
    p_pr.append(char)
