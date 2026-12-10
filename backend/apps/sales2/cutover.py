"""
Cut-over: bringing the company's sales so far into فروش ۲.

From the cut-over day on, every آرپا invoice (and return) becomes an issued
فروش ۲ document numbered «ARPA-<year>-<number>», with its lines, its
salesperson and accounting's own totals; what accounting had settled on it
becomes one confirmed «تسویه در آرپا» receipt allocated to it; and since the
goods already left, one issued حواله covers them. Before that day nothing is
brought line by line: each customer gets an opening balance, the sum of what
آرپا still shows as unsettled.

Open CRM deals with product lines become draft proformas linked to their
deal, for the salesperson to check and issue.

Repeatable: every document and receipt carries `external_ref`, and a second
run skips what the first brought (and picks up invoices whose customer has
since been matched in CRM). Invoices with no CRM customer are reported, not
guessed at.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.core import jalali
from apps.crm.models import Deal, Product, SalesInvoice
from apps.sales2 import cost_import, pricing, services
from apps.sales2.models import (
    ZERO,
    CustomerAccount,
    Delivery,
    DeliveryLine,
    Receipt,
    ReceiptAllocation,
    Sales2Setting,
    SalesDocument,
    SalesDocumentLine,
)

Kind = SalesDocument.Kind
Status = SalesDocument.Status


@dataclass
class Report:
    opening_customers: int = 0
    opening_total: Decimal = ZERO
    invoices: int = 0
    returns: int = 0
    receipts: int = 0
    skipped_existing: int = 0
    products_created: int = 0
    proformas: int = 0
    receipts_updated: int = 0
    unmatched: list = field(default_factory=list)  # (number, party, total)
    cancelled: list = field(default_factory=list)  # (number, customer, total): gone from آرپا
    gone_skipped: int = 0
    returns_linked: int = 0
    refreshed: int = 0

    def lines(self) -> list[str]:
        out = [
            f"مانده‌ی اول دوره: {self.opening_customers} مشتری · {int(self.opening_total):,} ریال",
            f"فاکتور: {self.invoices} · مرجوعی: {self.returns} · دریافت «تسویه در آرپا»: {self.receipts}",
            f"از قبل منتقل‌شده: {self.skipped_existing} · تسویه‌ی به‌روزشده: {self.receipts_updated}"
            f" · کالای تازه: {self.products_created}",
            f"پیش‌فاکتور پیش‌نویس از معاملات باز: {self.proformas}",
        ]
        if self.unmatched:
            total = sum((u[2] for u in self.unmatched), ZERO)
            out.append(f"بدون مشتری CRM (منتقل نشد): {len(self.unmatched)} فاکتور · {int(total):,} ریال")
        if self.cancelled:
            total = sum((c[2] for c in self.cancelled), ZERO)
            out.append(f"ابطال‌شده در آرپا (در فروش ۲ هم ابطال شد): {len(self.cancelled)} برگه · "
                       f"{int(total):,} ریال — " + "، ".join(f"{n} ({c})" for n, c, _ in self.cancelled[:10]))
        if self.gone_skipped:
            out.append(f"⚠ {self.gone_skipped} برگه در CRM نیست — بیش از حد عادی؛ ابطال نشد. ورود آرپا را کامل کنید.")
        if self.refreshed:
            out.append(f"برگه‌هایی که مبلغشان در آرپا عوض شده بود و به‌روز شد: {self.refreshed}")
        if self.returns_linked:
            out.append(f"مرجوعی‌های وصل‌شده به فاکتورشان: {self.returns_linked}")
        return out


def _aware(d: date) -> datetime:
    return timezone.make_aware(datetime.combine(d, time(12)))


def _product_for(item, created: list) -> Product:
    """The item's CRM product; else one matched by name; else a new one."""
    if item.product_id:
        return item.product
    key = cost_import.product_key(item.product_name or item.product_code)
    for p in Product.objects.filter(name_fa__icontains=key.split(" - ")[0] if key else "~"):
        if cost_import.product_key(p.name_fa) == key:
            return p
    n = 1
    while Product.objects.filter(code=f"s2-{n}").exists():
        n += 1
    p = Product.objects.create(code=f"s2-{n}", name_fa=key or item.product_code or "کالای آرپا",
                               unit=Product.Unit.ROLL)
    created.append(p)
    return p


