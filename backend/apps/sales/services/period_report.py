"""
Period report — the one thing the B2B manager's workbook does that the
platform could not: look at a *range* of months rather than a single one, and
put it next to the equivalent range before it.

A quarter, a half-year or any custom span: pick the first and last month and
this returns, for the span and for the preceding span of equal length:

* every measure the channel records, per salesperson and in total, with the
  ratios beside them (تحقق، حاشیه، نرخ وصول، تبدیل تماس، …);
* the span month by month, and each salesperson month by month;
* teams, provinces and customer segments (the whole department's cuts — not
  in a کارشناس's own report);
* a short written reading of the figures — what grew, what fell, who is
  behind plan — so the report says something, not only shows it.

Approved figures only, the same rule as the dashboards: a draft or a sheet
waiting for its manager is counted separately (`pending`) rather than mixed
in, so the report and the dashboard never disagree about a month.

Measures that are balances rather than flows (مانده مطالبات، مشتری فعال) are
not added up over the span: each person's latest value is taken.

Everything is aggregated from facts that already exist (FactSalesMonthly,
FactSalesProvince, FactSalesByCustomerGroup, SalesTarget). No new storage:
a period report is a question, not a measurement.
"""
from __future__ import annotations

from decimal import Decimal

from apps.core.models import DimPeriod, PeriodKind
from apps.core.periods import channel_department, unit_ids
from apps.sales.models import (
    ApprovalStatus,
    FactSalesByCustomerGroup,
    FactSalesMonthly,
    FactSalesProvince,
    SalesChannel,
    SalesTarget,
)

ZERO = Decimal(0)
APPROVED = ApprovalStatus.APPROVED

#: (model field, report key) — summed over the span.
FLOWS = [
    ("revenue_rial", "sales_rial"),
    ("profit_rial", "profit_rial"),
    ("cost_rial", "cost_rial"),
    ("invoice_count", "invoice_count"),
    ("calls", "calls"),
    ("new_customers", "new_customers"),
    ("collected_rial", "collected_rial"),
    ("quantity_ton", "quantity_ton"),
    ("inquiries_rial", "inquiries_rial"),
    ("proforma_issued_rial", "proforma_issued_rial"),
    ("proforma_cancelled_rial", "proforma_cancelled_rial"),
    ("won_invoices_rial", "won_invoices_rial"),
]
#: Balances: the latest value, never a sum.
STOCKS = [
    ("receivables_rial", "receivables_rial"),
    ("active_customers", "active_customers"),
]
INT_KEYS = {"invoice_count", "calls", "new_customers", "active_customers"}
KEYS = [k for _, k in FLOWS + STOCKS]


class PeriodRangeError(ValueError):
    """The requested range cannot be interpreted."""


# --------------------------------------------------------------------------
# Range arithmetic
# --------------------------------------------------------------------------
def _month_key(period: DimPeriod) -> int:
    """Sortable absolute month number, so ranges can cross a year boundary."""
    return period.jalali_year * 12 + (period.jalali_month - 1)


def months_between(start: DimPeriod, end: DimPeriod) -> list[DimPeriod]:
    """
    Every month row from `start` to `end` inclusive, in calendar order.

    Only months that actually exist are returned — a gap in the calendar is
    simply absent rather than an error, because a department that recorded
    nothing in a month should still be able to report across it.
    """
    if _month_key(start) > _month_key(end):
        raise PeriodRangeError("ماه شروع باید پیش از ماه پایان باشد.")
    lo, hi = _month_key(start), _month_key(end)
    months = [
        p for p in DimPeriod.objects.filter(kind=PeriodKind.MONTH)
        if lo <= _month_key(p) <= hi
    ]
    return sorted(months, key=_month_key)


def previous_span(start: DimPeriod, length: int) -> list[DimPeriod]:
    """
    The `length` months immediately before `start`.

    Equal-length is the point: comparing a quarter against a half-year would
    make growth meaningless. When the calendar does not reach back far enough
    the list comes back short, and the caller reports "no comparable period"
    rather than dividing by a partial one.
    """
    if length <= 0:
        return []
    hi = _month_key(start) - 1
    lo = hi - (length - 1)
    months = [
        p for p in DimPeriod.objects.filter(kind=PeriodKind.MONTH)
        if lo <= _month_key(p) <= hi
    ]
    return sorted(months, key=_month_key)


