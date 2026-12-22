"""
داشبورد فروش ۲ — everything the channel dashboards draw, from آرپا only.

The old sales dashboard (فروش ۱) read the hand-entered weekly sheets. This one
reads what accounting actually booked: the آرپا invoices and returns brought
into فروش ۲, the receipts finance confirmed, the CEO's targets and the calls
logged in CRM. Nothing from the data-entry sheets.

Channels: an invoice with no channel is «فروش بدون بازاریاب»; management
counts it as فروش همکار, so here an empty channel *is* همکار.

One call returns the whole page for one channel and one range of Jalali
months, plus the same headline figures for the range just before it. Passing
`rep` narrows every figure to one کارشناس — that is the drill-down popup.

Done in Python over one fetch of the range's invoices: about a thousand rows,
and every chart is a different grouping of the same rows.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Case, Count, DecimalField, ExpressionWrapper, F, Max, Min, Sum, When

from apps.core import jalali
from apps.sales2 import services
from apps.sales2.models import ReceiptAllocation, SalesDocument, SalesDocumentLine

Kind = SalesDocument.Kind
Status = SalesDocument.Status
ZERO = Decimal(0)

CHANNELS = ("team", "b2b", "organizational")
CHANNEL_LABELS = {"team": "فروش همکار", "b2b": "فروش B2B", "organizational": "فروش بانکی"}
#: Channels whose sales are counted as «مبلغ برگه» (`total_rial`), exactly
#: as فروش ۱ enters and checks them against آرپا; همکار stays «مبلغ فروش»
#: (net). «مبلغ برگه» is VAT included on دفتر اصلی and equal to the net on
#: رول مارکت, which charges no VAT — so a B2B/بانکی sale carries VAT only when
#: it was booked in دفتر اصلی. Every «فروش» figure below — `net_rial` in the
#: rows — is on this basis, so B2B here is the same number as in فروش ۱.
#: Margin and cost coverage stay on the VAT-free figure (`pure_net`).
GROSS_CHANNELS = ("b2b", "organizational")
_SALE = Case(When(channel__in=GROSS_CHANNELS, then=F("total_rial")), default=F("net_rial"))
_LINE_SALE = Case(When(document__channel__in=GROSS_CHANNELS, then=F("total_rial")),
                  default=F("net_rial"))
#: Under this share of sales carrying a cost, a margin would be a guess.
MIN_COST_COVERAGE = 50.0


def effective_channel(ch: str) -> str:
    return ch if ch in CHANNELS else "team"


def _pct(a, b):
    return round(float(a) / float(b) * 100, 1) if b else None


def _f(v) -> float:
    return float(v or 0)


@dataclass(frozen=True)
class Range:
    fy: int
    fm: int
    ty: int
    tm: int
    #: Cut the range short — the previous range of one still running.
    upto: date | None = None

    @property
    def start(self) -> date:
        return jalali.to_gregorian(self.fy, self.fm, 1)

    @property
    def end(self) -> date:
        full = jalali.to_gregorian(self.ty, self.tm, jalali.month_days(self.ty, self.tm))
        return min(full, self.upto) if self.upto else full

    def months(self) -> list[tuple[int, int]]:
        out, y, m = [], self.fy, self.fm
        while (y, m) <= (self.ty, self.tm):
            out.append((y, m))
            y, m = (y, m + 1) if m < 12 else (y + 1, 1)
        return out

    def previous(self) -> "Range":
        n = len(self.months())
        y, m = self.fy, self.fm
        for _ in range(n):
            y, m = (y, m - 1) if m > 1 else (y - 1, 12)
        ey, em = (self.fy, self.fm - 1) if self.fm > 1 else (self.fy - 1, 12)
        prev = Range(y, m, ey, em)
        # A range still running (this month, day 17) is compared with the same
        # number of days of the one before — not with all of it, which made
        # every month look like a collapse until its last day.
        today = date.today()
        if self.start <= today < self.end:
            return Range(y, m, ey, em, prev.start + (today - self.start))
        return prev

    def label(self) -> str:
        a = f"{jalali_month_name(self.fm)} {self.fy}"
        b = f"{jalali_month_name(self.tm)} {self.ty}"
        out = a if (self.fy, self.fm) == (self.ty, self.tm) else f"{a} تا {b}"
        if self.upto:
            _, um, ud = jalali.from_gregorian(self.upto)
            out += f" (تا {ud} {jalali_month_name(um)})"
        return out


MONTHS_FA = ("فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
             "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند")


def jalali_month_name(m: int) -> str:
    return MONTHS_FA[m - 1]


def _counted():
    """
    `SalesDocument.objects.counted()`, with its exclusions resolved once.

    `counted()` matches every document against آرپا's not-counted invoices
    through a computed string — fine for one list, seconds per query here,
    where a page runs a dozen. The excluded set is small: fetch it, then
    exclude by plain `external_ref IN (...)`.
    """
    from django.db.models import Q

    from apps.crm.models import NOT_COUNTED, SalesInvoice

    refs = [f"arpa:{c}" for c in SalesInvoice.objects.filter(
        Q(review__in=NOT_COUNTED) | Q(is_intercompany=True)).values_list("code", flat=True)]
    return SalesDocument.objects.exclude(external_ref__in=refs).exclude(customer__is_intercompany=True)


# ---------------------------------------------------------------------------
# The rows every chart is built from
# ---------------------------------------------------------------------------
def _docs(kind, start: date, end: date, channel: str, rep: int | None, province: int | None):
    qs = _counted().filter(
        kind=kind, status=Status.ISSUED, doc_date__gte=start, doc_date__lte=end)
    if channel == "team":
        qs = qs.exclude(channel__in=("b2b", "organizational"))
    elif channel in CHANNELS:
        qs = qs.filter(channel=channel)
    if rep:
        qs = qs.filter(salesperson_id=rep)
    if province:
        qs = qs.filter(customer__province_id=province)
    return qs


INV_FIELDS = ("id", "number", "doc_date", "channel", "salesperson_id",
              "salesperson__full_name_fa", "customer_id", "customer__name_fa",
              "customer__province_id", "customer__province__name_fa",
              "net_rial", "total_rial", "cost_rial")


def _rows(qs) -> list[dict]:
    """Invoice rows, `net_rial` on the channel's basis (see `GROSS_CHANNELS`)."""
    out = list(qs.values(*INV_FIELDS))
    for i in out:
        i["pure_net"] = i["net_rial"]
        if i["channel"] in GROSS_CHANNELS:
            i["net_rial"] = i["total_rial"]
    return out


