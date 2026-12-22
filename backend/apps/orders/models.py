"""
سفارش و تولید — the signed «فرم سفارش خرید», from the salesperson's row to the
customer's door.

The paper form is a sheet of up to fifteen rows, and the rows are what
matter: one sheet gathers several customers and several marketers, and the
support manager decided each row on its own («موجود» in red beside some of
them). So the sheet is only the envelope a salesperson sends up for
signatures; every row (`OrderLine`) carries its own stage, its own decision
and its own trail of signatures (`LineEvent`).

After the CEO signs, a row splits into what actually happens to it: rolls
taken from the factory warehouse or the Tehran depot (`Dispatch`), and rolls
that have to be made first (`ProductionJob`). The factory answers how many it
has in stock and by when it makes the rest, may give the job its نوبت‌ها
(`ProductionRun`: day × line × shift), and records what came off the lines
(`JobOutput`); every recorded roll becomes a load مدیر فروش is asked about.
Labels and ribbons are not made in the factory: what انبار تهران lacks of them
پشتیبانی buys in. The same `ProductionJob` tracks that (`OrderLine.bought`),
but it is پشتیبانی's and never on برنامه تولید. A row is done when every roll
has reached the customer or پشتیبانی has waived it.

No remaining quantity is stored anywhere: it always follows from the outputs
(`planning.ledger`). See docs/production-planning-design.md.

Nothing here talks to آرپا: these orders are entered by hand, by the people
who used to fill in the paper.
"""
from __future__ import annotations

from django.conf import settings
from django.db import models, transaction
from django.db.models import Q, Sum

from apps.core.models import TimeStampedModel
from apps.production.models import Shift
from apps.sales.models import SalesChannel


class Priority(models.TextChoices):
    NORMAL = "normal", "عادی"
    URGENT = "urgent", "فوری"
    CRITICAL = "critical", "خیلی فوری"


class Stage(models.TextChoices):
    DRAFT = "draft", "پیش‌نویس"
    SALES = "sales", "منتظر مدیر فروش"
    SUPPORT = "support", "منتظر مدیر پشتیبانی"
    CEO = "ceo", "منتظر مدیرعامل"
    EXECUTION = "execution", "در حال اجرا"
    DONE = "done", "تحویل شد"
    REVISION = "revision", "برگشت برای اصلاح"
    REJECTED = "rejected", "رد شد"
    CANCELLED = "cancelled", "لغو شد"


#: The stages someone has to sign, in order.
REVIEW_STAGES = (Stage.SALES, Stage.SUPPORT, Stage.CEO)
#: A row the submitter may still change and send (again).
EDITABLE_STAGES = (Stage.DRAFT, Stage.REVISION)
CLOSED_STAGES = (Stage.DONE, Stage.REJECTED, Stage.CANCELLED)


class Source(models.TextChoices):
    FACTORY = "factory", "انبار کارخانه"
    TEHRAN = "tehran", "انبار تهران"


class Item(models.TextChoices):
    """What a row orders. A sheet is one of the two paper forms: thermal
    rolls, or «فرم لیبل» — which ribbons are ordered on as well."""

    ROLL = "roll", "رول"
    LABEL = "label", "لیبل"
    RIBBON = "ribbon", "ریبون"


#: «فروش نمابر مهر»: not a sales unit's channel but a road of its own, kept
#: to مدیر پشتیبانی and مدیرعامل (`roles.sees_private`). No مدیر فروش signs or
#: releases it. Its rolls are the factory's to make like any other, so the
#: factory sees a sheet once it has work on it. It numbers on its own series, so others' numbers show no gap.
PRIVATE_CHANNEL = "mehr"
CHANNELS = [*SalesChannel.choices, (PRIVATE_CHANNEL, "فروش نمابر مهر")]
SHEET_PREFIX, PRIVATE_PREFIX = "SO", "NM"


class Counter(models.Model):
    """Last number issued per series and Jalali year — never reused."""

    prefix = models.CharField(max_length=8)
    jalali_year = models.PositiveSmallIntegerField()
    last_value = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = ("prefix", "jalali_year")


DEMO = "DEMO"