def _leaf_months(months: list[DimPeriod], channel: str) -> dict[int, int]:
    """
    {leaf period id: its month id}.

    A month may be split into weeks (and weeks into days); figures then live
    on the leaves, never on the month itself, so summing the month rows would
    silently return zero. Each month is read at the channel's own grain.
    """
    out: dict[int, int] = {}
    for month in months:
        for uid in unit_ids(month, channel_department(channel)):
            out[uid] = month.id
    return out


def _leaves(months: list[DimPeriod], channel: str) -> list[int]:
    return list(_leaf_months(months, channel))


# --------------------------------------------------------------------------
# Arithmetic helpers
# --------------------------------------------------------------------------
def _growth(current, previous):
    """Percent change, or None when there is no base to grow from."""
    if previous is None or not previous:
        return None
    return float((Decimal(current) - Decimal(previous)) / abs(Decimal(previous)) * 100)


def _ratio(numerator, denominator):
    if not denominator:
        return None
    return float(Decimal(numerator) / Decimal(denominator) * 100)


def _per(numerator, denominator):
    """A plain quotient (ریال per invoice, per ton), or None."""
    if not denominator:
        return None
    return float(Decimal(numerator) / Decimal(denominator))


def _zero() -> dict:
    return {k: ZERO for k in KEYS}


def _out(values: dict) -> dict:
    """Decimals as exact strings (money, tonnage), counts as ints."""
    return {k: int(v) if k in INT_KEYS else str(v) for k, v in values.items()}


def _ratios(v: dict, channel_sales=None) -> dict:
    sales = v["sales_rial"]
    return {
        "achievement_pct": _ratio(sales, v.get("target_rial", ZERO)),
        "margin_pct": _ratio(v["profit_rial"], sales),
        "cost_to_sales_pct": _ratio(v["cost_rial"], sales),
        "collection_pct": _ratio(v["collected_rial"], sales),
        "call_conversion_pct": _ratio(v["invoice_count"], v["calls"]),
        "cancel_pct": _ratio(v["proforma_cancelled_rial"], v["proforma_issued_rial"]),
        "quote_to_sale_pct": _ratio(sales, v["proforma_issued_rial"]),
        "avg_invoice_rial": _per(sales, v["invoice_count"]),
        "price_per_ton_rial": _per(sales, v["quantity_ton"]),
        "share_pct": _ratio(sales, channel_sales) if channel_sales is not None else None,
    }


# --------------------------------------------------------------------------
# Aggregation
# --------------------------------------------------------------------------
def _facts(months, channel, employee=None, status=APPROVED):
    qs = FactSalesMonthly.objects.filter(
        period_id__in=_leaves(months, channel), channel=channel,
    ).select_related("employee", "employee__team", "period").order_by(
        "period__start_date", "period_id", "id")
    if status is not None:
        qs = qs.filter(status=status)
    if employee is not None:
        qs = qs.filter(employee=employee)
    return list(qs)


def _sum(facts) -> dict[int, dict]:
    """Per-employee measures over `facts` (already in date order)."""
    out: dict[int, dict] = {}
    for row in facts:
        v = out.setdefault(row.employee_id, _zero())
        for field, key in FLOWS:
            v[key] += getattr(row, field) or 0
        for field, key in STOCKS:
            v[key] = Decimal(getattr(row, field) or 0)   # later rows overwrite
    return out


def _merge(buckets) -> dict:
    total = _zero()
    for v in buckets:
        for k in KEYS:
            total[k] += v[k]
    return total


def _plans(months, channel, employee=None) -> dict[tuple[int, int], Decimal]:
    """{(month id, employee id): plan}. Targets are monthly, so never summed over leaves."""
    only = {"employee": employee} if employee is not None else {}
    out: dict[tuple[int, int], Decimal] = {}
    for plan in SalesTarget.objects.filter(
        period_id__in=[m.id for m in months], channel=channel,
        province__isnull=True, employee__isnull=False, **only,
    ):
        key = (plan.period_id, plan.employee_id)
        out[key] = out.get(key, ZERO) + plan.target_rial
    return out