def _invoices(start, end, channel, rep, province) -> list[dict]:
    return _rows(_docs(Kind.INVOICE, start, end, channel, rep, province))


def _first_purchase(customer_ids) -> dict[int, date]:
    return {
        r["customer_id"]: r["f"]
        for r in _counted()
        .filter(kind=Kind.INVOICE, status=Status.ISSUED, customer_id__in=customer_ids)
        .values("customer_id").annotate(f=Min("doc_date"))
    }


_COST = ExpressionWrapper(F("unit_cost_rial") * F("quantity"),
                          output_field=DecimalField(max_digits=24, decimal_places=2))


def _line_costs(inv_ids) -> dict[int, tuple[Decimal, Decimal]]:
    """Per invoice: (net of the lines that carry a cost, their cost)."""
    out = {}
    for r in (SalesDocumentLine.objects.filter(document_id__in=inv_ids, unit_cost_rial__gt=0)
              .values("document_id").annotate(n=Sum("net_rial"), c=Sum(_COST))):
        out[r["document_id"]] = (r["n"] or ZERO, r["c"] or ZERO)
    return out


def _collected(start, end, inv_filter) -> dict[int, Decimal]:
    """Confirmed money received in the range, per invoice it was allocated to."""
    out: dict[int, Decimal] = defaultdict(lambda: ZERO)
    qs = ReceiptAllocation.objects.filter(
        receipt__in=services.paid_receipts(),
        receipt__received_on__gte=start, receipt__received_on__lte=end,
        invoice__in=inv_filter,
    ).values("invoice_id", "invoice__salesperson_id").annotate(s=Sum("amount_rial"))
    for r in qs:
        out[r["invoice__salesperson_id"]] += r["s"] or ZERO
    return out


def _receivables(end, inv_filter, by: str = "salesperson_id") -> dict[int, Decimal]:
    """
    What is still owed, per rep (or customer), as of the range's end — the
    ledger's figure (apps.sales2.owed), the same as فروش ۲ › مطالبات,
    attributed through the invoices the page's filters keep.
    """
    from apps.sales2 import owed

    return owed.split(end, inv_filter, by)


def _unfiltered(channel, rep, province) -> bool:
    return channel not in CHANNELS and not rep and not province


def _targets(rng: Range, channel: str, rep: int | None):
    from apps.sales.models import SalesTarget

    qs = SalesTarget.objects.filter(
        period__kind="month",
        period__jalali_year__gte=rng.fy, period__jalali_year__lte=rng.ty,
    )
    qs = [t for t in qs.values("period__jalali_year", "period__jalali_month", "channel",
                               "employee_id", "province_id", "target_rial")
          if (t["period__jalali_year"], t["period__jalali_month"]) in set(rng.months())]
    if channel in CHANNELS:
        qs = [t for t in qs if t["channel"] == channel]
    else:
        qs = [t for t in qs if t["channel"] in CHANNELS]
    by_rep, by_prov, by_month = defaultdict(lambda: ZERO), defaultdict(lambda: ZERO), defaultdict(lambda: ZERO)
    for t in qs:
        if t["employee_id"]:
            by_rep[t["employee_id"]] += t["target_rial"]
            by_month[(t["period__jalali_year"], t["period__jalali_month"])] += t["target_rial"]
        elif t["province_id"]:
            by_prov[t["province_id"]] += t["target_rial"]
    if rep:
        total = by_rep.get(rep, ZERO)
        mine = [t for t in qs if t["employee_id"] == rep]
        by_month = defaultdict(lambda: ZERO)
        for t in mine:
            by_month[(t["period__jalali_year"], t["period__jalali_month"])] += t["target_rial"]
    else:
        total = sum(by_rep.values(), ZERO)
    return total, by_rep, by_prov, by_month


