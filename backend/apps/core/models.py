from django.conf import settings
from django.db import models

# Persian (Jalali) month names, index 1..12
JALALI_MONTHS = [
    "",
    "فروردین",
    "اردیبهشت",
    "خرداد",
    "تیر",
    "مرداد",
    "شهریور",
    "مهر",
    "آبان",
    "آذر",
    "دی",
    "بهمن",
    "اسفند",
]


class TimeStampedModel(models.Model):
    """Abstract base: every row records when it was created/updated."""

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class PeriodKind(models.TextChoices):
    MONTH = "month", "ماه"
    WEEK = "week", "هفته"
    DAY = "day", "روز"


class DimPeriod(TimeStampedModel):
    """
    A reporting period, arranged as a tree: month → week → day.

    THE INVARIANT: facts are stored **only on leaf periods**. A parent's
    figures are always computed by rolling its children up, never written.
    If a month held facts *and* its weeks did too, every total would be
    double counted — silently, with no error anywhere.

    That rule is what makes the existing monthly history valid unchanged:
    those months have no children, so they are leaves themselves.
    """

    jalali_year = models.PositiveSmallIntegerField()
    jalali_month = models.PositiveSmallIntegerField()  # 1..12

    kind = models.CharField(
        max_length=8, choices=PeriodKind.choices, default=PeriodKind.MONTH
    )
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.CASCADE, related_name="children"
    )
    # Position inside the parent: week 1..6 in a month, day 1..7 in a week.
    seq = models.PositiveSmallIntegerField(default=0)

    # Gregorian bounds, inclusive. Every date calculation (pro-rated targets,
    # "data as of", days-in-period) reads these rather than guessing from the
    # month number — weeks are not all the same length.
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)

    # Human-readable id: "1405.03" (month), "1405.03.2" (week 2).
    code = models.CharField(max_length=24, blank=True, db_index=True)

    class Meta:
        ordering = ("jalali_year", "jalali_month", "seq")
        verbose_name = "period (month / week / day)"
        constraints = [
            # One month row per Jalali month. Weeks share the same year+month,
            # so the old blanket unique_together had to go.
            models.UniqueConstraint(
                fields=["jalali_year", "jalali_month"],
                condition=models.Q(kind="month"),
                name="uniq_month_period",
            ),
            models.UniqueConstraint(
                fields=["parent", "seq"],
                condition=~models.Q(parent=None),
                name="uniq_child_seq",
            ),
        ]

    @property
    def month_name_fa(self) -> str:
        return JALALI_MONTHS[self.jalali_month]

    @property
    def label(self) -> str:
        base = f"{self.month_name_fa} {self.jalali_year}"
        if self.kind == PeriodKind.MONTH:
            return base
        if self.kind == PeriodKind.WEEK:
            return f"{base} · هفته {self.seq}"
        # `seq` for a day is its position inside its week, so "روز ۱" of week 2
        # is really the 9th of the month — useless on a tab. Show the date.
        if self.start_date:
            from apps.core import jalali

            _, _, jd = jalali.from_gregorian(self.start_date)
            return f"{jd} {self.month_name_fa} {self.jalali_year}"
        return f"{base} · روز {self.seq}"

    @property
    def days(self) -> int:
        """Length in days — 1 for a day, 7-ish for a week, 29-31 for a month."""
        if self.start_date and self.end_date:
            return (self.end_date - self.start_date).days + 1
        return 0

    @property
    def is_leaf(self) -> bool:
        return not self.children.exists()

    def __str__(self) -> str:
        return self.label


class KPIDirection(models.TextChoices):
    HIGHER_BETTER = "higher", "Higher is better"
    LOWER_BETTER = "lower", "Lower is better"


class DimKPI(TimeStampedModel):
    """
    Catalog of every KPI the platform knows how to compute, extracted from
    the source workbooks. Formulas live in code (services/), this is the
    human-facing definition + display metadata.
    """

    code = models.SlugField(unique=True)
    name_fa = models.CharField(max_length=150)
    name_en = models.CharField(max_length=150)
    domain = models.CharField(max_length=30, default="sales")
    unit = models.CharField(max_length=30, blank=True)  # rial, %, count, ratio
    direction = models.CharField(
        max_length=10, choices=KPIDirection.choices, default=KPIDirection.HIGHER_BETTER
    )
    formula_note = models.TextField(blank=True)

    class Meta:
        ordering = ("domain", "code")

    def __str__(self) -> str:
        return f"{self.name_en} ({self.code})"


