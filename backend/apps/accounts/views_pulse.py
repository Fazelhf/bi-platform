"""
POST /api/auth/pulse/ {"badges": bool} — everything an open tab asks for on a timer.

Presence, the bell, the chat badge, and (for the main menu, `badges`) the
کارتابل and سفارش‌ها counts, in one request. They were seven, sent together by
every tab; each could land on a server process of its own, and the host had
to start those processes first.

Each count is what its own page lists, for the same people, and a module
closed for the account counts nothing — as its API would answer 403.
"""
from __future__ import annotations

from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts import modules
from apps.accounts.models import Message
from apps.core.models import Notification
from apps.sales.models import ApprovalStatus


def _open(user, path: str) -> bool:
    return user.is_superuser or modules.closed_by_path(user, path) is None


def _orders(user) -> int:
    from apps.orders.views import can_use, review_count

    return review_count(user) if can_use(user) and _open(user, "/api/orders/inbox/") else 0


def _approvals(user) -> int:
    """Sales by sheet, production by day and person, cash by month — as کارتابل
    lists them."""
    from apps.core.approval import approves
    from apps.core.periods import month_of
    from apps.finance.models import CashMovement
    from apps.finance.permissions import can_read_finance
    from apps.production.models import FactProduction
    from apps.sales.services import approval_sheets

    if not (user.can_approve or user.is_superuser):
        return 0
    company = user.is_superuser or user.role == "executive"
    n = 0
    if _open(user, "/api/sales/approvals/"):
        n += len(approval_sheets.list_sheets(user, ApprovalStatus.SUBMITTED))
    if ((company or user.department == "production") and approves(user, "production")
            and _open(user, "/api/production/production/")):
        n += FactProduction.objects.filter(status=ApprovalStatus.SUBMITTED) \
            .order_by().values("period", "submitted_by").distinct().count()
    if ((company or user.department == "finance") and can_read_finance(user)
            and _open(user, "/api/finance/approvals/")):
        rows = CashMovement.objects.filter(status=ApprovalStatus.SUBMITTED) \
            .select_related("period__parent__parent").order_by()
        n += len({month_of(m.period).id for m in rows})
    return n


class PulseView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        user = request.user
        user.touch_presence()
        out = {
            "notifications": Notification.objects.filter(recipient=user, is_read=False).count(),
            "messages": Message.objects.filter(recipient=user, is_read=False, group__isnull=True)
            .exclude(sender=user).count(),
        }
        if request.data.get("badges"):
            out["orders"] = _orders(user)
            out["approvals"] = _approvals(user)
        return Response(out)
