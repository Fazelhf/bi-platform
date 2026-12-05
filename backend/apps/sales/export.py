"""
The sales workbook: everything a channel's dashboard shows, as an .xlsx with
native charts — one file per channel (فروش همکار، بانکی، B2B) and period.

Who gets what:

* the CEO, the finance manager and the channel's own manager get the whole
  channel — every salesperson, teams, provinces, customer groups, KPIs;
* a کارشناس gets their own figures only (apps.sales.views.own_employee): the
  same sheets cut to one person, and none of the channel-wide ones.

Figures are read the way the dashboard reads them: approved rows only, rolled
up over the weeks or days the channel records at, targets from the month's
plan. The «جزئیات» sheet is the exception on purpose — it lists every row as
entered, with its status, so what is still waiting is visible too.
"""
from collections import defaultdict
from types import SimpleNamespace

from django.db.models import Sum
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font

from apps.core.models import PeriodKind
from apps.core.periods import channel_department, units_of
from apps.core.xlsx import (
    ACCENT, DEC, FONT, INK, MUTED, NUM, PCT, _f, bar, cards, finish, kpi_sheet, line, pie,
    section, sheet, table, title,
)
from apps.sales.models import (
    ApprovalStatus,
    DimEmployee,
    DimTeam,
    FactSalesByCustomerGroup,
    FactSalesMonthly,
    SalesChannel,
)

CHANNEL_LABEL = {
    SalesChannel.TEAM: "فروش همکار",
    SalesChannel.ORGANIZATIONAL: "فروش بانکی",
    SalesChannel.B2B: "فروش B2B",
}
STATUS_FA = {
    ApprovalStatus.DRAFT: "پیش‌نویس",
    ApprovalStatus.SUBMITTED: "منتظر تأیید",
    ApprovalStatus.APPROVED: "تأییدشده",
    ApprovalStatus.REJECTED: "ردشده",
    ApprovalStatus.NEEDS_REVISION: "نیاز به اصلاح",
}
TARGET = "CBD5E1"   # the plan, drawn quieter than what was sold
RED = "DC2626"
BLUE = "3B82F6"
AMBER = "F59E0B"
VIOLET = "8B5CF6"


def _pct(num, den):
    return num / den * 100 if den else None


def _or_dash(v):
    return "—" if v is None else v


def _unit_label(unit) -> str:
    from apps.core.jalali import from_gregorian

    if unit.kind == PeriodKind.DAY and unit.start_date:
        y, m, d = from_gregorian(unit.start_date)
        return f"{d}/{m}"
    if unit.kind == PeriodKind.WEEK:
        return f"هفته {unit.seq}"
    return unit.label


# --------------------------------------------------------------------------
# The figures
# --------------------------------------------------------------------------
def _people(period, channel, own):
    """One approved, rolled-up row per salesperson, with the month's plan as target."""
    from apps.sales.views import _rolled_up_facts, month_plans

    facts = _rolled_up_facts(period, channel)
    plans, province_plans = month_plans(period, channel)
    # Someone with a plan and nothing approved yet is 0% of target, not absent.
    seen = {f.employee.id for f in facts}
    missing = [e for e, t in plans.items() if t and e not in seen]
    if missing:
        zero = {
            f.name: 0 for f in FactSalesMonthly._meta.concrete_fields
            if f.get_internal_type() in {"DecimalField", "PositiveIntegerField", "IntegerField"}
        }
        for emp in DimEmployee.objects.filter(id__in=missing).select_related("team"):
            facts.append(SimpleNamespace(employee=emp, **zero))
    for f in facts:
        f.target_rial = _f(plans.get(f.employee.id, 0))
    if own is not None:
        facts = [f for f in facts if f.employee.id == own.id]
    # Biggest sellers first — the order a manager reads a league table in.
    facts.sort(key=lambda f: (-_f(f.revenue_rial), -_f(f.target_rial), f.employee.full_name_fa))
    return facts, province_plans


def _derived(f, channel_revenue):
    rev = _f(f.revenue_rial)
    return {
        "share": _pct(rev, channel_revenue),
        "achievement": _pct(rev, _f(f.target_rial)),
        "margin": _pct(_f(f.profit_rial), rev),
        "cost_to_sales": _pct(_f(f.cost_rial), rev),
        "call_conversion": _pct(_f(f.invoice_count), _f(f.calls)),
        "avg_invoice": rev / f.invoice_count if f.invoice_count else None,
        "cancel_rate": _pct(_f(f.proforma_cancelled_rial), _f(f.proforma_issued_rial)),
        "quote_to_sale": _pct(rev, _f(f.proforma_issued_rial)),
        "collection_rate": _pct(_f(f.collected_rial), rev),
        "price_per_ton": rev / _f(f.quantity_ton) if _f(f.quantity_ton) else None,
    }


def _entries(period, channel, own):
    """Every row entered for the period, any status, in entry order."""
    units = units_of(period, channel_department(channel))
    qs = (FactSalesMonthly.objects.filter(period__in=units, channel=channel)
          .select_related("employee", "employee__team", "period")
          .order_by("period__start_date", "period_id", "employee__id"))
    if own is not None:
        qs = qs.filter(employee=own)
    return units, list(qs)


