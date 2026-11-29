"""
بازرگانی in the smart analysis: what was bought, from whom, at what price, and
what is late.

Read straight from the purchasing services the بازرگانی pages use
(:mod:`apps.commercial.services`), so a number here is the number on those
pages. Same contract as :mod:`apps.dashboards.insights`: computed sentences,
numbers beside the text, and an ``action`` where the next step is obvious.
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from apps.dashboards.insights import (
    BAD, GOOD, INFO, WARN, Ctx, Finding, V, _progress, _section, change, trend_word,
)

ZERO = Decimal(0)
#: A purchase request still unanswered after this many days is late.
REQUEST_LATE_DAYS = 14
#: An order not delivered this many days after it was placed is late.
ORDER_LATE_DAYS = 45
#: A paid price this much above the month before is worth a sentence.
PRICE_RISE_PCT = 5


def can_read(user) -> bool:
    from apps.commercial.permissions import can_read_commercial

    return can_read_commercial(user)


def _as_of(ctx: Ctx) -> date:
    """Today for the running month, else the month's last day."""
    from apps.core import jalali
    from django.utils import timezone

    p = ctx.period
    end = jalali.to_gregorian(p.jalali_year, p.jalali_month,
                              jalali.month_days(p.jalali_year, p.jalali_month))
    return min(timezone.localdate(), end)


