import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone

ONLINE_WINDOW = timedelta(minutes=2)


class Role(models.TextChoices):
    """Coarse RBAC roles that map onto BI-platform personas."""

    ADMIN = "admin", "Administrator (system management)"
    EXECUTIVE = "executive", "Executive (CEO / board)"
    MANAGER = "manager", "Manager / supervisor (approves data)"
    OPERATOR = "operator", "Operator (enters data)"
    VIEWER = "viewer", "Viewer (read-only dashboards)"


class Department(models.TextChoices):
    """
    Which section a manager owns. Data entry is scoped to a manager's own
    department; the CEO (executive) owns none and only views dashboards.
    """

    NONE = "", "— (no data-entry section)"
    PRODUCTION = "production", "تولید"
    SUPPORT = "support", "پشتیبانی"
    SALES_ORG = "sales_org", "فروش بانکی"
    SALES_TEAM = "sales_team", "فروش همکار"
    SALES_B2B = "sales_b2b", "فروش B2B"
    FINANCE = "finance", "مالی"
    # One department, both halves. بازرگانی داخلی and بازرگانی خارجی are two
    # jobs but one manager does them, so splitting them into two departments
    # only meant her account could hold one at a time.
    COMMERCIAL = "commercial", "بازرگانی"


class User(AbstractUser):
    """
    Custom user with a role (what they may do) and a department (which
    section's data they own). Together these drive API permissions:
    executives view every dashboard but enter nothing; department managers
    enter/approve only their own section.
    """

    role = models.CharField(
        max_length=20, choices=Role.choices, default=Role.VIEWER
    )
    department = models.CharField(
        max_length=20, choices=Department.choices, default=Department.NONE, blank=True
    )
    display_name_fa = models.CharField(
        "display name (Persian)", max_length=150, blank=True
    )
    job_title_fa = models.CharField("job title", max_length=120, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    avatar_color = models.CharField(max_length=7, blank=True)  # e.g. #3b6fed
    # Profile photo stored as a small resized data-URL (no media files / no
    # Pillow needed) — the client resizes to ~160px before upload.
    avatar_image = models.TextField(blank=True)
    # The person's real handwritten signature, as a small data-URL (PNG with
    # a transparent background, resized by the client). Printed under what
    # they sign — order forms first, other papers later.
    signature_image = models.TextField(blank=True)
    #: Off: kept on file, printed nowhere. Both are مدیر سامانه's to set.
    signature_active = models.BooleanField(default=True)
    last_seen = models.DateTimeField(null=True, blank=True)

    # Which CRM dataset this account is looking at. Per-account rather than
    # global so one person can walk an outsider through the showroom while
    # everyone else keeps working on the real customer file. Never sticky in
    # the dangerous direction: it defaults to the real data, so an account
    # left alone always shows the truth.
    crm_dataset = models.CharField(
        "داده‌ی CRM", max_length=4, default="real",
        choices=[("real", "داده واقعی"), ("demo", "داده نمایشی")],
    )

    # Two-step login: after the password, a one-time code sent to `phone`.
    # Enabling it is a self-service act (the user proves they hold the phone
    # by entering a code sent to it), which is why there is no plain admin
    # checkbox that turns it on for someone else — see the accounts API.
    two_factor_enabled = models.BooleanField(
        "ورود دو مرحله‌ای", default=False
    )
    two_factor_enabled_at = models.DateTimeField(null=True, blank=True)

    @property
    def two_factor_active(self) -> bool:
        """2FA only counts when there is a number to send the code to."""
        return bool(self.two_factor_enabled and self.phone)

    # Explicit, per-account grant of Admin-Panel access. The panel is for
    # administrators only: the CEO (executive) has their own dashboards and is
    # deliberately locked out unless someone ticks this flag for them.
    admin_access = models.BooleanField(
        "admin panel access (explicit grant)", default=False
    )

    class SalesScope(models.TextChoices):
        OWN = "own", "فقط خودش"
        CHANNEL = "channel", "کانال فروش خودش"
        ALL = "all", "کل بخش فروش"

    # One per section (apps.accounts.modules, SCOPE_FIELDS). Empty means follow
    # the role's setting / built-in rule.
    sales_scope = models.CharField(
        "محدوده‌ی فروش ۱", max_length=16, blank=True, default="",
        choices=SalesScope.choices,
    )
    sales2_scope = models.CharField(
        "محدوده‌ی فروش ۲", max_length=16, blank=True, default="",
        choices=SalesScope.choices,
    )
    orders_scope = models.CharField(
        "محدوده‌ی سفارش‌ها", max_length=16, blank=True, default="",
        choices=SalesScope.choices,
    )

    @property
    def is_admin_panel_user(self) -> bool:
        """Who may open the Admin Panel at all. Role alone is not enough for
        the CEO — `admin_access` is the documented escape hatch."""
        from apps.accounts import modules

        return modules.has(self, "admin")

    @property
    def is_online(self) -> bool:
        return bool(self.last_seen and timezone.now() - self.last_seen <= ONLINE_WINDOW)

    def touch_presence(self):
        self.last_seen = timezone.now()
        self.save(update_fields=["last_seen"])

    @property
    def initials(self) -> str:
        source = self.display_name_fa or self.get_username()
        parts = source.split()
        if len(parts) >= 2:
            return parts[0][:1] + parts[1][:1]
        return source[:2]

    @property
    def reads_company(self) -> bool:
        """
        Read-only oversight of every section's figures: the CEO, and the
        finance manager — whose job is the whole company's money, so sales,
        production and بازرگانی are what their budget and cash are made of.

        Reading only. Entry, approval and every write keep their own rules;
        CRM (the customer file) is not part of it.
        """
        return bool(
            self.is_superuser
            or self.role == Role.EXECUTIVE
            or (self.department == "finance" and self.role in {Role.MANAGER, Role.ADMIN})
        )

    @property
    def sees_manager_fun(self) -> bool:
        """The managers-only fun themes (SiteSetting.MANAGER_ONLY_THEMES):
        every section manager — مدیر فروش and up — the CEO and admins."""
        return bool(
            self.is_superuser
            or self.role in {Role.MANAGER, Role.EXECUTIVE, Role.ADMIN}
        )

    @property
    def can_approve(self) -> bool:
        # A department manager approves their own section's submissions (see
        # apps.core.approval); the CEO and superusers may decide on anything.
        # Which records a given manager may decide on is checked per record.
        return (
            self.role == Role.EXECUTIVE or self.is_superuser
            or (self.role == Role.MANAGER and bool(self.department))
        )

    @property
    def can_enter_data(self) -> bool:
        return (
            self.role in {Role.OPERATOR, Role.MANAGER}
            and bool(self.department)
        ) or self.is_superuser

    def owns_department(self, dept: str) -> bool:
        """True if this user may enter data for the given section."""
        return self.is_superuser or (self.can_enter_data and self.department == dept)

    def __str__(self) -> str:
        return self.display_name_fa or self.get_username()


class RoleModuleAccess(models.Model):
    """
    A module's setting for everyone with one access level in one department
    («کارشناس · فروش همکار») — see apps.accounts.modules. A person's own
    ModuleAccess row wins over it; no row means the built-in rule.
    """

    role = models.CharField(max_length=20)
    department = models.CharField(max_length=20, blank=True)
    module = models.CharField(max_length=40)
    allowed = models.BooleanField()
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["role", "department", "module"],
                                               name="uniq_role_dept_module")]

    def __str__(self) -> str:
        return f"{self.role}/{self.department} - {self.module} - {self.allowed}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        from apps.accounts.modules import forget_roles

        forget_roles()

    def delete(self, *args, **kwargs):
        out = super().delete(*args, **kwargs)
        from apps.accounts.modules import forget_roles

        forget_roles()
        return out


