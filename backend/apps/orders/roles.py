"""
Who signs what — read from the org chart (منابع انسانی › چارت سازمانی).

Nobody is named in code. The chart already says who heads فروش همکار, who
heads پشتیبانی and who the مدیرعامل is; when someone changes seat, the chart
is updated once and the کارتابل follows.

* **مدیر فروش** of a submitter: climbing from the submitter's own seat, the
  first unit with a head. A head who submits is their own مدیر فروش, so that
  signature is given at once.
* **مدیر پشتیبانی**, **مدیر کارخانه**: the head of the department of that name —
  and, for پشتیبانی, any manager account in the «پشتیبانی» section.
  پشتیبانی answers for انبار تهران and buys in labels and ribbons, which the
  factory does not make; the factory answers for its own warehouse and for
  production. Each sends out its own loads.
* **مدیرعامل**: any account whose access level is CEO (role «executive»),
  not a box on the chart.

Each falls back to the account fields (role, department, job title) when the
chart has no answer, so an order never waits in a کارتابل nobody reads.
"""
from __future__ import annotations

import re

from django.contrib.auth import get_user_model

from apps.sales.models import SalesChannel

User = get_user_model()

SUPPORT_UNIT = "پشتیبانی"
FACTORY_UNIT = "کارخانه"


def _active(qs):
    """Who an order waits for, by name. Never مدیر سامانه, whatever box or
    access level the account also has: it may do everything (see the guards
    below), but nobody is told «منتظر ادمین سیستم»."""
    return [u for u in qs if u and u.is_active and not u.is_superuser]


def _unit_heads(unit) -> list:
    return _active(
        p.holder.user for p in unit.positions.filter(is_head=True).select_related("holder__user")
        if p.holder_id and p.holder.user_id
    )


def _heads_of(name: str, kind: str | None = None) -> list:
    from apps.hr.models import OrgUnit

    qs = OrgUnit.objects.filter(is_active=True, name_fa=name)
    if kind:
        qs = qs.filter(kind=kind)
    out: list = []
    for unit in qs:
        out += _unit_heads(unit)
    return out


def ceo_users() -> list:
    """Every account with the CEO access level (role «executive») signs as مدیرعامل."""
    people = list(User.objects.filter(is_active=True, role="executive"))
    # Unless that is the only such account: an order must have someone to sign it.
    return _active(people) or people


def support_users() -> list:
    people = _heads_of(SUPPORT_UNIT)
    people += [u for u in _active(User.objects.filter(role="manager", department="support"))
               if not is_in(u, people)]
    return people or _active(
        User.objects.filter(role="manager", job_title_fa__contains=SUPPORT_UNIT)
    )


def suppliers(line) -> list:
    """Who finds what انبار تهران does not have: پشتیبانی buys in labels and
    ribbons, the factory makes the rolls."""
    return support_users() if line.bought else factory_users()


def factory_users() -> list:
    return _heads_of(FACTORY_UNIT) or _active(
        User.objects.filter(role="manager", department="production", job_title_fa__contains=FACTORY_UNIT)
    )


def _seats(user):
    """The user's chart positions, heads first."""
    from apps.hr.models import Position

    return list(
        Position.objects.filter(holder__user=user, unit__is_active=True)
        .select_related("unit").order_by("-is_head", "id")
    )


def _channel_head(channel: str):
    """The head of the sales unit that sells in `channel`: the unit whose
    `sales_channel` it is, climbing until a unit has a head («بانکی» has
    none, so «فروش سازمان و نهادهای بانکی» signs)."""
    from apps.hr.models import OrgUnit

    for unit in OrgUnit.objects.filter(is_active=True, sales_channel=channel):
        while unit is not None:
            heads = _unit_heads(unit)
            if heads:
                return heads[0]
            unit = unit.parent
    dept = {c: d for d, c in _DEPT_CHANNEL.items()}.get(channel)
    if dept:
        return next(iter(_active(User.objects.filter(role="manager", department=dept))), None)
    return None


def sales_manager_for(user, channel: str | None = None):
    """
    Who signs as مدیر فروش (may be the user themself).

    With the sheet's `channel` — the normal case — it is the head of that
    channel's sales unit, whoever typed the sheet in. Climbing the
    submitter's own seat instead sent a sheet that مدیر سیستم (head of
    انفورماتیک) entered for a کارشناس to himself, never to مدیر فروش.
    """
    if channel:
        head = _channel_head(channel)
        if head is not None:
            return head
    for seat in _seats(user):
        unit = seat.unit
        while unit is not None:
            heads = _unit_heads(unit)
            if heads:
                return user if user in heads else heads[0]
            unit = unit.parent
    # Off the chart: the manager of their department, or themselves if they are one.
    if user.role == "manager" and user.department.startswith("sales") and not user.is_superuser:
        return user
    return User.objects.filter(
        is_active=True, is_superuser=False, role="manager", department=user.department
    ).exclude(department="").first()


