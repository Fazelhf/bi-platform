"""A person's devices for system notifications — see apps.core.push."""
from __future__ import annotations

from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core import push
from apps.core.models import PushSubscription

#: Old devices drop off after this many; nobody carries twenty.
MAX_DEVICES = 20


class PushView(APIView):
    """GET the key to subscribe with; POST this device; DELETE it (sign-out)."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response({"key": push.public_key()})

    def post(self, request):
        endpoint = str(request.data.get("endpoint") or "")
        keys = request.data.get("keys")
        keys = keys if isinstance(keys, dict) else {}
        p256dh, auth = str(keys.get("p256dh") or ""), str(keys.get("auth") or "")
        if len(endpoint) > 1000 or not push.valid_endpoint(endpoint):
            raise ValidationError({"endpoint": "سرویس اعلان این مرورگر پشتیبانی نمی‌شود."})
        if len(p256dh) > 120 or not push.valid_keys(p256dh, auth):
            raise ValidationError({"keys": "کلید اعلان نامعتبر است."})
        # One browser, one subscription: whoever signed in last on it owns it.
        PushSubscription.objects.update_or_create(
            endpoint=endpoint, defaults={"user": request.user, "p256dh": p256dh, "auth": auth},
        )
        mine = PushSubscription.objects.filter(user=request.user).order_by("-updated_at")
        mine.filter(pk__in=list(mine.values_list("pk", flat=True)[MAX_DEVICES:])).delete()
        return Response({"ok": True})

    def delete(self, request):
        PushSubscription.objects.filter(user=request.user, endpoint=str(request.data.get("endpoint") or "")).delete()
        return Response({"ok": True})


class PushTestView(APIView):
    """Send one to this device now, and say plainly whether it went."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        sub = PushSubscription.objects.filter(
            user=request.user, endpoint=str(request.data.get("endpoint") or "")).first()
        if not sub:
            return Response({"ok": False, "detail": "این دستگاه ثبت نشده است؛ صفحه را تازه کنید و دوباره بزنید."})
        try:
            push.send(sub.endpoint, sub.p256dh, sub.auth, {
                "id": None, "title": "اعلان آزمایشی", "body": "اعلان‌ها روی این دستگاه فعال است."})
        except push.PushError as exc:
            if exc.gone:
                sub.delete()
                # `expired`: the app subscribes anew and tries once more by itself.
                return Response({"ok": False, "expired": True,
                                 "detail": "ثبت این دستگاه منقضی شده؛ صفحه را تازه کنید و دوباره بزنید."})
            if not exc.status:
                return Response({"ok": False, "detail": "سرور به سرویس اعلان مرورگر وصل نشد. به مدیر سامانه خبر دهید."})
            return Response({"ok": False, "detail": f"سرویس اعلان مرورگر پیام را نپذیرفت (کد {exc.status})."})
        return Response({"ok": True, "detail": "اعلان آزمایشی ارسال شد."})