def analyse_commercial(ctx: Ctx) -> dict | None:
    from apps.commercial.models import PurchaseOrder, PurchaseRequest
    from apps.commercial.services import price_history, purchase_report, stalled
    from apps.commercial.services.base import month_key

    key = (ctx.period.jalali_year, ctx.period.jalali_month)
    spend = purchase_report.monthly_spend(months=24)
    if not spend:
        return None
    by_key = {(r["year"], r["month"]): r for r in spend}
    cur = by_key.get(key)
    prev = by_key.get((key[0], key[1] - 1) if key[1] > 1 else (key[0] - 1, 12))
    findings: list[Finding] = []
    stats: list[dict] = []
    table: list[dict] = []
    prog = _progress(ctx.period)
    as_of = _as_of(ctx)

    amount = Decimal(cur["amount_rial"]) if cur else ZERO
    before = Decimal(prev["amount_rial"]) if prev else ZERO
    pct = change(float(amount), float(before)) if not prog else None
    stats.append({"label": "خرید ماه", "value": V(amount, "rial"), "change": V(pct, "percent")})
    stats.append({"label": "تعداد سفارش", "value": V(cur["order_count"] if cur else 0)})
    table.append({"label": "مبلغ خرید", "now": V(amount, "rial"), "before": V(before, "rial"),
                  "change": V(change(float(amount), float(before)), "percent"), "higher_is_good": False})
    table.append({"label": "تعداد سفارش خرید", "now": V(cur["order_count"] if cur else 0),
                  "before": V(prev["order_count"] if prev else 0),
                  "change": V(change(cur["order_count"] if cur else 0, prev["order_count"] if prev else 0),
                              "percent"), "higher_is_good": True})

    if amount:
        text = "خرید این ماه {a} در {n} سفارش بود"
        vals = {"a": V(amount, "rial"), "n": V(cur["order_count"])}
        if pct is not None:
            text += f"؛ {{p}} {trend_word(pct)} نسبت به ماه قبل ({{b}})."
            vals |= {"p": V(abs(pct), "percent"), "b": V(before, "rial")}
        else:
            text += "."
        findings.append(Finding(INFO if pct is None or abs(pct) < 25 else WARN, text, vals, weight=30))
        hist = [Decimal(r["amount_rial"]) for r in spend
                if (r["year"], r["month"]) < key and r["has_data"]][-6:]
        if len(hist) >= 3 and not prog:
            avg = sum(hist) / len(hist)
            d = change(float(amount), float(avg))
            if d is not None and abs(d) >= 50:
                findings.append(Finding(
                    WARN if d > 0 else INFO,
                    f"خرید این ماه {{p}} {trend_word(d, up='بیشتر', down='کمتر')} از میانگین "
                    f"{len(hist)} ماه قبل ({{a}}) بود.",
                    {"p": V(abs(d), "percent"), "a": V(avg, "rial")}, weight=27))
    else:
        findings.append(Finding(INFO, "این ماه سفارش خریدی ثبت نشده است.", weight=20))

    # Who and what the month's money went to.
    orders = [o for o in PurchaseOrder.objects.exclude(status=PurchaseOrder.Status.CANCELLED)
              .select_related("supplier", "material") if month_key(o.ordered_on) == key]
    if orders and amount:
        sup: dict[str, Decimal] = {}
        mat: dict[str, Decimal] = {}
        for o in orders:
            sup[o.supplier.name_fa] = sup.get(o.supplier.name_fa, ZERO) + o.total_rial
            mat[o.material.name_fa] = mat.get(o.material.name_fa, ZERO) + o.total_rial
        top_s = sorted(sup.items(), key=lambda kv: -kv[1])
        top_m = sorted(mat.items(), key=lambda kv: -kv[1])[:3]
        share = float(top_s[0][1] / amount * 100)
        findings.append(Finding(
            INFO, "بیشترین خرید: " + "، ".join(f"«{n}» ({{m{i}}})" for i, (n, _) in enumerate(top_m))
            + f"؛ بزرگ‌ترین تامین‌کننده «{top_s[0][0]}» با {{s}} از خرید ماه.",
            {**{f"m{i}": V(v, "rial") for i, (_, v) in enumerate(top_m)}, "s": V(share, "percent")},
            weight=15))
        if share >= 60 and len(orders) >= 3:
            findings.append(Finding(
                WARN, f"بیش از {{s}} خرید ماه از یک تامین‌کننده («{top_s[0][0]}») بود.",
                {"s": V(share, "percent")}, weight=24,
                action="برای همین کالاها از دست‌کم یک تامین‌کننده‌ی دیگر استعلام بگیرید."))

    # Prices that went up.
    rises = [r for r in price_history.increases(months=2, limit=20)
             if (r["change_pct"] or 0) >= PRICE_RISE_PCT]
    if rises:
        top = rises[:4]
        findings.append(Finding(
            BAD if top[0]["change_pct"] >= 20 else WARN,
            "افزایش قیمت خرید: " + "، ".join(
                f"«{r['material']}» ({{r{i}}})" for i, r in enumerate(top)) + ".",
            {f"r{i}": V(r["change_pct"], "percent") for i, r in enumerate(top)},
            weight=33 + min(top[0]["change_pct"] / 5, 10),
            action="پیش از سفارش بعدی این کالاها، قیمت را با تامین‌کننده‌های دیگر مقایسه و مذاکره کنید."))
        table.append({"label": "کالای با افزایش قیمت (≥۵٪)", "now": V(len(rises)), "before": V(None),
                      "change": V(None, "percent"), "higher_is_good": False})

    # Requests nobody has turned into an order.
    open_req = PurchaseRequest.objects.filter(status__in=[
        PurchaseRequest.Status.OPEN, PurchaseRequest.Status.QUOTING, PurchaseRequest.Status.AWARDED])
    late_req = [r for r in open_req.select_related("material")
                if (r.needed_by and r.needed_by < as_of)
                or (r.requested_on and r.requested_on < as_of - timedelta(days=REQUEST_LATE_DAYS))]
    if open_req.exists():
        stats.append({"label": "درخواست باز", "value": V(open_req.count())})
    if late_req:
        past_need = [r for r in late_req if r.needed_by and r.needed_by < as_of]
        names = sorted({r.material.name_fa for r in late_req if r.material_id})[:4]
        findings.append(Finding(
            BAD if past_need else WARN,
            "{n} درخواست خرید بیش از " f"{REQUEST_LATE_DAYS} روز" " بدون سفارش مانده"
            + ("؛ {m} تا از تاریخ نیازشان هم گذشته" if past_need else "")
            + (f" (از جمله {'، '.join(f'«{n}»' for n in names)})" if names else "") + ".",
            {"n": V(len(late_req)), "m": V(len(past_need))}, weight=36 if past_need else 26,
            action="درخواست‌های مانده را تعیین تکلیف کنید: استعلام، سفارش یا لغو."))

    # Orders placed but not delivered.
    open_orders = PurchaseOrder.objects.filter(status__in=[
        PurchaseOrder.Status.PENDING, PurchaseOrder.Status.BUYING,
        PurchaseOrder.Status.PRODUCING, PurchaseOrder.Status.SHIPPED])
    late_orders = [o for o in open_orders.select_related("supplier")
                   if o.ordered_on and o.ordered_on < as_of - timedelta(days=ORDER_LATE_DAYS)]
    if late_orders:
        value = sum((o.total_rial for o in late_orders), ZERO)
        sups = sorted({o.supplier.name_fa for o in late_orders})[:3]
        findings.append(Finding(
            WARN, f"{{n}} سفارش خرید به ارزش {{a}} بیش از {ORDER_LATE_DAYS} روز است تحویل نشده "
                  f"({'، '.join(f'«{s}»' for s in sups)}).",
            {"n": V(len(late_orders)), "a": V(value, "rial")}, weight=30,
            action="وضعیت تحویل را از تامین‌کننده بپرسید و تاریخ تازه ثبت کنید."))

    # Foreign files nobody has touched.
    try:
        st = stalled.build(min_days=0, today=as_of)
    except Exception:  # foreign module not in use here
        st = None
    if st and st["counts"].get("danger"):
        worst = [r for r in st["rows"] if r["level"] == "danger"][:3]
        findings.append(Finding(
            BAD, "{n} پرونده‌ی خرید خارجی بیش از " f"{st['bands']['danger_after']} روز" " بدون اقدام مانده"
            + (" (" + "، ".join(f"«{r['file_no'] or r['goods'] or r['supplier']}»" for r in worst) + ")" if worst else "")
            + ".", {"n": V(st["counts"]["danger"])}, weight=35,
            action="مسئول هر پرونده اقدام بعدی را ثبت کند."))

    out = _section("commercial", "بازرگانی", findings, stats)
    out["table"] = table
    return out