def _calls(start, end, channel, rep):
    """CRM calls per owner: (all, successful)."""
    from apps.crm.models import Activity, Dataset

    qs = Activity.objects.filter(
        dataset=Dataset.REAL, kind__in=(Activity.Kind.CALL_OUT, Activity.Kind.CALL_IN),
        at__date__gte=start, at__date__lte=end, owner__isnull=False)
    if rep:
        qs = qs.filter(owner_id=rep)
    elif channel in CHANNELS:
        qs = qs.filter(owner__memberships__channel=channel)
    else:
        qs = qs.filter(owner__memberships__channel__in=CHANNELS)
    out = defaultdict(lambda: [0, 0])
    for r in qs.distinct().values("owner_id", "result"):
        out[r["owner_id"]][0] += 1
        if r["result"] == Activity.Result.SUCCESS:
            out[r["owner_id"]][1] += 1
    return out


# ---------------------------------------------------------------------------
# Headline figures — for the range and, for the ▲▼, the one before it
# ---------------------------------------------------------------------------
def _headline(rng: Range, channel, rep, province, invs=None) -> dict:
    start, end = rng.start, rng.end
    invs = invs if invs is not None else _invoices(start, end, channel, rep, province)
    net = sum((i["net_rial"] for i in invs), ZERO)
    returns = _docs(Kind.RETURN, start, end, channel, rep, province) \
        .aggregate(s=Sum(_SALE))["s"] or ZERO
    customers = {i["customer_id"] for i in invs}
    firsts = _first_purchase(customers)
    new = sum(1 for c in customers if firsts.get(c) and firsts[c] >= start)

    costs = _line_costs([i["id"] for i in invs])
    costed_net = sum((n for n, _ in costs.values()), ZERO)
    cost = sum((c for _, c in costs.values()), ZERO)
    coverage = _pct(costed_net, sum((i["pure_net"] for i in invs), ZERO)) or 0.0
    margin = _pct(costed_net - cost, costed_net) if coverage >= MIN_COST_COVERAGE else None

    inv_filter = _docs(Kind.INVOICE, date(2000, 1, 1), end, channel, rep, province)
    collected = sum(_collected(start, end, inv_filter).values(), ZERO)
    if _unfiltered(channel, rep, province):
        from apps.sales2 import owed

        receivable = owed.snapshot(end)["total"]  # every debtor, linked to CRM or not
    else:
        receivable = sum(_receivables(end, inv_filter).values(), ZERO)
    target, *_ = _targets(rng, channel, rep)
    calls = _calls(start, end, channel, rep)
    n_calls = sum(c[0] for c in calls.values())
    ok_calls = sum(c[1] for c in calls.values())

    pfs = _docs(Kind.PROFORMA, start, end, channel, rep, province)

    return {
        "net_rial": _f(net - returns),
        "gross_rial": _f(net),
        "returns_rial": _f(returns),
        "invoices": len(invs),
        "avg_invoice_rial": _f(net / len(invs)) if invs else 0,
        "active_customers": len(customers),
        "new_customers": new,
        "repeat_customers": len(customers) - new,
        "collected_rial": _f(collected),
        "collection_pct": _pct(collected, net),
        "receivable_rial": _f(receivable),
        "profit_rial": _f(costed_net - cost) if margin is not None else None,
        "margin_pct": margin,
        "cost_coverage_pct": coverage,
        "target_rial": _f(target),
        "target_pct": _pct(net - returns, target),
        "calls": n_calls,
        "call_success_pct": _pct(ok_calls, n_calls),
        "proformas": pfs.count(),
    }


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------
# Arpa's group names mix Arabic and Persian «ي/ی» and «ك/ک», so one group
# shows up twice. Shown in Persian spelling; filtered on every spelling.
_AR = str.maketrans({"ي": "ی", "ك": "ک"})


def _cat(name: str | None) -> str:
    return (name or "سایر").translate(_AR).strip() or "سایر"


def _cat_spellings(name: str) -> list[str]:
    out = {""}
    for ch in name.translate(_AR):
        alts = {"ی": "یي", "ک": "کك"}.get(ch, ch) if len(out) < 64 else ch
        out = {o + a for o in out for a in alts}
    return list(out)