# --------------------------------------------------------------------------
# The report
# --------------------------------------------------------------------------
def build(start: DimPeriod, end: DimPeriod, channel: str = "b2b", employee=None) -> dict:
    """
    The report for a span. With `employee` (a کارشناس) it holds that one
    person's figures only: their row, their totals, their trend — and no
    team, province or segment cuts, which are the whole department's numbers
    and so would show a rep everyone else's sales in aggregate.
    """
    months = months_between(start, end)
    if not months:
        raise PeriodRangeError("در این بازه هیچ ماهی تعریف نشده است.")

    length = len(months)
    prior = previous_span(start, length)
    comparable = len(prior) == length  # a short tail is not a fair comparison

    leaf_month = _leaf_months(months, channel)
    facts = _facts(months, channel, employee)
    prior_facts = _facts(prior, channel, employee) if comparable else []
    plans = _plans(months, channel, employee)
    prior_plans = _plans(prior, channel, employee) if comparable else {}

    current = _sum(facts)
    before = _sum(prior_facts)
    for (_, emp), t in plans.items():
        current.setdefault(emp, _zero())
    targets = {emp: sum((t for (_, e), t in plans.items() if e == emp), ZERO) for emp in current}
    prior_targets = {}
    for (_, emp), t in prior_plans.items():
        prior_targets[emp] = prior_targets.get(emp, ZERO) + t

    # Names and teams, from the facts or — for someone with a plan and no
    # sales yet — from the people themselves.
    from apps.sales.models import DimEmployee

    people = {e.id: e for e in DimEmployee.objects.filter(
        id__in=set(current) | set(before)).select_related("team")}

    now_total = _merge(current.values())
    now_total["target_rial"] = sum(targets.values(), ZERO)
    was_total = None
    if comparable:
        was_total = _merge(before.values())
        was_total["target_rial"] = sum(prior_targets.values(), ZERO)

    # Each person, month by month, for the matrix.
    by_person_month: dict[tuple[int, int], Decimal] = {}
    for row in facts:
        key = (row.employee_id, leaf_month[row.period_id])
        by_person_month[key] = by_person_month.get(key, ZERO) + row.revenue_rial

    rows = []
    for emp_id in sorted(set(current) | set(before)):
        now = {**current.get(emp_id, _zero()), "target_rial": targets.get(emp_id, ZERO)}
        # Someone with nothing in this span — no approved figure, no plan —
        # is not in it: they left, or moved on. Listing them as «−100٪» read
        # as a collapse. Their earlier sales still sit in the department's
        # previous total, so the overall growth stays a fair comparison.
        if not now["target_rial"] and not any(now[k] for k in KEYS):
            continue
        was = before.get(emp_id)
        person = people.get(emp_id)
        rows.append({
            "employee_id": emp_id,
            "name": person.full_name_fa if person else "—",
            "team": person.team.name_fa if person and person.team else "",
            **_out(now),
            **_ratios(now, now_total["sales_rial"]),
            "prev_sales_rial": str(was["sales_rial"]) if was else None,
            "prev_profit_rial": str(was["profit_rial"]) if was else None,
            "growth_pct": _growth(now["sales_rial"], was["sales_rial"]) if was else None,
            "profit_growth_pct": _growth(now["profit_rial"], was["profit_rial"]) if was else None,
            "months": [str(by_person_month.get((emp_id, m.id), ZERO)) for m in months],
        })
    rows.sort(key=lambda r: Decimal(r["sales_rial"]), reverse=True)

    totals = {
        **_out(now_total),
        **_ratios(now_total),
        "share_pct": 100.0 if now_total["sales_rial"] else None,
        "prev_sales_rial": str(was_total["sales_rial"]) if was_total else None,
        "growth_pct": _growth(now_total["sales_rial"], was_total["sales_rial"]) if was_total else None,
        "gap_to_target_rial": str(max(now_total["target_rial"] - now_total["sales_rial"], ZERO)),
        "people": len([r for r in rows if Decimal(r["sales_rial"])]),
    }

    # An untouched draft (every cell zero) is an empty sheet, not figures waiting.
    pending_facts = [
        f for f in _facts(months, channel, employee, status=None)
        if f.status != APPROVED and any(getattr(f, field) for field, _ in FLOWS + STOCKS)
    ]
    pending = {
        "rows": len(pending_facts),
        "sales_rial": str(sum((f.revenue_rial for f in pending_facts), ZERO)),
        "submitted": sum(1 for f in pending_facts if f.status == ApprovalStatus.SUBMITTED),
    }

    monthly = _monthly(months, facts, plans, leaf_month)
    whole = employee is None
    provinces = _provinces(months, prior if comparable else [], channel) if whole else []
    groups = _customer_groups(months, prior if comparable else [], channel) if whole else []
    teams = _teams(rows, before, people) if whole else []
    comparison = _comparison(channel, now_total, was_total)

    report = {
        "channel": channel,
        "scope": "own" if employee is not None else "channel",
        "employee": employee.full_name_fa if employee is not None else None,
        "range": {
            "from": {"id": start.id, "label": start.label},
            "to": {"id": end.id, "label": end.label},
            "months": [{"id": m.id, "label": m.label} for m in months],
            "length": length,
        },
        "previous_range": {
            "comparable": comparable,
            "from": {"id": prior[0].id, "label": prior[0].label} if comparable else None,
            "to": {"id": prior[-1].id, "label": prior[-1].label} if comparable else None,
            "note": None if comparable else
                    "دوره‌ی هم‌طولِ قبلی در تقویم موجود نیست، پس مقایسه‌ای انجام نشده.",
        },
        "rows": rows,
        "totals": totals,
        "comparison": comparison,
        "pending": pending,
        "provinces": provinces,
        "customer_groups": groups,
        "teams": teams,
        "monthly": monthly,
    }
    report["insights"] = _insights(report)
    return report


