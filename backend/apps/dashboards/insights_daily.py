"""
The month's production day by day and shift by shift — what the monthly totals
hide: the usual day, the best and the worst one, day against night, the days
with nothing approved. Read from the approved daily forms of the cutting lines,
in rolls (the شاخص of the section's first figure is weighted; a day is not).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from statistics import median

from django.db.models import Sum
from django.utils import timezone

from apps.dashboards.insights import BAD, GOOD, INFO, WARN, Ctx, Finding, V, change, trend_word
from apps.dashboards.insights_ops import _row, bounds, day, fa

KINDS = (("actual_journal", "ژورنال"), ("actual_pos", "پوز"), ("actual_receipt", "رسید"))
SHIFTS = {"day": "روز", "night": "شب"}


def read(start: date, end: date) -> dict:
    """{days: {date: rolls}, shifts: {shift: [rolls, forms]}, kinds: {label: rolls}} between two days."""
    from apps.core.models import PeriodKind
    from apps.production.models import FactProduction
    from apps.sales.models import ApprovalStatus

    days: dict[date, float] = defaultdict(float)
    shifts: dict[str, set] = defaultdict(set)
    by_shift: dict[str, float] = defaultdict(float)
    kinds: dict[str, float] = defaultdict(float)
    for r in FactProduction.objects.filter(
            machine__kind="cutting", status=ApprovalStatus.APPROVED, period__kind=PeriodKind.DAY,
            period__start_date__range=(start, end)).order_by().values("period__start_date", "shift") \
            .annotate(**{k: Sum(k) for k, _ in KINDS}):
        rolls = 0.0
        for k, label in KINDS:
            kinds[label] += float(r[k] or 0)
            rolls += float(r[k] or 0)
        if rolls:
            days[r["period__start_date"]] += rolls
            by_shift[r["shift"]] += rolls
            shifts[r["shift"]].add(r["period__start_date"])
    return {"days": dict(days), "kinds": dict(kinds),
            "shifts": {s: (by_shift[s], len(ds)) for s, ds in shifts.items() if s in SHIFTS}}


def missing(data: dict, start: date, end: date) -> list[date]:
    """Days but Fridays, up to yesterday, with no approved production."""
    last = min(end, timezone.localdate() - timedelta(days=1))
    span = (start + timedelta(days=i) for i in range((last - start).days + 1))
    return [d for d in span if d.weekday() != 4 and d not in data["days"]]


def enrich(ctx: Ctx, findings: list[Finding], table: list[dict]) -> list[dict]:
    """Adds the daily findings and rows to the production section; returns its lists."""
    start, end = bounds(ctx.period)
    data = read(start, end)
    days = data["days"]
    if len(days) < 5:
        return []
    before = read(*bounds(ctx.prev)) if ctx.prev else {"days": {}, "shifts": {}, "kinds": {}}
    total = sum(days.values())
    avg = total / len(days)
    prev_avg = sum(before["days"].values()) / len(before["days"]) if len(before["days"]) >= 5 else None
    table.append(_row("تولید هر روز کاری (رول)", avg, prev_avg))
    table.append(_row("روزهای دارای تولید", len(days), len(before["days"]) or None))
    best, worst = max(days, key=days.get), min(days, key=days.get)
    pct = change(avg, prev_avg) if prev_avg else None
    findings.append(Finding(
        INFO if pct is None or abs(pct) < 8 else GOOD if pct > 0 else BAD,
        f"در {{n}} روز کاری، هر روز به‌طور میانگین {{a}} رول برش خورد"
        + (f" ({{p}} {trend_word(pct)} نسبت به ماه قبل)" if pct is not None else "")
        + f"؛ بهترین روز {day(best)} با {{b}} و کم‌ترین {day(worst)} با {{w}} رول.",
        {"n": V(len(days)), "a": V(avg), "p": V(abs(pct or 0), "percent"), "b": V(days[best]), "w": V(days[worst])},
        weight=27, ask="تولید روزانه این ماه"))
    weak = [d for d, v in days.items() if v < median(days.values()) * 0.5]
    if len(weak) >= 3:
        findings.append(Finding(
            WARN, "{n} روز تولید کمتر از نصف یک روز معمولی بود: " + "، ".join(day(d) for d in sorted(weak)[:5])
            + (" و …" if len(weak) > 5 else "") + ".", {"n": V(len(weak))}, weight=25, ask="تولید روزانه این ماه",
            action="علت این روزها را در توضیحات فرم روزانه‌ی تولید ببینید: خرابی، نبود کار یا کمبود نیرو؟"))
    if len(data["shifts"]) == 2:
        rate = {s: v / n for s, (v, n) in data["shifts"].items()}
        gap = change(rate["night"], rate["day"])
        if gap is not None and abs(gap) >= 15 and min(n for _, n in data["shifts"].values()) >= 4:
            findings.append(Finding(
                INFO, f"هر شیفت شب {{p}} {'بیشتر' if gap > 0 else 'کمتر'} از شیفت روز تولید کرد ({{a}} در برابر {{b}} رول).",
                {"p": V(abs(gap), "percent"), "a": V(rate["night"]), "b": V(rate["day"])}, weight=21,
                ask="مقایسه شیفت روز و شب"))
    empty = missing(data, start, end)
    if len(empty) >= 3:
        findings.append(Finding(
            WARN, "{n} روز غیرجمعه تولید تاییدشده ندارد: " + "، ".join(day(d) for d in empty[:5])
            + (" و …" if len(empty) > 5 else "") + ". اگر تعطیل نبوده، فرم آن روزها ثبت یا تایید نشده است.",
            {"n": V(len(empty))}, weight=22, action="فرم تولید روزهای جاافتاده را ثبت و تایید کنید."))
    return [{"title": "ترکیب تولید", **kinds_table(data, before)}]


def kinds_table(data: dict, before: dict) -> dict:
    total = sum(data["kinds"].values()) or 1
    return {"columns": ["نوع رول", "رول", "سهم", "ماه قبل"],
            "rows": [[k, V(v), V(v / total * 100, "percent"), V(before["kinds"].get(k))]
                     for k, v in sorted(data["kinds"].items(), key=lambda x: -x[1]) if v]}


def answer(kind: str, ctx: Ctx) -> tuple[str, str, dict, dict | None]:
    """(understood, text, values, table) of «تولید روزانه» or «شیفت روز و شب»."""
    start, end = bounds(ctx.period)
    data, label = read(start, end), ctx.period.label
    days = data["days"]
    if not days:
        return f"تولید روزانه · {label}", f"در {label} تولید روزانه‌ی تاییدشده‌ای ثبت نشده است.", {}, None
    if kind == "prod.shift":
        rows = [[SHIFTS[s], V(v), V(n), V(v / n)] for s, (v, n) in sorted(data["shifts"].items())]
        text, vals = f"تولید {label} به تفکیک شیفت:", {}
        if len(rows) == 2:
            a, b = (data["shifts"][s][0] / data["shifts"][s][1] for s in ("day", "night"))
            text = f"در {label} هر شیفت روز {{a}} و هر شیفت شب {{b}} رول تولید کرد (میانگین)."
            vals = {"a": V(a), "b": V(b)}
        return f"شیفت روز و شب · {label}", text, vals, {
            "columns": ["شیفت", "رول", "روز کاری", "میانگین هر شیفت"], "rows": rows}
    best, worst = max(days, key=days.get), min(days, key=days.get)
    empty = missing(data, start, end)
    text = (f"در {label}، {{n}} روز تولید ثبت شده با میانگین {{a}} رول در روز. بهترین روز {day(best)} با {{b}} "
            f"و کم‌ترین {day(worst)} با {{w}} رول بود.")
    if empty:
        text += f" {fa(len(empty))} روز غیرجمعه هم تولید تاییدشده ندارد."
    avg = sum(days.values()) / len(days)
    return f"تولید روزانه · {label}", text, {
        "n": V(len(days)), "a": V(avg), "b": V(days[best]), "w": V(days[worst])}, {
        "columns": ["روز", "رول", "نسبت به میانگین"],
        "rows": [[day(d), V(days[d]), V(days[d] / avg * 100, "percent")] for d in sorted(days)]}
