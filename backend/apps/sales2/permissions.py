"""
Who may open فروش ۲.

Administrators only, for reading as much as writing. The module is being
built alongside the sales section that is in use today and will be merged
into it; until then it issues real-looking documents against the real
customer file, and a salesperson who stumbled on it would reasonably take an
invoice there for one that counts.

The rule is the Admin Panel's own (`User.is_admin_panel_user`), so granting
someone the panel is also how they are let into this — one switch, not two.
"""
from rest_framework.permissions import BasePermission


def can_use_sales2(user) -> bool:
    from apps.accounts.modules import has

    return has(user, "sales2")


class CommissionAccess(BasePermission):
    """پورسانت — its own module (تنظیمات › دسترسی‌ها), so it can be opened alone."""

    message = "پورسانت برای شما باز نیست."

    def has_permission(self, request, view):
        from apps.accounts.modules import has

        return has(request.user, "commission")


class Sales2Access(BasePermission):
    message = "فروش ۲ فعلاً فقط برای مدیر سامانه باز است."

    def has_permission(self, request, view):
        return can_use_sales2(request.user)


def can_manage_ledger(user) -> bool:
    """
    Who may change مطالبات طبق دفتر آرپا: bring in آرپا's files and finance's
    workbook, put parties on the ignore list, delete an account, write its
    notes — and undo any of it. Finance's own people and the system admin;
    everyone else who may open فروش ۲ only reads.
    """
    from apps.accounts.models import Role

    if not getattr(user, "is_authenticated", False):
        return False
    return bool(
        user.is_superuser or user.role == Role.ADMIN
        or (user.department == "finance" and user.role != Role.VIEWER)
    )


def is_system_admin(user) -> bool:
    """مدیر سامانه himself — not the CEO, who may also be a superuser."""
    from apps.accounts.models import Role

    if not getattr(user, "is_authenticated", False):
        return False
    return user.role == Role.ADMIN or (user.is_superuser and user.role != Role.EXECUTIVE)


class LedgerManage(BasePermission):
    """Reading needs فروش ۲; every write to the ledger also needs finance or admin."""

    message = "کنار گذاشتن، حذف و ورود فایل مطالبات فقط برای کارشناسان مالی و مدیر سامانه است."

    def has_permission(self, request, view):
        # Finance works مطالبات from its own section (مالی › مطالبات), with
        # or without فروش ۲ opened to it.
        if can_manage_ledger(request.user):
            return True
        return can_use_sales2(request.user) and request.method in ("GET", "HEAD", "OPTIONS")


#: No person and no channel of their own: a scope that matches nothing.
NOBODY = -1


def scope_filter(user) -> tuple[str, int | None, str | None]:
    """
    `(scope, employee_id, channel)` for `user` in فروش ۲.

    Someone outside the sales departments whose scope nobody has set (مالی,
    پشتیبانی, مدیر سامانه) reads all of it, as the module's switch promised.
    """
    from apps.accounts.modules import sales2_scope
    from apps.core.permissions import CHANNEL_DEPARTMENT
    from apps.sales.models import DimEmployee

    scope = sales2_scope(user)
    if scope == "own":
        emp = DimEmployee.objects.filter(user=user).values_list("id", flat=True).first()
        return scope, emp or NOBODY, None
    if scope == "channel":
        ch = next((c for c, d in CHANNEL_DEPARTMENT.items() if d == user.department), None)
        return scope, None if ch else NOBODY, ch
    return "all", None, None


def documents_q(user, prefix: str = ""):
    """The documents `user` may read, as a Q on `prefix` («invoice__» …)."""
    from django.db.models import Q

    scope, emp, ch = scope_filter(user)
    if emp:
        return Q(**{f"{prefix}salesperson_id": emp})
    if ch == "team":
        # آرپا's papers with no channel count as فروش همکار (analytics._docs).
        return ~Q(**{f"{prefix}channel__in": ("b2b", "organizational")})
    if ch:
        return Q(**{f"{prefix}channel": ch})
    return Q()


def receipts_q(user):
    """
    The receipts `user` may read: what they recorded, what settled a document
    they may read, and — nothing settled yet — those of their own customers.
    """
    from django.db.models import Q

    from apps.sales2.models import ReceiptAllocation

    scope, emp, ch = scope_filter(user)
    if scope == "all":
        return Q()
    settled = ReceiptAllocation.objects.filter(documents_q(user, "invoice__")).values("receipt")
    theirs = Q(customer__owner_id=emp) if emp else Q(customer__channel=ch)
    unsettled = ~Q(pk__in=ReceiptAllocation.objects.values("receipt"))
    return Q(created_by=user) | Q(pk__in=settled) | (unsettled & theirs)


def customers_q(user):
    """The customers `user` may read: their own book (or their channel's), and
    whoever holds a document they may read."""
    from django.db.models import Q

    from apps.sales2.models import SalesDocument

    scope, emp, ch = scope_filter(user)
    if scope == "all":
        return Q()
    theirs = Q(owner_id=emp) if emp else Q(channel=ch)
    return theirs | Q(pk__in=SalesDocument.objects.filter(documents_q(user)).values("customer"))


def customer_ids(user) -> set[int] | None:
    """`customers_q` as ids, for reports built in Python. None = everyone.
    Whoever works the ledger reads all of it."""
    from apps.crm.models import Customer

    if can_manage_ledger(user) or scope_filter(user)[0] == "all":
        return None
    return set(Customer.objects.filter(customers_q(user)).values_list("id", flat=True))
