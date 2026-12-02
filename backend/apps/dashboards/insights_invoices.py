"""
تحلیل فروش از روی فاکتورها: who bought, what, at what price, and whether it was paid.

The «فروش» section of the smart analysis reads the monthly sales entry (the
figures the dashboards and targets use). This one reads the issued invoices
themselves (فروش ۲, imported from آرپا), which carry what a monthly total
cannot: each customer, each product, each price and each due date. That is
where the questions a manager asks after «how much did we sell?» get answered:
on whom does the month depend, who stopped buying, which product moved, did
the price hold, and what is overdue.

Same contract as :mod:`apps.dashboards.insights`: every sentence is a
comparison computed here, numbers travel beside the text, and a finding may
carry an ``action``, the next step a manager would take on it.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone

from apps.core import jalali
from apps.dashboards.insights import (
    BAD, GOOD, INFO, WARN, Ctx, Finding, V, _progress, _section, _unusual, change, trend_word,
)

ZERO = Decimal(0)
#: A customer who bought in any of these many months before and not in this one has «stopped».
LAPSE_LOOKBACK = 3
#: The top customer's share above which the month leans on one buyer.
ONE_CUSTOMER_SHARE = 25
#: The top five's share above which the month leans on a few buyers.
FIVE_CUSTOMER_SHARE = 60


def _month_bounds(jy: int, jm: int) -> tuple[date, date]:
    return jalali.to_gregorian(jy, jm, 1), jalali.to_gregorian(jy, jm, jalali.month_days(jy, jm))


def _shift(jy: int, jm: int, by: int) -> tuple[int, int]:
    n = jy * 12 + (jm - 1) + by
    return n // 12, n % 12 + 1


def family(product_name: str) -> str:
    """«79 - 36 - ساده» → «رول ۷۹ ساده»: the width and whether it is printed."""
    head = (product_name or "").split(" - ")[0].strip()
    kind = "چاپی" if "چاپ" in (product_name or "") else "ساده"
    return f"{head} {kind}".strip() if head.isdigit() else (product_name or "سایر")


class Month:
    """One month (or the first `days` of it) of issued invoices, read once."""

    def __init__(self, jy: int, jm: int, channels: list[str] | None, days: int | None = None):
        from apps.sales2.models import SalesDocument, SalesDocumentLine

        start, end = _month_bounds(jy, jm)
        if days is not None:
            end = min(end, start + timedelta(days=days - 1))
        self.start, self.end = start, end
        docs = SalesDocument.objects.counted().filter(
            status=SalesDocument.Status.ISSUED, doc_date__gte=start, doc_date__lte=end)
        if channels is not None:
            docs = docs.filter(channel__in=channels)
        inv = docs.filter(kind=SalesDocument.Kind.INVOICE)
        ret = docs.filter(kind=SalesDocument.Kind.RETURN)

        self.returns = ret.aggregate(s=Sum("net_rial"))["s"] or ZERO
        self.invoiced = inv.aggregate(s=Sum("net_rial"))["s"] or ZERO
        self.net = self.invoiced - self.returns
        self.count = inv.count()

        self.customers: dict[int, list] = {}          # id -> [name, net]
        for cid, name, net in inv.values_list("customer_id", "customer__name_fa", "net_rial"):
            row = self.customers.setdefault(cid, [name or "—", ZERO])
            row[1] += net or ZERO
        self.people: dict[str, Decimal] = defaultdict(lambda: ZERO)
        #: Invoices nobody is named on — not a person to rank, a gap in the data.
        self.unassigned = ZERO
        for name, net in inv.values_list("salesperson__full_name_fa", "net_rial"):
            if name:
                self.people[name] += net or ZERO
            else:
                self.unassigned += net or ZERO
        self.credit = inv.filter(settlement="credit").aggregate(s=Sum("net_rial"))["s"] or ZERO
        agg = inv.aggregate(d=Sum("discount_rial"), g=Sum("subtotal_rial"))
        self.discount, self.gross = agg["d"] or ZERO, agg["g"] or ZERO
        self.channels: dict[str, Decimal] = defaultdict(lambda: ZERO)
        for ch, net in inv.values_list("channel", "net_rial"):
            self.channels[ch or ""] += net or ZERO
        # The month's last 7 days: a month sold in its final week is a push
        # to make the number, not a steady flow.
        self.last_week = inv.filter(doc_date__gte=end - timedelta(days=6)) \
            .aggregate(s=Sum("net_rial"))["s"] or ZERO

        self.products: dict[str, list] = {}          # family -> [qty in rolls, net]
        self.prices: dict[str, list] = {}            # product -> [qty, net] for unit prices
        lines = SalesDocumentLine.objects.filter(document__in=inv)
        for name, unit, qty, net in lines.values_list("product_name", "unit", "quantity", "net_rial"):
            fam = self.products.setdefault(family(name), [ZERO, ZERO])
            if unit == "رول":
                fam[0] += qty or ZERO
            fam[1] += net or ZERO
            if unit == "رول" and qty:
                p = self.prices.setdefault(name, [ZERO, ZERO])
                p[0] += qty
                p[1] += net or ZERO

    def rolls(self, width: str) -> Decimal:
        """Rolls sold of one width (57 or 79), printed or not."""
        return sum((q for f, (q, _) in self.products.items() if f.split(" ")[0] == width), ZERO)


def _list(items: list[tuple[str, float]], unit: str, key: str) -> tuple[str, dict]:
    """«الف» ({k0})، «ب» ({k1}) … with the numbers beside the text."""
    text = "، ".join(f"«{n}» ({{{key}{i}}})" for i, (n, _) in enumerate(items))
    return text, {f"{key}{i}": V(float(v), unit) for i, (_, v) in enumerate(items)}


def _overdue(channels: list[str] | None, as_of: date,
             limit: int = 5) -> tuple[Decimal, list[tuple[str, Decimal, int]]]:
    """
    What fell due by `as_of` and is still unpaid: total, and the largest
    debtors with how many days the oldest of their overdue invoices is late.
    Paid means a receipt finance confirmed, allocated to that invoice, the
    rule فروش ۲ › مطالبات uses.
    """
    from apps.sales2 import services
    from apps.sales2.models import ReceiptAllocation, SalesDocument

    inv = SalesDocument.objects.counted().filter(
        status=SalesDocument.Status.ISSUED, kind=SalesDocument.Kind.INVOICE,
        due_date__isnull=False, due_date__lt=as_of)
    if channels is not None:
        inv = inv.filter(channel__in=channels)
    rows = list(inv.values("id", "customer__name_fa", "total_rial", "due_date"))
    if not rows:
        return ZERO, []
    ids = [r["id"] for r in rows]
    paid = dict(
        ReceiptAllocation.objects.filter(invoice_id__in=ids, receipt__in=services.paid_receipts())
        .values("invoice_id").annotate(s=Sum("amount_rial")).values_list("invoice_id", "s"))
    returned = dict(
        SalesDocument.objects.filter(source_id__in=ids, kind=SalesDocument.Kind.RETURN,
                                     status=SalesDocument.Status.ISSUED)
        .values("source_id").annotate(s=Sum("total_rial")).values_list("source_id", "s"))
    total = ZERO
    by_customer: dict[str, list] = {}
    for r in rows:
        left = r["total_rial"] - (paid.get(r["id"]) or ZERO) - (returned.get(r["id"]) or ZERO)
        if left <= 0:
            continue
        total += left
        c = by_customer.setdefault(r["customer__name_fa"] or "—", [ZERO, 0])
        c[0] += left
        c[1] = max(c[1], (as_of - r["due_date"]).days)
    top = sorted(((n, v[0], v[1]) for n, v in by_customer.items()), key=lambda x: -x[1])[:limit]
    return total, top


def _late_reorders(channels: list[str] | None, as_of: date,
                   limit: int = 8) -> list[tuple[str, int, int]]:
    """
    Regular customers (5+ buying days in the last year) whose days since
    their last invoice are past 1.5x their usual gap, but not yet 4x it
    (those have «stopped» and are reported apart). Biggest buyers first:
    (name, days since, usual gap).
    """
    from apps.sales2.models import SalesDocument

    docs = SalesDocument.objects.counted().filter(
        kind=SalesDocument.Kind.INVOICE, status=SalesDocument.Status.ISSUED, customer__isnull=False,
        doc_date__lte=as_of, doc_date__gte=as_of - timedelta(days=365))
    if channels is not None:
        docs = docs.filter(channel__in=channels)
    seen: dict[int, list] = {}
    for cid, name, day, net in docs.order_by("doc_date").values_list(
            "customer_id", "customer__name_fa", "doc_date", "net_rial"):
        r = seen.setdefault(cid, [name, [], ZERO])
        if not r[1] or r[1][-1] != day:
            r[1].append(day)
        r[2] += net or ZERO
    out = []
    for name, days, total in seen.values():
        if len(days) < 5:
            continue
        gaps = sorted((b - a).days for a, b in zip(days, days[1:]))
        usual = gaps[len(gaps) // 2]          # the median gap
        since = (as_of - days[-1]).days
        if usual >= 3 and usual * 1.5 < since < usual * 4:
            out.append((total, name, since, usual))
    out.sort(key=lambda x: -x[0])
    return [(n, s_, u) for _, n, s_, u in out[:limit]]


def has_invoices(jy: int, jm: int) -> bool:
    from apps.sales2.models import SalesDocument

    start, end = _month_bounds(jy, jm)
    return SalesDocument.objects.counted().filter(
        kind=SalesDocument.Kind.INVOICE, status=SalesDocument.Status.ISSUED,
        doc_date__gte=start, doc_date__lte=end).exists()


def analyse_invoices(ctx: Ctx) -> dict | None:
    if ctx.channels == []:
        return None
    jy, jm = ctx.period.jalali_year, ctx.period.jalali_month
    if not has_invoices(jy, jm):
        return None
    prog = _progress(ctx.period)
    # Mid-month, the month so far is set against the same days of the last one.
    days = prog[0] if prog else None
    now = Month(jy, jm, ctx.channels, days)
    before = Month(*_shift(jy, jm, -1), ctx.channels, days)
    findings: list[Finding] = []
    stats: list[dict] = []
    table: list[dict] = []

    def row(label, a, b, unit, higher_is_good=True):
        """A line of the report's table: this month, last month, the change."""
        table.append({"label": label, "now": V(a, unit), "before": V(b, unit),
                      "change": V(None if b is None else change(float(a), float(b)), "percent"),
                      "higher_is_good": higher_is_good})

    pct = change(float(now.net), float(before.net))
    scope = f"در {days} روز اول ماه" if days else "در این ماه"
    stats.append({"label": "فروش فاکتورشده", "value": V(now.net, "rial"), "change": V(pct, "percent")})
    stats.append({"label": "تعداد فاکتور", "value": V(now.count)})
    stats.append({"label": "مشتری فعال", "value": V(len(now.customers))})
    row("فروش خالص فاکتورها", now.net, before.net, "rial")
    row("تعداد فاکتور", now.count, before.count, "number")
    row("مشتری فعال", len(now.customers), len(before.customers), "number")
    avg_now = now.net / now.count if now.count else ZERO
    avg_before = before.net / before.count if before.count else ZERO
    row("میانگین مبلغ هر فاکتور", avg_now, avg_before, "rial")

    if pct is not None:
        findings.append(Finding(
            GOOD if pct >= 0 else BAD,
            f"{scope} {{n}} فاکتور به مبلغ {{a}} صادر شد؛ {{p}} {trend_word(pct)} نسبت به "
            f"{'همین روزهای ' if days else ''}ماه قبل ({{b}}).",
            {"n": V(now.count), "a": V(now.net, "rial"), "p": V(abs(pct), "percent"),
             "b": V(before.net, "rial")},
            weight=34 + min(abs(pct) / 3, 20)))
    # Why it moved: more buyers, or bigger invoices?
    if pct is not None and abs(pct) >= 10 and before.count and now.count:
        c_pct = change(now.count, before.count)
        a_pct = change(float(avg_now), float(avg_before))
        if c_pct is not None and a_pct is not None:
            driver = "تعداد فاکتورها" if abs(c_pct) >= abs(a_pct) else "مبلغ هر فاکتور"
            findings.append(Finding(
                INFO, f"عامل اصلی این تغییر «{driver}» بود: تعداد فاکتور {{c}} {trend_word(c_pct)} و "
                      f"میانگین هر فاکتور {{d}} {trend_word(a_pct)} داشت.",
                {"c": V(abs(c_pct), "percent"), "d": V(abs(a_pct), "percent")}, weight=31))

    # Six-month context (whole months only).
    if not prog:
        series = [float(Month(*_shift(jy, jm, -k), ctx.channels).net) for k in range(6, 0, -1)]
        findings += _unusual(series + [float(now.net)], "فروش فاکتورشده", "rial")
        hist = [x for x in series if x]
        if len(hist) >= 3:
            avg = sum(hist) / len(hist)
            d = change(float(now.net), avg)
            if d is not None and abs(d) >= 15:
                findings.append(Finding(
                    GOOD if d > 0 else WARN,
                    f"فروش فاکتورشده {{p}} {trend_word(d, up='بالاتر', down='پایین‌تر')} از میانگین "
                    f"{len(hist)} ماه قبل ({{a}}) است.",
                    {"p": V(abs(d), "percent"), "a": V(avg, "rial")}, weight=24))

    # -- customers -------------------------------------------------------------
    ranked = sorted(now.customers.items(), key=lambda kv: -kv[1][1])
    if ranked and now.net > 0:
        top1 = float(ranked[0][1][1] / now.net * 100)
        top5 = float(sum(v[1] for _, v in ranked[:5]) / now.net * 100)
        stats.append({"label": "سهم ۵ مشتری اول", "value": V(top5, "percent")})
        text, vals = _list([(v[0], v[1]) for _, v in ranked[:5]], "rial", "t")
        findings.append(Finding(INFO, "بزرگ‌ترین خریداران: " + text + ".", vals, weight=14))
        if top1 >= ONE_CUSTOMER_SHARE or top5 >= FIVE_CUSTOMER_SHARE:
            findings.append(Finding(
                WARN, f"فروش ماه به چند مشتری وابسته است: «{ranked[0][1][0]}» به تنهایی {{a}} و "
                      "پنج مشتری اول {b} فروش را ساخته‌اند.",
                {"a": V(top1, "percent"), "b": V(top5, "percent")}, weight=33,
                action="برای کم کردن ریسک، فروش به مشتری‌های متوسط و مشتری‌های غیرفعال را هدف بگذارید."))

    # New customers: no invoice at all before this month.
    from apps.sales2.models import SalesDocument
    earlier = set(SalesDocument.objects.counted().filter(
        kind=SalesDocument.Kind.INVOICE, status=SalesDocument.Status.ISSUED,
        customer_id__in=list(now.customers), doc_date__lt=now.start,
    ).values_list("customer_id", flat=True))
    new = [cid for cid in now.customers if cid not in earlier]
    if new:
        new_net = sum((now.customers[c][1] for c in new), ZERO)
        findings.append(Finding(
            GOOD, "{n} مشتری جدید اولین خرید خود را انجام دادند ({a}، {p} فروش ماه).",
            {"n": V(len(new)), "a": V(new_net, "rial"),
             "p": V(float(new_net / now.net * 100) if now.net else 0, "percent")}, weight=22))
    row("مشتری جدید", len(new), None, "number")

    # Stopped buying: bought in the last few months, nothing this month.
    if not prog:
        regular: dict[int, list] = {}
        for k in range(1, LAPSE_LOOKBACK + 1):
            for cid, (name, net) in Month(*_shift(jy, jm, -k), ctx.channels).customers.items():
                r = regular.setdefault(cid, [name, ZERO, 0])
                r[1] += net
                r[2] += 1
        lapsed = sorted(((v[0], v[1] / LAPSE_LOOKBACK, v[2]) for cid, v in regular.items()
                         if cid not in now.customers and v[2] >= 2), key=lambda x: -x[1])
        if lapsed:
            at_risk = sum((x[1] for x in lapsed), ZERO)
            text, vals = _list([(n, a) for n, a, _ in lapsed[:5]], "rial", "l")
            findings.append(Finding(
                BAD if at_risk >= now.net * Decimal("0.1") else WARN,
                f"{{n}} مشتری که در {LAPSE_LOOKBACK} ماه قبل مرتب خرید می‌کردند این ماه فاکتوری "
                "نداشتند؛ میانگین خرید ماهانه‌شان روی هم {a} بود. مهم‌ترین‌ها (میانگین ماهانه): " + text + ".",
                {"n": V(len(lapsed)), "a": V(at_risk, "rial"), **vals}, weight=39,
                action="کارشناس هر کدام همین هفته تماس بگیرد و علت را در CRM ثبت کند."))

    # Still buying, but far less: a big customer at under half its usual month.
    if not prog:
        usual: dict[int, list] = {}
        for k in range(1, LAPSE_LOOKBACK + 1):
            for cid, (name, net) in Month(*_shift(jy, jm, -k), ctx.channels).customers.items():
                r = usual.setdefault(cid, [name, ZERO])
                r[1] += net
        shrinking = sorted(
            ((v[0], v[1] / LAPSE_LOOKBACK, now.customers[cid][1]) for cid, v in usual.items()
             if cid in now.customers and v[1] / LAPSE_LOOKBACK >= now.net * Decimal("0.02")
             and now.customers[cid][1] < v[1] / LAPSE_LOOKBACK * Decimal("0.5")),
            key=lambda x: -(x[1] - x[2]))
        if shrinking:
            gap = sum((a - b for _, a, b in shrinking), ZERO)
            text = "، ".join(f"«{n}» (از {{u{i}}} به {{c{i}}})" for i, (n, _, _) in enumerate(shrinking[:4]))
            vals = {**{f"u{i}": V(a, "rial") for i, (_, a, _) in enumerate(shrinking[:4])},
                    **{f"c{i}": V(c, "rial") for i, (_, _, c) in enumerate(shrinking[:4])}}
            findings.append(Finding(
                WARN, "{n} مشتری بزرگ هنوز خرید می‌کنند ولی کمتر از نصف میانگین ۳ ماه قبلشان؛ "
                      "روی هم {g} کمتر. مهم‌ترین‌ها: " + text + ".",
                {"n": V(len(shrinking)), "g": V(gap, "rial"), **vals}, weight=29,
                action="علت کم شدن خرید (رقیب، قیمت، کیفیت یا موجودی) را از خود مشتری بپرسید و در CRM ثبت کنید."))

    # Past their usual buying cycle: the next order is late.
    late = _late_reorders(ctx.channels, min(now.end, timezone.localdate()))
    if late:
        text = "، ".join(f"«{n}» ({{d{i}}} روز، معمولاً هر {{e{i}}} روز)" for i, (n, _, _) in enumerate(late[:5]))
        vals = {**{f"d{i}": V(d) for i, (_, d, _) in enumerate(late[:5])},
                **{f"e{i}": V(e) for i, (_, _, e) in enumerate(late[:5])}}
        findings.append(Finding(
            WARN, "{n} مشتری دائمی از فاصله‌ی معمول بین دو خریدشان گذشته‌اند و هنوز سفارش نداده‌اند: "
                  + text + ".",
            {"n": V(len(late)), **vals}, weight=26,
            action="پیش از اینکه سراغ رقیب بروند، کارشناس هر کدام تماس بگیرد و پیش‌فاکتور بفرستد."))

    # -- salespeople -----------------------------------------------------------
    if now.net > 0 and now.unassigned >= now.invoiced * Decimal("0.1"):
        findings.append(Finding(
            WARN, "{p} فروش ماه ({a}) روی فاکتورهایی است که کارشناس فروش ندارند؛ "
                  "رتبه‌بندی کارشناسان بدون آن‌ها است.",
            {"p": V(float(now.unassigned / now.invoiced * 100), "percent"), "a": V(now.unassigned, "rial")},
            weight=21, action="کارشناس این فاکتورها در آرپا ثبت شود تا عملکرد هر نفر درست دیده شود."))
    if len(now.people) > 1:
        top = sorted(now.people.items(), key=lambda kv: -kv[1])[:3]
        text, vals = _list(top, "rial", "s")
        findings.append(Finding(INFO, "بیشترین فروش کارشناسان: " + text + ".", vals, weight=12))
        deltas = [(now.people.get(n, ZERO) - before.people.get(n, ZERO), n)
                  for n in set(now.people) | set(before.people)
                  if max(now.people.get(n, ZERO), before.people.get(n, ZERO)) >= now.net * Decimal("0.03")]
        if deltas and before.net:
            d, name = min(deltas)
            if d < 0:
                # No name on a fall: said to the manager, not to the team.
                findings.append(Finding(
                    WARN, "فروش یکی از کارشناسان این ماه کم بود — از {b} به {a}.",
                    {"a": V(now.people.get(name, ZERO), "rial"), "b": V(before.people.get(name, ZERO), "rial")},
                    weight=24, action="مدیر فروش جداگانه با او پیش‌فاکتورهای باز و مشتری‌های از‌دست‌رفته را مرور کند."))
            d, name = max(deltas)
            if d > 0:
                findings.append(Finding(
                    GOOD, f"بیشترین رشد بین کارشناسان: «{name}» — از {{b}} به {{a}}.",
                    {"a": V(now.people.get(name, ZERO), "rial"), "b": V(before.people.get(name, ZERO), "rial")},
                    weight=18))

    # -- products ----------------------------------------------------------------
    fams = sorted(now.products.items(), key=lambda kv: -kv[1][1])
    if fams and now.net > 0:
        text, vals = _list([(f, v[1] / now.net * 100) for f, v in fams[:4]], "percent", "f")
        findings.append(Finding(INFO, "سهم محصولات از فروش: " + text + ".", vals, weight=11))
        moves = []
        for f in set(now.products) | set(before.products):
            a, b = now.products.get(f, [ZERO, ZERO])[1], before.products.get(f, [ZERO, ZERO])[1]
            if max(a, b) >= now.net * Decimal("0.05"):
                moves.append((a - b, f, a, b))
        if moves:
            d, f, a, b = min(moves)
            if d < 0 and b:
                findings.append(Finding(
                    WARN, f"بیشترین افت محصول: «{f}» — از {{b}} به {{a}} ({{p}} کاهش).",
                    {"a": V(a, "rial"), "b": V(b, "rial"), "p": V(abs(change(float(a), float(b)) or 0), "percent")},
                    weight=25))
    # Price per roll of the best sellers, against last month.
    price_moves = []
    for name, (q, net) in now.prices.items():
        pq, pn = before.prices.get(name, [ZERO, ZERO])
        if q >= 100 and pq >= 100 and pn:
            p_now, p_before = net / q, pn / pq
            c = change(float(p_now), float(p_before))
            if c is not None and abs(c) >= 3:
                price_moves.append((net, name, c, p_now, p_before))
    if price_moves:
        price_moves.sort(reverse=True)
        falls = [m for m in price_moves[:8] if m[2] < 0]
        rises = [m for m in price_moves[:8] if m[2] > 0]
        for group, tone, word in ((falls, WARN, "کاهش"), (rises, INFO, "افزایش")):
            if group:
                _, name, c, p_now, p_before = group[0]
                findings.append(Finding(
                    tone, f"میانگین قیمت فروش هر رول «{name}» {{p}} {word} یافت (از {{b}} به {{a}}).",
                    {"p": V(abs(c), "percent"), "a": V(p_now, "rial"), "b": V(p_before, "rial")},
                    weight=26 if tone == WARN else 16,
                    action="تخفیف‌ها و قیمت این محصول را با لیست قیمت ماه مقایسه کنید." if tone == WARN else None))

    # Rolls sold, all widths.
    rolls_now = sum((q for q, _ in now.products.values()), ZERO)
    rolls_before = sum((q for q, _ in before.products.values()), ZERO)
    if rolls_now:
        row("رول فروخته‌شده", rolls_now, rolls_before or None, "number")
        r_pct = change(float(rolls_now), float(rolls_before))
        if r_pct is not None and pct is not None and abs(r_pct) >= 10 and abs(r_pct - pct) >= 10:
            why = ("یعنی قیمت هر رول یا سهم رول‌های گران‌تر بالا رفته." if pct > r_pct
                   else "یعنی رول ارزان‌تر یا با تخفیف بیشتر فروخته شده.")
            findings.append(Finding(
                INFO, f"تعداد رول فروخته‌شده {{r}} {trend_word(r_pct)} داشت ولی مبلغ فروش {{p}} "
                      f"{trend_word(pct)}؛ " + why,
                {"r": V(abs(r_pct), "percent"), "p": V(abs(pct), "percent")}, weight=24))

    # Discount given, against last month.
    if now.gross:
        disc = float(now.discount / now.gross * 100)
        disc_before = float(before.discount / before.gross * 100) if before.gross else None
        row("میانگین تخفیف", disc, disc_before, "percent", higher_is_good=False)
        if disc_before is not None and disc - disc_before >= 1.5:
            findings.append(Finding(
                WARN, "میانگین تخفیف به {a} رسید ({d} واحد درصد بیشتر از ماه قبل).",
                {"a": V(disc, "percent"), "d": V(disc - disc_before, "pp")}, weight=27,
                action="تخفیف‌های بالای سقف را با مدیر فروش مرور کنید؛ هر تخفیف ویژه دلیل ثبت‌شده داشته باشد."))

    # Sold in the last week: a month made at the end.
    if not prog and now.net > 0:
        tail = float(now.last_week / now.net * 100)
        row("فروش هفته‌ی آخر ماه", tail,
            float(before.last_week / before.net * 100) if before.net else None, "percent")
        if tail >= 40:
            findings.append(Finding(
                WARN, "{p} فروش ماه در ۷ روز آخر آن ثبت شد؛ فروش به جای جریان یکنواخت، آخر ماه فشرده شده.",
                {"p": V(tail, "percent")}, weight=22,
                action="تارگت هفتگی بگذارید تا فروش در طول ماه پخش شود و تولید و ارسال آخر ماه قفل نشود."))

    # Channel mix: which way the month moved.
    if ctx.channels is None and len(now.channels) > 1 and before.net > 0 and now.net > 0:
        from apps.sales.models import SalesChannel

        labels = dict(SalesChannel.choices)
        moves = []
        for ch in set(now.channels) | set(before.channels):
            a_sh = float(now.channels.get(ch, ZERO) / now.net * 100)
            b_sh = float(before.channels.get(ch, ZERO) / before.net * 100)
            moves.append((a_sh - b_sh, labels.get(ch, ch or "بدون کانال"), a_sh))
        d, label, share = max(moves, key=lambda m: abs(m[0]))
        if abs(d) >= 8:
            findings.append(Finding(
                INFO, f"سهم «{label}» از فروش به {{s}} رسید ({{d}} واحد درصد {trend_word(d)}).",
                {"s": V(share, "percent"), "d": V(abs(d), "pp")}, weight=17))

    # -- terms and money ---------------------------------------------------------
    if now.net > 0:
        credit = float(now.credit / now.invoiced * 100) if now.invoiced else 0
        credit_before = float(before.credit / before.invoiced * 100) if before.invoiced else None
        row("سهم فروش اعتباری", credit, credit_before, "percent", higher_is_good=False)
        if credit_before is not None and credit - credit_before >= 10:
            findings.append(Finding(
                WARN, "سهم فروش اعتباری به {a} رسید ({d} واحد درصد بیشتر از ماه قبل).",
                {"a": V(credit, "percent"), "d": V(credit - credit_before, "pp")}, weight=28,
                action="سقف اعتبار مشتری‌های بزرگ و سررسیدها را کنترل کنید."))
    if now.returns:
        r = float(now.returns / now.invoiced * 100) if now.invoiced else 0
        findings.append(Finding(WARN if r >= 3 else INFO, "مرجوعی {a} بود، معادل {p} فروش.",
                                {"a": V(now.returns, "rial"), "p": V(r, "percent")}, weight=20 if r >= 3 else 8))

    from apps.dashboards.insights import SHOW_RECEIVABLES

    as_of = min(timezone.localdate(), _month_bounds(jy, jm)[1] + timedelta(days=1))
    overdue, debtors = _overdue(ctx.channels, as_of) if SHOW_RECEIVABLES else (ZERO, [])
    if overdue > 0:
        stats.append({"label": "سررسید گذشته", "value": V(overdue, "rial")})
        text, vals = _list([(n, v) for n, v, _ in debtors], "rial", "o")
        late = max((d for _, _, d in debtors), default=0)
        findings.append(Finding(
            BAD if overdue >= now.net * Decimal("0.3") else WARN,
            f"طبق تسویه‌های آرپا، تا {jalali.format_day(*jalali.from_gregorian(as_of))} "
            "{a} از فاکتورهای سررسیدشده وصول نشده است. بیشترین بدهی سررسیدگذشته: " + text + ".",
            {"a": V(overdue, "rial"), **vals}, weight=41,
            action=f"پیگیری وصول از این مشتری‌ها؛ قدیمی‌ترین بدهی {late} روز از سررسیدش گذشته است."))

    from apps.sales2 import kpis
    k = kpis.month(jy, jm)
    if k.get("proformas"):
        conv = k.get("conversion_pct") or 0
        findings.append(Finding(
            GOOD if conv >= 60 else WARN if conv >= 35 else BAD,
            "از {n} پیش‌فاکتور این ماه {c} تا به فاکتور تبدیل شد ({p})"
            + ("؛ به‌طور میانگین {d} روز بعد." if k.get("avg_conversion_days") is not None else "."),
            {"n": V(k["proformas"]), "c": V(k["converted"]), "p": V(conv, "percent"),
             "d": V(k.get("avg_conversion_days"))}, weight=23 if conv >= 35 else 32,
            action=None if conv >= 60 else "پیش‌فاکتورهای باز را با کارشناس‌ها مرور کنید؛ هر کدام یک قدم بعدی و تاریخ بگیرد."))
    if SHOW_RECEIVABLES and k.get("on_time_pct") is not None:
        on_time = k["on_time_pct"]
        findings.append(Finding(
            GOOD if on_time >= 80 else WARN if on_time >= 50 else BAD,
            "از فاکتورهایی که این ماه سررسید داشتند {p} به موقع وصول شد.",
            {"p": V(on_time, "percent")}, weight=21 if on_time >= 50 else 35))
    if k.get("repeat_pct") is not None:
        row("خرید تکراری (مشتری‌های ۶ ماه اخیر)", k["repeat_pct"], None, "percent")
    try:
        idle = kpis.deals_without_next_action()
    except Exception:  # CRM not set up: not a reason to drop the section
        idle = 0
    if idle:
        findings.append(Finding(
            WARN, "{n} فرصت فروش باز در CRM هیچ کار بعدی (وظیفه‌ی باز) ندارد.",
            {"n": V(idle)}, weight=19, action="برای هر فرصت باز یک وظیفه با تاریخ تعیین شود."))

    out = _section("invoices", "فروش — تحلیل فاکتورهای آرپا", findings, stats)
    out["table"] = table
    out["note"] = "منبع: فروش از آرپا — فاکتورهای صادرشده و مرجوعی‌ها؛ برگه‌های ابطال‌شده حساب نمی‌شوند."
    out["_month"] = now
    return out