def _opening(cutover: date, report: Report) -> None:
    rows = (SalesInvoice.objects.filter(issued_at__lt=cutover, customer__isnull=False)
            .values("customer_id").annotate(s=Sum("unsettled_rial")))
    for r in rows:
        amount = r["s"] or ZERO
        acc, _ = CustomerAccount.objects.get_or_create(customer_id=r["customer_id"])
        acc.opening_balance_rial = amount
        acc.opening_as_of = cutover
        acc.save(update_fields=["opening_balance_rial", "opening_as_of", "updated_at"])
        if amount:
            report.opening_customers += 1
            report.opening_total += amount


#: Why a brought document was cancelled here: its آرپا برگه is gone.
GONE_REASON = "این برگه در آرپا ابطال/حذف شده است"
#: More vanished than this share of brought documents is a wiped or partial
#: CRM, not a wave of cancellations: nothing is cancelled and it is reported.
GONE_MAX_SHARE = Decimal("0.1")


def _retire_vanished(report: Report) -> None:
    """
    A brought invoice or return whose آرپا برگه no longer exists in CRM was
    cancelled (ابطال) in آرپا — often reissued under a new number. Kept as
    issued it stays in مطالبات and the debt counts twice.
    """
    codes = set(SalesInvoice.objects.values_list("code", flat=True))
    brought = SalesDocument.objects.filter(
        external_ref__startswith="arpa:", status=Status.ISSUED, kind__in=(Kind.INVOICE, Kind.RETURN))
    gone = [d for d in brought if d.external_ref[len("arpa:"):] not in codes]
    if not gone:
        return
    if len(gone) > max(5, int(brought.count() * GONE_MAX_SHARE)):
        report.gone_skipped = len(gone)
        return
    now = timezone.now()
    for doc in gone:
        doc.status, doc.cancelled_at, doc.cancel_reason = Status.CANCELLED, now, GONE_REASON
        doc.save(update_fields=["status", "cancelled_at", "cancel_reason", "updated_at"])
        Delivery.objects.filter(invoice=doc, status=Delivery.Status.ISSUED).update(
            status=Delivery.Status.CANCELLED, cancel_reason=GONE_REASON)
        Receipt.objects.filter(external_ref=doc.external_ref, status=Receipt.Status.ISSUED).update(
            status=Receipt.Status.CANCELLED, cancel_reason=GONE_REASON)
        # A return that pointed at it now offsets nothing in particular.
        SalesDocument.objects.filter(source=doc, kind=Kind.RETURN).update(source=None)
        report.cancelled.append((doc.number, doc.customer.name_fa if doc.customer_id else "", doc.total_rial))


def _reinstate(doc: SalesDocument) -> None:
    """A برگه cancelled here as vanished that آرپا has again."""
    doc.status, doc.cancelled_at, doc.cancel_reason = Status.ISSUED, None, ""
    doc.save(update_fields=["status", "cancelled_at", "cancel_reason", "updated_at"])
    Delivery.objects.filter(invoice=doc, cancel_reason=GONE_REASON).update(
        status=Delivery.Status.ISSUED, cancel_reason="")
    Receipt.objects.filter(external_ref=doc.external_ref, cancel_reason=GONE_REASON).update(
        status=Receipt.Status.ISSUED, cancel_reason="")


def _link_returns(report: Report) -> None:
    """
    آرپا's «مرجوع از فروش» names no invoice, and آرپا leaves the invoice it
    reverses unsettled, so a brought return with no `source` lowers the
    customer's balance but not any invoice: per-invoice views (سررسید گذشته،
    open invoices) kept showing it as owed. Link each to the customer's open
    invoice it reverses: the one whose remaining equals it, else the oldest
    open invoice big enough to hold it.
    """
    rets = SalesDocument.objects.filter(
        external_ref__startswith="arpa:", kind=Kind.RETURN, status=Status.ISSUED,
        source__isnull=True, customer__isnull=False).order_by("doc_date", "id")
    def book(ref: str) -> bool:   # رول مارکت codes start «arpa2-inv»
        return ref.startswith("arpa:arpa2-")

    for ret in rets:
        open_ = [(inv, amt) for inv, amt in services.open_invoices(ret.customer)
                 if inv.external_ref.startswith("arpa:") and book(inv.external_ref) == book(ret.external_ref)]
        pick = next((inv for inv, amt in open_ if amt == ret.total_rial), None)
        if pick is None:
            pick = next((inv for inv, amt in sorted(open_, key=lambda x: (x[0].doc_date, x[0].id))
                         if amt >= ret.total_rial), None)
        if pick is not None:
            ret.source = pick
            ret.save(update_fields=["source", "updated_at"])
            report.returns_linked += 1


