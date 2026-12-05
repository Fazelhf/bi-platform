"""
The house style for every .xlsx the platform hands out: a dark title band,
headline cards, zebra tables with a total row, and native Excel charts that
open with their axes, legends and colours already right.

Shared by the production and sales workbooks so the two read as one set.
"""
from openpyxl.chart import BarChart, LineChart, PieChart, Reference
from openpyxl.chart.label import DataLabelList
from openpyxl.chart.marker import DataPoint
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

FONT = "Tahoma"  # renders Persian on every Excel without an extra font
INK = "1C1C1E"
ACCENT = "0E9F6E"
DAY = "F59E0B"
NIGHT = "6366F1"
MUTED = "8E8E93"
ZEBRA = "F7F7F5"

HEADER_FILL = PatternFill("solid", fgColor=INK)
TITLE_FILL = PatternFill("solid", fgColor=INK)
CARD_FILL = PatternFill("solid", fgColor="F2F2EF")
ZEBRA_FILL = PatternFill("solid", fgColor=ZEBRA)
TOTAL_FILL = PatternFill("solid", fgColor="E8F5EF")
THIN = Side(style="thin", color="E2E1DC")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

NUM = "#,##0"
DEC = "#,##0.0"
PCT = '0.0"٪"'
PALETTE = ["3B82F6", "F59E0B", "10B981", "8B5CF6", "EF4444", "06B6D4", "84CC16", "EC4899"]


def _f(v) -> float:
    return float(v or 0)


# --------------------------------------------------------------------------
# Styling helpers
# --------------------------------------------------------------------------
def sheet(wb, title, first=False):
    ws = wb.active if first else wb.create_sheet()
    ws.title = title
    ws.sheet_view.rightToLeft = True
    ws.sheet_view.showGridLines = False
    return ws


def title(ws, text, sub, width):
    """A dark title band across the top of a sheet."""
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=width)
    c = ws.cell(row=1, column=1, value=text)
    c.font = Font(name=FONT, bold=True, size=15, color="FFFFFF")
    c.fill = TITLE_FILL
    c.alignment = Alignment(horizontal="right", vertical="center", indent=1)
    ws.row_dimensions[1].height = 34
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=width)
    s = ws.cell(row=2, column=1, value=sub)
    s.font = Font(name=FONT, size=10, color=MUTED)
    s.alignment = Alignment(horizontal="right", indent=1)
    return 4


def section(ws, row, text, width):
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=width)
    c = ws.cell(row=row, column=1, value=text)
    c.font = Font(name=FONT, bold=True, size=12, color=INK)
    c.border = Border(bottom=Side(style="medium", color=ACCENT))
    return row + 1


def table(ws, row, headers, rows, formats=None, total=None, widths=True):
    """
    Header + zebra rows (+ an optional bold total row). Returns
    (first_data_row, last_data_row, next_free_row).
    """
    formats = formats or {}
    for c, h in enumerate(headers, 1):
        cell = ws.cell(row=row, column=c, value=h)
        cell.fill = HEADER_FILL
        cell.font = Font(name=FONT, bold=True, color="FFFFFF", size=10)
        cell.border = BORDER
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[row].height = 30
    first = row + 1
    body = list(rows) + ([total] if total else [])
    for i, values in enumerate(body):
        r = first + i
        is_total = total is not None and i == len(body) - 1
        for c, v in enumerate(values, 1):
            cell = ws.cell(row=r, column=c, value=v)
            cell.border = BORDER
            cell.font = Font(name=FONT, size=10, bold=is_total)
            if is_total:
                cell.fill = TOTAL_FILL
            elif i % 2:
                cell.fill = ZEBRA_FILL
            if c - 1 in formats and isinstance(v, (int, float)):
                cell.number_format = formats[c - 1]
                cell.alignment = Alignment(horizontal="center")
            else:
                cell.alignment = Alignment(horizontal="right", vertical="top", wrap_text=True)
    last = first + len(rows) - 1
    if widths:
        for c, h in enumerate(headers, 1):
            longest = max([len(str(h))] + [len(str(v[c - 1])) for v in body if v[c - 1] is not None])
            col = get_column_letter(c)
            ws.column_dimensions[col].width = max(ws.column_dimensions[col].width or 0,
                                                  min(48, max(11, longest + 3)))
    return first, last, first + len(body) + 1


def cards(ws, row, cards):
    """Headline figures as a row of cards: label above, big number below."""
    col = 1
    for label, value, fmt, color in cards:
        ws.merge_cells(start_row=row, start_column=col, end_row=row, end_column=col + 1)
        ws.merge_cells(start_row=row + 1, start_column=col, end_row=row + 1, end_column=col + 1)
        top = ws.cell(row=row, column=col, value=label)
        top.font = Font(name=FONT, size=9, color=MUTED)
        top.alignment = Alignment(horizontal="center", vertical="bottom")
        big = ws.cell(row=row + 1, column=col, value=value)
        big.font = Font(name=FONT, size=16, bold=True, color=color)
        big.alignment = Alignment(horizontal="center", vertical="center")
        if isinstance(value, (int, float)):
            big.number_format = fmt
        for r in (row, row + 1):
            for c in (col, col + 1):
                ws.cell(row=r, column=c).fill = CARD_FILL
        col += 3
    ws.row_dimensions[row].height = 20
    ws.row_dimensions[row + 1].height = 34
    return row + 3


