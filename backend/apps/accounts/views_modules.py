"""
«دسترسی‌ها»: the CEO's switchboard of who opens which module.

GET  /api/auth/modules/            the catalog, every account and every role
PUT  /api/auth/modules/<user_id>/  {"module": true | false | null}
PUT  /api/auth/modules/role/       {"role": …, "department": …, "settings": {"module": true | false | null}}

Both take "sales_scope" (فروش ۱), "sales2_scope" and "orders_scope" too, each
"own" | "channel" | "all" | "" (follow the rule) and independent of the others.

A role is an access level within a department («کارشناس · فروش همکار»):
its switch reaches everyone in it who has no setting of their own.

`null` drops the setting so the module follows its rule again. Nobody sets
their own switches (closing «تنظیمات» on yourself is a lock-out with no way
back), and superusers are not on the board: they are the way back.
"""
from __future__ import annotations

from django.contrib.auth import get_user_model
from django.db import transaction
from django.http import JsonResponse
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts import modules
from apps.accounts.models import ModuleAccess, RoleModuleAccess, RoleSalesScope

User = get_user_model()


def _check(request):
    if not modules.can_manage(request.user):
        raise PermissionDenied("تعیین دسترسی‌ها فقط با مدیرعامل و مدیر سامانه است.")


def _scope(raw, field: str, department: str) -> str:
    if raw in (None, ""):
        return ""
    if raw not in modules.SALES_SCOPES:
        raise ValidationError("محدوده‌ی دسترسی نامعتبر است.")
    if raw not in modules.scope_choices(field, department):
        raise ValidationError("سفارش‌های هر کانال فروش فقط برای همان کانال است.")
    return raw


def _row(u, viewer) -> dict:
    over = modules.personal(u)
    return {
        "id": u.pk,
        "name": u.display_name_fa or u.get_username(),
        "username": u.get_username(),
        "role": u.role,
        "department": u.department,
        "job_title": u.job_title_fa,
        # «طبق نقش»: the role's setting where there is one, else the rule.
        "defaults": {m.key: modules.role_default(u, m.key) for m in modules.MODULES},
        "overrides": {k: v for k, v in over.items() if k in modules.BY_KEY},
        "scopes": {f: getattr(u, f) for f in modules.SCOPE_FIELDS},
        "scope_defaults": {f: modules.role_scope(u, f) for f in modules.SCOPE_FIELDS},
        # Signatures are مدیر سامانه's alone; the CEO's board does not carry them.
        **({"signature_image": u.signature_image, "signature_active": u.signature_active}
           if viewer.is_superuser else {}),
    }


def _roles(users) -> list[dict]:
    """Every role × department someone holds, with what the rule gives its
    members (`mixed` when the chart makes it differ person to person) and
    the role's own settings."""
    groups: dict[tuple[str, str], list] = {}
    for u in users:
        groups.setdefault((u.role, u.department or ""), []).append(u)
    out = []
    for (role, dept), members in sorted(groups.items()):
        rule = {}
        for m in modules.MODULES:
            vals = {bool(m.default(u)) for u in members}
            rule[m.key] = vals.pop() if len(vals) == 1 else "mixed"
        rules = {f: {modules.default_scope(u, f) for u in members} for f in modules.SCOPE_FIELDS}
        out.append({
            "role": role, "department": dept,
            "members": [u.display_name_fa or u.get_username() for u in members],
            "rule": rule,
            "settings": {k: v for k, v in modules.role_settings(role, dept).items() if k in modules.BY_KEY},
            "scopes": modules.role_scope_settings(role, dept),
            "scope_defaults": {f: v.pop() if len(v) == 1 else "mixed" for f, v in rules.items()},
        })
    return out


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
            "users": [_row(u, request.user) for u in users],
            # Your own role is not on the board: closing «تنظیمات» on it
            # would lock you out (the server refuses it anyway).
            "roles": [r for r in _roles(users)
                      if (r["role"], r["department"]) != (request.user.role, request.user.department or "")],
        })


class ModuleUserView(APIView):
    # All of a request or none: a bad key must not leave the ones before it saved.
    @transaction.atomic
    def put(self, request, user_id: int):
        _check(request)
        if int(user_id) == request.user.pk:
            raise PermissionDenied("دسترسی خودتان را نمی‌توانید عوض کنید.")
        try:
            target = User.objects.get(pk=user_id, is_superuser=False)
        except User.DoesNotExist:
            raise ValidationError("کاربر پیدا نشد.")
        data = request.data if isinstance(request.data, dict) else {}
        for field in (f for f in modules.SCOPE_FIELDS if f in data):
            scope = _scope(data[field], field, target.department or "")
            setattr(target, field, "" if (not scope or scope == modules.role_scope(target, field)) else scope)
            target.save(update_fields=[field])
        for key, value in data.items():
            if key in modules.SCOPE_FIELDS:
                continue
            m = modules.BY_KEY.get(key)
            if m is None:
                raise ValidationError(f"ماژول ناشناخته: {key}")
            # A setting equal to the rule is no setting: dropping it keeps the
            # account following the rule if the rule itself changes later.
            if value is None or bool(value) == modules.role_default(target, key) or (value and not m.grantable):
                ModuleAccess.objects.filter(user=target, module=key).delete()
            else:
                ModuleAccess.objects.update_or_create(
                    user=target, module=key,
                    defaults={"allowed": bool(value), "updated_by": request.user})
        modules.forget(target.pk)
        target = User.objects.get(pk=target.pk)
        return Response(_row(target, request.user))


class ModuleRoleView(APIView):
    @transaction.atomic
    def put(self, request):
        _check(request)
        data = request.data if isinstance(request.data, dict) else {}
        role, dept = data.get("role"), data.get("department") or ""
        if not role:
            raise ValidationError("نقش مشخص نیست.")
        members = list(User.objects.filter(is_active=True, is_superuser=False, role=role, department=dept))
        if any(u.pk == request.user.pk for u in members):
            # Closing «تنظیمات» on your own role locks you out with no way back.
            raise PermissionDenied("دسترسی نقشی را که خودتان در آن هستید نمی‌توانید عوض کنید.")
        changed = {}
        for field in (f for f in modules.SCOPE_FIELDS if f in data):
            scope = _scope(data[field], field, dept)
            changed[field] = "" if {modules.default_scope(u, field) for u in members} == {scope} else scope
        if changed:
            row, _ = RoleSalesScope.objects.update_or_create(
                role=role, department=dept, defaults={**changed, "updated_by": request.user})
            if not any(getattr(row, f) for f in modules.SCOPE_FIELDS):
                row.delete()
            # Below, a module's rule is asked with the new scope in place.
            for u in members:
                u.__dict__.pop("_role_scopes", None)
        for key, value in (data.get("settings") or {}).items():
            m = modules.BY_KEY.get(key)
            if m is None:
                raise ValidationError(f"ماژول ناشناخته: {key}")
            rule = {bool(m.default(u)) for u in members}
            # Equal to the rule for every member: no setting, so the role keeps
            # following the rule if the rule itself changes later.
            if value is None or (rule == {bool(value)}) or (value and not m.grantable):
                RoleModuleAccess.objects.filter(role=role, department=dept, module=key).delete()
            else:
                RoleModuleAccess.objects.update_or_create(
                    role=role, department=dept, module=key,
                    defaults={"allowed": bool(value), "updated_by": request.user})
        modules.forget_roles()
        users = (User.objects.filter(is_active=True, is_superuser=False)
                 .exclude(pk=request.user.pk))
        return Response({"roles": _roles(users), "users": [_row(u, request.user) for u in users.filter(role=role, department=dept)]})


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