_DEPT_CHANNEL = {"sales_team": "team", "sales_org": "organizational", "sales_b2b": "b2b"}


def own_channels(user) -> list[str]:
    """The sales channels this person sells in — the units' `sales_channel`.
    Empty for someone outside sales."""
    found: list[str] = []
    for seat in _seats(user):
        unit = seat.unit
        while unit is not None:
            if unit.sales_channel:
                if unit.sales_channel not in found:
                    found.append(unit.sales_channel)
                break
            unit = unit.parent
    dept = _DEPT_CHANNEL.get(user.department)
    if dept and dept not in found:
        found.append(dept)
    return found


def channels_for(user) -> list[str]:
    """The channels to offer this person: their own, or every one when they
    sell in none. For filling a form — never for deciding what they may read."""
    return own_channels(user) or [c for c, _ in SalesChannel.choices]


def is_in(user, people: list) -> bool:
    return any(p.pk == user.pk for p in people)


def is_ceo(user) -> bool:
    """Signs as مدیرعامل: the CEO access level only. مدیر سامانه (a superuser)
    does not — the signature is the CEO's, by name, on the printed form."""
    return is_in(user, ceo_users())


def is_support(user) -> bool:
    return user.is_superuser or is_in(user, support_users())


def the_ceo() -> list:
    """مدیرعامل in person: others may hold the CEO access level, but the job
    title says whose seat it is. With no such title, whoever has the level."""
    people = ceo_users()
    return [u for u in people if "مدیرعامل" in re.sub(r"[\s\u200c]", "", u.job_title_fa or "")] or people


def sees_private(user) -> bool:
    """«فروش نمابر مهر» is for مدیر پشتیبانی and مدیرعامل, by name: not for a
    company reader. مدیر سامانه reaches it as everything else, unnamed."""
    return user.is_superuser or is_in(user, the_ceo()) or is_in(user, support_users())


def hidden_private(user):
    """The «نمابر مهر» sheets kept from `user`: all of them, except that the
    factory sees the ones it has rolls to make or send for."""
    from apps.orders.models import PRIVATE_CHANNEL, OrderLine, OrderSheet, bought_q

    sheets = OrderSheet.objects.filter(channel=PRIVATE_CHANNEL)
    if sees_private(user):
        return sheets.none()
    if is_factory(user):
        work = OrderLine.objects.filter(sheet__channel=PRIVATE_CHANNEL, jobs__isnull=False).exclude(bought_q())
        return sheets.exclude(pk__in=work.values("sheet"))
    return sheets


def is_factory(user) -> bool:
    """Plans and records production: the factory head and production staff."""
    return user.is_superuser or is_in(user, factory_users()) or (
        user.department == "production" and not is_in(user, support_users())
    )


class Hats:
    """What `user` is, read from the chart once per request — a list of five
    hundred rows must not ask the chart five hundred times."""

    def __init__(self, user):
        from apps.accounts.modules import has

        self.user = user
        self.ceo = is_ceo(user)
        self.support = is_support(user)
        self.factory = is_factory(user)
        self.makes, self.manages = has(user, "plan_record"), has(user, "plan_manage")
        self._signers: dict = {}

    def signers(self, line) -> list[str]:
        """Names of `workflow.stage_people`, the chart asked once per kind of row."""
        from apps.orders import workflow

        s = line.sheet
        key = (line.stage, s.private, s.sales_manager_id, s.created_by_id)
        if key not in self._signers:
            self._signers[key] = [str(u) for u in workflow.stage_people(line)]
        return self._signers[key]

    def releases(self, sheet) -> bool:
        """Says «ارسال شود»: the sheet's مدیر فروش (the CEO if it has none)."""
        if self.user.is_superuser or sheet.sales_manager_id == self.user.pk:
            return True
        return not sheet.sales_manager_id and self.ceo

    def supplies(self, line) -> bool:
        """Answers for the part of the row انبار تهران did not have."""
        return self.support if line.bought else self.makes

    def closes(self, line) -> bool:
        """Ends that part short of, or at, what was asked."""
        return self.support if line.bought else self.manages

    def ships(self, source: str) -> bool:
        """Each warehouse sends its own: تهران is پشتیبانی's, کارخانه the factory's."""
        return self.support if source == "tehran" else self.factory


def sees_everything(user) -> bool:
    return bool(
        user.is_superuser or user.reads_company or is_ceo(user)
        or is_support(user) or user.department in {"production", "support"}
    )