def bar(title, ws, cats, data_cols, first, last, *, stacked=False, colors=None,
         y_title=None, horizontal=False, width=17, height=8.5):
    ch = BarChart()
    ch.type = "bar" if horizontal else "col"
    ch.title = title
    ch.style = 10
    ch.width, ch.height = width, height
    if stacked:
        ch.grouping, ch.overlap = "stacked", 100
    for col in data_cols:
        ch.add_data(Reference(ws, min_col=col, min_row=first - 1, max_row=last), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=cats, min_row=first, max_row=last))
    for s, color in zip(ch.series, colors or []):
        s.graphicalProperties.solidFill = color
        s.graphicalProperties.line.solidFill = color
    if y_title:
        ch.y_axis.title = y_title
    axes(ch)
    return ch


def axes(ch):
    # openpyxl 3.1 writes its axes as deleted: Excel then draws no line names
    # and no numbers.
    ch.x_axis.delete = False
    ch.y_axis.delete = False
    ch.y_axis.number_format = "#,##0"
    ch.y_axis.majorGridlines = None
    # One series needs no legend; several get theirs below — at the top Excel
    # draws it over the title.
    if len(ch.series) == 1:
        ch.legend = None
    else:
        ch.legend.position = "b"
        ch.legend.overlay = False  # left unset, Excel lays it over the axis labels


def pie(title, ws, cats, col, first, last, width=12, height=8.5):
    ch = PieChart()
    ch.title = title
    ch.width, ch.height = width, height
    ch.add_data(Reference(ws, min_col=col, min_row=first - 1, max_row=last), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=cats, min_row=first, max_row=last))
    ch.dataLabels = DataLabelList()
    ch.dataLabels.showPercent = True
    for flag in ("showVal", "showCatName", "showSerName", "showLegendKey"):
        setattr(ch.dataLabels, flag, False)
    palette = PALETTE
    for i in range(last - first + 1):
        pt = DataPoint(idx=i)
        pt.graphicalProperties.solidFill = palette[i % len(palette)]
        ch.series[0].dPt.append(pt)
    ch.legend.position = "b"
    ch.legend.overlay = False
    # Slices run clockwise biggest first, so the slivers end just left of
    # twelve o'clock — under the title. Starting at six puts them low.
    ch.firstSliceAng = 180
    return ch


def line(title, ws, cats, data_cols, first, last, *, colors=None, width=24, height=8):
    """A smooth trend line per column, one point per row."""
    ch = LineChart()
    ch.title = title
    ch.width, ch.height = width, height
    for col in data_cols:
        ch.add_data(Reference(ws, min_col=col, min_row=first - 1, max_row=last), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=cats, min_row=first, max_row=last))
    for s, color in zip(ch.series, colors or PALETTE):
        s.graphicalProperties.line.solidFill = color
        s.graphicalProperties.line.width = 22000
        s.smooth = False
    axes(ch)
    return ch


def finish(wb, accent_title: str) -> None:
    """Tab colours and a print setup that fits each sheet to the page width."""
    for ws in wb.worksheets:
        ws.sheet_properties.tabColor = ACCENT if ws.title == accent_title else INK
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = 1
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.fitToHeight = 0


def kpi_sheet(wb, period, domain: str, channel: str, heading: str, fmt: str = NUM):
    """The section's KPIs — actual against target and ideal — with a chart of efficiency."""
    from apps.core.models import FactKPI, KPIScope

    ws = sheet(wb, "شاخص‌ها")
    row = title(ws, f"{heading} — {period.label}",
                "واقعی در برابر مطلوب و ایده‌آل (فقط داده‌ی تأییدشده)", 8)
    kpis = FactKPI.objects.filter(period=period, scope=KPIScope.COMPANY, kpi__domain=domain,
                                  channel=channel).select_related("kpi").order_by("kpi__code")
    rows = [[
        k.kpi.name_fa,
        _f(k.actual) if k.actual is not None else "ثبت نشده",
        _f(k.target) if k.target is not None else "—",
        _f(k.ideal) if k.ideal is not None else "—",
        _f(k.deviation) if k.deviation is not None else "—",
        _f(k.efficiency_pct) if k.efficiency_pct is not None else "—",
        k.kpi.unit,
    ] for k in kpis]
    _, _, row = table(ws, row, ["شاخص", "واقعی", "مطلوب", "ایده‌آل", "انحراف",
                                "درصد بهره‌وری", "واحد"],
                      rows or [["برای این دوره شاخصی محاسبه نشده", None, None, None, None, None, ""]],
                      formats={1: fmt, 2: fmt, 3: fmt, 4: fmt, 5: PCT})
    eff = [i for i, r in enumerate(rows) if isinstance(r[5], float)]
    if eff:
        # A chart of the KPIs that have an efficiency, from a helper block.
        hr = row + 1
        ws.cell(row=hr, column=1, value="شاخص").font = Font(name=FONT, bold=True)
        ws.cell(row=hr, column=2, value="درصد بهره‌وری").font = Font(name=FONT, bold=True)
        for j, i in enumerate(eff, 1):
            ws.cell(row=hr + j, column=1, value=rows[i][0])
            ws.cell(row=hr + j, column=2, value=rows[i][5]).number_format = PCT
        ch = bar("درصد بهره‌وری شاخص‌ها", ws, 1, [2], hr + 1, hr + len(eff),
                 colors=[ACCENT], horizontal=True, width=18, height=7)
        ws.add_chart(ch, f"D{hr}")
    return ws