# --------------------------------------------------------------------------
# Sheets
# --------------------------------------------------------------------------
def _summary_sheet(wb, period, channel, heading, people, units, entries, own):
    ws = sheet(wb, "خلاصه", first=True)
    for col in range(1, 16):
        ws.column_dimensions[chr(64 + col)].width = 13
    who = f" — {own.full_name_fa}" if own else ""
    row = title(ws, f"گزارش {heading}{who} — {period.label}",
                "فقط ارقام تأییدشده؛ تارگت از برنامه‌ی ماه", 15)

    tot = defaultdict(float)
    for f in people:
        for k in ("revenue_rial", "target_rial", "profit_rial", "cost_rial", "invoice_count",
                  "active_customers", "new_customers", "calls", "inquiries_rial",
                  "proforma_issued_rial", "proforma_cancelled_rial", "quantity_ton",
                  "collected_rial", "receivables_rial", "won_invoices_rial"):
            tot[k] += _f(getattr(f, k, 0))
    rev, tgt = tot["revenue_rial"], tot["target_rial"]
    ach = _pct(rev, tgt)
    margin = _pct(tot["profit_rial"], rev)
    row = cards(ws, row, [
        ("فروش (ریال)", rev, NUM, INK),
        ("تارگت ماه (ریال)", tgt if tgt else "تعیین نشده", NUM, MUTED),
        ("تحقق تارگت", _or_dash(ach), PCT, ACCENT if (ach or 0) >= 100 else (AMBER if (ach or 0) >= 70 else RED)),
        ("سود فروش (ریال)", tot["profit_rial"], NUM, ACCENT if tot["profit_rial"] >= 0 else RED),
        ("حاشیه سود", _or_dash(margin), PCT, INK),
    ])
    if channel == SalesChannel.B2B:
        second = [
            ("مقدار (تن)", tot["quantity_ton"], DEC, INK),
            ("قیمت هر تن (ریال)", rev / tot["quantity_ton"] if tot["quantity_ton"] else "—", NUM, INK),
            ("وصول‌شده (ریال)", tot["collected_rial"], NUM, ACCENT),
            ("مانده مطالبات (ریال)", tot["receivables_rial"], NUM, RED if tot["receivables_rial"] else INK),
            ("نرخ وصول", _or_dash(_pct(tot["collected_rial"], rev)), PCT, INK),
        ]
    elif channel == SalesChannel.ORGANIZATIONAL:
        second = [
            ("تعداد فاکتور", tot["invoice_count"], NUM, INK),
            ("مشتری جدید", tot["new_customers"], NUM, INK),
            ("استعلام ثبت‌شده (ریال)", tot["inquiries_rial"], NUM, INK),
            ("پیش‌فاکتور صادره (ریال)", tot["proforma_issued_rial"], NUM, INK),
            ("وصول نقدی (ریال)", tot["collected_rial"], NUM, ACCENT),
        ]
    else:
        second = [
            ("تعداد فاکتور", tot["invoice_count"], NUM, INK),
            ("مشتری فعال", tot["active_customers"], NUM, INK),
            ("مشتری جدید", tot["new_customers"], NUM, INK),
            ("پیش‌فاکتور صادره (ریال)", tot["proforma_issued_rial"], NUM, INK),
            ("تبدیل تماس به فاکتور", _or_dash(_pct(tot["invoice_count"], tot["calls"])), PCT, INK),
        ]
    row = cards(ws, row, second)

    waiting = [e for e in entries if e.status != ApprovalStatus.APPROVED]
    if waiting:
        c = ws.cell(row=row, column=1, value=(
            f"{len(waiting)} ردیف هنوز تأیید نشده و در ارقام بالا نیست "
            f"(به مبلغ {sum(_f(e.revenue_rial) for e in waiting):,.0f} ریال) — "
            "در برگه‌ی «جزئیات» با وضعیتش آمده است."))
        c.font = Font(name=FONT, size=10, bold=True, color=AMBER)
        row += 2

    # Salespeople against their plan
    label = "شرکت" if channel == SalesChannel.B2B else "فروشنده"
    row = section(ws, row, f"فروش هر {label} در برابر تارگت", 15)
    pf, pl, row = table(
        ws, row, [label, "فروش (ریال)", "تارگت (ریال)", "تحقق (٪)", "سهم از فروش (٪)"],
        [[f.employee.full_name_fa, _f(f.revenue_rial), _f(f.target_rial),
          _or_dash(_pct(_f(f.revenue_rial), _f(f.target_rial))), _or_dash(_pct(_f(f.revenue_rial), rev))]
         for f in people] or [["فروشی ثبت نشده", 0.0, 0.0, "—", "—"]],
        formats={1: NUM, 2: NUM, 3: PCT, 4: PCT},
        total=["جمع", rev, tgt, _or_dash(ach), 100.0 if rev else "—"] if people else None,
        widths=False,
    )
    ws.column_dimensions["A"].width = 24

    # The trend over the weeks or days of the period
    trend = defaultdict(lambda: defaultdict(float))
    for e in entries:
        if e.status == ApprovalStatus.APPROVED:
            d = trend[e.period_id]
            d["revenue"] += _f(e.revenue_rial)
            d["invoices"] += _f(e.invoice_count)
            d["new"] += _f(e.new_customers)
            d["profit"] += _f(e.profit_rial)
    trend_rows = [[_unit_label(u), trend[u.id]["revenue"], trend[u.id]["profit"],
                   trend[u.id]["invoices"], trend[u.id]["new"]] for u in units]
    tf = tl = None
    if len(units) > 1:
        row = section(ws, row, "روند در طول دوره", 15)
        tf, tl, row = table(ws, row, ["دوره", "فروش (ریال)", "سود (ریال)", "فاکتور", "مشتری جدید"],
                            trend_rows, formats={1: NUM, 2: NUM, 3: NUM, 4: NUM},
                            total=["جمع", *(sum(r[i] for r in trend_rows) for i in range(1, 5))],
                            widths=False)

    # Charts
    anchor = row + 1
    if people and (rev or tgt):
        n = len(people)
        ws.add_chart(bar(f"فروش و تارگت هر {label}" if tgt else f"فروش هر {label}", ws, 1,
                         [2, 3] if tgt else [2], pf, pl, colors=[ACCENT, TARGET],
                         width=max(17, min(30, n * 2.2))), f"A{anchor}")
        # Rows run biggest first, so the sellers are the first `sold` rows;
        # a 0% slice is only a label crowding the title.
        sold = sum(1 for f in people if _f(f.revenue_rial) > 0)
        if sold > 1:
            ws.add_chart(pie(f"سهم هر {label} از فروش", ws, 1, 2, pf, pf + sold - 1, width=13),
                         f"J{anchor}")
        anchor += 18
    if tf is not None and any(r[1] for r in trend_rows):
        with_profit = any(r[2] for r in trend_rows)
        ws.add_chart(line("روند فروش و سود" if with_profit else "روند فروش", ws, 1,
                          [2, 3] if with_profit else [2], tf, tl, colors=[ACCENT, VIOLET]),
                     f"A{anchor}")
        anchor += 17
        counts = bar("فاکتور و مشتری جدید در هر دوره", ws, 1, [4, 5], tf, tl,
                     colors=[BLUE, AMBER], width=24)
        # Whole steps: a count axis left to Excel reads «2, 2, 3, 3».
        peak = max(max(r[3], r[4]) for r in trend_rows)
        counts.y_axis.majorUnit = max(1, -(-peak // 5))
        ws.add_chart(counts, f"A{anchor}")
    return ws


def _people_sheet(wb, period, channel, people):
    """The league table, every measure the channel records, with the ratios beside them."""
    is_b2b = channel == SalesChannel.B2B
    label = "شرکت" if is_b2b else "فروشنده"
    ws = sheet(wb, "شرکت‌ها" if is_b2b else "فروشندگان")
    rev_total = sum(_f(f.revenue_rial) for f in people)

    if is_b2b:
        cols = [
            ("مقدار (تن)", lambda f, d: _f(f.quantity_ton), DEC),
            ("قیمت هر تن", lambda f, d: d["price_per_ton"], NUM),
            ("تعداد قرارداد", lambda f, d: _f(f.invoice_count), NUM),
            ("شرکت فعال", lambda f, d: _f(f.active_customers), NUM),
            ("شرکت جدید", lambda f, d: _f(f.new_customers), NUM),
            ("وصول‌شده", lambda f, d: _f(f.collected_rial), NUM),
            ("مانده مطالبات", lambda f, d: _f(f.receivables_rial), NUM),
            ("نرخ وصول (٪)", lambda f, d: d["collection_rate"], PCT),
            ("فاکتور برنده‌شده", lambda f, d: _f(f.won_invoices_rial), NUM),
        ]
    else:
        cols = [
            ("تعداد فاکتور", lambda f, d: _f(f.invoice_count), NUM),
            ("میانگین فاکتور", lambda f, d: d["avg_invoice"], NUM),
            ("مشتری فعال", lambda f, d: _f(f.active_customers), NUM),
            ("مشتری جدید", lambda f, d: _f(f.new_customers), NUM),
            ("تعداد تماس", lambda f, d: _f(f.calls), NUM),
            ("تبدیل تماس (٪)", lambda f, d: d["call_conversion"], PCT),
        ]
    head = [
        (label, None, None),
        ("تیم", None, None),
        ("فروش (ریال)", lambda f, d: _f(f.revenue_rial), NUM),
        ("تارگت (ریال)", lambda f, d: _f(f.target_rial), NUM),
        ("تحقق (٪)", lambda f, d: d["achievement"], PCT),
        ("سهم (٪)", lambda f, d: d["share"], PCT),
        ("سود (ریال)", lambda f, d: _f(f.profit_rial), NUM),
        ("حاشیه سود (٪)", lambda f, d: d["margin"], PCT),
        ("هزینه (ریال)", lambda f, d: _f(f.cost_rial), NUM),
        ("هزینه به فروش (٪)", lambda f, d: d["cost_to_sales"], PCT),
    ] + cols
    row = title(ws, f"{CHANNEL_LABEL[channel]} — هر {label} — {period.label}",
                "همه‌ی شاخص‌های ثبت‌شده و نسبت‌های محاسبه‌شده", len(head))

    rows = []
    for f in people:
        d = _derived(f, rev_total)
        rows.append([f.employee.full_name_fa, f.employee.team.name_fa if f.employee.team else "—",
                     *(_or_dash(fn(f, d)) for _, fn, _ in head[2:])])
    # A total row of sums; the ratios are recomputed from the sums, not added up.
    agg = SimpleNamespace(**{k: sum(_f(getattr(f, k, 0)) for f in people) for k in (
        "revenue_rial", "target_rial", "profit_rial", "cost_rial", "invoice_count",
        "active_customers", "new_customers", "calls", "quantity_ton", "collected_rial",
        "receivables_rial", "won_invoices_rial", "proforma_issued_rial",
        "proforma_cancelled_rial", "inquiries_rial")})
    total = ["جمع", "", *(_or_dash(fn(agg, _derived(agg, rev_total))) for _, fn, _ in head[2:])]
    formats = {i: fmt for i, (_, _, fmt) in enumerate(head) if fmt}
    first, last, row = table(ws, row, [h for h, _, _ in head],
                             rows or [["فروشی ثبت نشده", *[""] * (len(head) - 1)]],
                             formats=formats, total=total if rows else None)
    ws.column_dimensions["A"].width = 24
    if not rows:
        return ws

    # Charts from a numeric helper block (the table holds «—» where a ratio
    # has no denominator, which a chart would read as text).
    hr = row + 1
    helper = ["نام", "تحقق تارگت (٪)", "حاشیه سود (٪)"]
    extra = (["وصول‌شده", "مانده مطالبات"] if is_b2b else ["تعداد تماس", "تعداد فاکتور"])
    helper += extra
    for c, h in enumerate(helper, 1):
        ws.cell(row=hr, column=c, value=h).font = Font(name=FONT, bold=True, color=MUTED)
    for j, f in enumerate(people, 1):
        d = _derived(f, rev_total)
        vals = [f.employee.full_name_fa, d["achievement"] or 0, d["margin"] or 0]
        vals += ([_f(f.collected_rial), _f(f.receivables_rial)] if is_b2b
                 else [_f(f.calls), _f(f.invoice_count)])
        for c, v in enumerate(vals, 1):
            ws.cell(row=hr + j, column=c, value=v).font = Font(name=FONT, size=9, color=MUTED)
    hf, hl = hr + 1, hr + len(people)
    n = len(people)
    h = max(7, min(16, n * 0.8))
    # A chart of nothing is noise: each is drawn only when its figures exist.
    has = lambda attr: any(_f(getattr(f, attr, 0)) for f in people)  # noqa: E731
    top = []
    if has("target_rial"):
        top.append(bar("درصد تحقق تارگت", ws, 1, [2], hf, hl, colors=[ACCENT], horizontal=True,
                       width=16, height=h))
    if has("profit_rial"):
        top.append(bar("حاشیه سود (٪)", ws, 1, [3], hf, hl, colors=[VIOLET], horizontal=True,
                       width=16, height=h))
    for ch, col in zip(top, ("G", "P")):
        ws.add_chart(ch, f"{col}{hr}")
    anchor = hr + (max(n, int(h * 2)) + 3 if top else 0)
    if is_b2b and (has("collected_rial") or has("receivables_rial")):
        ws.add_chart(bar("وصول و مطالبات هر شرکت (ریال)", ws, 1, [4, 5], hf, hl, stacked=True,
                         colors=[ACCENT, RED], width=22), f"G{anchor}")
    elif not is_b2b and (has("calls") or has("invoice_count")):
        ws.add_chart(bar("تماس و فاکتور هر فروشنده", ws, 1, [4, 5], hf, hl,
                         colors=[TARGET, BLUE], width=22), f"G{anchor}")
    return ws


def _funnel_sheet(wb, period, channel, people):
    """Quote funnel (همکار and بانکی): inquiry → proforma → invoice, and what fell through."""
    ws = sheet(wb, "قیف فروش")
    org = channel == SalesChannel.ORGANIZATIONAL
    row = title(ws, f"قیف فروش — {CHANNEL_LABEL[channel]} — {period.label}",
                "از استعلام و پیش‌فاکتور تا فاکتور؛ و آنچه کنسل شد", 10)

    def sums(fs):
        return {k: sum(_f(getattr(f, k, 0)) for f in fs) for k in (
            "inquiries_rial", "proforma_issued_rial", "proforma_cancelled_rial", "revenue_rial",
            "collected_rial")}

    t = sums(people)
    steps = ([("استعلام ثبت‌شده", t["inquiries_rial"])] if org else []) + [
        ("پیش‌فاکتور صادره", t["proforma_issued_rial"]),
        ("پیش‌فاکتور کنسل‌شده", t["proforma_cancelled_rial"]),
        ("فروش (فاکتور)", t["revenue_rial"]),
    ] + ([("وصول نقدی", t["collected_rial"])] if org else [])
    top = steps[0][1]
    row = section(ws, row, "قیف کل بخش", 10)
    sf, sl, row = table(ws, row, ["مرحله", "مبلغ (ریال)", "نسبت به مرحله‌ی اول (٪)"],
                        [[s, v, _or_dash(_pct(v, top))] for s, v in steps],
                        formats={1: NUM, 2: PCT})
    if t["proforma_issued_rial"] or t["inquiries_rial"]:
        ws.add_chart(bar("قیف فروش (ریال)", ws, 1, [2], sf, sl, colors=[BLUE], horizontal=True,
                         width=16, height=7), f"F{sf - 1}")
        row = max(row, sf + 15)

    row = section(ws, row, "هر فروشنده", 10)
    head = (["فروشنده"] + (["استعلام"] if org else [])
            + ["پیش‌فاکتور صادره", "پیش‌فاکتور کنسل‌شده", "فروش", "نرخ کنسلی (٪)",
               "تبدیل پیش‌فاکتور به فروش (٪)"] + (["وصول نقدی"] if org else []))
    rows = []
    for f in people:
        d = _derived(f, 0)
        rows.append([f.employee.full_name_fa] + ([_f(f.inquiries_rial)] if org else [])
                    + [_f(f.proforma_issued_rial), _f(f.proforma_cancelled_rial), _f(f.revenue_rial),
                       _or_dash(d["cancel_rate"]), _or_dash(d["quote_to_sale"])]
                    + ([_f(f.collected_rial)] if org else []))
    off = 1 if org else 0
    formats = {i: NUM for i in range(1, len(head))}
    formats[4 + off] = PCT
    formats[5 + off] = PCT
    tt = _derived(SimpleNamespace(**{**{k: 0 for k in (
        "profit_rial", "cost_rial", "target_rial", "invoice_count", "calls", "quantity_ton")}, **t}), 0)
    total = (["جمع"] + ([t["inquiries_rial"]] if org else [])
             + [t["proforma_issued_rial"], t["proforma_cancelled_rial"], t["revenue_rial"],
                _or_dash(tt["cancel_rate"]), _or_dash(tt["quote_to_sale"])]
             + ([t["collected_rial"]] if org else []))
    pf, pl, row = table(ws, row, head, rows or [["—", *[""] * (len(head) - 1)]], formats=formats,
                        total=total if rows else None)
    ws.column_dimensions["A"].width = 24
    if rows and t["proforma_issued_rial"]:
        ws.add_chart(bar("پیش‌فاکتور، کنسلی و فروش هر فروشنده", ws, 1,
                         [2 + off, 3 + off, 4 + off], pf, pl, colors=[BLUE, RED, ACCENT],
                         width=max(18, min(30, len(rows) * 2.5))), f"A{row + 1}")
    return ws


def _trend_sheet(wb, period, channel, units, entries):
    """Each week or day of the period, every measure — approved rows only."""
    from apps.sales.views import metric_rows_for

    ws = sheet(wb, "روند")
    fields = [(f, lbl) for f, lbl in metric_rows_for(channel) if f != "target_rial"]
    row = title(ws, f"روند {CHANNEL_LABEL[channel]} — {period.label}",
                "هر دوره‌ی ورود (هفته یا روز)، جمع ارقام تأییدشده", len(fields) + 1)
    by = defaultdict(lambda: defaultdict(float))
    for e in entries:
        if e.status == ApprovalStatus.APPROVED:
            for f, _ in fields:
                by[e.period_id][f] += _f(getattr(e, f))
    rows = [[_unit_label(u), *(by[u.id][f] for f, _ in fields)] for u in units]
    first, last, row = table(
        ws, row, ["دوره", *(lbl for _, lbl in fields)], rows,
        formats={i: (DEC if f == "quantity_ton" else NUM) for i, (f, _) in enumerate(fields, 1)},
        total=["جمع", *(sum(r[i] for r in rows) for i in range(1, len(fields) + 1))],
    )
    if len(rows) > 1:
        idx = {f: i for i, (f, _) in enumerate(fields, 2)}
        ws.add_chart(line("فروش ریالی در هر دوره", ws, 1, [idx["revenue_rial"]], first, last,
                          colors=[ACCENT]), f"A{row + 1}")
        money = [idx[f] for f in ("proforma_issued_rial", "proforma_cancelled_rial",
                                  "collected_rial", "receivables_rial") if f in idx]
        if money:
            ws.add_chart(line("سایر ارقام ریالی در هر دوره", ws, 1, money, first, last),
                         f"A{row + 18}")
    return ws


def _teams_sheet(wb, period, people):
    agg: dict[int, dict] = {}
    for f in people:
        t = f.employee.team
        if t is None:
            continue
        a = agg.setdefault(t.id, defaultdict(float, name=t.name_fa))
        for k in ("revenue_rial", "target_rial", "profit_rial", "cost_rial", "invoice_count",
                  "new_customers", "calls"):
            a[k] += _f(getattr(f, k, 0))
        a["people"] += 1
    if not agg:
        return None
    ws = sheet(wb, "تیم‌ها")
    row = title(ws, f"تیم‌ها — {period.label}", "جمع فروشندگان هر تیم", 11)
    order = {t.id: i for i, t in enumerate(DimTeam.objects.order_by("id"))}
    total_rev = sum(a["revenue_rial"] for a in agg.values())
    rows = [[a["name"], a["people"], a["revenue_rial"], a["target_rial"],
             _or_dash(_pct(a["revenue_rial"], a["target_rial"])), _or_dash(_pct(a["revenue_rial"], total_rev)),
             a["profit_rial"], _or_dash(_pct(a["profit_rial"], a["revenue_rial"])),
             _or_dash(_pct(a["cost_rial"], a["revenue_rial"])), a["invoice_count"], a["new_customers"]]
            for tid, a in sorted(agg.items(), key=lambda kv: order.get(kv[0], 0))]
    first, last, row = table(
        ws, row, ["تیم", "نفرات", "فروش", "تارگت", "تحقق (٪)", "سهم (٪)", "سود", "حاشیه سود (٪)",
                  "هزینه به فروش (٪)", "فاکتور", "مشتری جدید"], rows,
        formats={1: NUM, 2: NUM, 3: NUM, 4: PCT, 5: PCT, 6: NUM, 7: PCT, 8: PCT, 9: NUM, 10: NUM},
    )
    ws.add_chart(bar("فروش و تارگت هر تیم", ws, 1, [3, 4], first, last, colors=[ACCENT, TARGET]),
                 f"A{row + 1}")
    if len(rows) > 1 and total_rev:
        ws.add_chart(pie("سهم هر تیم از فروش", ws, 1, 3, first, last), f"J{row + 1}")
    return ws


def _provinces_sheet(wb, period, channel, province_plans):
    from apps.sales.views import _province_rows

    provinces = _province_rows(period, channel, province_plans)
    ws = sheet(wb, "استان‌ها")
    row = title(ws, f"استان‌ها — {CHANNEL_LABEL[channel]} — {period.label}",
                "فروش تأییدشده‌ی هر استان در برابر تارگت استانی ماه", 6)
    total = sum(p["sales"] for p in provinces)
    total_target = sum(p["target"] for p in provinces)
    rows = [[p["name"], p["sales"], p["target"], _or_dash(_pct(p["sales"], p["target"])),
             _or_dash(_pct(p["sales"], total)), p["target"] - p["sales"] if p["target"] > p["sales"] else 0.0]
            for p in provinces]
    first, last, row = table(
        ws, row, ["استان", "فروش (ریال)", "تارگت (ریال)", "تحقق (٪)", "سهم از فروش (٪)",
                  "مانده تا تارگت (ریال)"],
        rows or [["فروش استانی ثبت نشده", 0.0, 0.0, "—", "—", 0.0]],
        formats={1: NUM, 2: NUM, 3: PCT, 4: PCT, 5: NUM},
        total=["جمع", total, total_target, _or_dash(_pct(total, total_target)),
               100.0 if total else "—", max(total_target - total, 0.0)] if rows else None,
    )
    if rows and (total or total_target):
        top = min(len(rows), 15)
        ws.add_chart(bar(f"فروش و تارگت {top} استان اول", ws, 1, [2, 3], first, first + top - 1,
                         colors=[ACCENT, TARGET], horizontal=True, width=18,
                         height=max(8, top * 0.7)), f"H{first - 1}")
        sold = min(sum(1 for p in provinces if p["sales"] > 0), 15)
        if sold > 1:
            ws.add_chart(pie("سهم استان‌ها از فروش", ws, 1, 2, first, first + sold - 1, width=14),
                         f"H{first + int(max(8, top * 0.7) * 2) + 2}")
    return ws


def _groups_sheet(wb, period, channel):
    from apps.sales.views import channel_units

    groups = list(
        FactSalesByCustomerGroup.objects.filter(
            period_id__in=channel_units(period, channel), channel=channel,
            status=ApprovalStatus.APPROVED,
        ).values("customer_group__name_fa", "customer_group__sort_order")
        .annotate(sales=Sum("sales_rial"), profit=Sum("profit_rial"), invoices=Sum("invoice_count"))
        .order_by("customer_group__sort_order")
    )
    if not groups:
        return None
    ws = sheet(wb, "گروه مشتری")
    row = title(ws, f"گروه‌های مشتری — {period.label}", "کدام بخش از بازار فروش را می‌برد", 6)
    total = sum(_f(g["sales"]) for g in groups)
    rows = [[g["customer_group__name_fa"], _f(g["sales"]), _or_dash(_pct(_f(g["sales"]), total)),
             _f(g["profit"]), _or_dash(_pct(_f(g["profit"]), _f(g["sales"]))), _f(g["invoices"])]
            for g in groups]
    profit = sum(r[3] for r in rows)
    first, last, row = table(
        ws, row, ["گروه مشتری", "فروش (ریال)", "سهم (٪)", "سود (ریال)", "حاشیه سود (٪)", "فاکتور"],
        rows, formats={1: NUM, 2: PCT, 3: NUM, 4: PCT, 5: NUM},
        total=["جمع", total, 100.0 if total else "—", profit, _or_dash(_pct(profit, total)),
               sum(r[5] for r in rows)],
    )
    if total:
        ws.add_chart(pie("سهم گروه‌ها از فروش", ws, 1, 2, first, last), f"H{first - 1}")
        ws.add_chart(bar("فروش و سود هر گروه", ws, 1, [2, 4], first, last, colors=[ACCENT, VIOLET]),
                     f"H{first + 17}")
    return ws


def _details_sheet(wb, period, channel, entries):
    """Every row as it was entered, any status — the one sheet that is not approved-only."""
    from apps.sales.views import metric_rows_for

    ws = sheet(wb, "جزئیات")
    fields = [(f, lbl) for f, lbl in metric_rows_for(channel) if f != "target_rial"]
    row = title(ws, f"جزئیات ورود — {period.label}",
                "هر ردیف همان‌طور که وارد شده، با وضعیت تأییدش", len(fields) + 4)
    rows = [[_unit_label(e.period), e.employee.full_name_fa,
             e.employee.team.name_fa if e.employee.team else "—",
             *(_f(getattr(e, f)) for f, _ in fields), STATUS_FA.get(e.status, e.status)]
            for e in entries]
    table(ws, row, ["دوره", "فروشنده", "تیم", *(lbl for _, lbl in fields), "وضعیت"],
          rows or [["—", "ردیفی ثبت نشده", "", *[None] * len(fields), ""]],
          formats={i: (DEC if f == "quantity_ton" else NUM) for i, (f, _) in enumerate(fields, 3)})
    ws.column_dimensions["B"].width = 24
    return ws


def _guide_sheet(wb, channel, own):
    ws = sheet(wb, "راهنما")
    row = title(ws, "راهنمای این گزارش", "هر عدد از کجا آمده و هر نسبت چطور حساب شده", 3)
    items = [
        ("دامنه", "ارقام شخص شما" if own else "کل بخش، همه‌ی فروشندگان"),
        ("کدام ارقام", "فقط ردیف‌های تأییدشده؛ پیش‌نویس و منتظر تأیید فقط در برگه‌ی «جزئیات»"),
        ("تارگت", "برنامه‌ی ماه از صفحه‌ی «تعیین تارگت»؛ هفته و روز تارگت ماهشان را دارند"),
        ("تحقق تارگت", "فروش ÷ تارگت × ۱۰۰"),
        ("سهم", "فروش هر نفر ÷ فروش کل بخش × ۱۰۰"),
        ("حاشیه سود", "سود فروش ÷ فروش × ۱۰۰"),
        ("هزینه به فروش", "هزینه فروش ÷ فروش × ۱۰۰"),
    ]
    if channel == SalesChannel.B2B:
        items += [("نرخ وصول", "وصول‌شده ÷ فروش × ۱۰۰"),
                  ("قیمت هر تن", "فروش ÷ مقدار (تن)"),
                  ("مانده مطالبات", "مانده‌ی آخرین دوره (موجودی است، جمع نمی‌شود)")]
    else:
        items += [("تبدیل تماس", "تعداد فاکتور ÷ تعداد تماس × ۱۰۰"),
                  ("میانگین فاکتور", "فروش ÷ تعداد فاکتور"),
                  ("نرخ کنسلی", "پیش‌فاکتور کنسل‌شده ÷ پیش‌فاکتور صادره × ۱۰۰"),
                  ("تبدیل پیش‌فاکتور", "فروش ÷ پیش‌فاکتور صادره × ۱۰۰")]
    items += [("مشتری فعال", "مانده‌ی آخرین دوره، نه جمع دوره‌ها"),
              ("«—»", "نسبتی که مخرجش صفر است (مثلاً تارگت تعیین نشده)")]
    table(ws, row, ["مورد", "توضیح"], [[a, b] for a, b in items])
    ws.column_dimensions["B"].width = 70
    return ws


def sales_workbook(period, channel: str, user=None):
    """(Workbook, file label) for one channel. `user` decides whole channel or own figures."""
    from apps.sales.views import own_employee

    own = own_employee(user) if user is not None else None
    heading = CHANNEL_LABEL.get(channel, channel)
    people, province_plans = _people(period, channel, own)
    units, entries = _entries(period, channel, own)

    wb = Workbook()
    _summary_sheet(wb, period, channel, heading, people, units, entries, own)
    _people_sheet(wb, period, channel, people)
    if channel != SalesChannel.B2B:
        _funnel_sheet(wb, period, channel, people)
    if len(units) > 1:
        _trend_sheet(wb, period, channel, units, entries)
    if own is None:
        # Channel-wide sheets: a کارشناس's file carries none of them.
        _teams_sheet(wb, period, people)
        _provinces_sheet(wb, period, channel, province_plans)
        _groups_sheet(wb, period, channel)
        kpi_sheet(wb, period, "sales", channel, f"شاخص‌های {heading}")
    _details_sheet(wb, period, channel, entries)
    _guide_sheet(wb, channel, own)
    finish(wb, "خلاصه")
    label = f"{heading} - {own.full_name_fa}" if own else heading
    return wb, label


# ==========================================================================
# The period report (گزارش دوره‌ای) — a span of months against the span before
# ==========================================================================
TONE_COLOR = {"bad": RED, "warn": AMBER, "good": ACCENT, "info": INK}
TONE_MARK = {"bad": "▼", "warn": "!", "good": "▲", "info": "•"}


def _n(v):
    """A report figure (exact string, number or None) as a float, or «—»."""
    if v is None:
        return "—"
    return float(v)


def _pr_summary(wb, r, heading):
    ws = sheet(wb, "خلاصه", first=True)
    # Wide enough for a trillion-rial figure in full; B–D carry the comparison.
    for col in range(1, 16):
        ws.column_dimensions[chr(64 + col)].width = 20 if col in (2, 3, 4) else 15
    rng = r["range"]
    who = f" — {r['employee']}" if r["employee"] else ""
    prev = r["previous_range"]
    sub = (f"{rng['from']['label']} تا {rng['to']['label']} ({rng['length']} ماه) · "
           + (f"مقایسه با {prev['from']['label']} تا {prev['to']['label']}" if prev["comparable"]
              else "بدون بازه‌ی قبلی هم‌طول") + " · فقط ارقام تأییدشده")
    row = title(ws, f"گزارش دوره‌ای {heading}{who}", sub, 15)
    t = r["totals"]
    ach = t["achievement_pct"]
    g = t["growth_pct"]
    row = cards(ws, row, [
        ("فروش (ریال)", _n(t["sales_rial"]), NUM, INK),
        ("رشد نسبت به قبل", _or_dash(g), PCT, MUTED if g is None else (ACCENT if g >= 0 else RED)),
        ("تارگت (ریال)", _n(t["target_rial"]) or "تعیین نشده", NUM, MUTED),
        ("تحقق تارگت", _or_dash(ach), PCT,
         MUTED if ach is None else (ACCENT if ach >= 100 else AMBER if ach >= 70 else RED)),
        ("سود فروش (ریال)", _n(t["profit_rial"]), NUM, ACCENT if float(t["profit_rial"]) >= 0 else RED),
    ])
    if r["channel"] == SalesChannel.B2B:
        second = [("مقدار (تن)", _n(t["quantity_ton"]), DEC, INK),
                  ("قیمت هر تن (ریال)", _or_dash(t["price_per_ton_rial"]), NUM, INK),
                  ("وصول‌شده (ریال)", _n(t["collected_rial"]), NUM, ACCENT),
                  ("مانده مطالبات (ریال)", _n(t["receivables_rial"]), NUM, INK),
                  ("نرخ وصول", _or_dash(t["collection_pct"]), PCT, INK)]
    else:
        second = [("حاشیه سود", _or_dash(t["margin_pct"]), PCT, INK),
                  ("تعداد فاکتور", t["invoice_count"], NUM, INK),
                  ("مشتری جدید", t["new_customers"], NUM, INK),
                  ("میانگین فاکتور (ریال)", _or_dash(t["avg_invoice_rial"]), NUM, INK),
                  ("تبدیل تماس به فاکتور", _or_dash(t["call_conversion_pct"]), PCT, INK)]
    row = cards(ws, row, second)

    # The written reading
    row = section(ws, row, "خلاصه‌ی تحلیلی", 15)
    for ins in r["insights"]:
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=15)
        c = ws.cell(row=row, column=1, value=f"{TONE_MARK[ins['tone']]}  {ins['text']}")
        c.font = Font(name=FONT, size=10, color=TONE_COLOR[ins["tone"]],
                      bold=ins["tone"] in ("bad", "good"))
        c.alignment = Alignment(horizontal="right", vertical="center", indent=1)
        ws.row_dimensions[row].height = 18
        row += 1
    row += 1

    # Every measure against the span before
    row = section(ws, row, "مقایسه با بازه‌ی قبل", 15)
    comp = r["comparison"]
    rows = []
    for c in comp:
        pct = c["kind"] == "pct"
        rows.append([c["label"], _or_dash(c["now"]) if pct else _n(c["now"]),
                     _or_dash(c["prev"]) if pct else _n(c["prev"]),
                     _or_dash(c["change"]) if pct else _n(c["change"]),
                     "واحد درصد" if pct else _or_dash(c["growth_pct"])])
    cf, cl, row = table(ws, row, ["شاخص", "این بازه", "بازه‌ی قبل", "تغییر", "رشد (٪)"], rows,
                        formats={1: NUM, 2: NUM, 3: NUM, 4: PCT}, widths=False)
    ws.column_dimensions["A"].width = 24
    for i, c in enumerate(comp):
        fmt = PCT if c["kind"] == "pct" else DEC if c["kind"] == "decimal" else NUM
        for col in (2, 3, 4):
            ws.cell(row=cf + i, column=col).number_format = fmt
        if c["growth_pct"] is not None or (c["kind"] == "pct" and c["change"] is not None):
            v = c["growth_pct"] if c["growth_pct"] is not None else c["change"]
            ws.cell(row=cf + i, column=5 if c["growth_pct"] is not None else 4).font = Font(
                name=FONT, size=10, bold=True, color=ACCENT if v >= 0 else RED)

    # Charts: the money measures, now against before
    if r["previous_range"]["comparable"]:
        money = [i for i, c in enumerate(comp) if c["kind"] == "money"
                 and c["key"] in ("sales_rial", "target_rial", "profit_rial", "collected_rial",
                                  "proforma_issued_rial")]
        hr = row + 1
        for col, h in enumerate(["شاخص", "این بازه", "بازه‌ی قبل"], 1):
            ws.cell(row=hr, column=col, value=h).font = Font(name=FONT, bold=True, color=MUTED)
        for j, i in enumerate(money, 1):
            for col, v in enumerate([rows[i][0], rows[i][1], rows[i][2]], 1):
                cell = ws.cell(row=hr + j, column=col, value=v)
                cell.font = Font(name=FONT, size=9, color=MUTED)
                cell.number_format = NUM
        ws.add_chart(bar("این بازه در برابر بازه‌ی قبل (ریال)", ws, 1, [2, 3], hr + 1, hr + len(money),
                         colors=[ACCENT, TARGET], width=20), f"F{hr}")
    return ws


def _pr_monthly(wb, r, heading):
    ws = sheet(wb, "روند ماهانه")
    is_b2b = r["channel"] == SalesChannel.B2B
    cols = [("فروش", "sales_rial", NUM), ("تارگت", "target_rial", NUM),
            ("تحقق (٪)", "achievement_pct", PCT), ("سود", "profit_rial", NUM),
            ("حاشیه (٪)", "margin_pct", PCT), ("هزینه", "cost_rial", NUM),
            ("فاکتور", "invoice_count", NUM), ("مشتری جدید", "new_customers", NUM)]
    if is_b2b:
        cols += [("تن", "quantity_ton", DEC), ("وصول‌شده", "collected_rial", NUM),
                 ("مانده مطالبات", "receivables_rial", NUM)]
    else:
        cols += [("تماس", "calls", NUM), ("پیش‌فاکتور صادره", "proforma_issued_rial", NUM),
                 ("پیش‌فاکتور کنسل‌شده", "proforma_cancelled_rial", NUM)]
        if r["channel"] == SalesChannel.ORGANIZATIONAL:
            cols += [("استعلام", "inquiries_rial", NUM), ("وصول نقدی", "collected_rial", NUM)]
    cols += [("فروش تجمعی", "cumulative_sales_rial", NUM),
             ("تارگت تجمعی", "cumulative_target_rial", NUM),
             ("تحقق تجمعی (٪)", "cumulative_achievement_pct", PCT)]
    row = title(ws, f"روند ماهانه — {heading}", "هر ماه بازه، همه‌ی شاخص‌ها و جمع تجمعی", len(cols) + 1)
    rows = [[m["label"], *(_n(m[k]) if not k.endswith("_pct") else _or_dash(m[k]) for _, k, _ in cols)]
            for m in r["monthly"]]
    first, last, row = table(ws, row, ["ماه", *(h for h, _, _ in cols)], rows,
                             formats={i: fmt for i, (_, _, fmt) in enumerate(cols, 1)})
    if len(rows) > 1:
        idx = {k: i for i, (_, k, _) in enumerate(cols, 2)}
        ws.add_chart(bar("فروش و تارگت هر ماه", ws, 1, [idx["sales_rial"], idx["target_rial"]],
                         first, last, colors=[ACCENT, TARGET], width=18), f"A{row + 1}")
        ws.add_chart(line("فروش و تارگت تجمعی", ws, 1,
                          [idx["cumulative_sales_rial"], idx["cumulative_target_rial"]], first, last,
                          colors=[ACCENT, MUTED], width=18), f"K{row + 1}")
        ws.add_chart(line("سود و هزینه هر ماه", ws, 1, [idx["profit_rial"], idx["cost_rial"]],
                          first, last, colors=[VIOLET, RED], width=18), f"A{row + 18}")
    return ws


def _pr_people(wb, r, heading):
    is_b2b = r["channel"] == SalesChannel.B2B
    label = "شرکت" if is_b2b else "فروشنده"
    ws = sheet(wb, "شرکت‌ها" if is_b2b else "فروشندگان")
    cols = [("تیم", "team", None), ("فروش", "sales_rial", NUM), ("تارگت", "target_rial", NUM),
            ("تحقق (٪)", "achievement_pct", PCT), ("سهم (٪)", "share_pct", PCT),
            ("بازه‌ی قبل", "prev_sales_rial", NUM), ("رشد (٪)", "growth_pct", PCT),
            ("سود", "profit_rial", NUM), ("حاشیه (٪)", "margin_pct", PCT),
            ("رشد سود (٪)", "profit_growth_pct", PCT), ("فاکتور", "invoice_count", NUM),
            ("میانگین فاکتور", "avg_invoice_rial", NUM), ("مشتری جدید", "new_customers", NUM),
            ("مشتری فعال", "active_customers", NUM)]
    if is_b2b:
        cols += [("تن", "quantity_ton", DEC), ("قیمت هر تن", "price_per_ton_rial", NUM),
                 ("وصول‌شده", "collected_rial", NUM), ("نرخ وصول (٪)", "collection_pct", PCT),
                 ("مانده مطالبات", "receivables_rial", NUM)]
    else:
        cols += [("تماس", "calls", NUM), ("تبدیل تماس (٪)", "call_conversion_pct", PCT),
                 ("پیش‌فاکتور صادره", "proforma_issued_rial", NUM),
                 ("کنسلی (٪)", "cancel_pct", PCT)]
    row = title(ws, f"هر {label} — {heading}", "همه‌ی شاخص‌های بازه، با بازه‌ی قبل و رشد",
                len(cols) + 1)

    def val(x, k):
        v = x.get(k)
        if k == "team":
            return v or "—"
        return _or_dash(v) if k.endswith("_pct") or v is None else float(v)

    rows = [[x["name"], *(val(x, k) for _, k, _ in cols)] for x in r["rows"]]
    t = r["totals"]
    total = ["جمع", "", *(val(t, k) if k in t else "" for _, k, _ in cols[1:])]
    first, last, row = table(ws, row, [label, *(h for h, _, _ in cols)],
                             rows or [["فروشی ثبت نشده", *[""] * len(cols)]],
                             formats={i: fmt for i, (_, _, fmt) in enumerate(cols, 1) if fmt},
                             total=total if rows else None)
    ws.column_dimensions["A"].width = 24
    if rows and len(rows) > 0:
        series = [3, 7] if r["previous_range"]["comparable"] else [3]
        n = len(rows)
        ws.add_chart(bar(f"فروش هر {label}" + (" — این بازه و قبل" if len(series) > 1 else ""),
                         ws, 1, series, first, last, colors=[ACCENT, TARGET],
                         width=max(18, min(32, n * 2.4))), f"A{row + 1}")
    return ws


def _pr_matrix(wb, r):
    """Each person, each month — who carried which month."""
    months = [m["label"] for m in r["range"]["months"]]
    if len(months) < 2 or not r["rows"]:
        return None
    ws = sheet(wb, "ماه‌به‌ماه")
    row = title(ws, "فروش هر نفر در هر ماه", "ریال، فقط تأییدشده", len(months) + 2)
    rows = [[x["name"], *(float(v) for v in x["months"]), float(x["sales_rial"])] for x in r["rows"]]
    total = ["جمع", *(sum(rw[i] for rw in rows) for i in range(1, len(months) + 2))]
    table(ws, row, ["نام", *months, "جمع"], rows,
          formats={i: NUM for i in range(1, len(months) + 2)}, total=total)
    ws.column_dimensions["A"].width = 24
    # Transposed helper for a stacked chart: months down, the top sellers across.
    top = rows[:8]
    hr = row + len(rows) + 4
    ws.cell(row=hr, column=1, value="ماه").font = Font(name=FONT, bold=True, color=MUTED)
    for j, p in enumerate(top, 2):
        ws.cell(row=hr, column=j, value=p[0]).font = Font(name=FONT, bold=True, color=MUTED)
    for i, m in enumerate(months, 1):
        ws.cell(row=hr + i, column=1, value=m).font = Font(name=FONT, size=9, color=MUTED)
        for j, p in enumerate(top, 2):
            cell = ws.cell(row=hr + i, column=j, value=p[i])
            cell.font = Font(name=FONT, size=9, color=MUTED)
            cell.number_format = NUM
    from apps.core.xlsx import PALETTE

    ws.add_chart(bar("سهم هر نفر از فروش هر ماه", ws, 1, list(range(2, len(top) + 2)),
                     hr + 1, hr + len(months), stacked=True, colors=PALETTE, width=24, height=10),
                 f"A{hr + len(months) + 2}")
    return ws


def _pr_cut(wb, name, heading, items, label, extra):
    """Teams, provinces or customer groups: one table and its charts."""
    if not items:
        return None
    ws = sheet(wb, name)
    cols = [("فروش", "sales_rial", NUM)] + extra + [
        ("سهم (٪)", "share_pct", PCT), ("بازه‌ی قبل", "prev_sales_rial", NUM),
        ("رشد (٪)", "growth_pct", PCT)]
    row = title(ws, f"{name} — {heading}", "این بازه، با بازه‌ی قبل", len(cols) + 1)
    rows = [[x["name"], *(_or_dash(x.get(k)) if k.endswith("_pct") else _n(x.get(k))
                          for _, k, _ in cols)] for x in items]
    first, last, row = table(ws, row, [label, *(h for h, _, _ in cols)], rows,
                             formats={i: fmt for i, (_, _, fmt) in enumerate(cols, 1)})
    ws.column_dimensions["A"].width = 24
    top = min(len(rows), 15)
    has_target = any(k == "target_rial" for _, k, _ in cols)
    series = [2, 3] if has_target else [2]
    ws.add_chart(bar(f"فروش{' و تارگت' if has_target else ''} هر {label}", ws, 1, series,
                     first, first + top - 1, colors=[ACCENT, TARGET], horizontal=True,
                     width=18, height=max(7, top * 0.7)), f"A{row + 1}")
    sold = min(sum(1 for x in items if float(x["sales_rial"]) > 0), 15)
    if sold > 1:
        ws.add_chart(pie(f"سهم هر {label}", ws, 1, 2, first, first + sold - 1, width=13),
                     f"K{row + 1}")
    return ws


def _pr_guide(wb, r):
    ws = sheet(wb, "راهنما")
    row = title(ws, "راهنمای گزارش دوره‌ای", "هر عدد از کجا آمده", 2)
    items = [
        ("دامنه", "ارقام شخص شما" if r["scope"] == "own" else "کل بخش"),
        ("کدام ارقام", "فقط ردیف‌های تأییدشده؛ ردیف‌های تأییدنشده جدا شمرده شده‌اند"),
        ("بازه‌ی قبل", "همان تعداد ماه، درست پیش از ماه شروع"),
        ("رشد", "(این بازه − بازه‌ی قبل) ÷ بازه‌ی قبل × ۱۰۰"),
        ("تارگت", "جمع برنامه‌ی ماه‌های بازه"),
        ("مانده مطالبات و مشتری فعال", "مانده‌ی آخرین دوره، نه جمع ماه‌ها"),
        ("تغییر حاشیه و تحقق", "به واحد درصد (اختلاف دو درصد)"),
        ("«—»", "مقداری که مخرجش صفر است یا بازه‌ی قبلی ندارد"),
    ]
    table(ws, row, ["مورد", "توضیح"], [list(i) for i in items])
    ws.column_dimensions["B"].width = 70
    return ws


def period_report_workbook(report: dict):
    """(Workbook, file label) for a period report already built by services.period_report."""
    heading = CHANNEL_LABEL.get(report["channel"], report["channel"])
    wb = Workbook()
    _pr_summary(wb, report, heading)
    _pr_monthly(wb, report, heading)
    _pr_people(wb, report, heading)
    _pr_matrix(wb, report)
    _pr_cut(wb, "تیم‌ها", heading, report["teams"], "تیم",
            [("تارگت", "target_rial", NUM), ("تحقق (٪)", "achievement_pct", PCT),
             ("سود", "profit_rial", NUM), ("حاشیه (٪)", "margin_pct", PCT)])
    _pr_cut(wb, "استان‌ها", heading, report["provinces"], "استان",
            [("تارگت", "target_rial", NUM), ("تحقق (٪)", "achievement_pct", PCT)])
    _pr_cut(wb, "گروه مشتری", heading, report["customer_groups"], "گروه",
            [("سود", "profit_rial", NUM), ("حاشیه (٪)", "margin_pct", PCT)])
    _pr_guide(wb, report)
    finish(wb, "خلاصه")
    rng = report["range"]
    who = f" - {report['employee']}" if report["employee"] else ""
    return wb, f"گزارش دوره‌ای {heading}{who} - {rng['from']['label']} تا {rng['to']['label']}"