def report(rng: Range, channel: str = "all", rep: int | None = None,
           province: int | None = None) -> dict:
    start, end = rng.start, rng.end
    invs = _invoices(start, end, channel, rep, province)
    total_net = sum((i["net_rial"] for i in invs), ZERO)
    inv_filter = _docs(Kind.INVOICE, date(2000, 1, 1), end, channel, rep, province)

    # ---- per کارشناس --------------------------------------------------------
    target_total, t_rep, t_prov, t_month = _targets(rng, channel, rep)
    collected = _collected(start, end, inv_filter)
    receivable = _receivables(end, inv_filter)
    calls = _calls(start, end, channel, rep)
    prev = rng.previous()
    prev_by_rep = defaultdict(lambda: ZERO)
    for i in _invoices(prev.start, prev.end, channel, rep, province):
        prev_by_rep[i["salesperson_id"]] += i["net_rial"]
    firsts = _first_purchase({i["customer_id"] for i in invs})
    costs = _line_costs([i["id"] for i in invs])

    reps: dict = {}
    for i in invs:
        r = reps.setdefault(i["salesperson_id"], {
            "id": i["salesperson_id"], "name": i["salesperson__full_name_fa"] or "بدون کارشناس",
            "net": ZERO, "invoices": 0, "customers": set(), "new": set(),
            "costed": ZERO, "cost": ZERO, "pure": ZERO})
        r["net"] += i["net_rial"]
        r["pure"] += i["pure_net"]
        r["invoices"] += 1
        r["customers"].add(i["customer_id"])
        if firsts.get(i["customer_id"]) and firsts[i["customer_id"]] >= start:
            r["new"].add(i["customer_id"])
        n, c = costs.get(i["id"], (ZERO, ZERO))
        r["costed"] += n
        r["cost"] += c
    # A کارشناس with a target and no sale still gets a row: «who sold
    # nothing» is as much the question as «who sold most».
    if not rep:
        from apps.sales.models import DimEmployee

        missing = [rid for rid in t_rep if rid not in reps and t_rep[rid]]
        for e in DimEmployee.objects.filter(id__in=missing).values("id", "full_name_fa"):
            reps[e["id"]] = {"id": e["id"], "name": e["full_name_fa"], "net": ZERO, "invoices": 0,
                             "customers": set(), "new": set(), "costed": ZERO, "cost": ZERO,
                             "pure": ZERO}
    rolls_by_rep = {
        r["document__salesperson_id"]: (r["q"] or ZERO, r["n"] or ZERO)
        for r in SalesDocumentLine.objects.filter(document_id__in=[i["id"] for i in invs], unit="رول")
        .values("document__salesperson_id").annotate(q=Sum("quantity"), n=Sum(_LINE_SALE))
    }
    rep_rows = []
    for rid, r in reps.items():
        rq, rn = rolls_by_rep.get(rid, (ZERO, ZERO))
        coverage = _pct(r["costed"], r["pure"]) or 0
        ok = coverage >= MIN_COST_COVERAGE
        c = calls.get(rid, [0, 0])
        rep_rows.append({
            "id": rid, "name": r["name"],
            "net_rial": _f(r["net"]), "prev_net_rial": _f(prev_by_rep.get(rid)),
            "share_pct": _pct(r["net"], total_net),
            "invoices": r["invoices"],
            "avg_invoice_rial": _f(r["net"] / r["invoices"]) if r["invoices"] else 0,
            "rolls": _f(rq), "roll_price_rial": _f(rn / rq) if rq else None,
            "active_customers": len(r["customers"]), "new_customers": len(r["new"]),
            "profit_rial": _f(r["costed"] - r["cost"]) if ok else None,
            "margin_pct": _pct(r["costed"] - r["cost"], r["costed"]) if ok else None,
            "target_rial": _f(t_rep.get(rid)), "target_pct": _pct(r["net"], t_rep.get(rid)),
            "collected_rial": _f(collected.get(rid)), "receivable_rial": _f(receivable.get(rid)),
            "collection_pct": _pct(collected.get(rid, ZERO), r["net"]),
            "calls": c[0], "call_success_pct": _pct(c[1], c[0]),
        })
    rep_rows.sort(key=lambda x: -x["net_rial"])

    # ---- استان ----------------------------------------------------------------
    provs: dict = {}
    for i in invs:
        pid = i["customer__province_id"]
        p = provs.setdefault(pid, {"id": pid, "name": i["customer__province__name_fa"] or "نامشخص",
                                   "net": ZERO, "invoices": 0, "customers": set()})
        p["net"] += i["net_rial"]
        p["invoices"] += 1
        p["customers"].add(i["customer_id"])
    prov_rows = sorted(({
        "id": p["id"], "name": p["name"], "net_rial": _f(p["net"]),
        "target_rial": _f(t_prov.get(p["id"])), "invoices": p["invoices"],
        "customers": len(p["customers"]), "share_pct": _pct(p["net"], total_net),
    } for p in provs.values()), key=lambda x: -x["net_rial"])

    # ---- مشتری ---------------------------------------------------------------
    custs: dict = {}
    for i in invs:
        c = custs.setdefault(i["customer_id"], {"id": i["customer_id"], "name": i["customer__name_fa"],
                                                "net": ZERO, "invoices": 0})
        c["net"] += i["net_rial"]
        c["invoices"] += 1
    ranked = sorted(custs.values(), key=lambda x: -x["net"])
    run, pareto, n80 = ZERO, [], None
    for k, c in enumerate(ranked, 1):
        run += c["net"]
        share = _pct(run, total_net) or 0
        if n80 is None and share >= 80:
            n80 = k
        if k <= 30:
            pareto.append({"id": c["id"], "name": c["name"], "net_rial": _f(c["net"]), "cum_pct": share})
    top_customers = [{"id": c["id"], "name": c["name"], "net_rial": _f(c["net"]),
                      "invoices": c["invoices"], "share_pct": _pct(c["net"], total_net)}
                     for c in ranked[:15]]

    # ---- محصول ---------------------------------------------------------------
    merged: dict[tuple, dict] = {}
    for r in (SalesDocumentLine.objects.filter(document_id__in=[i["id"] for i in invs])
              .values("product__category__name_fa", "product_name", "unit")
              .annotate(n=Sum(_LINE_SALE), q=Sum("quantity"), c=Count("document", distinct=True),
                        k=Count("document__customer", distinct=True))):
        key = (_cat(r["product__category__name_fa"]), r["product_name"], r["unit"])
        m = merged.setdefault(key, {"category": key[0], "name": key[1], "unit": key[2],
                                    "net_rial": 0.0, "quantity": 0.0, "invoices": 0, "customers": 0})
        m["net_rial"] += _f(r["n"]); m["quantity"] += _f(r["q"])
        m["invoices"] += r["c"]; m["customers"] += r["k"]
    products = sorted(merged.values(), key=lambda p: -p["net_rial"])
    rolls = sum(p["quantity"] for p in products if p["unit"] == "رول")
    rolls_net = sum(p["net_rial"] for p in products if p["unit"] == "رول")

    # ---- زمان: روزانه، روز هفته -----------------------------------------------
    by_day = defaultdict(lambda: [ZERO, 0])
    weekday = [[0.0, 0] for _ in range(7)]
    for i in invs:
        by_day[i["doc_date"]][0] += i["net_rial"]
        by_day[i["doc_date"]][1] += 1
        w = weekday[jalali.weekday(i["doc_date"])]
        w[0] += _f(i["net_rial"])
        w[1] += 1
    daily = []
    d = start
    while d <= min(end, date.today()):
        jy, jm, jd = jalali.from_gregorian(d)
        v = by_day.get(d, [ZERO, 0])
        daily.append({"date": d.isoformat(), "jy": jy, "jm": jm, "jd": jd,
                      "weekday": jalali.weekday(d), "net_rial": _f(v[0]), "invoices": v[1]})
        d += timedelta(days=1)

    # ---- روند ۱۲ ماهه، به تفکیک کانال ----------------------------------------
    ty, tm = rng.ty, rng.tm
    trend_rng = Range(*_back(ty, tm, 11), ty, tm)
    t_invs = _invoices(trend_rng.start, trend_rng.end, channel, rep, province)
    t_first = _first_purchase({i["customer_id"] for i in t_invs})
    _, _, _, t_targets = _targets(trend_rng, channel, rep)
    months = {ym: {"jy": ym[0], "jm": ym[1], "label": f"{jalali_month_name(ym[1])} {str(ym[0])[2:]}",
                   **{c: 0.0 for c in CHANNELS}, "net_rial": 0.0, "invoices": 0,
                   "_cust": set(), "_new": set(), "target_rial": _f(t_targets.get(ym))}
              for ym in trend_rng.months()}
    for i in t_invs:
        jy, jm, _ = jalali.from_gregorian(i["doc_date"])
        m = months[(jy, jm)]
        v = _f(i["net_rial"])
        m[effective_channel(i["channel"])] += v
        m["net_rial"] += v
        m["invoices"] += 1
        m["_cust"].add(i["customer_id"])
        f = t_first.get(i["customer_id"])
        if f and jalali.from_gregorian(f)[:2] == (jy, jm):
            m["_new"].add(i["customer_id"])
    trend = []
    for m in months.values():
        cust, new = m.pop("_cust"), m.pop("_new")
        m["active_customers"], m["new_customers"] = len(cust), len(new)
        trend.append(m)
    # Leading months before any data (pre cut-over) are noise, not zeros.
    while trend and not trend[0]["invoices"]:
        trend.pop(0)

    out = {
        "range": {"from": [rng.fy, rng.fm], "to": [rng.ty, rng.tm], "label": rng.label(),
                  "start": start.isoformat(), "end": end.isoformat()},
        "previous": {"label": prev.label()},
        "channel": channel,
        "kpis": _headline(rng, channel, rep, province, invs),
        "kpis_prev": _headline(prev, channel, rep, province),
        "rolls": {"quantity": rolls, "avg_price_rial": rolls_net / rolls if rolls else None},
        "reps": rep_rows,
        "provinces": prov_rows,
        "top_customers": top_customers,
        "pareto": {"rows": pareto, "customers_for_80": n80, "customers": len(ranked)},
        "products": products[:60],
        "daily": daily,
        "weekday": [{"net_rial": w[0], "invoices": w[1]} for w in weekday],
        "trend": trend,
        "target_total_rial": _f(target_total),
    }
    if channel == "all" and not rep:
        split = defaultdict(lambda: [ZERO, 0])
        for i in invs:
            ch = effective_channel(i["channel"])
            split[ch][0] += i["net_rial"]
            split[ch][1] += 1
        out["channels"] = [{"key": c, "label": CHANNEL_LABELS[c], "net_rial": _f(split[c][0]),
                            "invoices": split[c][1], "share_pct": _pct(split[c][0], total_net)}
                           for c in CHANNELS]
    if rep:
        out["recent_invoices"] = [{
            "id": i["id"], "number": i["number"], "date": i["doc_date"].isoformat(),
            "customer": i["customer__name_fa"], "net_rial": _f(i["net_rial"]),
        } for i in sorted(invs, key=lambda x: x["doc_date"], reverse=True)[:12]]
    return out