def _monthly(months, facts, plans, leaf_month) -> list[dict]:
    """The span month by month — every measure, plus the running totals."""
    by_month: dict[int, list] = {m.id: [] for m in months}
    for row in facts:
        by_month[leaf_month[row.period_id]].append(row)
    out = []
    run_sales = run_target = ZERO
    for month in months:
        v = _merge(_sum(by_month[month.id]).values())
        v["target_rial"] = sum((t for (mid, _), t in plans.items() if mid == month.id), ZERO)
        run_sales += v["sales_rial"]
        run_target += v["target_rial"]
        out.append({
            "period_id": month.id,
            "label": month.label,
            **_out(v),
            **_ratios(v),
            "cumulative_sales_rial": str(run_sales),
            "cumulative_target_rial": str(run_target),
            "cumulative_achievement_pct": _ratio(run_sales, run_target),
        })
    return out


def _comparison(channel, now, was) -> list[dict]:
    """Each measure the channel records, this span against the one before."""
    measures = [
        ("sales_rial", "فروش", "money"),
        ("target_rial", "تارگت", "money"),
        ("profit_rial", "سود فروش", "money"),
        ("cost_rial", "هزینه فروش", "money"),
        ("invoice_count", "تعداد فاکتور", "count"),
        ("new_customers", "مشتری جدید", "count"),
        ("active_customers", "مشتری فعال (آخرین)", "count"),
    ]
    if channel == SalesChannel.B2B:
        measures += [
            ("quantity_ton", "مقدار (تن)", "decimal"),
            ("collected_rial", "وصول‌شده", "money"),
            ("receivables_rial", "مانده مطالبات (آخرین)", "money"),
            ("won_invoices_rial", "فاکتور برنده‌شده", "money"),
        ]
    else:
        measures += [("calls", "تعداد تماس", "count")]
        if channel == SalesChannel.ORGANIZATIONAL:
            measures += [("inquiries_rial", "استعلام ثبت‌شده", "money"),
                         ("collected_rial", "وصول نقدی", "money")]
        measures += [("proforma_issued_rial", "پیش‌فاکتور صادره", "money"),
                     ("proforma_cancelled_rial", "پیش‌فاکتور کنسل‌شده", "money")]
    out = []
    for key, label, kind in measures:
        prev = was[key] if was else None
        out.append({
            "key": key, "label": label, "kind": kind,
            "now": str(now[key]), "prev": str(prev) if prev is not None else None,
            "change": str(now[key] - prev) if prev is not None else None,
            "growth_pct": _growth(now[key], prev) if prev is not None else None,
        })
    # Ratios move in points, not percent of themselves.
    for key, label in (("achievement_pct", "تحقق تارگت"), ("margin_pct", "حاشیه سود")):
        a = _ratios(now)[key]
        b = _ratios(was)[key] if was else None
        out.append({
            "key": key, "label": label, "kind": "pct",
            "now": a, "prev": b,
            "change": (a - b) if a is not None and b is not None else None,
            "growth_pct": None,
        })
    return out