class KPIScope(models.TextChoices):
    """
    Who/what a KPI result describes. Conformed across every domain so one
    table and one API serve sales, production and anything added later.
    """

    COMPANY = "company", "Company"
    TEAM = "team", "Team"
    EMPLOYEE = "employee", "Employee"
    MACHINE = "machine", "Machine / production line"
    PRODUCT = "product", "Product"


class FactKPI(TimeStampedModel):
    """
    Computed KPI results for every domain. Grain: kpi x scope x period.

    This is the single analytical surface the dashboards read — the Excel
    workbooks' hidden calculation sheets, for both sales and production,
    materialise into rows here.
    """

    period = models.ForeignKey(DimPeriod, on_delete=models.CASCADE, related_name="kpis")
    kpi = models.ForeignKey(DimKPI, on_delete=models.CASCADE, related_name="results")
    scope = models.CharField(max_length=12, choices=KPIScope.choices)
    scope_id = models.PositiveBigIntegerField(null=True, blank=True)
    scope_label = models.CharField(max_length=150, blank=True)

    # Optional partition within a domain. Sales uses it to separate the
    # team vs organizational channels; production leaves it blank.
    channel = models.CharField(max_length=16, blank=True, default="")

    # actual / مطلوب / ایده‌آل — the comparison frame the production
    # workbook uses, applied uniformly to every KPI.
    actual = models.DecimalField(max_digits=24, decimal_places=4, null=True)
    target = models.DecimalField(max_digits=24, decimal_places=4, null=True)
    ideal = models.DecimalField(max_digits=24, decimal_places=4, null=True)
    deviation = models.DecimalField(max_digits=24, decimal_places=4, null=True)
    efficiency_pct = models.DecimalField(max_digits=12, decimal_places=2, null=True)

    class Meta:
        unique_together = ("period", "kpi", "scope", "scope_id", "channel")
        ordering = ("period", "kpi", "scope")

    def __str__(self) -> str:
        return f"{self.kpi.code} · {self.scope}:{self.scope_label} · {self.period}"


# --------------------------------------------------------------------------
# Formula engine — versioned, DB-driven KPI formulas
# --------------------------------------------------------------------------
class FormulaSlot(models.TextChoices):
    """Which value of the KPI this formula computes (the production domain
    compares actual against desired/ideal, so each is its own formula)."""

    ACTUAL = "actual", "واقعی"
    TARGET = "target", "مطلوب"
    IDEAL = "ideal", "ایده‌آل"


class KPIFormula(TimeStampedModel):
    """
    One immutable VERSION of a KPI's formula. Editing never mutates a row —
    a new version is created and activated, so the full history is always
    auditable and any prior version can be re-activated (rollback).

    The expression is safe arithmetic over named variables (see
    apps.core.formula) and may use Persian identifiers:
        (فروش / تارگت) * 100
    """

    kpi = models.ForeignKey(DimKPI, on_delete=models.CASCADE, related_name="formulas")
    slot = models.CharField(
        max_length=10, choices=FormulaSlot.choices, default=FormulaSlot.ACTUAL
    )
    version = models.PositiveIntegerField()
    expression = models.CharField(max_length=500)
    note = models.CharField(max_length=300, blank=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )

    class Meta:
        unique_together = ("kpi", "slot", "version")
        ordering = ("kpi", "slot", "-version")

    def __str__(self) -> str:
        flag = "✓" if self.is_active else "·"
        return f"{flag} {self.kpi.code}.{self.slot} v{self.version}: {self.expression}"


