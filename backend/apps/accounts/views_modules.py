"""
«دسترسی‌ها»: the CEO's switchboard of who opens which module.

GET  /api/auth/modules/            the catalog and every account's state
PUT  /api/auth/modules/<user_id>/  {"module": true | false | null}

`null` drops the setting so the module follows its rule again. Nobody sets
their own switches (closing «تنظیمات» on yourself is a lock-out with no way
back), and superusers are not on the board: they are the way back.
"""
from __future__ import annotations

from django.contrib.auth import get_user_model
from django.http import JsonResponse
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts import modules
from apps.accounts.models import ModuleAccess

User = get_user_model()


def _check(request):
    if not modules.can_manage(request.user):
        raise PermissionDenied("تعیین دسترسی‌ها فقط با مدیرعامل و مدیر سامانه است.")


def _row(u) -> dict:
    over = modules.overrides(u)
    return {
        "id": u.pk,
        "name": u.display_name_fa or u.get_username(),
        "username": u.get_username(),
        "role": u.role,
        "department": u.department,
        "job_title": u.job_title_fa,
        "defaults": {m.key: m.default(u) for m in modules.MODULES},
        "overrides": {k: v for k, v in over.items() if k in modules.BY_KEY},
    }


class ModuleBoardView(APIView):
    def get(self, request):
        _check(request)
        users = (User.objects.filter(is_active=True, is_superuser=False)
                 .exclude(pk=request.user.pk).order_by("department", "display_name_fa"))
        return Response({
            "modules": [
                {"key": m.key, "label": m.label, "group": m.group,
                 "grantable": m.grantable, "hint": m.hint}
                for m in modules.MODULES
            ],
            "users": [_row(u) for u in users],
        })


class ModuleUserView(APIView):
    def put(self, request, user_id: int):
        _check(request)
        if int(user_id) == request.user.pk:
            raise PermissionDenied("دسترسی خودتان را نمی‌توانید عوض کنید.")
        try:
            target = User.objects.get(pk=user_id, is_superuser=False)
        except User.DoesNotExist:
            raise ValidationError("کاربر پیدا نشد.")
        data = request.data if isinstance(request.data, dict) else {}
        for key, value in data.items():
            m = modules.BY_KEY.get(key)
            if m is None:
                raise ValidationError(f"ماژول ناشناخته: {key}")
            # A setting equal to the rule is no setting: dropping it keeps the
            # account following the rule if the rule itself changes later.
            if value is None or bool(value) == m.default(target) or (value and not m.grantable):
                ModuleAccess.objects.filter(user=target, module=key).delete()
            else:
                ModuleAccess.objects.update_or_create(
                    user=target, module=key,
                    defaults={"allowed": bool(value), "updated_by": request.user})
        modules.forget(target.pk)
        target = User.objects.get(pk=target.pk)
        return Response(_row(target))


class ModuleAccessMiddleware:
    """
    A closed module's API answers 403 whatever the view's own rule says —
    that is what makes «بسته» mean closed for writes too, not only reads.

    Costs nothing on paths no module claims; on the rest, one token check and
    a cached lookup of the account's settings.
    """

    def __init__(self, get_response):
        self.get_response = get_response
        self.prefixes = tuple(p for m in modules.MODULES for p in m.api)

    def __call__(self, request):
        path = request.path
        if path.startswith(self.prefixes):
            user = self._user(request)
            if user is not None and not user.is_superuser:
                m = modules.closed_by_path(user, path)
                if m is not None:
                    return JsonResponse(
                        {"detail": f"دسترسی شما به «{m.label}» بسته شده است."}, status=403)
        return self.get_response(request)

    @staticmethod
    def _user(request):
        try:
            from apps.adminpanel.authentication import PanelJWTAuthentication

            result = PanelJWTAuthentication().authenticate(request)
            return result[0] if result else None
        except Exception:
            return None
