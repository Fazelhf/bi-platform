"""
The production workbook: everything the production dashboard shows, as an
.xlsx the CEO can hand on — a summary page with charts first, then one sheet
per table of the input form, every day and shift of the period.

Figures are read the way the dashboard reads them: at تولید's own grain (a
month recorded day by day is its days), costs from the month (services.costs).
"""
from collections import defaultdict

from openpyxl import Workbook
from openpyxl.chart import LineChart, Reference
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from apps.core.periods import unit_ids
from apps.production.models import (
    PRINT_SQM_PER_METRE,
    DimMachine,
    FactPrintColor,
    FactProduction,
    FactProductionRevenue,
    Shift,
)
from apps.production.services.costs import costs_for

from apps.core.xlsx import (  # noqa: F401 — the house style, shared with sales
    ACCENT, DAY, DEC, FONT, INK, MUTED, NIGHT, NUM, PCT, _f,
    axes as _axes, bar as _bar, cards as _cards, pie as _pie, section as _section,
    finish, kpi_sheet, sheet as _sheet, table as _table, title as _title,
)

SHIFT_FA = dict(Shift.choices)
COLOR_FA = {1: "تک‌رنگ", 2: "دورنگ", 3: "سه‌رنگ", 4: "چهاررنگ"}


# --------------------------------------------------------------------------
# The figures
# --------------------------------------------------------------------------
def _gather(period):
    units = unit_ids(period, "production")
    facts = list(
        FactProduction.objects.filter(period_id__in=units)
        .select_related("machine", "period")
        .order_by("period__start_date", "period__id", "machine__sort_order", "shift")
    )
    cutting = [f for f in facts if f.machine.kind == DimMachine.Kind.CUTTING]
    printing = [f for f in facts if f.machine.kind == DimMachine.Kind.PRINT]
    colors = list(FactPrintColor.objects.filter(period_id__in=units).select_related("period")
                  .order_by("period__start_date", "period__id", "color_count", "shift"))
    rolls = list(FactProductionRevenue.objects.filter(period_id__in=units)
                 .select_related("product", "period").order_by("product__sort_order"))
    costs = list(costs_for(period).select_related("category", "period")
                 .order_by("category__sort_order"))
    return cutting, printing, colors, rolls, costs


def _shift_totals(cutting, colors, rolls):
    t = {s: defaultdict(float) for s in Shift.values}
    for f in cutting:
        d = t[f.shift]
        d["index"] += _f(f.output_units)
        d["journal"] += _f(f.actual_journal)
        d["pos"] += _f(f.actual_pos)
        d["receipt"] += _f(f.actual_receipt)
        d["weighted"] += _f(f.weighted_equivalent)
        d["waste_kg"] += _f(f.waste_kg)
        d["active_shifts"] += _f(f.active_shifts)
        d["downtime"] += _f(f.total_downtime_hours)
        d["repairs"] += _f(f.repair_count)
    for c in colors:
        t[c.shift]["print_m"] += _f(c.length_m)
    for r in rolls:
        t[r.shift]["revenue"] += _f(r.amount_rial)
    for d in t.values():
        d["actual"] = d["journal"] + d["pos"] + d["receipt"]
        d["print_sqm"] = d["print_m"] * float(PRINT_SQM_PER_METRE)
        d["waste_pct"] = d["waste_kg"] / d["weighted"] * 100 if d["weighted"] else 0
    return t