class RoleSalesScope(models.Model):
    """Reading scopes ('own' | 'channel' | 'all', "" = the rule) of a role ×
    department — one for each of فروش ۱, فروش ۲ and سفارش‌ها."""

    role = models.CharField(max_length=20)
    department = models.CharField(max_length=20, blank=True)
    sales_scope = models.CharField(max_length=16, blank=True, default="", choices=User.SalesScope.choices)
    sales2_scope = models.CharField(max_length=16, blank=True, default="", choices=User.SalesScope.choices)
    orders_scope = models.CharField(max_length=16, blank=True, default="", choices=User.SalesScope.choices)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["role", "department"],
                                               name="uniq_role_dept_sales_scope")]

    def __str__(self) -> str:
        return f"{self.role}/{self.department} - {self.sales_scope}/{self.sales2_scope}/{self.orders_scope}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        from apps.accounts.modules import forget_roles

        forget_roles()

    def delete(self, *args, **kwargs):
        out = super().delete(*args, **kwargs)
        from apps.accounts.modules import forget_roles

        forget_roles()
        return out


class ModuleAccess(models.Model):
    """
    One account's setting for one sidebar module — see apps.accounts.modules.
    No row means the module follows its built-in rule for that account.
    """

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name="module_access")
    module = models.CharField(max_length=40)
    allowed = models.BooleanField()
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "module"], name="uniq_user_module")]

    def __str__(self) -> str:
        return f"{self.user} - {self.module} - {self.allowed}"

    # However it changes (the page, Django admin, a shell), the cached copy goes.
    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        from apps.accounts.modules import forget

        forget(self.user_id)

    def delete(self, *args, **kwargs):
        uid = self.user_id
        result = super().delete(*args, **kwargs)
        from apps.accounts.modules import forget

        forget(uid)
        return result


