"""
CRM in the smart analysis: how hard the team worked the customers, what came
of it, and what each kind of customer bought.

Three readings, each a comparison computed here:

* **effort** — calls, meetings, quotes and samples logged this month against
  the last, and who logged least;
* **results** — deals won and lost, the win rate, why deals were lost, the
  open pipeline and the deals nobody owes a next step;
* **what was bought** — the invoice lines (فروش ۲) by product category, and by
  customer group: which group lives on which product, and which category moved.

Only the real dataset is read (the CRM also keeps a demo set).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from django.db.models import Count, Q, Sum

from apps.dashboards.insights import (
    BAD, GOOD, INFO, WARN, Ctx, Finding, V, _progress, _section, change, trend_word,
)
from apps.dashboards.insights_invoices import _month_bounds, _shift

ZERO = Decimal(0)
#: Activity kinds that are a salesperson reaching a customer.
CONTACT = ("call_out", "call_in", "meeting", "message", "quote", "sample")
KIND_FA = {"call_out": "تماس خروجی", "call_in": "تماس ورودی", "meeting": "جلسه", "message": "پیام",
           "quote": "استعلام/پیشنهاد قیمت", "sample": "نمونه"}


def can_read(user, request=None) -> bool:
    from apps.dashboards.permissions import can_read_section

    return can_read_section(user, "crm", request)


class Period:
    """One month of CRM activity and deals."""

    def __init__(self, jy: int, jm: int, days: int | None = None):
        from datetime import timedelta

        from apps.crm.models import Activity, Dataset, Deal

        start, end = _month_bounds(jy, jm)
        if days is not None:
            end = min(end, start + timedelta(days=days - 1))
        self.start, self.end = start, end
        acts = Activity.objects.filter(dataset=Dataset.REAL, at__date__gte=start, at__date__lte=end)
        self.by_kind = dict(acts.values_list("kind").annotate(c=Count("id")))
        self.contacts = sum(self.by_kind.get(k, 0) for k in CONTACT)
        self.customers_touched = set(acts.filter(kind__in=CONTACT).exclude(customer=None)
                                     .values_list("customer_id", flat=True))
        self.by_owner = dict(acts.filter(kind__in=CONTACT).exclude(owner=None)
                             .values_list("owner__full_name_fa").annotate(c=Count("id")))
        deals = Deal.objects.filter(dataset=Dataset.REAL)
        closed = deals.filter(closed_at__date__gte=start, closed_at__date__lte=end)
        self.opened = deals.filter(opened_at__date__gte=start, opened_at__date__lte=end).count()
        self.won = closed.filter(status=Deal.Status.WON).aggregate(n=Count("id"), a=Sum("amount_rial"))
        self.lost = closed.filter(status=Deal.Status.LOST).aggregate(n=Count("id"), a=Sum("amount_rial"))
        self.lost_reasons = list(closed.filter(status=Deal.Status.LOST).exclude(lost_reason=None)
                                 .values_list("lost_reason__name_fa").annotate(c=Count("id")).order_by("-c"))

    @property
    def win_rate(self) -> float | None:
        w, l_ = self.won["n"] or 0, self.lost["n"] or 0
        return w / (w + l_) * 100 if w + l_ else None


def _bought(jy: int, jm: int, channels) -> tuple[dict, dict]:
    """
    Invoice lines of the month: net by product category, and by customer group
    then category. Lines whose product has no category count as «سایر».
    """
    from apps.sales2.models import SalesDocument, SalesDocumentLine

    start, end = _month_bounds(jy, jm)
    lines = SalesDocumentLine.objects.filter(
        document__in=SalesDocument.objects.counted(),
        document__kind=SalesDocument.Kind.INVOICE, document__status=SalesDocument.Status.ISSUED,
        document__doc_date__gte=start, document__doc_date__lte=end)
    if channels is not None:
        lines = lines.filter(document__channel__in=channels)
    cats: dict[str, Decimal] = defaultdict(lambda: ZERO)
    groups: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(lambda: ZERO))
    for cat, grp, net in lines.values_list("product__category__name_fa", "document__customer__group__name_fa",
                                           "net_rial"):
        cat = cat or "سایر"
        cats[cat] += net or ZERO
        groups[grp or "بدون گروه"][cat] += net or ZERO
    return cats, groups


def analyse_crm(ctx: Ctx) -> dict | None:
    from apps.crm.models import Activity, Dataset

    jy, jm = ctx.period.jalali_year, ctx.period.jalali_month
    start, end = _month_bounds(jy, jm)
    if not Activity.objects.filter(dataset=Dataset.REAL, at__date__gte=start, at__date__lte=end).exists():
        return None
    prog = _progress(ctx.period)
    days = prog[0] if prog else None
    now = Period(jy, jm, days)
    before = Period(*_shift(jy, jm, -1), days)
    findings: list[Finding] = []
    stats: list[dict] = []
    table: list[dict] = []

    def row(label, a, b, unit="number", higher_is_good=True):
        table.append({"label": label, "now": V(a, unit), "before": V(b, unit),
                      "change": V(None if a is None or b is None else change(float(a), float(b)), "percent"),
                      "higher_is_good": higher_is_good})

    # -- effort -------------------------------------------------------------------
    pct = change(now.contacts, before.contacts)
    stats.append({"label": "ارتباط با مشتری", "value": V(now.contacts), "change": V(pct, "percent")})
    stats.append({"label": "مشتری‌های تماس‌گرفته", "value": V(len(now.customers_touched))})
    row("ارتباط ثبت‌شده با مشتری (تماس، جلسه، پیام، استعلام، نمونه)", now.contacts, before.contacts)
    row("مشتری‌هایی که با آن‌ها ارتباط گرفته شد", len(now.customers_touched), len(before.customers_touched))
    for k in ("call_out", "meeting", "quote", "sample"):
        row(KIND_FA[k], now.by_kind.get(k, 0), before.by_kind.get(k, 0))
    kinds = "، ".join(f"{KIND_FA[k]} {{k{i}}}" for i, k in enumerate(CONTACT) if now.by_kind.get(k))
    vals = {f"k{i}": V(now.by_kind.get(k, 0)) for i, k in enumerate(CONTACT) if now.by_kind.get(k)}
    text = "در CRM {a} ارتباط با {c} مشتری ثبت شد (" + kinds + ")"
    vals |= {"a": V(now.contacts), "c": V(len(now.customers_touched))}
    if pct is not None:
        text += f"؛ {{p}} {trend_word(pct)} نسبت به {'همین روزهای ' if days else ''}ماه قبل."
        vals["p"] = V(abs(pct), "percent")
    else:
        text += "."
    findings.append(Finding(INFO if pct is None or abs(pct) < 15 else GOOD if pct > 0 else BAD, text, vals,
                            weight=30 + min(abs(pct or 0) / 4, 15),
                            action="علت کم شدن تماس‌ها را با مدیر فروش بررسی کنید؛ برای هر کارشناس هدف تماس روزانه بگذارید."
                            if (pct or 0) <= -15 else None))
    # Meetings are the scarce, valuable contact.
    meet_now, meet_before = now.by_kind.get("meeting", 0), before.by_kind.get("meeting", 0)
    if now.contacts and meet_now / now.contacts < 0.02:
        findings.append(Finding(
            WARN, "فقط {m} جلسه‌ی حضوری در برابر {c} تماس ثبت شد؛ ارتباط تیم تقریباً همه تلفنی است.",
            {"m": V(meet_now), "c": V(now.by_kind.get("call_out", 0))}, weight=18,
            action="برای ۱۰ مشتری بزرگ این ماه جلسه‌ی حضوری برنامه‌ریزی شود."))
    if len(now.by_owner) >= 3:
        ranked = sorted(now.by_owner.items(), key=lambda kv: kv[1])
        low, high = ranked[:2], ranked[-3:][::-1]
        findings.append(Finding(
            INFO, "بیشترین ارتباط ثبت‌شده: " + "، ".join(f"«{n}» ({{h{i}}})" for i, (n, _) in enumerate(high))
            + "؛ کمترین: " + "، ".join(f"«{n}» ({{l{i}}})" for i, (n, _) in enumerate(low)) + ".",
            {**{f"h{i}": V(c) for i, (_, c) in enumerate(high)}, **{f"l{i}": V(c) for i, (_, c) in enumerate(low)}},
            weight=14))

    # -- results ------------------------------------------------------------------
    won_n, lost_n = now.won["n"] or 0, now.lost["n"] or 0
    row("فرصت جدید", now.opened, before.opened)
    row("فرصت موفق", won_n, before.won["n"] or 0)
    row("مبلغ فرصت‌های موفق", now.won["a"] or 0, before.won["a"] or 0, "rial")
    row("فرصت ازدست‌رفته", lost_n, before.lost["n"] or 0, higher_is_good=False)
    row("نرخ موفقیت فرصت‌ها", now.win_rate, before.win_rate, "percent")
    if won_n or lost_n:
        stats.append({"label": "نرخ موفقیت", "value": V(now.win_rate, "percent")})
        wr, wr_b = now.win_rate, before.win_rate
        text = ("{o} فرصت جدید باز شد؛ {w} فرصت به مبلغ {a} موفق و {l} فرصت از دست رفت "
                "(نرخ موفقیت {r})")
        vals = {"o": V(now.opened), "w": V(won_n), "a": V(now.won["a"] or 0, "rial"), "l": V(lost_n),
                "r": V(wr, "percent")}
        tone = INFO
        if wr is not None and wr_b is not None and abs(wr - wr_b) >= 5:
            text += f"؛ {{d}} واحد درصد {trend_word(wr - wr_b)} نسبت به ماه قبل."
            vals["d"] = V(abs(wr - wr_b), "pp")
            tone = GOOD if wr > wr_b else BAD
        else:
            text += "."
        findings.append(Finding(tone, text, vals, weight=33))
    if now.lost_reasons and lost_n:
        reason, n = now.lost_reasons[0]
        share = n / lost_n * 100
        action = {
            "قیمت": "قیمت‌های رقبا را در فرصت‌های ازدست‌رفته ثبت و با مدیر فروش برای سیاست تخفیف بررسی کنید.",
            "تاخیر در تحویل": "زمان تحویل وعده‌داده‌شده را با برنامه‌ی تولید هماهنگ کنید.",
        }.get(reason, "علت شکست‌ها را در جلسه‌ی فروش مرور کنید.")
        findings.append(Finding(
            BAD if share >= 50 else WARN,
            f"مهم‌ترین علت ازدست‌رفتن فرصت‌ها «{reason}» بود: {{n}} از {{l}} فرصت ({{p}}).",
            {"n": V(n), "l": V(lost_n), "p": V(share, "percent")}, weight=31, action=action))
    try:
        from apps.sales2 import kpis

        idle = kpis.deals_without_next_action()
    except Exception:  # CRM tasks not in use
        idle = 0
    if idle:
        stats.append({"label": "فرصت بی‌اقدام", "value": V(idle)})
        findings.append(Finding(
            WARN, "{n} فرصت باز هیچ وظیفه‌ی بازی ندارد — کسی قدم بعدی آن را بر عهده ندارد.",
            {"n": V(idle)}, weight=26, action="برای هر فرصت باز یک وظیفه با مسئول و تاریخ ثبت شود."))

    # -- did calling turn into buying? ------------------------------------------------
    from apps.dashboards.insights_invoices import Month

    sold = Month(jy, jm, ctx.channels, days)
    buyers = set(sold.customers)
    if buyers and now.customers_touched:
        called_bought = len(buyers & now.customers_touched)
        unworked = buyers - now.customers_touched - before.customers_touched
        findings.append(Finding(
            INFO, "از {b} مشتری که این ماه خرید کردند، با {c} نفر در همین ماه ارتباط ثبت شده بود؛ "
                  "از {t} مشتری تماس‌گرفته {x} خرید کردند ({r}).",
            {"b": V(len(buyers)), "c": V(called_bought), "t": V(len(now.customers_touched)),
             "x": V(called_bought), "r": V(called_bought / len(now.customers_touched) * 100, "percent")},
            weight=20))
        if len(unworked) >= max(3, len(buyers) * 0.3):
            names = sorted(((sold.customers[c][0], sold.customers[c][1]) for c in unworked), key=lambda x: -x[1])[:3]
            findings.append(Finding(
                WARN, "{n} مشتری خرید کردند اما در دو ماه اخیر هیچ ارتباطی از آن‌ها در CRM ثبت نشده"
                      + (" (از جمله " + "، ".join(f"«{n}»" for n, _ in names) + ")" if names else "") + ".",
                {"n": V(len(unworked))}, weight=22,
                action="کارشناس مسئول این مشتری‌ها مشخص و ارتباط‌ها در CRM ثبت شود."))

    # -- what was bought ---------------------------------------------------------------
    cats, groups = _bought(jy, jm, ctx.channels)
    total = sum(cats.values(), ZERO)
    if total:
        top = sorted(cats.items(), key=lambda kv: -kv[1])[:4]
        findings.append(Finding(
            INFO, "مشتری‌ها بیشتر این‌ها را خریدند: " + "، ".join(
                f"«{c}» ({{c{i}}})" for i, (c, _) in enumerate(top)) + ".",
            {f"c{i}": V(float(v / total * 100), "percent") for i, (_, v) in enumerate(top)}, weight=24))
        lines = []
        vals = {}
        for i, (g, by_cat) in enumerate(sorted(groups.items(), key=lambda kv: -sum(kv[1].values()))[:4]):
            g_total = sum(by_cat.values(), ZERO)
            cat, v = max(by_cat.items(), key=lambda kv: kv[1])
            lines.append(f"«{g}» بیشتر «{cat}» ({{g{i}}} خریدشان)")
            vals[f"g{i}"] = V(float(v / g_total * 100) if g_total else 0, "percent")
        if lines:
            findings.append(Finding(INFO, "به تفکیک گروه مشتری: " + "؛ ".join(lines) + ".", vals, weight=23))
        prev_cats, _ = _bought(*_shift(jy, jm, -1), ctx.channels)
        if prev_cats and not prog:
            moves = [(cats.get(c, ZERO) - prev_cats.get(c, ZERO), c) for c in set(cats) | set(prev_cats)
                     if max(cats.get(c, ZERO), prev_cats.get(c, ZERO)) >= total * Decimal("0.05")]
            if moves:
                d, c = max(moves, key=lambda m: abs(m[0]))
                b = prev_cats.get(c, ZERO)
                if b and abs(d) / b >= Decimal("0.25"):
                    findings.append(Finding(
                        GOOD if d > 0 else WARN,
                        f"بیشترین تغییر در خرید مشتری‌ها: «{c}» از {{b}} به {{a}} ({{p}} {trend_word(float(d))}).",
                        {"a": V(cats.get(c, ZERO), "rial"), "b": V(b, "rial"),
                         "p": V(abs(float(d / b * 100)), "percent")}, weight=25))

    out = _section("crm", "CRM و رفتار مشتری", findings, stats)
    out["table"] = table
    out["note"] = "از فعالیت‌ها و فرصت‌های واقعی CRM و ردیف‌های فاکتور فروش ۲"
    return out