def _teams(rows, before, people) -> list[dict]:
    teams: dict[str, dict] = {}
    for r in rows:
        if not r["team"]:
            continue
        t = teams.setdefault(r["team"], {"name": r["team"], "people": 0, "sales": ZERO,
                                         "target": ZERO, "profit": ZERO, "invoices": 0,
                                         "new_customers": 0, "prev": ZERO, "has_prev": False})
        t["people"] += 1
        t["sales"] += Decimal(r["sales_rial"])
        t["target"] += Decimal(r["target_rial"])
        t["profit"] += Decimal(r["profit_rial"])
        t["invoices"] += r["invoice_count"]
        t["new_customers"] += r["new_customers"]
        if r["prev_sales_rial"] is not None:
            t["prev"] += Decimal(r["prev_sales_rial"])
            t["has_prev"] = True
    grand = sum((t["sales"] for t in teams.values()), ZERO)
    out = [{
        "name": t["name"], "people": t["people"],
        "sales_rial": str(t["sales"]), "target_rial": str(t["target"]),
        "profit_rial": str(t["profit"]), "invoice_count": t["invoices"],
        "new_customers": t["new_customers"],
        "achievement_pct": _ratio(t["sales"], t["target"]),
        "margin_pct": _ratio(t["profit"], t["sales"]),
        "share_pct": _ratio(t["sales"], grand),
        "prev_sales_rial": str(t["prev"]) if t["has_prev"] else None,
        "growth_pct": _growth(t["sales"], t["prev"]) if t["has_prev"] else None,
    } for t in teams.values()]
    out.sort(key=lambda t: Decimal(t["sales_rial"]), reverse=True)
    return out


def _provinces(months, prior, channel) -> list[dict]:
    """Sales by province across the span, biggest first, zeros omitted."""
    def totals(period_ids):
        out: dict[int, dict] = {}
        rows = FactSalesProvince.objects.filter(
            period_id__in=period_ids, channel=channel, status=APPROVED,
        ).select_related("province")
        for row in rows:
            bucket = out.setdefault(
                row.province_id,
                {"name": row.province.name_fa, "sales": ZERO, "target": ZERO},
            )
            bucket["sales"] += row.sales_rial
        return out

    now = totals(_leaves(months, channel))
    # The provincial plan is set per month in SalesTarget; the fact rows'
    # own `target_rial` is a column nothing writes any more.
    for plan in SalesTarget.objects.filter(
        period_id__in=[m.id for m in months], channel=channel, province__isnull=False,
        employee__isnull=True,
    ).select_related("province"):
        bucket = now.setdefault(
            plan.province_id,
            {"name": plan.province.name_fa, "sales": ZERO, "target": ZERO},
        )
        bucket["target"] += plan.target_rial
    was = totals(_leaves(prior, channel)) if prior else {}
    grand = sum((d["sales"] for d in now.values()), ZERO)

    rows = [
        {
            "province_id": pid,
            "name": data["name"],
            "sales_rial": str(data["sales"]),
            "target_rial": str(data["target"]),
            "achievement_pct": _ratio(data["sales"], data["target"]),
            "share_pct": _ratio(data["sales"], grand),
            "prev_sales_rial": str(was[pid]["sales"]) if pid in was else None,
            "growth_pct": _growth(data["sales"], was[pid]["sales"]) if pid in was else None,
        }
        # A province with a plan and nothing sold stays: it is the one to chase.
        for pid, data in now.items() if data["sales"] or data["target"]
    ]
    rows.sort(key=lambda r: (Decimal(r["sales_rial"]), Decimal(r["target_rial"])), reverse=True)
    return rows