def next_number(prefix: str, demo: bool = False) -> str:
    """«SO-1405-0012». Handed out at submit, so an abandoned draft burns none.

    A demo sheet counts on its own series («DEMO-SO-1405-0001»), so trying
    the system out never takes a number from the real paper trail.
    """
    from django.utils import timezone

    from apps.core import jalali

    year = jalali.from_gregorian(timezone.localdate())[0]
    series = f"{prefix}-{DEMO}" if demo else prefix
    with transaction.atomic():
        c, _ = Counter.objects.select_for_update().get_or_create(prefix=series, jalali_year=year)
        c.last_value += 1
        c.save(update_fields=["last_value"])
    head = f"{DEMO}-{prefix}" if demo else prefix
    return f"{head}-{year}-{c.last_value:04d}"


def tidy_counter(number: str) -> None:
    """After a sheet is deleted, let its series carry on from the highest
    number still in use — removing test sheets leaves no gap behind."""
    import re

    m = re.fullmatch(r"(?:(DEMO)-)?([A-Z]+)-(\d{4})-(\d+)", number or "")
    if not m:
        return
    demo, prefix, year = m.group(1), m.group(2), int(m.group(3))
    head = f"{DEMO}-{prefix}-{year}-" if demo else f"{prefix}-{year}-"
    model = OrderSheet if prefix in (SHEET_PREFIX, PRIVATE_PREFIX) else ProductionJob
    used = [int(n[len(head):]) for n in model.objects.filter(number__startswith=head).values_list("number", flat=True)
            if n[len(head):].isdigit()]
    Counter.objects.filter(prefix=f"{prefix}-{DEMO}" if demo else prefix, jalali_year=year) \
        .update(last_value=max(used, default=0))


def plain(text: str) -> str:
    """Persian ی/ک and Latin digits, for comparing names typed two ways."""
    return (text or "").translate(str.maketrans("يك۰۱۲۳۴۵۶۷۸۹", "یک0123456789"))


#: Names of what is bought in rather than made — in آرپا's spelling too.
_BOUGHT_NAMES = ("لیبل", "ليبل", "ریبون", "ريبون")


#: «ساده» — not printed; not the name of a design.
PLAIN = "ساده"


def bought_q(prefix: str = "") -> models.Q:
    """`OrderLine.bought` as a filter, e.g. `bought_q("line__")`."""
    q = models.Q(**{f"{prefix}item__in": [Item.LABEL, Item.RIBBON]})
    for name in _BOUGHT_NAMES:
        q |= models.Q(**{f"{prefix}product_label__contains": name})
    return q


class OrderSheet(TimeStampedModel):
    """برگه سفارش — what goes up for signatures together."""

    class Form(models.TextChoices):
        ROLL = "roll", "رول حرارتی"
        LABEL = "label", "لیبل و ریبون"

    number = models.CharField(max_length=24, blank=True, db_index=True)
    form = models.CharField(max_length=8, choices=Form.choices, default=Form.ROLL)
    channel = models.CharField(max_length=16, choices=CHANNELS)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="order_sheets"
    )
    #: Who signs as مدیر فروش — read from the chart at submit and kept, so the
    #: row stays in that person's کارتابل even if the chart changes meanwhile.
    sales_manager = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    submitted_at = models.DateTimeField(null=True, blank=True)
    note = models.CharField(max_length=300, blank=True)
    #: For trying the system out: own numbering, no notifications, kept out
    #: of the کارتابل, the figures and the factory's plan — and deletable.
    is_demo = models.BooleanField(default=False, db_index=True)

    class Meta:
        ordering = ("-id",)
        verbose_name = "برگه سفارش"

    def __str__(self) -> str:
        return self.number or f"پیش‌نویس #{self.pk}"

    @property
    def private(self) -> bool:
        return self.channel == PRIVATE_CHANNEL