# --------------------------------------------------------------------------
# Audit log — who / when / what / before / after
# --------------------------------------------------------------------------
class AuditLog(models.Model):
    """Append-only record of every mutation made through the API."""

    class Action(models.TextChoices):
        CREATE = "create", "ایجاد"
        UPDATE = "update", "ویرایش"
        DELETE = "delete", "حذف"
        SUBMIT = "submit", "ارسال برای تایید"
        APPROVE = "approve", "تایید"
        REJECT = "reject", "رد"
        REVISION = "revision", "ارسال برای اصلاح"
        IMPORT = "import", "ایمپورت اکسل"
        FORMULA = "formula", "تغییر فرمول"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    action = models.CharField(max_length=12, choices=Action.choices)
    model_label = models.CharField(max_length=100)  # e.g. "sales.FactSalesMonthly"
    object_id = models.CharField(max_length=40, blank=True)
    object_repr = models.CharField(max_length=200, blank=True)
    # {field: {"before": "...", "after": "..."}} — values stringified.
    changes = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.user} {self.action} {self.model_label}#{self.object_id}"


# --------------------------------------------------------------------------
# Notifications — the workflow's messenger
# --------------------------------------------------------------------------
class NotificationQuerySet(models.QuerySet):
    """Most notifications are written in bulk, which skips `save`: this is
    where those reach the recipients' devices (apps.core.push)."""

    def bulk_create(self, objs, *args, **kwargs):
        from apps.core import push

        rows = super().bulk_create(objs, *args, **kwargs)
        push.enqueue(rows)
        return rows


class Notification(TimeStampedModel):
    """In-app notification. Submit -> notifies approvers; decision -> notifies
    the submitter. The frontend bell polls unread count."""

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications"
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    verb = models.CharField(max_length=20)  # submitted / approved / rejected / revision
    message = models.CharField(max_length=300)
    target_label = models.CharField(max_length=100, blank=True)
    target_id = models.CharField(max_length=40, blank=True)
    is_read = models.BooleanField(default=False)

    objects = NotificationQuerySet.as_manager()

    class Meta:
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"→ {self.recipient}: {self.message[:50]}"

    def save(self, *args, **kwargs):
        from apps.core import push

        new = self._state.adding
        super().save(*args, **kwargs)
        if new:
            push.enqueue([self])


