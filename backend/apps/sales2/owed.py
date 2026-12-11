"""
مطالبات — one figure, everywhere.

The receivables page (فروش ۲ › مطالبات, and مالی › مطالبات) reads آرپا's
ledger, with what finance has done to it: «اصلاح حسابدار» corrections and the
parties set aside («کنار گذاشته»). Every other place that prints a
receivables figure — the dashboard's cards, the KPIs, the per-rep and
per-customer tables — reads it from here, so the numbers agree wherever
they are shown.

    total     what debtors owe (positive balances only — what the
              charts call «مطالبات (بدهکاران)»)
    credit    what we owe creditors (پیش‌دریافت)
    old       open for more than three months (the charts' «معوق بیش از
              سه ماه»: every month column but the last three)
    by_customer  CRM customer → balance, for the accounts linked to one
    unlinked  debtors not linked to a CRM customer: count and amount

The report takes a fraction of a second; it is cached for a few minutes and
dropped at once when an account, a correction or an import changes.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from django.core.cache import cache
from django.utils import timezone

ZERO = Decimal(0)
TTL = 600
VERSION_KEY = "sales2:owed:version"
MONTHS = 11
RECENT = 3  # the last three month columns are «recent»; the rest is «old»


def forget() -> None:
    try:
        cache.incr(VERSION_KEY)
    except ValueError:
        cache.set(VERSION_KEY, 1, None)


def snapshot(as_of: date | None = None) -> dict:
    today = timezone.localdate()
    as_of = min(as_of or today, today)
    key = f"sales2:owed:{cache.get(VERSION_KEY, 0)}:{as_of.isoformat()}"
    got = cache.get(key)
    if got is not None:
        return got
    from apps.sales2 import ledger

    rep = ledger.report("all", as_of, MONTHS)
    old_keys = [c["key"] for c in rep["columns"]][: max(0, len(rep["columns"]) - RECENT)]
    total = credit = old = ZERO
    by_customer: dict[int, Decimal] = defaultdict(lambda: ZERO)
    old_by_customer: dict[int, Decimal] = defaultdict(lambda: ZERO)
    unlinked_n, unlinked = 0, ZERO
    for r in rep["rows"]:
        b = r["balance"]
        if not b:
            continue  # settled: what the page leaves out («open» only)
        o = sum((r["buckets"].get(k, ZERO) for k in old_keys), ZERO)
        old += o
        if b > 0:
            total += b
        elif b < 0:
            credit -= b
        if r["customer"]:
            by_customer[r["customer"]] += b
            old_by_customer[r["customer"]] += o
        elif b > 0:
            unlinked_n += 1
            unlinked += b
    got = {
        "as_of": as_of, "total": total, "credit": credit, "old": old,
        "by_customer": dict(by_customer), "old_by_customer": dict(old_by_customer),
        "unlinked_count": unlinked_n, "unlinked": unlinked,
    }
    cache.set(key, got, TTL)
    return got


def split(as_of: date, inv_filter, by: str = "salesperson_id") -> dict:
    """
    The ledger's balances, attributed through the invoices in `inv_filter`
    (the filters of the page: channel, کارشناس, province): a customer's
    balance goes to whoever sold to them, in proportion to what each sold
    them. A customer with no invoice in the filter is not in it.
    """
    owed = snapshot(as_of)["by_customer"]
    sold: dict[int, dict] = defaultdict(lambda: defaultdict(lambda: ZERO))
    for r in inv_filter.values("customer_id", by, "total_rial"):
        sold[r["customer_id"]][r[by]] += r["total_rial"] or ZERO
    out: dict = defaultdict(lambda: ZERO)
    for cid, parts in sold.items():
        bal = owed.get(cid, ZERO)
        if bal <= 0:
            continue
        whole = sum(parts.values(), ZERO)
        if whole <= 0:
            continue
        for k, v in parts.items():
            out[k] += bal * v / whole
    return out