def _invoice(inv: SalesInvoice, report: Report, created: list) -> None:
    ref = f"arpa:{inv.code}"
    existing = SalesDocument.objects.filter(external_ref=ref).first()
    if existing is not None:
        report.skipped_existing += 1
        if existing.status == Status.CANCELLED and existing.cancel_reason == GONE_REASON:
            _reinstate(existing)
        if existing.status == Status.ISSUED:
            _refresh(existing, inv, report)
        if existing.kind == Kind.INVOICE and existing.status == Status.ISSUED:
            _settle(existing, inv, report)
        return
    is_return = inv.kind == SalesInvoice.Kind.RETURN
    jy, _, _ = jalali.from_gregorian(inv.issued_at)
    net, vat, total = abs(inv.amount_rial), abs(inv.vat_rial), abs(inv.total_rial)
    vat_pct = (vat / net * 100).quantize(Decimal("0.01")) if net and vat else ZERO
    number = f"ARPA-{jy}-{inv.number}"
    kind = Kind.RETURN if is_return else Kind.INVOICE
    if SalesDocument.objects.filter(kind=kind, number=number).exists():
        number = f"{number}-{inv.pk}"
    c = inv.customer
    doc = SalesDocument.objects.create(
        kind=kind, number=number, status=Status.ISSUED, external_ref=ref,
        customer=c, salesperson=inv.owner, channel=inv.channel or "",
        doc_date=inv.issued_at, due_date=inv.due_date,
        settlement=SalesDocument.Settlement.CREDIT if inv.payment_terms and "نقد" not in inv.payment_terms
        else SalesDocument.Settlement.CASH,
        period=services.month_period(inv.issued_at),
        is_official=bool(vat), vat_pct=vat_pct or Sales2Setting.load().vat_pct,
        return_type=SalesDocument.ReturnType.GOODS,
        customer_name=c.name_fa, customer_national_id=c.national_id,
        customer_economic_code=c.economic_code, customer_address=c.address,
        customer_postal_code=c.postal_code, customer_phone=c.mobile or c.phone,
        subtotal_rial=net + abs(inv.discount_rial), discount_rial=abs(inv.discount_rial),
        net_rial=net, vat_rial=vat, total_rial=total,
        issued_at=_aware(inv.issued_at),
        issue_checks=[{"code": "imported", "level": "warn", "line": None,
                       "message": f"منتقل‌شده از آرپا (برگه‌ی {inv.number})؛ کنترل‌های صدور اجرا نشده."}],
        note=f"منتقل‌شده از آرپا · برگه {inv.number}" + (f" · {inv.note}" if inv.note else ""),
    )
    cost_total = ZERO
    for i, it in enumerate(inv.items.all()):
        product = _product_for(it, created)
        qty = abs(it.quantity)
        line_net = abs(it.amount_rial)
        gross = (qty * it.unit_price_rial).quantize(Decimal(1))
        cost = pricing.accounting_cost(product, None, inv.issued_at) or ZERO
        line_vat = (line_net * vat_pct / 100).quantize(Decimal(1)) if vat_pct else ZERO
        line = SalesDocumentLine.objects.create(
            document=doc, sort_order=i, product=product,
            product_name=it.product_name or product.name_fa, unit=it.sub_unit or product.get_unit_display(),
            quantity=qty, unit_price_rial=it.unit_price_rial,
            gross_rial=max(gross, line_net), discount_rial=max(ZERO, gross - line_net),
            net_rial=line_net, vat_rial=line_vat, total_rial=line_net + line_vat,
            unit_cost_rial=cost,
        )
        cost_total += (qty * cost).quantize(Decimal(1))
        if not is_return:
            # The goods left before the cut-over; one حواله records it.
            dlv = getattr(doc, "_arpa_delivery", None)
            if dlv is None:
                dlv = Delivery.objects.create(
                    invoice=doc, delivery_date=inv.issued_at, status=Delivery.Status.ISSUED,
                    number=f"DLV-{number}", issued_at=_aware(inv.issued_at),
                    note="تحویل پیش از انتقال به فروش ۲",
                )
                doc._arpa_delivery = dlv
            DeliveryLine.objects.create(delivery=dlv, invoice_line=line, quantity=qty)
    doc.cost_rial = cost_total
    doc.save(update_fields=["cost_rial"])

    if is_return:
        report.returns += 1
        return
    report.invoices += 1
    _settle(doc, inv, report)