class Note(models.Model):
    """
    A note — personal (`subject` null) or attached to a colleague's profile.

    Grown into something closer to a real notes app, because that is what a
    note is used as: things get colour-coded, the important one gets pinned to
    the top, the finished one gets filed rather than deleted, and some of them
    are really reminders with a date on them.

    `people` is the piece that makes it more than a text box. «تماس با
    مهسا درباره‌ی سفارش ۵۷» is about a person, and linking them means the note
    can be found from either end later.
    """

    #: Eight, matching the project palette — enough to sort by at a glance,
    #: few enough that two notes rarely collide. Empty means the default card.
    COLORS = ["#f59e0b", "#ef4444", "#8b5cf6", "#10b981",
              "#0ea5e9", "#3b6fed", "#ec4899", "#64748b"]

    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notes_written"
    )
    subject = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.CASCADE, related_name="notes_about",
    )
    title = models.CharField(max_length=200, blank=True)
    body = models.TextField(blank=True)

    color = models.CharField(max_length=7, blank=True)
    #: When it was pinned, not whether — pinned notes sort newest-pinned
    #: first, so pinning something again moves it up rather than doing
    #: nothing visible.
    pinned_at = models.DateTimeField(null=True, blank=True)
    #: Filed, not deleted. A note someone spent thought on should be
    #: recoverable; the archive is what makes deleting feel unnecessary.
    archived_at = models.DateTimeField(null=True, blank=True)
    #: Makes the note a reminder and puts it on the calendar.
    remind_on = models.DateField(null=True, blank=True)
    #: Who this note is about. Distinct from `subject`, which is the single
    #: colleague whose profile carries it.
    people = models.ManyToManyField(
        settings.AUTH_USER_MODEL, blank=True, related_name="notes_mentioning"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # Pinned first, then newest. `-pinned_at` puts nulls last on both
        # SQLite and Postgres for descending order, which is what we want.
        ordering = ("-pinned_at", "-created_at")
        indexes = [
            models.Index(fields=["author", "archived_at"]),
            models.Index(fields=["remind_on"]),
        ]

    @property
    def is_pinned(self) -> bool:
        return self.pinned_at is not None

    @property
    def is_archived(self) -> bool:
        return self.archived_at is not None

    def __str__(self) -> str:
        return f"{self.title or self.body[:30]} — {self.author}"


class OtpChallenge(models.Model):
    """
    One outstanding SMS code.

    Kept in the database rather than the cache on purpose: the cache here is
    Django's per-process default, so under more than one gunicorn worker a
    code issued by worker A would be unverifiable on worker B — a login that
    fails roughly half the time. The row is also the whole rate limit: the
    attempt and resend counters live on it, so a code cannot be brute-forced
    or used to pump the SMS bill regardless of which worker answers.

    The client only ever sees `token`; the code itself is stored hashed.
    """

    class Purpose(models.TextChoices):
        LOGIN = "login", "ورود دو مرحله‌ای"
        ENABLE = "enable", "فعال‌سازی ورود دو مرحله‌ای"
        OTP_LOGIN = "otp_login", "ورود با کد پیامکی"
        RESET = "reset", "بازیابی رمز عبور"

    token = models.CharField(max_length=64, unique=True, default=secrets.token_hex)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="otp_challenges"
    )
    purpose = models.CharField(
        max_length=12, choices=Purpose.choices, default=Purpose.LOGIN
    )
    phone = models.CharField(max_length=30)
    code_hash = models.CharField(max_length=64)

    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    sends = models.PositiveSmallIntegerField(default=0)
    last_sent_at = models.DateTimeField(null=True, blank=True)
    consumed_at = models.DateTimeField(null=True, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [models.Index(fields=["user", "purpose", "consumed_at"])]

    @property
    def is_expired(self) -> bool:
        return timezone.now() >= self.expires_at

    @property
    def is_live(self) -> bool:
        return not self.consumed_at and not self.is_expired

    @property
    def seconds_left(self) -> int:
        return max(int((self.expires_at - timezone.now()).total_seconds()), 0)

    def __str__(self) -> str:
        return f"{self.get_purpose_display()} — {self.user} ({self.token[:8]}…)"


class ChatGroup(models.Model):
    """
    A named conversation with more than two people in it (گفتگوی گروهی).

    Kept here beside Message rather than in apps.office, where the rest of
    اتوماسیون اداری lives: Message is already in this file, and a group is a
    property of a message, so splitting them would make apps.accounts import
    from apps.office for its own foreign key.
    """

    title = models.CharField(max_length=150)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        verbose_name = "chat group (گروه گفتگو)"

    @property
    def member_count(self) -> int:
        return self.memberships.count()

    def __str__(self) -> str:
        return self.title


class ChatGroupMember(models.Model):
    """
    One person's membership, and the only piece of state that is theirs
    alone: how far they have read.

    `Message.is_read` is a single flag, which is right for a conversation with
    two people in it and wrong for one with ten — it would answer «has anyone
    read this». A timestamp per member answers «what is new for me», which is
    what the unread badge is actually asking.
    """

    group = models.ForeignKey(
        ChatGroup, on_delete=models.CASCADE, related_name="memberships"
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="chat_groups"
    )
    last_read_at = models.DateTimeField(null=True, blank=True)
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("group", "user")
        ordering = ("id",)
        verbose_name = "chat group member (عضو گروه)"

    def __str__(self) -> str:
        return f"{self.user} @ {self.group}"


class Message(models.Model):
    """
    A chat message — either 1:1 (`recipient`) or to a group (`group`).

    Exactly one of the two is set. Adding `group` beside `recipient` rather
    than replacing it with a Conversation table keeps every existing direct
    message working untouched; a migration that rehomed thousands of live
    messages to buy a tidier schema would be risk taken for no user-visible
    gain.
    """

    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="messages_sent"
    )
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.CASCADE, related_name="messages_received",
    )
    group = models.ForeignKey(
        ChatGroup, null=True, blank=True,
        on_delete=models.CASCADE, related_name="messages",
    )
    body = models.TextField(blank=True)
    #: What this message answers. A thread in a busy group is unreadable
    #: without it — «کدام سؤال؟» is the commonest question in group chat.
    reply_to = models.ForeignKey(
        "self", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="replies",
    )
    #: Only meaningful for a direct message. A group's read state lives on
    #: ChatGroupMember, one row per person.
    is_read = models.BooleanField(default=False)
    edited_at = models.DateTimeField(null=True, blank=True)
    #: Set when the sender withdraws it. The row stays so the thread keeps its
    #: shape — a reply to it still has something to point at — but its words,
    #: files and reactions are gone; «این پیام حذف شد» is all anyone sees.
    deleted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    #: How long the sender may still correct a message.
    EDIT_WINDOW_HOURS = 48

    class Meta:
        ordering = ("created_at",)
        indexes = [
            models.Index(fields=["group", "created_at"]),
            models.Index(fields=["recipient", "is_read"]),
        ]

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None

    def can_edit(self, user) -> bool:
        """Only the sender, only a live message, only inside the window."""
        from datetime import timedelta

        from django.utils import timezone

        return (
            user is not None
            and self.sender_id == user.pk
            and not self.is_deleted
            and timezone.now() - self.created_at
            < timedelta(hours=self.EDIT_WINDOW_HOURS)
        )

    def withdraw(self) -> None:
        """Delete for everyone: keep the row, drop what it said."""
        from django.utils import timezone

        self.body = ""
        self.deleted_at = timezone.now()
        self.save(update_fields=["body", "deleted_at"])
        self.attachments.all().delete()
        self.reactions.all().delete()

    def __str__(self) -> str:
        return f"{self.sender} → {self.recipient or self.group}: {self.body[:30]}"


