"""
فروش ۲ — the sales documents themselves, issued here rather than imported.

Everything else in the platform *reads* sales: `sales.FactSalesMonthly` is a
figure a manager types once a month, and `crm.SalesInvoice` is a copy of what
آرپا already issued. This module is where a sale is *made*: a پیش‌فاکتور is
written and sent, becomes a فاکتور, leaves the warehouse on a حواله, and is
paid off by a دریافت. Built beside the existing sales section, for admins
only, to be merged into it once it has earned that.

The rules that shape the models:

* **The customer and product files are CRM's.** A second customer list is
  how two records of one company start to disagree, so documents point at
  `crm.Customer` and `crm.Product`. What CRM lacks — a credit limit, a sale
  price, a cost — lives here, one-to-one beside the row it describes, so the
  merge later is a column move rather than a de-duplication.

* **An issued document does not change.** A فاکتور is a legal record: once it
  has a number it is printed, sent and booked, and a figure on it that moved
  afterwards would disagree with the paper in the customer's hands. So a
  document is freely editable as a draft and frozen at issue — the customer's
  name and codes, each line's price and cost are copied onto it, and its
  totals are stored. (This is the opposite of بازرگانی, which computes totals
  on read; there nothing is ever issued to anyone.) Mistakes are undone by
  ابطال or a مرجوعی, never by editing.

* **Numbers are handed out at issue, never to drafts.** Invoice numbers must
  run without gaps; a draft that is abandoned must not burn one.
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import DimPeriod, TimeStampedModel

ZERO = Decimal(0)
#: مالیات بر ارزش افزوده. Each document keeps its own copy of the rate, so the
#: day the rate changes last year's invoices do not change with it.
DEFAULT_VAT_PCT = Decimal(10)
#: How long a received cheque may stay unregistered in سامانه صیاد before it
#: stops counting as payment — the company's rule, not the law's.
SAYAD_GRACE = timedelta(hours=48)


class Grade(models.TextChoices):
    SP = "SP", "SP · استراتژیک"
    A = "A", "A · ممتاز"
    B = "B", "B · خوب"
    C = "C", "C · پرریسک/کم‌اولویت"


#: Weights of the customer score — the book's proposal, to be approved by
#: sales management and finance (editable in تنظیمات).
DEFAULT_GRADE_WEIGHTS = {"profit": 25, "collection": 25, "volume": 20,
                         "strategic": 15, "service": 10, "growth": 5}


def default_grade_weights():
    return dict(DEFAULT_GRADE_WEIGHTS)


class Sales2Setting(TimeStampedModel):
    """
    One row: the company's letterhead and the module's policies.

    The header is printed on every پیش‌فاکتور and فاکتور, so it is data the
    admin edits rather than text baked into a template.
    """

    class CreditPolicy(models.TextChoices):
        BLOCK = "block", "جلوگیری از صدور"
        WARN = "warn", "فقط هشدار"
        OFF = "off", "بدون کنترل"

    company_name = models.CharField(max_length=200, blank=True)
    economic_code = models.CharField(max_length=20, blank=True)
    national_id = models.CharField(max_length=20, blank=True)
    registration_no = models.CharField(max_length=20, blank=True)
    address = models.CharField(max_length=400, blank=True)
    postal_code = models.CharField(max_length=10, blank=True)
    phone = models.CharField(max_length=60, blank=True)
    vat_pct = models.DecimalField(max_digits=5, decimal_places=2, default=DEFAULT_VAT_PCT)
    #: How long a پیش‌فاکتور holds its prices unless the document says otherwise.
    proforma_valid_days = models.PositiveSmallIntegerField(default=7)
    credit_policy = models.CharField(
        max_length=6, choices=CreditPolicy.choices, default=CreditPolicy.BLOCK
    )
    #: Printed under every document: delivery terms, bank account, etc.
    print_terms = models.TextField(blank=True)
    default_warehouse = models.ForeignKey(
        "Warehouse", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    # ---- کارت تصمیم پیش از صدور (کتاب فروش، فصل ۱۶ و ۲۰) ----------------
    #: کف حاشیه‌ی سود مصوب (٪). A document below it needs a written reason.
    margin_floor_pct = models.DecimalField(max_digits=5, decimal_places=2, default=5)
    #: «سفارش بزرگ‌تر از الگوی معمول»: this many times the customer's
    #: average invoice needs a written reason.
    big_order_factor = models.DecimalField(max_digits=4, decimal_places=1, default=2)
    grade_weights = models.JSONField(default=default_grade_weights)

    class Meta:
        verbose_name = "تنظیمات فروش ۲"

    @classmethod
    def load(cls) -> "Sales2Setting":
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class Warehouse(TimeStampedModel):
    """انبار — where a حواله takes the goods from."""

    code = models.CharField(max_length=20, unique=True)
    name_fa = models.CharField(max_length=120)
    address = models.CharField(max_length=300, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("name_fa",)
        verbose_name = "انبار"

    def __str__(self) -> str:
        return self.name_fa


class DocumentSequence(models.Model):
    """
    The last number issued in a series, per Jalali year.

    A stored counter rather than «highest number + 1»: that shortcut hands a
    cancelled document's number to the next one, and an invoice number exists
    precisely so that never happens.
    """

    prefix = models.CharField(max_length=8)
    jalali_year = models.PositiveSmallIntegerField()
    last_value = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = ("prefix", "jalali_year")

    def __str__(self) -> str:
        return f"{self.prefix}-{self.jalali_year}: {self.last_value}"


class ProductProfile(TimeStampedModel):
    """
    A CRM product as sales sees it: whether it is offered at all, its sale
    floor, and — for a roll — its size as data.

    The size used to be read out of the product's name («79 - 36 - ساده»),
    which works until a name is typed «79 -35 چاپي». Now it is filled once from
    the names and edited here; the price formula reads these fields.

    Price and cost do not live here: the price comes from the month's price
    list (`PriceSheet` for rolls, `PriceListItem` for the rest) and the cost
    from `AccountingCost`. One source each.
    """

    product = models.OneToOneField(
        "crm.Product", on_delete=models.CASCADE, related_name="sales2_profile"
    )
    #: Off: the product stays in CRM but leaves every sales dropdown.
    is_sellable = models.BooleanField(default=True)
    #: Below this a line is flagged — the floor a salesperson may discount to.
    min_price_rial = models.DecimalField(max_digits=18, decimal_places=0, default=0)
    #: A roll has both; anything else (labels) has neither.
    width_mm = models.PositiveSmallIntegerField(null=True, blank=True)
    length_m = models.PositiveSmallIntegerField(null=True, blank=True)
    is_printed = models.BooleanField(default=False)

    class Meta:
        verbose_name = "کالا در فروش"

    @property
    def is_roll(self) -> bool:
        return bool(self.width_mm and self.length_m)

    def __str__(self) -> str:
        return str(self.product)


class CustomerAccount(TimeStampedModel):
    """
    The credit side of a customer: how much they may owe, and whether sales
    to them are stopped. Beside `crm.Customer` rather than on it — CRM is a
    sales-team tool and a credit limit is a finance decision.
    """

    customer = models.OneToOneField(
        "crm.Customer", on_delete=models.CASCADE, related_name="sales2_account"
    )
    #: None means no limit has been set; zero means cash only.
    credit_limit_rial = models.DecimalField(
        max_digits=20, decimal_places=0, null=True, blank=True
    )
    credit_days = models.PositiveSmallIntegerField(default=0)
    #: توقف فروش — nothing may be invoiced to this customer.
    on_hold = models.BooleanField(default=False)
    note = models.CharField(max_length=300, blank=True)
    #: مانده‌ی اول دوره — what the customer owed on the cut-over day, carried
    #: from accounting. Counts as billed in every balance; invoices before
    #: that day are not brought over one by one.
    opening_balance_rial = models.DecimalField(max_digits=20, decimal_places=0, default=0)
    opening_as_of = models.DateField(null=True, blank=True)

    # ---- گرید مشتری (کتاب فروش، فصل ۱۷) --------------------------------
    #: The approved grade. The system only *suggests* A/B/C from the score
    #: (`apps.sales2.grading`); SP is never suggested — strategic importance
    #: is a management call. Approved by management, not by the salesperson.
    grade = models.CharField(max_length=2, choices=Grade.choices, blank=True)
    #: «ارزش استراتژیک» (0–100) — the one part of the score the data cannot
    #: tell: brand, market access, future development.
    strategic_score = models.PositiveSmallIntegerField(default=50)
    grade_score = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    grade_note = models.CharField(max_length=300, blank=True)
    grade_set_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )
    grade_set_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "حساب اعتباری مشتری"


class SalesDocumentQuerySet(models.QuerySet):
    def counted(self):
        """
        The documents that are sales — what an analysis of sales may sum.

        Leaves out what CRM's own reports leave out (`crm.reports` →
        `SalesInvoice.counted()` and `exclude(is_intercompany=True)`):

        * **فروش سوری** — still waiting for a ruling, or ruled fake.
        * **فی ما بین** — invoices to a sister company: real paper, not the
          sales team's work, and large enough (hundreds of billions) to
          swamp every figure they are counted into.

        `cutover.sync` brings every آرپا invoice over, these included, so a
        ruling of «واقعی» later needs nothing copied. Read at query time, so a
        ruling takes effect at once, either way.
        """
        from django.db.models import Q, Value
        from django.db.models.functions import Concat

        from apps.crm.models import NOT_COUNTED, SalesInvoice

        not_counted = (
            SalesInvoice.objects.filter(Q(review__in=NOT_COUNTED) | Q(is_intercompany=True))
            .annotate(ref=Concat(Value("arpa:"), "code", output_field=models.CharField()))
            .values("ref")
        )
        # A list read once, not a lookup per document: the ref is computed, so
        # no index serves it, and a correlated EXISTS scanned every CRM
        # invoice again for each document (2s a query).
        return self.exclude(external_ref__in=not_counted).exclude(customer__is_intercompany=True)


class SalesDocument(TimeStampedModel):
    """
    پیش‌فاکتور، فاکتور فروش یا مرجوعی — one table, three kinds.

    They share every column that matters (customer, lines, prices, VAT) and
    each is born from the one before it: a فاکتور from a پیش‌فاکتور, a
    مرجوعی from a فاکتور. One table makes that chain a single `source` link
    and lets the customer's page list their whole history in one query.
    """

    class Kind(models.TextChoices):
        PROFORMA = "proforma", "پیش‌فاکتور"
        INVOICE = "invoice", "فاکتور فروش"
        RETURN = "return", "مرجوعی"

    class Status(models.TextChoices):
        DRAFT = "draft", "پیش‌نویس"
        ISSUED = "issued", "صادر شده"
        CANCELLED = "cancelled", "ابطال"

    class ReturnType(models.TextChoices):
        #: Goods that went out and came back (capped by what was delivered).
        GOODS = "goods", "مرجوعی کالا"
        #: The undelivered part written off — money only, no goods move.
        UNDELIVERED = "undelivered", "کسر تحویل‌نشده"

    class Settlement(models.TextChoices):
        CASH = "cash", "نقدی"
        CREDIT = "credit", "اعتباری"
        CHEQUE = "cheque", "چک"
        MIXED = "mixed", "ترکیبی"

    PREFIX = {Kind.PROFORMA: "PF", Kind.INVOICE: "INV", Kind.RETURN: "RET"}

    objects = SalesDocumentQuerySet.as_manager()

    kind = models.CharField(max_length=10, choices=Kind.choices)
    number = models.CharField(max_length=24, blank=True, db_index=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    source = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="derived"
    )

    customer = models.ForeignKey(
        "crm.Customer", on_delete=models.PROTECT, related_name="sales2_documents"
    )
    salesperson = models.ForeignKey(
        "sales.DimEmployee", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="sales2_documents",
    )
    channel = models.CharField(max_length=16, blank=True)
    deal = models.ForeignKey(
        "crm.Deal", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="sales2_documents",
    )
    warehouse = models.ForeignKey(
        Warehouse, null=True, blank=True, on_delete=models.SET_NULL, related_name="documents"
    )

    doc_date = models.DateField()
    #: پیش‌فاکتور only — prices hold until this day.
    valid_until = models.DateField(null=True, blank=True)
    #: فاکتور only — when the money is due.
    due_date = models.DateField(null=True, blank=True)
    settlement = models.CharField(
        max_length=8, choices=Settlement.choices, default=Settlement.CASH
    )
    period = models.ForeignKey(
        DimPeriod, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    #: فاکتور رسمی — carries VAT and goes to سامانه مودیان.
    is_official = models.BooleanField(default=True)
    vat_pct = models.DecimalField(max_digits=5, decimal_places=2, default=DEFAULT_VAT_PCT)

    # ---- Customer as printed, frozen at issue -------------------------------
    customer_name = models.CharField(max_length=200, blank=True)
    customer_national_id = models.CharField(max_length=20, blank=True)
    customer_economic_code = models.CharField(max_length=20, blank=True)
    customer_address = models.CharField(max_length=400, blank=True)
    customer_postal_code = models.CharField(max_length=10, blank=True)
    customer_phone = models.CharField(max_length=40, blank=True)

    # ---- Totals, recomputed from the lines while a draft ---------------------
    subtotal_rial = models.DecimalField(max_digits=20, decimal_places=0, default=0)
    discount_rial = models.DecimalField(max_digits=20, decimal_places=0, default=0)
    net_rial = models.DecimalField(max_digits=20, decimal_places=0, default=0)
    vat_rial = models.DecimalField(max_digits=20, decimal_places=0, default=0)
    total_rial = models.DecimalField(max_digits=20, decimal_places=0, default=0)
    cost_rial = models.DecimalField(max_digits=20, decimal_places=0, default=0)

    # ---- The issue ---------------------------------------------------------
    #: What the checks found when the document was issued, and whether each
    #: was overridden. Kept so «why was this sold at a loss?» has an answer.
    issue_checks = models.JSONField(default=list, blank=True)
    override_reason = models.CharField(max_length=400, blank=True)
    issued_at = models.DateTimeField(null=True, blank=True)
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=400, blank=True)
    #: پیش‌فاکتور only — its remainder closed by hand. How far a proforma has
    #: been invoiced is never stored; it is counted from the invoices (see
    #: `services.invoicing_state`), so only this human decision is kept.
    closed_at = models.DateTimeField(null=True, blank=True)
    close_reason = models.CharField(max_length=400, blank=True)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    #: مرجوعی only.
    return_type = models.CharField(
        max_length=12, choices=ReturnType.choices, default=ReturnType.GOODS
    )

    note = models.TextField(blank=True)
    #: Where a document came from when it was brought over rather than written
    #: here — «arpa:<code>» or «deal:<id>». Makes the move repeatable: a
    #: second run skips what the first one brought.
    external_ref = models.CharField(max_length=80, blank=True, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )

    class Meta:
        ordering = ("-doc_date", "-id")
        verbose_name = "سند فروش"
        indexes = [
            models.Index(fields=["kind", "status", "doc_date"]),
            models.Index(fields=["customer", "kind", "status"]),
            models.Index(fields=["salesperson", "doc_date"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["kind", "number"],
                condition=~models.Q(number=""),
                name="sales2_unique_number_per_kind",
            ),
        ]

    @property
    def is_draft(self) -> bool:
        return self.status == self.Status.DRAFT

    @property
    def profit_rial(self) -> Decimal:
        return (self.net_rial or ZERO) - (self.cost_rial or ZERO)

    def __str__(self) -> str:
        return f"{self.get_kind_display()} {self.number or f'#{self.pk}'}"


class SalesDocumentLine(TimeStampedModel):
    """
    One row of a document. The product's name, unit and cost are copied onto
    it so an issued document reads the same after the catalogue changes.
    """

    document = models.ForeignKey(
        SalesDocument, on_delete=models.CASCADE, related_name="lines"
    )
    #: The proforma line an invoice line came from, or the invoice line a
    #: return line gives back — how «چقدر از این ردیف برگشت خورد» is answered.
    source_line = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="derived"
    )
    product = models.ForeignKey(
        "crm.Product", on_delete=models.PROTECT, related_name="sales2_lines"
    )
    product_name = models.CharField(max_length=200, blank=True)
    unit = models.CharField(max_length=20, blank=True)
    #: 48 or 55 gsm for a roll — the same size is two different products in
    #: price and in فی حسابداری. Null for products without one.
    grammage = models.PositiveSmallIntegerField(null=True, blank=True)
    description = models.CharField(max_length=300, blank=True)
    sort_order = models.PositiveSmallIntegerField(default=0)

    quantity = models.DecimalField(max_digits=14, decimal_places=3, default=0)
    unit_price_rial = models.DecimalField(max_digits=18, decimal_places=0, default=0)
    discount_pct = models.DecimalField(max_digits=5, decimal_places=2, default=0)

    # Stored for the same reason as the document's totals.
    gross_rial = models.DecimalField(max_digits=20, decimal_places=0, default=0)
    discount_rial = models.DecimalField(max_digits=20, decimal_places=0, default=0)
    net_rial = models.DecimalField(max_digits=20, decimal_places=0, default=0)
    vat_rial = models.DecimalField(max_digits=20, decimal_places=0, default=0)
    total_rial = models.DecimalField(max_digits=20, decimal_places=0, default=0)
    unit_cost_rial = models.DecimalField(max_digits=18, decimal_places=0, default=0)
    #: Below-floor price as it was when the line was priced; see ProductProfile.
    min_price_rial = models.DecimalField(max_digits=18, decimal_places=0, default=0)

    class Meta:
        ordering = ("sort_order", "id")
        verbose_name = "ردیف سند فروش"

    def __str__(self) -> str:
        return f"{self.product_name} × {self.quantity}"


class Delivery(TimeStampedModel):
    """
    حواله خروج — goods leaving the warehouse against an invoice.

    An invoice may go out in several loads, so delivery is its own document
    with its own lines rather than a flag on the invoice. There is no stock
    ledger yet; this records what left and who carried it, and caps it at
    what was invoiced.
    """

    class Status(models.TextChoices):
        DRAFT = "draft", "پیش‌نویس"
        ISSUED = "issued", "خارج شده"
        CANCELLED = "cancelled", "ابطال"

    number = models.CharField(max_length=24, blank=True, db_index=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    invoice = models.ForeignKey(
        SalesDocument, on_delete=models.PROTECT, related_name="deliveries"
    )
    warehouse = models.ForeignKey(
        Warehouse, null=True, blank=True, on_delete=models.SET_NULL, related_name="deliveries"
    )
    delivery_date = models.DateField()
    receiver_name = models.CharField(max_length=150, blank=True)
    driver_name = models.CharField(max_length=150, blank=True)
    driver_phone = models.CharField(max_length=40, blank=True)
    vehicle_plate = models.CharField(max_length=40, blank=True)
    waybill_no = models.CharField("شماره بارنامه", max_length=40, blank=True)
    shipping_address = models.CharField(max_length=400, blank=True)
    #: As on a document: what the checks found at issue, and the reason given
    #: for going past one (a customer on hold, a credit limit exceeded).
    issue_checks = models.JSONField(default=list, blank=True)
    override_reason = models.CharField(max_length=400, blank=True)
    note = models.CharField(max_length=400, blank=True)
    issued_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=400, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )

    class Meta:
        ordering = ("-delivery_date", "-id")
        verbose_name = "حواله خروج"

    def __str__(self) -> str:
        return f"حواله {self.number or f'#{self.pk}'}"


class DeliveryLine(models.Model):
    delivery = models.ForeignKey(Delivery, on_delete=models.CASCADE, related_name="lines")
    invoice_line = models.ForeignKey(
        SalesDocumentLine, on_delete=models.PROTECT, related_name="delivery_lines"
    )
    quantity = models.DecimalField(max_digits=14, decimal_places=3, default=0)

    class Meta:
        unique_together = ("delivery", "invoice_line")


class Receipt(TimeStampedModel):
    """
    دریافت — money in from a customer, by any means.

    A cheque is a receipt with more to say, so its fields sit on this row
    rather than in a table of their own: one form, one list, one balance. What
    a cheque adds is a *life* — in hand, deposited, cleared or bounced — and a
    bounced cheque stops counting as paid.
    """

    class Method(models.TextChoices):
        CASH = "cash", "نقد"
        TRANSFER = "transfer", "واریز / حواله بانکی"
        POS = "pos", "کارتخوان"
        CHEQUE = "cheque", "چک"
        #: What accounting had already settled on an invoice brought over at
        #: cut-over. How it was paid is not known, only that it was.
        ARPA = "arpa", "تسویه در آرپا"

    class Status(models.TextChoices):
        ISSUED = "issued", "ثبت شده"
        CANCELLED = "cancelled", "ابطال"

    class FinanceStatus(models.TextChoices):
        PENDING = "pending", "در انتظار تأیید مالی"
        CONFIRMED = "confirmed", "تأیید مالی"
        REJECTED = "rejected", "رد مالی"

    class ChequeStatus(models.TextChoices):
        IN_HAND = "in_hand", "نزد صندوق"
        DEPOSITED = "deposited", "واگذار به بانک"
        CLEARED = "cleared", "وصول شد"
        BOUNCED = "bounced", "برگشتی"
        RETURNED = "returned", "عودت به مشتری"

    number = models.CharField(max_length=24, blank=True, db_index=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ISSUED)
    customer = models.ForeignKey(
        "crm.Customer", on_delete=models.PROTECT, related_name="sales2_receipts"
    )
    received_on = models.DateField()
    period = models.ForeignKey(
        DimPeriod, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    method = models.CharField(max_length=10, choices=Method.choices, default=Method.TRANSFER)
    amount_rial = models.DecimalField(max_digits=20, decimal_places=0, default=0)
    bank_account = models.ForeignKey(
        "finance.BankAccount", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="sales2_receipts",
    )
    reference_no = models.CharField("شماره پیگیری", max_length=60, blank=True)
    external_ref = models.CharField(max_length=80, blank=True, db_index=True)

    # ---- Cheque ------------------------------------------------------------
    cheque_no = models.CharField(max_length=30, blank=True)
    sayad_no = models.CharField("شناسه صیاد", max_length=16, blank=True)
    cheque_bank = models.CharField(max_length=100, blank=True)
    cheque_due_date = models.DateField(null=True, blank=True)
    cheque_drawer = models.CharField("صادرکننده", max_length=150, blank=True)
    cheque_status = models.CharField(
        max_length=10, choices=ChequeStatus.choices, blank=True
    )
    #: ثبت در سامانه صیاد. A cheque that is in the drawer but was never
    #: registered is not yet a cheque in law; it gets `SAYAD_GRACE` to be
    #: registered and after that stops counting as paid (see `is_lapsed`).
    sayad_registered = models.BooleanField(default=False)
    sayad_registered_at = models.DateTimeField(null=True, blank=True)

    note = models.CharField(max_length=400, blank=True)
    cancel_reason = models.CharField(max_length=400, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    #: Sales records a receipt; finance confirms the money really arrived.
    #: Until then it pays nothing (see `counts_as_paid`).
    finance_status = models.CharField(
        max_length=10, choices=FinanceStatus.choices, default=FinanceStatus.PENDING
    )
    finance_note = models.CharField(max_length=300, blank=True)
    finance_at = models.DateTimeField(null=True, blank=True)
    finance_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )

    class Meta:
        ordering = ("-received_on", "-id")
        verbose_name = "دریافت"
        indexes = [
            models.Index(fields=["customer", "status"]),
            models.Index(fields=["method", "cheque_status", "cheque_due_date"]),
        ]

    @property
    def sayad_deadline(self):
        """When an unregistered cheque stops counting. None when it is not one."""
        if self.method != self.Method.CHEQUE or self.sayad_registered or not self.created_at:
            return None
        return self.created_at + SAYAD_GRACE

    @property
    def is_lapsed(self) -> bool:
        """
        An unregistered cheque past its 48 hours. It leaves مطالبات entirely:
        its amount is owed again, as if it had never been handed over.
        Computed from the clock rather than written by a job, so it cannot
        be late and there is nothing to schedule.
        """
        deadline = self.sayad_deadline
        return bool(deadline and timezone.now() >= deadline)

    @property
    def counts_as_paid(self) -> bool:
        """
        A cancelled receipt, a cheque that bounced or went back, or one never
        registered in صیاد within its grace, paid nothing.
        """
        if self.status != self.Status.ISSUED or self.is_lapsed:
            return False
        if self.finance_status != self.FinanceStatus.CONFIRMED:
            return False
        return self.cheque_status not in (
            self.ChequeStatus.BOUNCED, self.ChequeStatus.RETURNED
        )

    def __str__(self) -> str:
        return f"دریافت {self.number or f'#{self.pk}'}"


class ReceiptAllocation(models.Model):
    """تسویه — which invoice a receipt paid, and how much of it."""

    receipt = models.ForeignKey(Receipt, on_delete=models.CASCADE, related_name="allocations")
    invoice = models.ForeignKey(
        SalesDocument, on_delete=models.PROTECT, related_name="allocations"
    )
    amount_rial = models.DecimalField(max_digits=20, decimal_places=0, default=0)

    class Meta:
        unique_together = ("receipt", "invoice")


# ===========================================================================
# لیست قیمت — the company's price workbook, as data
# ===========================================================================
#
# The workbook the sales manager sends out each week is four sheets (48 and
# 55 gsm, رسمی and غیر رسمی) of one formula:
#
#     price per roll = width_mm × length_m × base_fi × waste ÷ 1000 + اجرت برش
#
# with the 200-roll price as the base and +3% / +6% for 50 and 10 rolls. Only
# the base fi changes week to week; every size follows from it. So the base
# and the per-size fees are stored, the prices are computed, and changing one
# number reprices a sheet — which is what the workbook already did.
def version_key(jy: int, jm: int, jd: int = 1) -> int:
    """1405/06/06 → 14050606: price lists and costs compare by this."""
    return jy * 10000 + jm * 100 + jd


class Grammage(models.IntegerChoices):
    G48 = 48, "۴۸ گرم"
    G55 = 55, "۵۵ گرم"


def default_qty_tiers() -> list:
    """The workbook's three columns: 200 rolls at base, 50 at +3%, 10 at +6%."""
    return [{"min_qty": 200, "pct": 0}, {"min_qty": 50, "pct": 3}, {"min_qty": 0, "pct": 6}]