def _settle(doc: SalesDocument, inv: SalesInvoice, report: Report) -> None:
    """
    The «تسویه در آرپا» receipt on `doc`, at what آرپا says is settled *now*.

    Run again after every آرپا import, so an invoice paid since it was brought
    over stops showing as owed in مطالبات.
    """
    ref = f"arpa:{inv.code}"
    settled = min(abs(inv.settled_rial), doc.total_rial)
    r = Receipt.objects.filter(external_ref=ref).first()
    if r is None:
        if settled <= 0:
            return
        r = Receipt.objects.create(
            customer=doc.customer, received_on=inv.issued_at, method=Receipt.Method.ARPA,
            amount_rial=settled, number=f"RCV-{doc.number}", external_ref=ref,
            period=services.month_period(inv.issued_at),
            finance_status=Receipt.FinanceStatus.CONFIRMED, finance_at=timezone.now(),
            finance_note="تسویه‌شده در آرپا", note=f"برگه‌ی آرپا {inv.number}",
        )
        ReceiptAllocation.objects.create(receipt=r, invoice=doc, amount_rial=settled)
        report.receipts += 1
    else:
        # It mirrors آرپا, so آرپا's figure wins: the amount, and a receipt
        # cancelled here (or its allocation lost) while آرپا still shows it
        # settled comes back — otherwise a paid invoice stays in مطالبات.
        changed = []
        if r.amount_rial != settled:
            r.amount_rial = settled
            changed.append("amount_rial")
        if settled > 0 and r.status != Receipt.Status.ISSUED:
            r.status, r.cancel_reason = Receipt.Status.ISSUED, ""
            changed += ["status", "cancel_reason"]
        if changed:
            r.save(update_fields=changed + ["updated_at"])
        allocs = ReceiptAllocation.objects.filter(receipt=r)
        if settled > 0 and not allocs.filter(invoice=doc).exists():
            allocs.delete()
            ReceiptAllocation.objects.create(receipt=r, invoice=doc, amount_rial=settled)
            changed.append("allocation")
        elif allocs.exclude(amount_rial=settled).exists():
            allocs.update(amount_rial=settled)
            changed.append("allocation")
        if changed:
            report.receipts_updated += 1


def _refresh(doc: SalesDocument, inv: SalesInvoice, report: Report) -> None:
    """
    An invoice edited in آرپا after it was brought over: its amounts follow,
    so مطالبات and the analysis read what accounting has now. (Lines stay as
    first brought; the header is what every balance reads.)
    """
    net, vat, total = abs(inv.amount_rial), abs(inv.vat_rial), abs(inv.total_rial)
    if inv.owner_id and doc.salesperson_id != inv.owner_id:
        # «بازاریاب بدون پورسانت» now reads as «فروش بدون بازاریاب».
        doc.salesperson_id = inv.owner_id
        doc.save(update_fields=["salesperson", "updated_at"])
    if (inv.channel or "") != doc.channel:
        # A manager's ruling, or the import's rule that a single-channel
        # کارشناس decides the channel, moved it; the dashboards read it here.
        doc.channel = inv.channel or ""
        doc.save(update_fields=["channel", "updated_at"])
    if (doc.net_rial, doc.vat_rial, doc.total_rial) == (net, vat, total) and doc.due_date == inv.due_date:
        return
    doc.net_rial, doc.vat_rial, doc.total_rial = net, vat, total
    doc.discount_rial = abs(inv.discount_rial)
    doc.subtotal_rial = net + doc.discount_rial
    doc.due_date = inv.due_date
    doc.save(update_fields=["net_rial", "vat_rial", "total_rial", "discount_rial", "subtotal_rial",
                            "due_date", "updated_at"])
    report.refreshed += 1