# --------------------------------------------------------------------------
# Sheets
# --------------------------------------------------------------------------
def _summary_sheet(wb, period, cutting, colors, rolls, costs):
    ws = _sheet(wb, "خلاصه", first=True)
    for col in range(1, 15):
        ws.column_dimensions[get_column_letter(col)].width = 13
    row = _title(ws, f"گزارش تولید — {period.label}",
                 "خلاصه‌ی ماه، شیفت روز در برابر شب، و نمودارها", 14)

    t = _shift_totals(cutting, colors, rolls)
    day, night = t[Shift.DAY], t[Shift.NIGHT]
    both = {k: day[k] + night[k] for k in set(day) | set(night)}
    weighted = both["weighted"]
    total_cost = sum(_f(c.amount_rial) for c in costs)
    revenue = both["revenue"]
    row = _cards(ws, row, [
        ("تولید (شاخص)", both["index"], NUM, INK),
        ("تولید واقعی", both["actual"], NUM, INK),
        ("معادل وزنی", weighted, NUM, INK),
        ("ضایعات", both["waste_kg"] / weighted * 100 if weighted else 0, PCT, INK),
        ("خواب دستگاه (ساعت)", both["downtime"], DEC, INK),
    ])
    row = _cards(ws, row, [
        ("درآمد اجرت (ریال)", revenue, NUM, ACCENT),
        ("هزینه‌ی ماه (ریال)", total_cost if total_cost else "ثبت نشده", NUM, INK),
        ("کارکرد خالص (ریال)", revenue - total_cost if total_cost else "هزینه ثبت نشده",
         NUM, ACCENT if revenue >= total_cost else "DC2626"),
        ("هزینه هر رول (ریال)", total_cost / both["index"] if total_cost and both["index"] else "—",
         NUM, INK),
        ("متراژ چاپ (م²)", both["print_sqm"], NUM, INK),
    ])

    # Day against night
    row = _section(ws, row, "شیفت روز در برابر شیفت شب", 14)
    lines = [
        ("تولید (شاخص)", "index", NUM), ("ژورنال", "journal", NUM), ("پوز", "pos", NUM),
        ("رسید", "receipt", NUM), ("معادل وزنی", "weighted", NUM),
        ("ضایعات (کیلو)", "waste_kg", NUM), ("شیفت فعال", "active_shifts", DEC),
        ("خواب دستگاه (ساعت)", "downtime", DEC), ("متراژ چاپ (م²)", "print_sqm", NUM),
        ("درآمد اجرت (ریال)", "revenue", NUM),
    ]
    first, last, row = _table(
        ws, row, ["شاخص", "شیفت روز", "شیفت شب", "جمع", "سهم شب (٪)"],
        [[label, day[k], night[k], day[k] + night[k],
          night[k] / (day[k] + night[k]) * 100 if day[k] + night[k] else 0]
         for label, k, _ in lines],
        formats={1: NUM, 2: NUM, 3: NUM, 4: PCT}, widths=False,
    )
    for i, (_, _, fmt) in enumerate(lines):
        for c in (2, 3, 4):
            ws.cell(row=first + i, column=c).number_format = fmt
    shift_first = first

    # Per line, for the charts
    per_line: dict[str, dict] = {}
    for f in cutting:
        d = per_line.setdefault(f.machine.name_fa, defaultdict(float))
        d[f.shift] += _f(f.actual_journal) + _f(f.actual_pos) + _f(f.actual_receipt)
        d["journal"] += _f(f.actual_journal)
        d["pos"] += _f(f.actual_pos)
        d["receipt"] += _f(f.actual_receipt)
        d["downtime"] += _f(f.total_downtime_hours)
    row = _section(ws, row, "هر خط برش", 14)
    lf, ll, row = _table(
        ws, row, ["خط", "روز", "شب", "ژورنال", "پوز", "رسید", "خواب (ساعت)"],
        [[name, d[Shift.DAY], d[Shift.NIGHT], d["journal"], d["pos"], d["receipt"], d["downtime"]]
         for name, d in per_line.items()],
        formats={i: NUM for i in range(1, 7)}, widths=False,
    )

    # Charts, under the tables
    anchor = row + 1
    if per_line:
        ws.add_chart(_bar("تولید واقعی هر خط — روز و شب", ws, 1, [2, 3], lf, ll,
                          colors=[DAY, NIGHT]), f"A{anchor}")
        ws.add_chart(_bar("ترکیب تولید واقعی هر خط", ws, 1, [4, 5, 6], lf, ll, stacked=True,
                          colors=["3B82F6", "F59E0B", "10B981"]), f"H{anchor}")
        anchor += 18
        ws.add_chart(_bar("خواب دستگاه هر خط (ساعت)", ws, 1, [7], lf, ll, colors=["EF4444"]),
                     f"A{anchor}")
    # Real output by kind: ژورنال / پوز / رسید rows of the shift table.
    if both["actual"]:
        pie = _pie("سهم ژورنال، پوز و رسید", ws, 1, 4, shift_first + 1, shift_first + 3)
        ws.add_chart(pie, f"H{anchor}")
    return ws