class PriceSheet(TimeStampedModel):
    name = models.CharField(max_length=60)
    grammage = models.PositiveSmallIntegerField(choices=Grammage.choices)
    is_official = models.BooleanField()
    #: «فی 02» — the base the whole sheet is priced from.
    base_fi_rial = models.DecimalField(max_digits=18, decimal_places=0, default=0)
    #: The 103% in the formula: paper lost to trimming and cores.
    waste_pct = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal(103))
    qty_tiers = models.JSONField(default=default_qty_tiers)
    #: The month this sheet is the price list of. It holds until a later
    #: month has its own sheet of the same weight and kind — the rule
    #: `AccountingCost` follows — so a document is always priced from the
    #: list of the month it was written in.
    jalali_year = models.PositiveSmallIntegerField()
    jalali_month = models.PositiveSmallIntegerField()
    #: With inflation a month may carry several lists — «لیست ۱ از ۱ شهریور،
    #: لیست ۲ از ۶ شهریور». A list holds from its day until the next one.
    jalali_day = models.PositiveSmallIntegerField(default=1)

    class Meta:
        ordering = ("-jalali_year", "-jalali_month", "-jalali_day", "grammage", "-is_official")
        verbose_name = "برگه لیست قیمت"
        unique_together = ("grammage", "is_official", "jalali_year", "jalali_month", "jalali_day")

    month_key = property(lambda self: self.jalali_year * 100 + self.jalali_month)
    version_key = property(lambda self: version_key(self.jalali_year, self.jalali_month, self.jalali_day))

    def __str__(self) -> str:
        return self.name