class PushSubscription(TimeStampedModel):
    """One browser or installed app that shows a person's notifications as
    the system's own (apps.core.push). Removed on sign-out."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="push_subscriptions"
    )
    endpoint = models.CharField(max_length=1000, unique=True)
    p256dh = models.CharField(max_length=120)
    auth = models.CharField(max_length=40)

    def __str__(self) -> str:
        return f"{self.user} · {self.endpoint[:40]}"


class SiteSetting(TimeStampedModel):
    """
    Singleton of site-wide preferences the CEO controls in تنظیمات سایت.
    `chart_theme` drives the graphic style of every chart in every section,
    so the whole platform stays visually coherent.
    """

    THEMES = [
        ("modern", "مدرن"),
        ("corporate", "سازمانی"),
        ("vivid", "پرکنتراست"),
        ("mono", "تک‌رنگ مینیمال"),
    ]

    # How often the sales sheets are filled in. Changing this only affects
    # months created from now on — a month that already holds figures cannot
    # be subdivided, so history keeps whatever grain it was recorded at.
    SALES_GRAINS = [
        ("month", "ماهانه"),
        ("week", "هفتگی"),
        ("day", "روزانه"),
    ]

    singleton = models.BooleanField(default=True, unique=True, editable=False)
    chart_theme = models.CharField(max_length=20, choices=THEMES, default="modern")
    company_name = models.CharField(max_length=150, default="شرکت کاغذ حساس نمابر مهر")
    sales_grain = models.CharField(
        max_length=8, choices=SALES_GRAINS, default="month",
        help_text="دانه‌بندی ثبت اطلاعات فروش",
    )
    # Slices shorter than this merge into the neighbouring week, so a month
    # never produces a one-day "week".
    min_week_days = models.PositiveSmallIntegerField(default=3)
    # Seasonal effect for everyone, picked by the CEO. Off by default; while
    # it is on each person can switch it off for themself with the button
    # at the bottom of the page. While it is off nobody sees that button.
    SEASONAL_THEMES = [
        ("off", "خاموش"),
        ("xmas", "کریسمس و سال نو"),
        ("snow", "بارش برف"),
        ("rain", "بارش باران"), ("yalda", "شب یلدا"),
        # For fun, managers only (مدیر بخش تا مدیرعامل): big geese flying
        # over in a V, honking, and Sir Alex's head popping up.
        ("geese", "غازها و فرگوسن (فقط مدیران)"),
    ]
    #: Themes nobody but managers sees (see User.sees_manager_fun).
    MANAGER_ONLY_THEMES = {"geese"}
    seasonal_theme = models.CharField(
        max_length=8, choices=SEASONAL_THEMES, default="off",
        help_text="تم مناسبتی برای همه",
    )

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(singleton=True)
        return obj

    def __str__(self) -> str:
        return f"تنظیمات سایت ({self.chart_theme})"


class SeasonalMusic(TimeStampedModel):
    """The music the CEO uploads for one seasonal theme (کریسمس، برف، باران).
    Kept in the database, like avatars: the server has no media storage, and
    a few MB per theme is nothing next to the backups. Served only through
    the signed-in API (SeasonalMusicView)."""

    THEMES = [k for k in SiteSetting.SEASONAL_THEMES if k[0] != "off"]
    MAX_BYTES = 15 * 1024 * 1024

    theme = models.CharField(max_length=8, choices=THEMES, unique=True)
    name = models.CharField(max_length=200)
    content_type = models.CharField(max_length=60)
    size = models.PositiveIntegerField()
    data = models.BinaryField()

    def __str__(self) -> str:
        return f"موزیک {self.get_theme_display()}: {self.name}"


class SeasonalImage(TimeStampedModel):
    """A picture a theme uses, uploaded by the CEO — today only the head that
    pops up in «غازها و فرگوسن». Kept in the database like SeasonalMusic."""

    THEMES = [("geese", "غازها و فرگوسن")]
    MAX_BYTES = 3 * 1024 * 1024

    theme = models.CharField(max_length=8, choices=THEMES, unique=True)
    name = models.CharField(max_length=200)
    content_type = models.CharField(max_length=60)
    size = models.PositiveIntegerField()
    data = models.BinaryField()

    def __str__(self) -> str:
        return f"تصویر {self.get_theme_display()}: {self.name}"


#: The sections that record figures against periods, each at its own grain.
GRAIN_DEPARTMENTS = [
    ("sales_team", "فروش همکار"),
    ("sales_org", "فروش بانکی"),
    ("sales_b2b", "فروش B2B"),
    ("production", "تولید"),
    ("finance", "مالی (نقدینگی)"),
]

GRAINS = [("month", "ماهانه"), ("week", "هفتگی"), ("day", "روزانه")]

#: What a month starts at for a section until the CEO says otherwise.
#: نقدینگی is recorded day by day.
DEFAULT_GRAINS = {"finance": "day"}


class PeriodGrain(TimeStampedModel):
    """
    How one section records one month: once for the month, week by week, or
    day by day.

    The period tree (month → week → day) is one shared calendar, but it used
    to be the grain too: splitting a month into weeks for فروش made تولید and
    مالی weekly as well. Now the tree is only the calendar — as deep as the
    finest section needs — and each section stores and totals its figures at
    the level this row names. See apps.core.periods.units_of().

    Set only by the CEO. A section that already holds figures in a month keeps
    its grain for that month; changing it would strand those figures.
    """

    month = models.ForeignKey(
        DimPeriod, on_delete=models.CASCADE, related_name="grains",
        limit_choices_to={"kind": PeriodKind.MONTH},
    )
    department = models.CharField(max_length=20, choices=GRAIN_DEPARTMENTS)
    grain = models.CharField(max_length=8, choices=GRAINS, default="month")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["month", "department"], name="uniq_month_grain"),
        ]

    def __str__(self) -> str:
        return f"{self.month} · {self.department}: {self.grain}"


class GrainDefault(TimeStampedModel):
    """The grain a section's *new* months start at — history is never re-grained."""

    department = models.CharField(max_length=20, choices=GRAIN_DEPARTMENTS, unique=True)
    grain = models.CharField(max_length=8, choices=GRAINS, default="month")

    @classmethod
    def for_department(cls, department: str) -> str:
        row = cls.objects.filter(department=department).first()
        return row.grain if row else DEFAULT_GRAINS.get(department, "month")