def _lines_sheet(wb, period, cutting):
    ws = _sheet(wb, "خطوط برش")
    row = _title(ws, f"خطوط برش — {period.label}", "جمع هر خط در هر شیفت، برای کل دوره", 14)
    agg: dict[tuple, dict] = {}
    for f in cutting:
        d = agg.setdefault((f.machine.sort_order, f.machine.name_fa, f.shift), defaultdict(float))
        d["active"] += _f(f.active_shifts)
        d["index"] += _f(f.output_units)
        d["journal"] += _f(f.actual_journal)
        d["pos"] += _f(f.actual_pos)
        d["receipt"] += _f(f.actual_receipt)
        d["weighted"] += _f(f.weighted_equivalent)
        d["waste_kg"] += _f(f.waste_kg)
        d["repairs"] += _f(f.repair_count)
        d["breakdown"] += _f(f.downtime_breakdown_hours)
        d["size"] += _f(f.downtime_sizechange_hours)
        d["nowork"] += _f(f.downtime_nowork_hours)
    keys = ["active", "index", "journal", "pos", "receipt", "weighted", "waste_kg", "repairs",
            "breakdown", "size", "nowork"]
    rows = []
    for (_, name, shift), d in sorted(agg.items()):
        rows.append([name, SHIFT_FA[shift], *(d[k] for k in keys),
                     d["waste_kg"] / d["weighted"] * 100 if d["weighted"] else 0])
    total = ["جمع", "", *(sum(r[2 + i] for r in rows) for i in range(len(keys)))]
    tw, tk = total[7], total[8]
    total.append(tk / tw * 100 if tw else 0)
    _table(ws, row,
           ["خط", "شیفت", "شیفت فعال", "تولید (شاخص)", "واقعی: ژورنال", "واقعی: پوز",
            "واقعی: رسید", "معادل وزنی", "ضایعات (کیلو)", "تعمیری", "خواب: خرابی (ساعت)",
            "خواب: تغییر سایز (ساعت)", "خواب: ظرفیت خالی (ساعت)", "ضایعات (٪)"],
           rows, formats={**{i: NUM for i in range(2, 13)}, 2: DEC, 10: DEC, 11: DEC, 12: DEC, 13: PCT},
           total=total)
    return ws


def _daily_sheet(wb, period, cutting, printing):
    """Every row of the input form: each day, each line, each shift, with its notes."""
    ws = _sheet(wb, "جزئیات روزانه")
    row = _title(ws, f"جزئیات روزانه — {period.label}", "هر روز، هر خط و هر شیفت، همان‌طور که وارد شده", 16)

    # Trend first: actual output per day, day vs night — and its chart.
    trend: dict[int, dict] = {}
    for f in cutting:
        d = trend.setdefault(f.period_id, {"label": f.period.label, Shift.DAY: 0.0, Shift.NIGHT: 0.0})
        d[f.shift] += _f(f.actual_journal) + _f(f.actual_pos) + _f(f.actual_receipt)
    trend_rows = [[d["label"], d[Shift.DAY], d[Shift.NIGHT], d[Shift.DAY] + d[Shift.NIGHT]]
                  for d in trend.values()]
    row = _section(ws, row, "روند تولید واقعی", 16)
    tf, tl, row = _table(ws, row, ["روز", "شیفت روز", "شیفت شب", "جمع"], trend_rows,
                         formats={1: NUM, 2: NUM, 3: NUM})
    if len(trend_rows) > 1:
        ch = LineChart()
        ch.title = "تولید واقعی هر روز"
        ch.width, ch.height = 24, 8
        ch.add_data(Reference(ws, min_col=2, max_col=4, min_row=tf - 1, max_row=tl), titles_from_data=True)
        ch.set_categories(Reference(ws, min_col=1, min_row=tf, max_row=tl))
        for s, color in zip(ch.series, [DAY, NIGHT, INK]):
            s.graphicalProperties.line.solidFill = color
            s.graphicalProperties.line.width = 22000
            s.smooth = True
        _axes(ch)
        ws.add_chart(ch, f"F{tf - 1}")
        row = max(row, tf + 17)

    row = _section(ws, row, "همه‌ی ردیف‌ها", 16)
    status_fa = {"draft": "پیش‌نویس", "submitted": "منتظر تأیید", "approved": "تأییدشده",
                 "rejected": "برگشتی"}
    rows = [[
        f.period.label, f.machine.name_fa, SHIFT_FA[f.shift], _f(f.active_shifts),
        _f(f.output_units), _f(f.actual_journal), _f(f.actual_pos), _f(f.actual_receipt),
        _f(f.weighted_equivalent), _f(f.waste_kg), _f(f.repair_count),
        _f(f.downtime_breakdown_hours), _f(f.downtime_sizechange_hours), _f(f.downtime_nowork_hours),
        status_fa.get(f.status, f.status), f.description.strip(),
    ] for f in cutting + printing]
    _table(ws, row,
           ["دوره", "خط", "شیفت", "شیفت فعال", "تولید (شاخص)", "ژورنال", "پوز", "رسید",
            "معادل وزنی", "ضایعات (کیلو)", "تعمیری", "خواب: خرابی", "خواب: تغییر سایز",
            "خواب: ظرفیت خالی", "وضعیت", "توضیحات"],
           rows, formats={i: NUM for i in range(3, 14)})
    ws.column_dimensions["P"].width = 48
    return ws