class PriceSheetRow(models.Model):
    sheet = models.ForeignKey(PriceSheet, on_delete=models.CASCADE, related_name="rows")
    width_mm = models.PositiveSmallIntegerField()
    length_m = models.PositiveSmallIntegerField()
    cut_fee_rial = models.DecimalField(max_digits=14, decimal_places=0, default=0)
    #: Added for a printed (چاپی) roll; the workbook lists it beside the size.
    print_fee_rial = models.DecimalField(max_digits=14, decimal_places=0, default=0)
    #: A few rows use 101% instead of the sheet's waste; null means the sheet's.
    waste_pct = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    note = models.CharField(max_length=60, blank=True)
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ("sort_order", "width_mm", "length_m")

    def __str__(self) -> str:
        return f"{self.width_mm}×{self.length_m}"


class PriceListItem(TimeStampedModel):
    """
    A fixed price in a month's price list — for what the roll formula does not
    price (labels and the like). Same month rule as `PriceSheet`.
    """

    product = models.ForeignKey(
        "crm.Product", on_delete=models.CASCADE, related_name="sales2_list_prices"
    )
    jalali_year = models.PositiveSmallIntegerField()
    jalali_month = models.PositiveSmallIntegerField()
    jalali_day = models.PositiveSmallIntegerField(default=1)
    price_rial = models.DecimalField(max_digits=18, decimal_places=0, default=0)
    is_official = models.BooleanField(default=True)

    class Meta:
        unique_together = ("product", "is_official", "jalali_year", "jalali_month", "jalali_day")
        ordering = ("-jalali_year", "-jalali_month", "-jalali_day")
        verbose_name = "قیمت ثابت لیست"

    month_key = property(lambda self: self.jalali_year * 100 + self.jalali_month)
    version_key = property(lambda self: version_key(self.jalali_year, self.jalali_month, self.jalali_day))