def _back(y: int, m: int, n: int) -> tuple[int, int]:
    for _ in range(n):
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return y, m


def latest_month() -> tuple[int, int] | None:
    """The newest month begun that has a counted invoice, for anyone."""
    last = _counted().filter(kind=Kind.INVOICE, status=Status.ISSUED, doc_date__lte=date.today()) \
        .aggregate(d=Max("doc_date"))["d"]
    return jalali.from_gregorian(last)[:2] if last else None


def available_months() -> list[dict]:
    """Every Jalali month that has at least one counted invoice, oldest first."""
    agg = _counted().filter(kind=Kind.INVOICE, status=Status.ISSUED) \
        .aggregate(a=Min("doc_date"))
    if not agg["a"]:
        return []
    y, m, _ = jalali.from_gregorian(agg["a"])
    ty, tm, _ = jalali.from_gregorian(date.today())
    out = []
    while (y, m) <= (ty, tm):
        out.append({"jy": y, "jm": m, "label": f"{jalali_month_name(m)} {y}"})
        y, m = (y, m + 1) if m < 12 else (y + 1, 1)
    return out


def invoice_list(rng: Range, channel: str = "all", rep: int | None = None,
                 province: int | None = None, day: date | None = None,
                 weekday: int | None = None, product: str = "", category: str = "",
                 limit: int | None = 300) -> dict:
    """
    The invoices behind any figure on the dashboards — a day of the calendar,
    a product of the treemap, a کارشناس — so every number opens onto the
    documents it was summed from.
    """
    start, end = (day, day) if day else (rng.start, rng.end)
    qs = _docs(Kind.INVOICE, start, end, channel, rep, province)
    if product or category:
        lines = SalesDocumentLine.objects.all()
        if product:
            lines = lines.filter(product_name=product)
        if category:
            lines = lines.filter(product__category__name_fa__in=_cat_spellings(category)) if category != "سایر" \
                else lines.filter(product__category__isnull=True)
        qs = qs.filter(id__in=lines.values("document_id"))
    rows = _rows(qs.order_by("-doc_date", "-id"))
    if weekday is not None:
        rows = [r for r in rows if jalali.weekday(r["doc_date"]) == weekday]
    total = sum((r["net_rial"] for r in rows), ZERO)
    return {
        "count": len(rows),
        "net_rial": _f(total),
        "rows": [{
            "id": r["id"], "number": r["number"], "date": r["doc_date"].isoformat(),
            "customer_id": r["customer_id"], "customer": r["customer__name_fa"],
            "rep_id": r["salesperson_id"], "rep": r["salesperson__full_name_fa"] or "",
            "province": r["customer__province__name_fa"] or "",
            "channel": effective_channel(r["channel"]), "net_rial": _f(r["net_rial"]),
        } for r in rows[:limit]],
    }


