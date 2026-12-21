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


_DEPT_CHANNEL = {"sales_team": "team", "sales_org": "organizational", "sales_b2b": "b2b"}


def scope_filter(user) -> tuple[str, int | None, str | None]:
    """Return `(scope, employee_id, channel)` for `user` in فروش ۲."""
    from apps.accounts.modules import sales_scope
    from apps.sales.models import DimEmployee

    scope = sales_scope(user)
    ch = _DEPT_CHANNEL.get(getattr(user, "department", "") or "")
    if scope == "own":
        emp_id = DimEmployee.objects.filter(user=user).values_list("id", flat=True).first()
        return scope, (emp_id if emp_id is not None else -1), ch
    if scope == "channel":
        return scope, None, ch
    return "all", None, None