class AccountingCost(TimeStampedModel):
    """
    فی حسابداری — what accounting says one unit costs, per product and paper
    weight, from a Jalali month on. Commission margin and the loss check are
    both measured against it. `grammage` is 0 for products without one.

    A row is valid from its month until the product's next row: there is no
    «valid to» column to keep in step. A month's import adds rows and never
    overwrites an earlier month, so last month's profit and commission read
    the same after this month's costs arrive; a product missing from the new
    file simply keeps its last cost.
    """

    product = models.ForeignKey(
        "crm.Product", on_delete=models.CASCADE, related_name="sales2_costs"
    )
    grammage = models.PositiveSmallIntegerField(default=0)
    jalali_year = models.PositiveSmallIntegerField()
    jalali_month = models.PositiveSmallIntegerField()
    #: A cost may change mid-month with the price list; it holds from its day.
    jalali_day = models.PositiveSmallIntegerField(default=1)
    cost_rial = models.DecimalField(max_digits=18, decimal_places=0, default=0)
    source = models.CharField(max_length=120, blank=True)

    class Meta:
        unique_together = ("product", "grammage", "jalali_year", "jalali_month", "jalali_day")
        ordering = ("-jalali_year", "-jalali_month", "-jalali_day")
        verbose_name = "فی حسابداری"

    month_key = property(lambda self: self.jalali_year * 100 + self.jalali_month)
    version_key = property(lambda self: version_key(self.jalali_year, self.jalali_month, self.jalali_day))