def _customer_groups(months, prior, channel) -> list[dict]:
    """Sales by customer segment, with each segment's share of the span."""
    def totals(period_ids):
        out: dict[int, dict] = {}
        rows = FactSalesByCustomerGroup.objects.filter(
            period_id__in=period_ids, channel=channel, status=APPROVED,
        ).select_related("customer_group")
        for row in rows:
            bucket = out.setdefault(row.customer_group_id, {
                "name": row.customer_group.name_fa,
                "sort": row.customer_group.sort_order,
                "sales": ZERO, "profit": ZERO, "invoices": 0,
            })
            bucket["sales"] += row.sales_rial
            bucket["profit"] += row.profit_rial
            bucket["invoices"] += row.invoice_count
        return out

    now = totals(_leaves(months, channel))
    was = totals(_leaves(prior, channel)) if prior else {}
    grand = sum((d["sales"] for d in now.values()), ZERO)

    return [
        {
            "group_id": gid,
            "name": data["name"],
            "sales_rial": str(data["sales"]),
            "profit_rial": str(data["profit"]),
            "invoice_count": data["invoices"],
            "share_pct": _ratio(data["sales"], grand),
            "margin_pct": _ratio(data["profit"], data["sales"]),
            "prev_sales_rial": str(was[gid]["sales"]) if gid in was else None,
            "growth_pct": _growth(data["sales"], was[gid]["sales"]) if gid in was else None,
        }
        for gid, data in sorted(now.items(), key=lambda kv: kv[1]["sort"])
    ]


# --------------------------------------------------------------------------
# The written reading
# --------------------------------------------------------------------------
def _money(v) -> str:
    """Rials as the board reads them: میلیارد / میلیون, rounded."""
    v = float(v)
    if abs(v) >= 1e9:
        return f"{v / 1e9:,.1f} میلیارد ریال"
    if abs(v) >= 1e6:
        return f"{v / 1e6:,.0f} میلیون ریال"
    return f"{v:,.0f} ریال"