def _print_sheet(wb, period, printing, colors):
    ws = _sheet(wb, "چاپ")
    row = _title(ws, f"چاپ — {period.label}", "متراژ به تفکیک رنگ، طرح‌ها و توضیحات", 8)
    by = defaultdict(lambda: defaultdict(float))
    for c in colors:
        by[c.color_count][c.shift] += _f(c.length_m)
    sqm = float(PRINT_SQM_PER_METRE)
    rows = [[COLOR_FA.get(n, f"{n} رنگ"), by[n][Shift.DAY], by[n][Shift.NIGHT],
             by[n][Shift.DAY] + by[n][Shift.NIGHT], (by[n][Shift.DAY] + by[n][Shift.NIGHT]) * sqm]
            for n in sorted(by)]
    total = ["جمع", *(sum(r[i] for r in rows) for i in range(1, 5))]
    row = _section(ws, row, "متراژ به تفکیک رنگ (متر)", 8)
    first, last, row = _table(ws, row, ["رنگ", "شیفت روز (متر)", "شیفت شب (متر)", "جمع (متر)",
                                        "جمع (م²)"], rows, formats={i: NUM for i in range(1, 5)},
                              total=total)
    if any(r[3] for r in rows):
        ws.add_chart(_pie("سهم هر رنگ از متراژ چاپ", ws, 1, 4, first, last), f"G{first - 1}")
        row = max(row, first + 17)

    row = _section(ws, row, "طرح‌ها و توضیحات", 8)
    notes = [[f.period.label, SHIFT_FA[f.shift], _f(f.active_shifts), f.print_design.strip(),
              f.description.strip()]
             for f in printing if f.print_design.strip() or f.description.strip()]
    _table(ws, row, ["دوره", "شیفت", "شیفت فعال", "طرح چاپ", "توضیحات"],
           notes or [["—", "", None, "طرح یا توضیحی ثبت نشده", ""]], formats={2: DEC})
    ws.column_dimensions["E"].width = 48
    return ws


def _cost_sheet(wb, period, costs):
    ws = _sheet(wb, "هزینه‌ها")
    row = _title(ws, f"هزینه‌های تولید — {period.label}", "هزینه‌های ماه به تفکیک دسته", 6)
    by: dict[str, dict] = {}
    for c in costs:
        d = by.setdefault(c.category.name_fa, {"amount": 0.0, "direct": c.category.is_direct, "notes": []})
        d["amount"] += _f(c.amount_rial)
        if c.description.strip() and c.description.strip() not in d["notes"]:
            d["notes"].append(c.description.strip())
    total = sum(d["amount"] for d in by.values())
    rows = [[name, d["amount"], d["amount"] / total * 100 if total else 0,
             "مستقیم" if d["direct"] else "غیرمستقیم", "؛ ".join(d["notes"])]
            for name, d in by.items()]
    if not total:
        ws.cell(row=row, column=1, value="برای این دوره هنوز هزینه‌ای ثبت نشده است.").font = Font(
            name=FONT, bold=True, color="DC2626")
        row += 2
    first, last, row = _table(ws, row, ["دسته هزینه", "مبلغ (ریال)", "سهم (٪)", "نوع", "شرح"], rows,
                              formats={1: NUM, 2: PCT}, total=["جمع کل", total, 100 if total else 0, "", ""])
    ws.column_dimensions["E"].width = 44
    if total:
        ws.add_chart(_pie("ترکیب هزینه‌ها", ws, 1, 2, first, last, width=14), f"G{first - 1}")
    return ws