# ===========================================================================
# پورسانت
# ===========================================================================
class CommissionTier(models.Model):
    """
    One step of the table: a line sold at least `min_margin_pct` above its
    فی حسابداری earns `rate_pct`. Read off the finance workbook — it
    reproduces 189 of Mordad's 199 lines; the rest were set by hand, which is
    what `CommissionOverride` is for.
    """

    min_margin_pct = models.DecimalField(max_digits=6, decimal_places=2)
    rate_pct = models.DecimalField(max_digits=5, decimal_places=2)

    class Meta:
        ordering = ("min_margin_pct",)

    def __str__(self) -> str:
        return f"≥{self.min_margin_pct}% → {self.rate_pct}%"


class CommissionOverride(TimeStampedModel):
    """A rate set by hand for one line, with the reason finance gave."""

    line = models.OneToOneField(
        SalesDocumentLine, on_delete=models.CASCADE, related_name="commission_override"
    )
    rate_pct = models.DecimalField(max_digits=5, decimal_places=2)
    reason = models.CharField(max_length=300)
    set_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )


class CommissionRun(TimeStampedModel):
    """
    One month's commission sheet. Live while open; on approval its figures are
    frozen into `snapshot`, so a late receipt or a cost correction next month
    does not quietly change what was already paid.
    """

    class Status(models.TextChoices):
        OPEN = "open", "باز"
        APPROVED = "approved", "تأیید شده"

    jalali_year = models.PositiveSmallIntegerField()
    jalali_month = models.PositiveSmallIntegerField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    snapshot = models.JSONField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    note = models.CharField(max_length=300, blank=True)

    class Meta:
        unique_together = ("jalali_year", "jalali_month")
        ordering = ("-jalali_year", "-jalali_month")