def _insights(r: dict) -> list[dict]:
    """
    A handful of plain sentences on what the figures say, worst news first
    within each tone. Each is {tone: good|warn|bad|info, text}.
    """
    out: list[dict] = []
    t = r["totals"]
    sales = Decimal(t["sales_rial"])
    own = r["scope"] == "own"

    def add(tone, text):
        out.append({"tone": tone, "text": text})

    if not sales:
        add("info", "در این بازه فروش تأییدشده‌ای ثبت نشده است.")
    g = t["growth_pct"]
    if g is not None:
        if g >= 0:
            add("good", f"فروش این بازه {g:.1f}٪ بیشتر از بازه‌ی هم‌طول قبل است: "
                        f"از {_money(t['prev_sales_rial'])} به {_money(sales)}.")
        else:
            add("bad", f"فروش این بازه {abs(g):.1f}٪ کمتر از بازه‌ی هم‌طول قبل است: "
                       f"از {_money(t['prev_sales_rial'])} به {_money(sales)}.")

    a = t["achievement_pct"]
    if a is not None:
        gap = Decimal(t["gap_to_target_rial"])
        if a >= 100:
            add("good", f"تارگت بازه {a:.1f}٪ محقق شده است.")
        else:
            add("bad" if a < 70 else "warn",
                f"تحقق تارگت {a:.1f}٪ است؛ {_money(gap)} تا تارگت فاصله مانده.")
    elif sales:
        add("info", "برای این بازه تارگتی تعیین نشده، پس تحققی محاسبه نمی‌شود.")

    for c in r["comparison"]:
        # A margin of exactly zero is profit not entered, not a collapse.
        if (c["key"] == "margin_pct" and c["change"] is not None and abs(c["change"]) >= 1
                and Decimal(t["profit_rial"])):
            add("good" if c["change"] > 0 else "warn",
                f"حاشیه سود {abs(c['change']):.1f} واحد درصد "
                f"{'بهتر' if c['change'] > 0 else 'بدتر'} از بازه‌ی قبل شده ({c['now']:.1f}٪).")

    months = [m for m in r["monthly"] if Decimal(m["sales_rial"])]
    if len(r["monthly"]) > 1 and months:
        best = max(months, key=lambda m: Decimal(m["sales_rial"]))
        worst = min(r["monthly"], key=lambda m: Decimal(m["sales_rial"]))
        add("info", f"بهترین ماه {best['label']} با {_money(best['sales_rial'])} و "
                    f"کم‌فروش‌ترین {worst['label']} با {_money(worst['sales_rial'])} بوده است.")

    rows = [x for x in r["rows"] if Decimal(x["sales_rial"])]
    if not own and rows:
        top = rows[0]
        share = top["share_pct"] or 0
        add("warn" if share >= 50 and len(rows) > 1 else "info",
            f"بیشترین فروش را {top['name']} داشته: {_money(top['sales_rial'])}، "
            f"{share:.0f}٪ فروش بخش"
            + ("؛ فروش بخش به یک نفر وابسته است." if share >= 50 and len(rows) > 1 else "."))
        grown = [x for x in r["rows"] if x["growth_pct"] is not None]
        if grown:
            up = max(grown, key=lambda x: x["growth_pct"])
            down = min(grown, key=lambda x: x["growth_pct"])
            if up["growth_pct"] > 0:
                add("good", f"بیشترین رشد: {up['name']} ({up['growth_pct']:+.0f}٪).")
            if down["growth_pct"] < 0:
                add("bad", f"بیشترین افت: {down['name']} ({down['growth_pct']:+.0f}٪).")
        behind = [x["name"] for x in r["rows"]
                  if x["achievement_pct"] is not None and x["achievement_pct"] < 70]
        if behind:
            add("warn", f"{len(behind)} نفر زیر ۷۰٪ تارگت‌اند: {'، '.join(behind[:6])}"
                        + ("، …" if len(behind) > 6 else "") + ".")
        idle = [x["name"] for x in r["rows"] if not Decimal(x["sales_rial"])
                and Decimal(x["target_rial"])]
        if idle:
            add("bad", f"با وجود تارگت، بدون فروش تأییدشده: {'، '.join(idle[:6])}.")

    if r["channel"] == SalesChannel.B2B and sales:
        cp = t["collection_pct"]
        # Nothing collected and nothing owed is collection not recorded.
        recorded = Decimal(t["collected_rial"]) or Decimal(t["receivables_rial"])
        if cp is not None and cp < 70 and recorded:
            add("warn", f"نرخ وصول {cp:.0f}٪ است؛ مانده مطالبات {_money(t['receivables_rial'])}.")
    elif sales:
        cancel = t["cancel_pct"]
        if cancel is not None and cancel >= 30:
            add("warn", f"{cancel:.0f}٪ مبلغ پیش‌فاکتورهای صادره کنسل شده است.")
        conv = t["call_conversion_pct"]
        if conv is not None:
            add("info", f"از هر ۱۰۰ تماس {conv:.0f} فاکتور به دست آمده است.")

    if r["provinces"]:
        top = r["provinces"][0]
        if Decimal(top["sales_rial"]):
            add("info", f"بزرگ‌ترین بازار استانی {top['name']} با "
                        f"{(top['share_pct'] or 0):.0f}٪ فروش است.")
        weak = [p["name"] for p in r["provinces"]
                if p["achievement_pct"] is not None and p["achievement_pct"] < 50]
        if weak:
            add("warn", f"استان‌های زیر ۵۰٪ تارگت: {'، '.join(weak[:6])}"
                        + ("، …" if len(weak) > 6 else "") + ".")
    if r["customer_groups"]:
        top = max(r["customer_groups"], key=lambda x: Decimal(x["sales_rial"]))
        if Decimal(top["sales_rial"]):
            add("info", f"گروه مشتری برتر {top['name']} با {(top['share_pct'] or 0):.0f}٪ فروش است.")

    p = r["pending"]
    if p["rows"]:
        amount = f" ({_money(p['sales_rial'])} فروش)" if Decimal(p["sales_rial"]) else ""
        add("warn", f"{p['rows']} ردیف{amount} هنوز تأیید نشده و در این گزارش حساب نشده است.")

    order = {"bad": 0, "warn": 1, "good": 2, "info": 3}
    out.sort(key=lambda x: order[x["tone"]])
    return out
