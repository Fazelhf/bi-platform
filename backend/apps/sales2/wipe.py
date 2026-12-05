"""
«پاک‌سازی مطالبات» — empty what مطالبات is built from, to load it again.

Each part can be chosen on its own; each is what one upload brings back:

* **arpa** — فاکتورها و مرجوعی‌های آمده از آرپا (external_ref «arpa:…»),
  with their lines, حواله‌ها and «تسویه در آرپا» receipts. Back with the
  next «ورود از آرپا» (or «بارگذاری دوباره» here), which runs `cutover.sync`.
* **openings** — مانده‌ی اول دوره of every customer. Nothing here rebuilds it
  (CRM holds no invoices from before its first); it was set by an older
  cut-over and is entered again by hand if still wanted.
* **receipts** — دریافت‌های ثبت‌شده در فروش ۲ (by hand or from the Excel
  receipts import). Not on by default: nothing reloads these by itself.
* **ledger** — the imported آرپا «دفتر حساب» files and the hand-kept
  «گزارش وصولی» figures (`LedgerAccount` and its entries).

Never touched: customers, products, proformas (the ones from CRM deals
included), and documents made in فروش ۲ itself — those only lose their link
to an آرپا document that goes.
"""
from __future__ import annotations

from django.db import transaction

from apps.sales2.models import (
    CommissionOverride, CustomerAccount, Delivery, DeliveryLine, LedgerAccount, LedgerEntry,
    Receipt, ReceiptAllocation, SalesDocument, SalesDocumentLine,
)

#: The phrase that has to be typed — a button alone is one slip away.
CONFIRM = "پاک شود"

PARTS = {
    "arpa": "فاکتورها، مرجوعی‌ها و تسویه‌های آمده از آرپا",
    "openings": "مانده‌ی اول دوره‌ی مشتریان",
    "receipts": "دریافت‌های ثبت‌شده در فروش ۲ (دستی / اکسل)",
    "ledger": "دفتر حساب آرپا و گزارش وصولی واردشده",
}
DEFAULT = ("arpa", "openings", "ledger")


def _arpa_docs():
    return SalesDocument.objects.filter(external_ref__startswith="arpa:")


def _arpa_receipts():
    return Receipt.objects.filter(method=Receipt.Method.ARPA)


def _local_receipts():
    return Receipt.objects.exclude(method=Receipt.Method.ARPA)


def counts() -> dict:
    docs = _arpa_docs()
    parts = [
        {"key": "arpa", "label": PARTS["arpa"], "default": True, "items": [
            {"label": "فاکتور آرپا", "count": docs.filter(kind=SalesDocument.Kind.INVOICE).count()},
            {"label": "مرجوعی آرپا", "count": docs.filter(kind=SalesDocument.Kind.RETURN).count()},
            {"label": "ردیف فاکتور", "count": SalesDocumentLine.objects.filter(document__in=docs).count()},
            {"label": "حواله‌ی خروج", "count": Delivery.objects.filter(invoice__in=docs).count()},
            {"label": "تسویه در آرپا", "count": _arpa_receipts().count()},
            {"label": "پورسانت دستیِ روی این ردیف‌ها (هم پاک می‌شود)",
             "count": CommissionOverride.objects.filter(line__document__in=docs).count()},
        ], "reload": "دکمه‌ی «بارگذاری دوباره از آرپا» یا ورود فایل آرپا در CRM"},
        {"key": "openings", "label": PARTS["openings"], "default": True, "items": [
            {"label": "مشتری با مانده‌ی اول دوره",
             "count": CustomerAccount.objects.exclude(opening_balance_rial=0).count()},
        ], "reload": "از فایل آرپا برنمی‌گردد (CRM فاکتور قبل از ۱۴۰۵ ندارد) — مانده‌ی فعلی از یک انتقال قدیمی مانده"},
        {"key": "receipts", "label": PARTS["receipts"], "default": False, "items": [
            {"label": "دریافت", "count": _local_receipts().count()},
        ], "reload": "ورود اکسل «دریافت‌ها» یا ثبت دوباره در «دریافت و چک»"},
        {"key": "ledger", "label": PARTS["ledger"], "default": True, "items": [
            {"label": "حساب مشتری در دفتر آرپا", "count": LedgerAccount.objects.count()},
            {"label": "ردیف دفتر", "count": LedgerEntry.objects.count()},
        ], "reload": "مطالبات ← «طبق دفتر آرپا» ← ورود دفتر حساب / گزارش وصولی"},
    ]
    return {"parts": parts, "confirm": CONFIRM}


@transaction.atomic
def wipe(parts) -> dict:
    """Delete the chosen parts in one transaction. Returns what went, by label."""
    parts = [p for p in parts if p in PARTS]
    removed: dict[str, int] = {}
    if "receipts" in parts:
        local = _local_receipts()
        ReceiptAllocation.objects.filter(receipt__in=local).delete()
        removed["دریافت فروش ۲"] = local.delete()[0]
    if "arpa" in parts:
        docs = _arpa_docs()
        lines = SalesDocumentLine.objects.filter(document__in=docs)
        # Documents made here keep themselves, only losing the link.
        SalesDocument.objects.filter(source__in=docs).exclude(pk__in=docs).update(source=None)
        SalesDocumentLine.objects.filter(source_line__in=lines).exclude(document__in=docs) \
            .update(source_line=None)
        # Allocations of any receipt to these invoices (the receipt itself
        # stays, and still counts against the customer's balance).
        ReceiptAllocation.objects.filter(invoice__in=docs).delete()
        removed["تسویه در آرپا"] = _arpa_receipts().delete()[0]
        DeliveryLine.objects.filter(delivery__invoice__in=docs).delete()
        removed["حواله‌ی خروج"] = Delivery.objects.filter(invoice__in=docs).delete()[0]
        # Returns among them point at invoices among them: clear first.
        docs.update(source=None)
        SalesDocumentLine.objects.filter(document__in=docs).update(source_line=None)
        removed["سند آرپا"] = docs.count()
        docs.delete()
    if "openings" in parts:
        removed["مانده‌ی اول دوره"] = CustomerAccount.objects.exclude(opening_balance_rial=0) \
            .update(opening_balance_rial=0, opening_as_of=None)
    if "ledger" in parts:
        removed["ردیف دفتر"] = LedgerEntry.objects.count()
        removed["حساب دفتر آرپا"] = LedgerAccount.objects.count()
        LedgerAccount.objects.all().delete()
    return removed


def reload() -> list[str]:
    """
    Bring فروش ۲ back from what CRM holds: every آرپا invoice, return and its
    settlement (`cutover.sync`). Opening balances are not rebuilt here: CRM
    no longer holds the invoices from before the first one it has.
    """
    from apps.sales2 import cutover

    rep = cutover.sync()
    if rep is None:
        return ["در CRM هیچ فاکتور آرپایی نیست — اول فایل آرپا را در CRM وارد کنید."]
    return rep.lines()