# ---------------------------------------------------------------------------
# دفتر حساب آرپا — what accounting has actually booked against each customer
# ---------------------------------------------------------------------------
# فروش ۲'s own receipts start at the cut-over; before it, and for everything
# still booked in آرپا, the truth about who paid what is accounting's ledger.
# So the ledger is brought in as it is — one row per row of آرپا's «دفتر
# حساب» export — and مطالبات is computed from it: each دریافت settles the
# فاکتور its description names, and aging reads off what is left.
#
# The company keeps two books: the official one (دفتر اصلی) and a second,
# unofficial one (دفتر دوم · رول مارکت). They are separate آرپا files with
# separate balances, and a customer can owe on both, so every account is
# one customer in one book.


class LedgerBook(models.TextChoices):
    MAIN = "main", "دفتر اصلی"
    SECOND = "second", "دفتر دوم (رول مارکت)"


#: آرپا's «بدهکاران تجاری رسمی» in دفتر اصلی; a party's row in finance's
#: «رسمی» sheet is matched here first when it also has 12/008/001.
OFFICIAL_ACCOUNT = "12/008/002"


class LedgerAccount(TimeStampedModel):
    """
    One party's account in one آرپا book, and the file it came from.

    Imported from the book's whole «بدهکاران تجاری» export, an account is
    one کد شخص under one کد حساب (دفتر اصلی keeps 12/008/001 and the
    official 12/008/002 apart). `customer` is the CRM customer, when the
    party is one; many are not (banks, آرال رول آریا, …). Accounts with no
    `account_code` are the older per-customer «دفتر حساب» uploads.
    """

    book = models.CharField(max_length=8, choices=LedgerBook.choices, default=LedgerBook.MAIN)
    customer = models.ForeignKey(
        "crm.Customer", on_delete=models.PROTECT, related_name="ledger_accounts", null=True, blank=True
    )
    #: کد تفصیل in that book — the second book numbers its parties itself.
    party_code = models.CharField(max_length=32, blank=True)
    #: «نام شخص» as آرپا spells it.
    party_name = models.CharField(max_length=200, blank=True)
    #: «کد حساب»: 12/008/001 بدهکاران تجاری, 12/008/002 … رسمی.
    account_code = models.CharField(max_length=20, blank=True)
    #: Not a receivable to chase (آرال رول آریا, اپکس, a bank, an order of
    #: the trading arm, …): kept and totalled, but out of the report.
    #: What is set aside is the balance at that moment (`ignored_amount`):
    #: if آرپا moves the account on from there, the difference comes back
    #: into the report, with what was set aside beside it.
    ignored = models.BooleanField(default=False)
    ignored_note = models.CharField(max_length=200, blank=True)
    ignored_amount = models.DecimalField(max_digits=20, decimal_places=0, null=True, blank=True)
    ignored_at = models.DateTimeField(null=True, blank=True)
    #: «توضیحات» and «بازاریاب» of the collections workbook, kept per book
    #: because finance writes them per book.
    note = models.CharField(max_length=400, blank=True)
    marketer = models.CharField(max_length=100, blank=True)

    # ---- the ledger file -----------------------------------------------
    source_file = models.CharField(max_length=200, blank=True)
    imported_at = models.DateTimeField(null=True, blank=True)
    imported_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    #: «موجودی قبل از دوره», signed: positive = بدهکار.
    opening_rial = models.DecimalField(max_digits=20, decimal_places=0, default=0)
    first_date = models.DateField(null=True, blank=True)
    last_date = models.DateField(null=True, blank=True)

    # ---- the hand-kept collections workbook, for comparison -------------
    #: «مانده بدهکاران» as finance last typed it into «گزارش وصولی».
    manual_balance_rial = models.DecimalField(max_digits=20, decimal_places=0, null=True, blank=True)
    manual_as_of = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ("book", "account_code", "party_code")
        verbose_name = "حساب مشتری در دفتر آرپا"
        constraints = [
            models.UniqueConstraint(
                fields=["book", "account_code", "party_code"], condition=~models.Q(account_code=""),
                name="ledger_account_party_unique",
            ),
        ]

    @property
    def name(self) -> str:
        """آرپا's name for the party; finance reads the report by it."""
        if self.party_name:
            return self.party_name
        return self.customer.name_fa if self.customer_id else self.party_code

    def __str__(self) -> str:
        return f"{self.get_book_display()} · {self.account_code} · {self.name}"