def _deals(report: Report) -> None:
    today = timezone.localdate()
    setting = Sales2Setting.load()
    for deal in Deal.objects.filter(status=Deal.Status.OPEN, items__isnull=False) \
            .distinct().select_related("customer", "owner").prefetch_related("items__product"):
        ref = f"deal:{deal.pk}"
        if SalesDocument.objects.filter(external_ref=ref).exists():
            report.skipped_existing += 1
            continue
        doc = SalesDocument.objects.create(
            kind=Kind.PROFORMA, status=Status.DRAFT, external_ref=ref, deal=deal,
            customer=deal.customer, salesperson=deal.owner, channel=deal.channel or "",
            doc_date=today, valid_until=today + timedelta(days=setting.proforma_valid_days),
            vat_pct=setting.vat_pct, note=f"از معامله‌ی CRM: {deal.title}",
        )
        for i, it in enumerate(deal.items.all()):
            SalesDocumentLine.objects.create(
                document=doc, sort_order=i, product=it.product, quantity=it.quantity,
                unit_price_rial=it.unit_price_rial, discount_pct=it.discount_pct,
            )
        services.recalc(doc)
        report.proformas += 1


def run(cutover: date, dry_run: bool = False) -> Report:
    """Bring the sales over. `dry_run` does it all and rolls it back."""
    report = Report()
    created: list = []
    try:
        with transaction.atomic():
            _opening(cutover, report)
            for inv in SalesInvoice.objects.filter(issued_at__gte=cutover) \
                    .select_related("customer", "owner").prefetch_related("items__product") \
                    .order_by("issued_at", "number"):
                if inv.customer_id is None:
                    report.unmatched.append((inv.number, inv.party_name, abs(inv.total_rial)))
                    continue
                _invoice(inv, report, created)
            _deals(report)
            report.products_created = len(created)
            if dry_run:
                raise _DryRun
    except _DryRun:
        pass
    return report


def sync(dry_run: bool = False) -> Report | None:
    """
    Every آرپا invoice in CRM, from the first one, into فروش ۲ — run after
    each آرپا import so فروش ۲ never lags CRM.

    Unlike a dated cut-over there is no «before» left, so an opening balance
    an earlier cut-over set for a period whose invoices are now brought one by
    one would count the same debt twice: those are cleared. Open deals are not
    turned into proformas here; that stays a one-off of `run`.
    """
    first = SalesInvoice.objects.order_by("issued_at").values_list("issued_at", flat=True).first()
    if first is None:
        return None
    report = Report()
    created: list = []
    try:
        with transaction.atomic():
            CustomerAccount.objects.filter(opening_as_of__gt=first).update(
                opening_balance_rial=0, opening_as_of=None)
            for inv in SalesInvoice.objects.filter(issued_at__gte=first)                     .select_related("customer", "owner").prefetch_related("items__product")                     .order_by("issued_at", "number"):
                if inv.customer_id is None:
                    report.unmatched.append((inv.number, inv.party_name, abs(inv.total_rial)))
                    continue
                _invoice(inv, report, created)
            _retire_vanished(report)
            _link_returns(report)
            report.products_created = len(created)
            if dry_run:
                raise _DryRun
    except _DryRun:
        pass
    return report


class _DryRun(Exception):
    pass


@transaction.atomic
def undo() -> dict:
    """Take back everything a cut-over brought, and nothing else."""
    docs = SalesDocument.objects.exclude(external_ref="")
    receipts = Receipt.objects.exclude(external_ref="")
    n = {"documents": docs.count(), "receipts": receipts.count()}
    ReceiptAllocation.objects.filter(receipt__in=receipts).delete()
    receipts.delete()
    DeliveryLine.objects.filter(delivery__invoice__in=docs).delete()
    Delivery.objects.filter(invoice__in=docs).delete()
    SalesDocumentLine.objects.filter(document__in=docs).delete()
    docs.delete()
    n["openings"] = CustomerAccount.objects.exclude(opening_balance_rial=0).update(
        opening_balance_rial=0, opening_as_of=None)
    return n