def _revenue_sheet(wb, period, rolls, costs):
    ws = _sheet(wb, "درآمد اجرت")
    row = _title(ws, f"درآمد اجرت — {period.label}",
                 "تعداد هر محصول (خودکار از تولید واقعی و چاپ) × نرخ اجرت", 8)
    by: dict[str, dict] = {}
    for r in rolls:
        d = by.setdefault(r.product.name_fa, defaultdict(float))
        d[r.shift] += _f(r.quantity)
        d["amount"] += _f(r.amount_rial)
        d["rate"] = _f(r.product.piece_rate_rial)
        d["unit"] = "م²" if r.product.unit == "sqm" else "رول"
    rows = [[name, d["unit"], d[Shift.DAY], d[Shift.NIGHT], d[Shift.DAY] + d[Shift.NIGHT],
             d["rate"], d["amount"]] for name, d in by.items()]
    revenue = sum(r[6] for r in rows)
    first, last, row = _table(ws, row, ["محصول", "واحد", "شیفت روز", "شیفت شب", "جمع", "نرخ اجرت (ریال)",
                                        "درآمد اجرت (ریال)"], rows,
                              formats={2: NUM, 3: NUM, 4: NUM, 5: NUM, 6: NUM},
                              total=["جمع", "", None, None, None, None, revenue])
    if revenue:
        ws.add_chart(_bar("درآمد اجرت هر محصول (ریال)", ws, 1, [7], first, last, colors=[ACCENT],
                          width=15), f"I{first - 1}")

    # Piece-rate against cost: the factory's own P&L.
    cost = sum(_f(c.amount_rial) for c in costs)
    row = max(row, first + 17)
    row = _section(ws, row, "سود و زیان تولید", 8)
    _table(ws, row, ["", "مبلغ (ریال)"], [
        ["درآمد اجرت", revenue],
        ["هزینه‌های ماه", cost if cost else "ثبت نشده"],
    ], formats={1: NUM}, total=["کارکرد خالص", revenue - cost if cost else "هزینه ثبت نشده"])
    return ws


def _notes_sheet(wb, period, cutting, printing, costs):
    ws = _sheet(wb, "توضیحات")
    row = _title(ws, f"توضیحات — {period.label}", "هر چه در فرم ورود نوشته شده", 5)
    rows = [[f.period.label, f.machine.name_fa, SHIFT_FA[f.shift], f.description.strip()]
            for f in cutting if f.description.strip()]
    rows += [[f.period.label, f"{f.machine.name_fa} (طرح: {f.print_design.strip() or '—'})",
              SHIFT_FA[f.shift], f.description.strip()]
             for f in printing if f.description.strip() or f.print_design.strip()]
    rows += [[c.period.label, f"هزینه: {c.category.name_fa}", "ماه", c.description.strip()]
             for c in costs if c.description.strip()]
    _table(ws, row, ["دوره", "مورد", "شیفت", "توضیح"], rows or [["—", "", "", "توضیحی ثبت نشده"]])
    ws.column_dimensions["D"].width = 70
    return ws


def production_workbook(period):
    cutting, printing, colors, rolls, costs = _gather(period)
    wb = Workbook()
    _summary_sheet(wb, period, cutting, colors, rolls, costs)
    kpi_sheet(wb, period, "production", "", "شاخص‌های تولید", DEC)
    _lines_sheet(wb, period, cutting)
    _daily_sheet(wb, period, cutting, printing)
    _print_sheet(wb, period, printing, colors)
    _cost_sheet(wb, period, costs)
    _revenue_sheet(wb, period, rolls, costs)
    _notes_sheet(wb, period, cutting, printing, costs)
    finish(wb, "خلاصه")
    return wb, "تولید"