class LedgerChange(models.Model):
    """
    A key change to مطالبات, kept so it can be undone: a book brought in from
    آرپا, finance's workbook brought in, parties put on or taken off the
    ignore list, an account deleted. `snapshot` holds what the change
    replaced; undoing puts it back. Open to undo for `UNDO_WINDOW`.
    """

    UNDO_WINDOW = timedelta(hours=72)

    class Kind(models.TextChoices):
        BOOK_IMPORT = "book_import", "ورود فایل آرپا"
        COLLECTIONS_IMPORT = "collections", "ورود گزارش وصولی حسابداری"
        IGNORE = "ignore", "کنار گذاشتن"
        RESTORE = "restore", "برگرداندن به مطالبات"
        DELETE = "delete", "حذف حساب"
        EDIT = "edit", "ویرایش توضیحات"
        ADJUST = "adjust", "اصلاح حسابدار"

    kind = models.CharField(max_length=12, choices=Kind.choices)
    book = models.CharField(max_length=8, choices=LedgerBook.choices, blank=True)
    summary = models.CharField(max_length=400)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    snapshot = models.JSONField(default=dict, blank=True)
    undone_at = models.DateTimeField(null=True, blank=True)
    undone_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                  related_name="+")

    class Meta:
        ordering = ("-created_at", "-pk")
        verbose_name = "تغییر مطالبات"

    def __str__(self) -> str:
        return f"{self.get_kind_display()} · {self.summary}"