class OrderLine(TimeStampedModel):
    """One row of the form: a product, a quantity, a customer."""

    sheet = models.ForeignKey(OrderSheet, on_delete=models.CASCADE, related_name="lines")
    row = models.PositiveSmallIntegerField(default=1)

    # -- the product, as picked and then as adjusted ------------------------
    product = models.ForeignKey(
        "crm.Product", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    product_label = models.CharField(max_length=150, blank=True)
    item = models.CharField(max_length=8, choices=Item.choices, default=Item.ROLL)
    width_mm = models.PositiveSmallIntegerField(null=True, blank=True)  # سایز
    length_m = models.PositiveSmallIntegerField(null=True, blank=True)  # متراژ
    #: Labels only: height, how many side by side («سه ردیفه»), count per roll.
    height_mm = models.PositiveSmallIntegerField(null=True, blank=True)
    label_rows = models.PositiveSmallIntegerField(null=True, blank=True)
    labels_per_roll = models.PositiveIntegerField(null=True, blank=True)
    grammage = models.PositiveSmallIntegerField(null=True, blank=True)
    paper_type = models.CharField(max_length=60, blank=True)
    print_type = models.CharField(max_length=60, blank=True)
    #: What is printed on a چاپی roll — «بانک رفاه».
    print_text = models.CharField(max_length=120, blank=True)
    carton_type = models.CharField(max_length=60, blank=True)
    per_carton = models.PositiveIntegerField(null=True, blank=True)
    cartons = models.PositiveIntegerField(null=True, blank=True)
    rolls = models.PositiveIntegerField(default=0)

    # -- who it is for -----------------------------------------------------
    customer = models.ForeignKey(
        "crm.Customer", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    customer_name = models.CharField(max_length=200, blank=True)
    marketer = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    marketer_name = models.CharField(max_length=120, blank=True)
    settlement = models.CharField(max_length=60, blank=True)  # تسویه
    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.NORMAL)
    due_date = models.DateField(null=True, blank=True)
    note = models.CharField(max_length=300, blank=True)

    # -- where it is -------------------------------------------------------
    stage = models.CharField(max_length=10, choices=Stage.choices, default=Stage.DRAFT)
    stage_since = models.DateTimeField(null=True, blank=True)
    #: Where the rolls come from; sums to `rolls` once پشتیبانی has answered.
    #: She says only how many انبار تهران has; the rest is the factory's
    #: (`qty_produce`) until the factory says how many of those it has in
    #: stock (moved to `qty_factory`) — what is left there is made.
    qty_factory = models.PositiveIntegerField(default=0)
    qty_tehran = models.PositiveIntegerField(default=0)
    qty_produce = models.PositiveIntegerField(default=0)
    #: کسری پذیرفته‌شده — rolls پشتیبانی agreed will never be delivered.
    qty_waived = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("sheet_id", "row", "id")
        verbose_name = "ردیف سفارش"

    def __str__(self) -> str:
        return f"{self.sheet} · {self.row}"

    @property
    def bought(self) -> bool:
        """A label or a ribbon: پشتیبانی supplies it, the factory has no part.
        By name as well, for rows entered on the roll form before «فرم لیبل»."""
        return self.item != Item.ROLL or any(n in self.product_label for n in _BOUGHT_NAMES)

    @property
    def on_plan(self) -> bool:
        """Made by the factory, so planned and recorded on برنامه تولید; demo rows stay off it."""
        return not self.bought and not self.sheet.is_demo

    @property
    def size(self) -> str:
        second = self.height_mm if self.item == Item.LABEL else self.length_m
        return f"{self.width_mm}×{second}" if self.width_mm and second else ""

    @property
    def title(self) -> str:
        """The product's name exactly as recorded: nothing cut, nothing added.
        Only a row entered with no name at all reads as its kind and size."""
        return self.product_label or (f"{self.get_item_display()} {self.size}" if self.size else "")

    @property
    def other_size(self) -> str:
        """The row's own size, when the name does not say the same one."""
        import re

        if not self.product_label or not self.size:
            return ""
        return "" if set(self.size.split("×")) <= set(re.findall(r"\d+", plain(self.product_label))) else self.size

    @property
    def design(self) -> str:
        """What is printed on it. «ساده» typed there says nothing is."""
        text = self.print_text.strip()
        return "" if text == PLAIN else text

    @property
    def spec(self) -> str:
        """«79 - 240 - بنکیت - چاپی · ۵۵گ · حرارتی» — the row as the factory reads it."""
        name = self.title
        parts = [name] if name else []
        if self.other_size:
            parts.append(f"سایز {self.other_size}")
        if self.label_rows:
            parts.append(f"{self.label_rows} ردیفه")
        if self.labels_per_roll:
            parts.append(f"{self.labels_per_roll} تایی")
        if self.grammage:
            parts.append(f"{self.grammage}گ")
        for v in (self.paper_type, self.print_type, self.print_text):
            if v and plain(v) not in plain(name):
                parts.append(v)
        return " · ".join(parts)

    def progress(self) -> dict:
        """Rolls made, sent and delivered so far — the tracking bar.

        Rolls only: a print job counts metres and is left out. An open job
        still owes its whole quantity; a closed one only what it made.
        """
        to_produce = produced = 0
        # Whole relations, so a list can prefetch them.
        for job in self.jobs.all():
            if job.process != ProductionJob.Process.SLITTING:
                continue
            made = sum(o.qty for o in job.outputs.all() if not o.voided_at)
            produced += made
            to_produce += job.qty if job.status in ProductionJob.OPEN else min(job.qty, made)
        loads = self.dispatches.all()
        delivered = sum(d.qty for d in loads if d.status == Dispatch.Status.DELIVERED)
        shipped = delivered + sum(d.qty for d in loads if d.status == Dispatch.Status.SHIPPED)
        return {
            "to_produce": to_produce,
            "produced": produced,
            "shipped": shipped,
            "delivered": delivered,
        }


class LineEvent(models.Model):
    """
    A signature, or anything else that happened to a row.

    This *is* the signature column of the paper form: who, as what, when, and
    what they said. Edits a reviewer makes carry their before/after in
    `changes`, so «۳۰۰۰ شد ۲۵۰۰» is never a mystery afterwards.
    """

    class Action(models.TextChoices):
        CREATED = "created", "ثبت"
        SUBMITTED = "submitted", "ارسال برای تأیید"
        APPROVED = "approved", "تأیید"
        REJECTED = "rejected", "رد"
        REVISION = "revision", "برگشت برای اصلاح"
        EDITED = "edited", "ویرایش"
        CANCELLED = "cancelled", "لغو"
        JOB = "job", "دستور تولید"
        SCHEDULED = "scheduled", "برنامه‌ریزی تولید"
        STARTED = "started", "شروع تولید"
        OUTPUT = "output", "ثبت تولید"
        PRODUCED = "produced", "پایان تولید"
        READY = "ready", "آماده ارسال"
        VOIDED = "voided", "ابطال ثبت تولید"
        REOPENED = "reopened", "بازگشایی تولید"
        SHORTAGE = "shortage", "کسری تولید"
        SUPPLIED = "supplied", "پاسخ کارخانه"
        RELEASED = "released", "تأیید ارسال"
        HELD = "held", "فعلاً ارسال نشود"
        PLANNED = "planned", "زمان ارسال"
        SHIPPED = "shipped", "ارسال"
        DELIVERED = "delivered", "تحویل"

    line = models.ForeignKey(OrderLine, on_delete=models.CASCADE, related_name="events")
    action = models.CharField(max_length=12, choices=Action.choices)
    #: The stage the row was in when this happened — whose signature it was.
    stage = models.CharField(max_length=10, choices=Stage.choices, blank=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    as_role = models.CharField(max_length=40, blank=True)
    note = models.TextField(blank=True)
    changes = models.JSONField(default=dict, blank=True)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("at", "id")
        indexes = [models.Index(fields=["line", "at"])]

    #: The same steps in a bought-in row's words.
    BOUGHT_LABEL = {
        Action.JOB: "درخواست تأمین", Action.SUPPLIED: "پاسخ پشتیبانی", Action.SCHEDULED: "موعد تأمین",
        Action.STARTED: "شروع تأمین", Action.OUTPUT: "رسید", Action.PRODUCED: "پایان تأمین",
    }

    @property
    def signer(self):
        """Who did it, for showing — but never مدیر سامانه: what the account does
        for someone is on record here (`actor`) and not on anyone's screen."""
        return None if self.actor and self.actor.is_superuser else self.actor

    def label(self, line) -> str:
        """`line` is passed in: the caller has it, already loaded."""
        return (line.bought and self.BOUGHT_LABEL.get(self.action)) or self.get_action_display()

    def __str__(self) -> str:
        return f"{self.line} · {self.get_action_display()}"


class PlanOption(TimeStampedModel):
    """نوع کاغذ و کارتن — lists the factory keeps itself. A value in use is
    switched off, never deleted."""

    class Kind(models.TextChoices):
        PAPER = "paper", "نوع کاغذ"
        CARTON = "carton", "نوع کارتن"

    kind = models.CharField(max_length=10, choices=Kind.choices)
    name = models.CharField(max_length=80)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ("kind", "sort_order", "name")
        constraints = [models.UniqueConstraint(fields=["kind", "name"], name="plan_option_once")]

    def __str__(self) -> str:
        return self.name


class PlanSetting(TimeStampedModel):
    """One row: what happens when more is made than was planned."""

    class OverPolicy(models.TextChoices):
        BLOCK = "block", "جلوگیری"
        WARN = "warn", "هشدار و اجازه"
        TOLERANCE = "tolerance", "اجازه تا سقف درصد"

    over_policy = models.CharField(max_length=10, choices=OverPolicy.choices, default=OverPolicy.TOLERANCE)
    #: Of the whole job's quantity — never per run, or every run could use it up again.
    over_tolerance_pct = models.PositiveSmallIntegerField(default=5)

    @classmethod
    def load(cls) -> "PlanSetting":
        return cls.objects.filter(pk=1).first() or cls(pk=1)


class ProductionJob(TimeStampedModel):
    """
    برنامه تولید — a quantity the factory has to make, across one or many runs.

    For a label or a ribbon it is تأمین: what پشتیبانی has to buy in, never on
    the plan.

    Its `status` is the colour of every one of its runs: آبی (scheduled), زرد
    (running, future runs too), سبز (done). A run has no status of its own.
    """

    class Process(models.TextChoices):
        SLITTING = "slitting", "برش"
        PRINT = "print", "چاپ"

    class Status(models.TextChoices):
        QUEUED = "queued", "منتظر پاسخ کارخانه"
        SCHEDULED = "scheduled", "موعد تولید مشخص شد"
        RUNNING = "running", "در حال تولید"
        DONE = "done", "تولید شد"
        CANCELLED = "cancelled", "لغو شد"

    OPEN = (Status.QUEUED, Status.SCHEDULED, Status.RUNNING)

    number = models.CharField(max_length=24, blank=True, db_index=True)
    #: شماره‌ی کارخانه («۱۰۸۳۲»). Not unique: one number often covers several sizes.
    plan_no = models.CharField(max_length=24, blank=True, db_index=True)
    process = models.CharField(max_length=10, choices=Process.choices, default=Process.SLITTING)
    #: Empty for a job no order asked for — then `title` and the reason are required.
    line = models.ForeignKey(OrderLine, null=True, blank=True, on_delete=models.CASCADE, related_name="jobs")
    title = models.CharField(max_length=150, blank=True)
    customer_name = models.CharField(max_length=200, blank=True)
    no_order_reason = models.CharField(max_length=300, blank=True)
    #: Number, size and quantity as the factory's Excel had them; reading the
    #: file again finds the job by this. Empty for jobs born here.
    excel_key = models.CharField(max_length=200, null=True, blank=True, unique=True, editable=False)
    #: The cells already read, so a نوبت moved or deleted here does not come back.
    excel_cells = models.JSONField(default=list, blank=True, editable=False)
    #: Rolls for slitting, metres for print.
    qty = models.PositiveIntegerField()
    paper = models.ForeignKey(PlanOption, null=True, blank=True,
                              on_delete=models.PROTECT, related_name="+")
    carton = models.ForeignKey(PlanOption, null=True, blank=True,
                               on_delete=models.PROTECT, related_name="+")
    print_design = models.CharField(max_length=150, blank=True)
    color_count = models.PositiveSmallIntegerField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.QUEUED)
    #: Superseded by ProductionRun, like `sequence`; kept, unread, until removal is approved.
    machine = models.ForeignKey(
        "production.DimMachine", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    #: موعد — by when the factory (or پشتیبانی) said the rest is ready.
    planned_date = models.DateField(null=True, blank=True)
    sequence = models.PositiveSmallIntegerField(default=0)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    finished_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    finish_reason = models.CharField(max_length=300, blank=True)
    cancel_reason = models.CharField(max_length=300, blank=True)
    note = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ("id",)
        verbose_name = "برنامه تولید"
        constraints = [
            models.UniqueConstraint(
                fields=["line", "process"], name="one_open_job_per_line",
                condition=Q(status__in=["queued", "scheduled", "running"]),
            ),
            models.CheckConstraint(
                name="job_has_order_or_reason",
                condition=Q(line__isnull=False) | (~Q(title="") & ~Q(no_order_reason="")),
            ),
            models.CheckConstraint(
                name="job_print_fields_only_on_print",
                condition=Q(process="print") | Q(print_design="", color_count__isnull=True),
            ),
        ]

    def __str__(self) -> str:
        return self.number or (f"برنامه {self.plan_no}" if self.plan_no else f"MO#{self.pk}")

    @property
    def status_label(self) -> str:
        if self.line_id and self.line.bought:
            return BOUGHT_STATUS.get(self.status) or self.get_status_display()
        return self.get_status_display()

    @property
    def produced(self) -> int:
        return self.outputs.filter(voided_at__isnull=True).aggregate(s=Sum("qty"))["s"] or 0

    @property
    def unit(self) -> str:
        return "متر" if self.process == self.Process.PRINT else "رول"


class ProductionRun(TimeStampedModel):
    """نوبت — a job on one line, in one shift of one day. A night shift
    carries the date it starts on."""

    job = models.ForeignKey(ProductionJob, on_delete=models.CASCADE, related_name="runs")
    date = models.DateField()
    machine = models.ForeignKey("production.DimMachine", on_delete=models.PROTECT, related_name="+")
    shift = models.CharField(max_length=10, choices=Shift.choices, default=Shift.DAY)
    #: Order on the line's shift — the queue the operator works down.
    sequence = models.PositiveSmallIntegerField(default=0)
    #: What this run should make, if the planner says so.
    target_qty = models.PositiveIntegerField(null=True, blank=True)
    note = models.CharField(max_length=300, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )

    class Meta:
        # «day» sorts before «night».
        ordering = ("date", "shift", "machine__sort_order", "machine_id", "sequence", "id")
        verbose_name = "نوبت تولید"
        constraints = [
            models.UniqueConstraint(fields=["job", "date", "machine", "shift"], name="one_run_per_slot"),
        ]
        indexes = [models.Index(fields=["date", "machine", "shift"])]

    def __str__(self) -> str:
        return f"{self.job} · {self.date} · {self.machine} · {self.get_shift_display()}"


BOUGHT_STATUS = {
    ProductionJob.Status.QUEUED: "پشتیبانی هنوز سفارش نداده",
    ProductionJob.Status.SCHEDULED: "سفارش داده شد",
    ProductionJob.Status.RUNNING: "بخشی رسیده",
    ProductionJob.Status.DONE: "تأمین شد",
}


class JobOutput(models.Model):
    """
    What came off the line for a job — partial is normal.

    A wrong figure is put right by the factory's manager or voided with a
    reason; the audit log keeps what it was.
    `run` is empty for what was recorded on the order row itself, and for
    old entries that match no run; they count in the job like any other.
    """

    job = models.ForeignKey(ProductionJob, on_delete=models.CASCADE, related_name="outputs")
    run = models.ForeignKey(
        # RESTRICT: never lost with its run, yet goes with the whole order.
        ProductionRun, null=True, blank=True, on_delete=models.RESTRICT, related_name="outputs"
    )
    date = models.DateField()
    qty = models.PositiveIntegerField()
    shift = models.CharField(max_length=20, blank=True)
    note = models.CharField(max_length=200, blank=True)
    #: Sent by the form with each entry, so a double click records once.
    client_key = models.UUIDField(null=True, blank=True, unique=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    voided_at = models.DateTimeField(null=True, blank=True)
    voided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    void_reason = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ("date", "id")


class Dispatch(TimeStampedModel):
    """ارسال — rolls leaving a warehouse for the customer."""

    class Status(models.TextChoices):
        READY = "ready", "آماده ارسال"
        SHIPPED = "shipped", "ارسال شد"
        DELIVERED = "delivered", "تحویل شد"
        CANCELLED = "cancelled", "لغو شد"

    class Release(models.TextChoices):
        WAITING = "waiting", "منتظر تأیید مدیر فروش"
        OK = "ok", "ارسال تأیید شد"
        HELD = "held", "مدیر فروش نگه داشته"

    line = models.ForeignKey(OrderLine, on_delete=models.CASCADE, related_name="dispatches")
    source = models.CharField(max_length=10, choices=Source.choices, default=Source.FACTORY)
    #: Made for this order, rather than taken from stock.
    from_production = models.BooleanField(default=False)
    qty = models.PositiveIntegerField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.READY)
    #: Ready is not enough: مدیر فروش says «ارسال شود» before anything leaves.
    release = models.CharField(max_length=10, choices=Release.choices, default=Release.WAITING)
    released_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    released_at = models.DateTimeField(null=True, blank=True)
    hold_note = models.CharField(max_length=300, blank=True)
    #: When the warehouse says it will leave — what the salesperson tells the customer.
    planned_on = models.DateField(null=True, blank=True)
    shipped_on = models.DateField(null=True, blank=True)
    delivered_on = models.DateField(null=True, blank=True)
    #: بارنامه، راننده، پلاک — whatever identifies the load.
    carrier = models.CharField(max_length=150, blank=True)
    note = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ("-id",)
        verbose_name = "ارسال"

    def __str__(self) -> str:
        return f"{self.line} · {self.qty}"