class MessageAttachment(models.Model):
    """
    A file on a chat message.

    Base64 in the database like every other attachment in this platform — the
    cPanel host has no writable media directory, so a FileField would work in
    development and fail on the server. Size is capped in the serializer.
    """

    message = models.ForeignKey(
        Message, on_delete=models.CASCADE, related_name="attachments"
    )
    name = models.CharField(max_length=200)
    content = models.TextField(blank=True)  # data:<mime>;base64,…
    mime = models.CharField(max_length=120, blank=True)
    size_bytes = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("id",)
        verbose_name = "message attachment (پیوست پیام)"

    @property
    def is_image(self) -> bool:
        """Images are shown inline; everything else is a download."""
        return self.mime.startswith("image/")

    def __str__(self) -> str:
        return self.name


class MessageReaction(models.Model):
    """
    One person's one reaction to a message.

    `unique_together` on all three is the whole rule: a person may react with
    several different emoji but not twice with the same one, and tapping the
    one you already gave takes it back. Without the constraint a double-tap
    silently doubles the count.
    """

    message = models.ForeignKey(
        Message, on_delete=models.CASCADE, related_name="reactions"
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+"
    )
    emoji = models.CharField(max_length=8)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("message", "user", "emoji")
        ordering = ("id",)
        verbose_name = "message reaction (واکنش پیام)"

    def __str__(self) -> str:
        return f"{self.emoji} {self.user}"
