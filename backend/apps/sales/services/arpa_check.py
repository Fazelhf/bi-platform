"""
A salesperson's sales as آرپا has them, beside what was entered for them.

The sales sheet is typed in by hand, day by day; آرپا holds the invoices
themselves. Both name the same person — an invoice's «بازاریاب» is resolved
to `SalesInvoice.owner`, the very DimEmployee the sheet's column is — so the
two can be laid side by side without any matching by name.

Two answers come out of it:

* **customers** — who this person sold to in the period, and how much,
  straight from the invoices.
* **days** — for every unit the channel enters on (a day, or a week for a
  weekly channel), the figure entered against the invoices issued in it, and
  whether they agree.

The figure compared is the one the channel's own sheet is entered in. فروش
همکار is entered as آرپا's «مبلغ فروش» (`amount_rial`: net of discount, VAT
excluded); فروش بانکی (PSP) and B2B are entered as «مبلغ برگه» (`total_rial`:
the same with VAT). Comparing those two channels against the net figure made
every one of their days a ۱۰٪ «مغایرت» that was not one, so each channel is
checked on its own basis (`GROSS_CHANNELS`). Returns are negative either way.
Invoices that are not sales are left out exactly as every
other report leaves them out: فروش سوری / مشکوک (`counted()`) and billing to
the sister company (`is_intercompany`).
"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from apps.core.models import DimPeriod, PeriodKind
from apps.core.periods import channel_department, units_of

#: Two figures «agree» when they differ by at most this share of the larger —
#: room for rounding, not for a missing invoice.
TOLERANCE = Decimal("0.01")

#: Channels whose sheet is entered VAT included («مبلغ برگه»). Every other
#: channel is entered net of VAT («مبلغ فروش»).
GROSS_CHANNELS = frozenset({"organizational", "b2b"})


def with_vat(channel: str) -> bool:
    return channel in GROSS_CHANNELS


def amount_of(inv, channel: str) -> Decimal:
    """An invoice's figure on the basis `channel`'s sheet is entered in."""
    return inv.total_rial if with_vat(channel) else inv.amount_rial


def agree(entered: Decimal, arpa: Decimal) -> bool:
    entered, arpa = Decimal(entered), Decimal(arpa)
    if entered == arpa:
        return True
    larger = max(abs(entered), abs(arpa))
    return larger > 0 and abs(entered - arpa) <= larger * TOLERANCE


def status_of(entered: Decimal, arpa: Decimal) -> str:
    if not entered and not arpa:
        return "empty"
    if not arpa:
        return "no_invoice"     # entered, but آرپا has no invoice for it
    if not entered:
        return "not_entered"    # آرپا has invoices, nothing was entered
    return "match" if agree(entered, arpa) else "diff"


def invoices_for(employee, start, end):
    from apps.crm.models import SalesInvoice

    return (
        SalesInvoice.objects.counted()
        .filter(owner=employee, issued_at__range=(start, end), is_intercompany=False)
        .exclude(customer__is_intercompany=True)
        .select_related("customer")
        .order_by("issued_at", "number")
    )


def _customer_key(inv) -> tuple[str, str]:
    """An invoice's buyer: the CRM customer, else آرپا's own party."""
    if inv.customer_id:
        return f"c{inv.customer_id}", inv.customer.name_fa
    return f"p{inv.party_code or inv.party_name}", inv.party_name or "طرف حساب نامشخص"


def check(employee, period: DimPeriod, channel: str) -> dict:
    from apps.sales.models import FactSalesMonthly

    units = units_of(period, channel_department(channel)) or [period]
    start = period.start_date or min(u.start_date for u in units if u.start_date)
    end = period.end_date or max(u.end_date for u in units if u.end_date)

    invoices = list(invoices_for(employee, start, end))
    vat = with_vat(channel)

    def amount(inv) -> Decimal:
        return amount_of(inv, channel)

    # ---- who they sold to --------------------------------------------------
    buyers: dict[str, dict] = {}
    for inv in invoices:
        key, name = _customer_key(inv)
        row = buyers.setdefault(key, {
            "key": key, "customer_id": inv.customer_id, "name": name,
            "invoices": 0, "returns": 0, "amount": Decimal(0), "last": None,
        })
        row["invoices" if inv.kind == inv.Kind.SALE else "returns"] += 1
        row["amount"] += amount(inv)
        row["last"] = max(row["last"], inv.issued_at) if row["last"] else inv.issued_at
    customers = sorted(buyers.values(), key=lambda r: (-r["amount"], r["name"]))

    # ---- day by day against the sheet -------------------------------------
    facts = defaultdict(lambda: {"revenue": Decimal(0), "statuses": set()})
    for f in FactSalesMonthly.objects.filter(
        employee=employee, channel=channel, period__in=units,
    ).values("period_id", "revenue_rial", "status"):
        facts[f["period_id"]]["revenue"] += f["revenue_rial"] or 0
        facts[f["period_id"]]["statuses"].add(f["status"])

    by_day = defaultdict(list)
    for inv in invoices:
        by_day[inv.issued_at].append(inv)

    # Two invoices to one buyer, for one amount, on one day: often a real
    # second order, sometimes the same sale keyed twice. Not decided here —
    # pointed at, so whoever reconciles the day looks.
    twins = defaultdict(int)
    for inv in invoices:
        twins[(inv.issued_at, _customer_key(inv)[0], amount(inv))] += 1

    def is_twin(inv) -> bool:
        return twins[(inv.issued_at, _customer_key(inv)[0], amount(inv))] > 1

    days = []
    for unit in units:
        if not (unit.start_date and unit.end_date):
            continue
        in_unit = [
            inv for d, invs in by_day.items() if unit.start_date <= d <= unit.end_date
            for inv in invs
        ]
        in_unit.sort(key=lambda i: (i.issued_at, i.number))
        arpa = sum((amount(i) for i in in_unit), Decimal(0))
        fact = facts.get(unit.id)
        entered = fact["revenue"] if fact else Decimal(0)
        state = status_of(entered, arpa)
        if state == "empty":
            continue
        days.append({
            "period_id": unit.id,
            "kind": unit.kind,
            "date": unit.start_date.isoformat(),
            "end": unit.end_date.isoformat(),
            "label": unit.label,
            "entered": entered,
            "arpa": arpa,
            "diff": entered - arpa,
            "status": state,
            "approved": bool(fact) and fact["statuses"] == {"approved"},
            "invoices": [
                {
                    "number": i.number, "date": i.issued_at.isoformat(),
                    "kind": i.kind, "customer": _customer_key(i)[1],
                    "amount": amount(i), "book": i.book,
                    "maybe_duplicate": is_twin(i),
                }
                for i in in_unit
            ],
        })

    counts = defaultdict(int)
    for d in days:
        counts[d["status"]] += 1
    entered_total = sum((d["entered"] for d in days), Decimal(0))
    arpa_total = sum((amount(i) for i in invoices), Decimal(0))
    return {
        "employee": {"id": employee.id, "name": employee.full_name_fa},
        "period": {"id": period.id, "label": period.label,
                   "start": start.isoformat(), "end": end.isoformat()},
        "channel": channel,
        "grain": units[0].kind if units else PeriodKind.MONTH,
        "tolerance_pct": float(TOLERANCE * 100),
        # Which آرپا figure every amount here is: «مبلغ برگه» or «مبلغ فروش».
        "with_vat": vat,
        "totals": {
            "arpa": arpa_total,
            "entered": entered_total,
            "diff": entered_total - arpa_total,
            "agree": agree(entered_total, arpa_total),
            "invoices": sum(1 for i in invoices if i.kind == i.Kind.SALE),
            "returns": sum(1 for i in invoices if i.kind != i.Kind.SALE),
            "customers": len(customers),
        },
        "counts": dict(counts),
        "customers": customers,
        "days": days,
    }