class LedgerEntry(models.Model):
    """
    One row of آرپا's «دفتر حساب», as آرپا printed it — plus what the row
    *is*, read off its description: a فاکتور, a مرجوعی, a دریافت (and which
    فاکتور it settles), or something else.
    """

    class Kind(models.TextChoices):
        OPENING = "opening", "موجودی قبل از دوره"
        INVOICE = "invoice", "فاکتور فروش"
        RETURN = "return", "برگشت از فروش"
        RECEIPT = "receipt", "دریافت"
        OTHER = "other", "سایر"

    class Method(models.TextChoices):
        CASH = "cash", "نقد"
        CHEQUE = "cheque", "چک"
        TRANSFER = "transfer", "واریز"
        OTHER = "", "—"

    account = models.ForeignKey(LedgerAccount, on_delete=models.CASCADE, related_name="entries")
    row_no = models.PositiveIntegerField()
    doc_no = models.CharField(max_length=20, blank=True)       # شماره سند
    fixed_no = models.CharField(max_length=20, blank=True)     # شماره ثابت سند
    date = models.DateField()
    debit_rial = models.DecimalField(max_digits=20, decimal_places=0, default=0)
    credit_rial = models.DecimalField(max_digits=20, decimal_places=0, default=0)
    #: آرپا's own «مانده» after this row, signed (بد +, بس −) — the figure
    #: every computed balance is checked against.
    file_balance_rial = models.DecimalField(max_digits=20, decimal_places=0, null=True, blank=True)
    description = models.CharField(max_length=500, blank=True)
    ticked = models.BooleanField(default=False)                # تیک
    kind = models.CharField(max_length=8, choices=Kind.choices, default=Kind.OTHER)
    method = models.CharField(max_length=8, choices=Method.choices, blank=True, default="")
    #: The فاکتور number the row is for («بابت فاکتور فروش 168»,
    #: «دریافت … بابت تسویه فاکتور فروش168»).
    invoice_no = models.CharField(max_length=20, blank=True, db_index=True)
    cheque_count = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ("account", "row_no")
        verbose_name = "ردیف دفتر آرپا"


class LedgerAdjustment(models.Model):
    """
    A correction finance makes to one party's balance outside آرپا: «this
    party owes 5,000,000 less (or more), because …». آرپا's own rows stay
    as آرپا has them; the correction sits on top, from its date on, in the
    balance, the aging and every export, with its reason beside it, until
    finance changes or removes it. So the report reaches the real figure
    without the hand-kept workbook.

    `amount_rial` is signed like a balance: positive = the party owes more,
    negative = owes less (or is owed).
    """

    account = models.ForeignKey(LedgerAccount, on_delete=models.CASCADE, related_name="adjustments")
    date = models.DateField()
    amount_rial = models.DecimalField(max_digits=20, decimal_places=0)
    reason = models.CharField(max_length=400)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")

    class Meta:
        ordering = ("account", "date", "pk")
        verbose_name = "اصلاح حسابدار"

    def __str__(self) -> str:
        return f"{self.account} · {self.amount_rial} · {self.reason}"