# ---------------------------------------------------------------------------
# Detail of one section — what a click on a chart opens
# ---------------------------------------------------------------------------
#: Column kinds the drawer knows how to draw: text, money, num, pct, date,
#: customer (links to the customer), doc (links to the document).
def _col(key, label, kind="text"):
    return {"key": key, "label": label, "kind": kind}


DETAIL_TITLES = {
    "new_customers": "مشتریان جدید",
    "customers": "مشتریان فعال و فاکتورها",
    "target": "فروش در برابر تارگت، ماه به ماه",
    "collection": "وصول‌ها و فاکتورهای باز",
    "receivables": "فاکتورهای باز (مانده مطالبات)",
    "products": "محصولات فروخته‌شده",
    "calls": "تماس‌های ثبت‌شده در CRM",
    "invoices": "فاکتورها",
}


def detail(metric: str, rng: Range, channel: str = "all", rep: int | None = None,
           province: int | None = None, full: bool = False) -> dict:
    """`full`: every row, for a file — the drawer draws only the first few hundred."""
    start, end = rng.start, rng.end
    invs = _invoices(start, end, channel, rep, province)
    out: dict = {"metric": metric, "title": DETAIL_TITLES.get(metric, "جزئیات"), "summary": [], "tables": []}

    if metric in ("new_customers", "customers"):
        firsts = _first_purchase({i["customer_id"] for i in invs})
        cs: dict = {}
        for i in invs:
            c = cs.setdefault(i["customer_id"], {"customer_id": i["customer_id"], "customer": i["customer__name_fa"],
                                                 "province": i["customer__province__name_fa"] or "",
                                                 "net_rial": 0.0, "invoices": 0,
                                                 "first": firsts.get(i["customer_id"])})
            c["net_rial"] += _f(i["net_rial"])
            c["invoices"] += 1
            c["last"] = max(c.get("last") or i["doc_date"], i["doc_date"])
        owed = _receivables(end, _docs(Kind.INVOICE, date(2000, 1, 1), end, channel, rep, province)
                            .filter(customer_id__in=list(cs)), by="customer_id")
        total = sum(c["net_rial"] for c in cs.values()) or 1
        rows = list(cs.values())
        for r in rows:
            r["is_new"] = "جدید" if r["first"] and r["first"] >= start else ""
            r["first"] = r["first"].isoformat() if r["first"] else None
            r["last"] = r["last"].isoformat()
            r["avg_rial"] = r["net_rial"] / r["invoices"]
            r["share_pct"] = round(r["net_rial"] / total * 100, 1)
            r["receivable_rial"] = _f(owed.get(r["customer_id"], ZERO))
        if metric == "new_customers":
            rows = [r for r in rows if r["is_new"] == "جدید"]
        rows.sort(key=lambda r: -r["net_rial"])
        out["summary"] = [{"label": "تعداد مشتری", "value": len(rows), "kind": "num"},
                          {"label": "فروش به این مشتریان", "value": sum(r["net_rial"] for r in rows), "kind": "money"}]
        out["tables"].append({"title": "", "columns": [
            _col("customer", "مشتری", "customer"), _col("province", "استان"),
            *([] if metric == "new_customers" else [_col("is_new", "نوع")]),
            _col("first", "اولین خرید", "date"), _col("last", "آخرین خرید", "date"), _col("invoices", "فاکتور", "num"),
            _col("avg_rial", "میانگین فاکتور", "money"), _col("net_rial", "فروش در بازه", "money"),
            _col("share_pct", "سهم", "pct"), _col("receivable_rial", "مانده بدهی", "money")], "rows": rows})

    elif metric == "target":
        _, _, _, by_month = _targets(rng, channel, rep)
        sold = defaultdict(float)
        for i in invs:
            jy, jm, _ = jalali.from_gregorian(i["doc_date"])
            sold[(jy, jm)] += _f(i["net_rial"])
        rows = [{"month": f"{jalali_month_name(m)} {y}", "target_rial": _f(by_month.get((y, m))),
                 "net_rial": sold[(y, m)], "pct": _pct(sold[(y, m)], by_month.get((y, m))),
                 "gap_rial": sold[(y, m)] - _f(by_month.get((y, m)))} for y, m in rng.months()]
        t = sum(r["target_rial"] for r in rows)
        n = sum(r["net_rial"] for r in rows)
        out["summary"] = [{"label": "تارگت", "value": t, "kind": "money"}, {"label": "فروش", "value": n, "kind": "money"},
                          {"label": "تحقق", "value": _pct(n, t), "kind": "pct"}]
        out["tables"].append({"title": "", "columns": [
            _col("month", "ماه"), _col("target_rial", "تارگت", "money"), _col("net_rial", "فروش", "money"),
            _col("gap_rial", "فاصله", "money"), _col("pct", "تحقق", "pct")], "rows": rows})

    elif metric in ("collection", "receivables"):
        inv_filter = _docs(Kind.INVOICE, date(2000, 1, 1), end, channel, rep, province)
        if metric == "collection":
            got = list(ReceiptAllocation.objects.filter(
                receipt__in=services.paid_receipts(), receipt__received_on__gte=start,
                receipt__received_on__lte=end, invoice__in=inv_filter)
                .order_by("-receipt__received_on")
                .values("receipt__received_on", "receipt__method", "invoice_id", "invoice__number",
                        "invoice__customer_id", "invoice__customer__name_fa", "amount_rial"))
            out["tables"].append({"title": "دریافت‌های این بازه", "columns": [
                _col("date", "تاریخ", "date"), _col("customer", "مشتری", "customer"),
                _col("number", "فاکتور", "doc"), _col("amount_rial", "مبلغ", "money")],
                "rows": [{"date": g["receipt__received_on"].isoformat(), "customer_id": g["invoice__customer_id"],
                          "customer": g["invoice__customer__name_fa"], "doc_id": g["invoice_id"],
                          "number": g["invoice__number"], "amount_rial": _f(g["amount_rial"])} for g in got]})
            out["summary"].append({"label": "وصول در بازه", "value": sum(_f(g["amount_rial"]) for g in got), "kind": "money"})
        # مانده مطالبات per customer — the ledger's figure, as on فروش ۲ › مطالبات.
        from apps.crm.models import Customer
        from apps.sales2 import owed

        snap = owed.snapshot(end)
        if _unfiltered(channel, rep, province):
            bal = {c: b for c, b in snap["by_customer"].items() if b > 0}
        else:
            bal = owed.split(end, inv_filter, "customer_id")
        names = dict(Customer.objects.filter(pk__in=list(bal)).values_list("id", "name_fa"))
        open_rows = sorted(({"customer_id": c, "customer": names.get(c, ""), "left_rial": _f(b),
                             "old_rial": _f(min(b, max(snap["old_by_customer"].get(c, ZERO), ZERO)))}
                            for c, b in bal.items() if b > 0), key=lambda r: -r["left_rial"])
        out["summary"] += [{"label": "مانده مطالبات", "value": sum(r["left_rial"] for r in open_rows), "kind": "money"},
                           {"label": "معوق بیش از سه ماه", "value": sum(r["old_rial"] for r in open_rows), "kind": "money"},
                           {"label": "مشتری بدهکار", "value": len(open_rows), "kind": "num"}]
        if _unfiltered(channel, rep, province) and snap["unlinked_count"]:
            out["summary"].append({"label": "بدهکار بدون اتصال به مشتری CRM", "value": _f(snap["unlinked"]),
                                   "kind": "money"})
        out["tables"].append({"title": "مانده‌ی مشتریان (طبق مطالبات)", "columns": [
            _col("customer", "مشتری", "customer"), _col("left_rial", "مانده", "money"),
            _col("old_rial", "بیش از سه ماه", "money")], "rows": open_rows[:None if full else 300]})

    elif metric == "products":
        rows = [{"category": _cat(r["product__category__name_fa"]), "product": r["product_name"],
                 "unit": r["unit"], "quantity": _f(r["q"]), "net_rial": _f(r["n"]),
                 "price_rial": _f(r["n"] / r["q"]) if r["q"] else None, "invoices": r["c"]}
                for r in (SalesDocumentLine.objects.filter(document_id__in=[i["id"] for i in invs])
                          .values("product__category__name_fa", "product_name", "unit")
                          .annotate(q=Sum("quantity"), n=Sum(_LINE_SALE),
                                    c=Count("document", distinct=True))
                          .order_by("-n"))]
        rolls = [r for r in rows if r["unit"] == "رول"]
        out["summary"] = [{"label": "تعداد رول", "value": sum(r["quantity"] for r in rolls), "kind": "num"},
                          {"label": "فروش", "value": sum(r["net_rial"] for r in rows), "kind": "money"}]
        out["tables"].append({"title": "", "columns": [
            _col("product", "محصول"), _col("category", "گروه"), _col("quantity", "مقدار", "num"), _col("unit", "واحد"),
            _col("price_rial", "میانگین قیمت", "money"), _col("net_rial", "فروش", "money"),
            _col("invoices", "فاکتور", "num")], "rows": rows})

    elif metric == "calls":
        from apps.crm.models import Activity, Dataset

        qs = Activity.objects.filter(
            dataset=Dataset.REAL, kind__in=(Activity.Kind.CALL_OUT, Activity.Kind.CALL_IN),
            at__date__gte=start, at__date__lte=end)
        if rep:
            qs = qs.filter(owner_id=rep)
        elif channel in CHANNELS:
            qs = qs.filter(owner__memberships__channel=channel)
        rows = [{"date": a["at"].date().isoformat(), "customer_id": a["customer_id"], "customer": a["customer__name_fa"],
                 "rep": a["owner__full_name_fa"] or "", "kind": Activity.Kind(a["kind"]).label,
                 "result": Activity.Result(a["result"]).label if a["result"] else "", "note": a["note"]}
                for a in qs.distinct().order_by("-at").values("at", "customer_id", "customer__name_fa",
                                                               "owner__full_name_fa", "kind", "result", "note")[:None if full else 400]]
        ok = sum(1 for r in rows if r["result"] == Activity.Result.SUCCESS.label)
        out["summary"] = [{"label": "تعداد تماس", "value": len(rows), "kind": "num"},
                          {"label": "تماس موفق", "value": _pct(ok, len(rows)), "kind": "pct"}]
        out["tables"].append({"title": "", "columns": [
            _col("date", "تاریخ", "date"), _col("customer", "مشتری", "customer"), _col("rep", "کارشناس"),
            _col("kind", "نوع"), _col("result", "نتیجه"), _col("note", "یادداشت")], "rows": rows})

    else:  # invoices
        lst = invoice_list(rng, channel, rep, province, limit=None if full else 300)
        out["metric"] = "invoices"
        out["summary"] = [{"label": "تعداد فاکتور", "value": lst["count"], "kind": "num"},
                          {"label": "فروش خالص", "value": lst["net_rial"], "kind": "money"},
                          {"label": "میانگین فاکتور", "value": lst["net_rial"] / lst["count"] if lst["count"] else 0,
                           "kind": "money"}]
        out["tables"].append({"title": "", "columns": [
            _col("date", "تاریخ", "date"), _col("number", "فاکتور", "doc"), _col("customer", "مشتری", "customer"),
            _col("rep", "کارشناس"), _col("province", "استان"), _col("net_rial", "مبلغ", "money")],
            "rows": [{**r, "doc_id": r["id"]} for r in lst["rows"]]})
    return out
