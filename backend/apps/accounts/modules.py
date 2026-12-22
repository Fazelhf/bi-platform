"""
ماژول‌ها — one switch per sidebar entry, per person.

Who sees what used to be written into the code: the role and the department
decided it, and changing it meant a release. Each sidebar entry is now a
module, and the CEO (or an administrator) can open or close any of them for
any account from «تنظیمات سایت › دسترسی‌ها».

A module with no setting for an account behaves exactly as before — the
`default` below is the rule that was always there. Settings come in two
layers, the narrower winning: one for a **role** (an access level within a
department — «کارشناس · فروش همکار», `RoleModuleAccess`), and one for a
single **person** (`ModuleAccess`). Either overrides the rule both ways:

* **closed** — the menu hides it, the page will not open, and the API under
  its `api` prefixes answers 403 (`ModuleAccessMiddleware`) — reading and
  writing alike, whatever the role.
* **open** — the section's own read gate lets the account in
  (`allows(...)` is wired into each gate). Opening is *reading*: entering
  data, approving and every other write keep their own rules, so opening
  «تولید» for a salesperson shows them the production dashboard but does not
  make them a production operator.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from django.core.cache import cache

CACHE_TTL = 300


@dataclass(frozen=True)
class Module:
    key: str
    label: str
    group: str
    default: Callable[[object], bool]
    # API prefixes closed with the module. Only ones that belong to this
    # module alone — a shared prefix would close a neighbour too.
    api: tuple[str, ...] = field(default_factory=tuple)
    api_except: tuple[str, ...] = field(default_factory=tuple)
    # Can it be opened for someone the default leaves out? A few modules are
    # a duty rather than a page (کارتابل is the approvals of *your* section),
    # so they can only be closed.
    grantable: bool = True
    hint: str = ""


# -- the old rules, as they were ---------------------------------------------

def _authed(u) -> bool:
    return bool(u and getattr(u, "is_authenticated", False))


def _exec(u) -> bool:
    return _authed(u) and (u.is_superuser or u.role == "executive")


def _reads(u) -> bool:
    return _authed(u) and u.reads_company


def _channel(dept):
    return lambda u: _authed(u) and (u.reads_company or sales_scope(u) == "all" or u.department == dept)


def _production(u) -> bool:
    # Its dashboard is readable by everyone; the menu offered it to the
    # company readers, to production itself and to پشتیبانی.
    return _authed(u) and (u.reads_company or u.department in {"production", "support"})


def _production_entry(u) -> bool:
    # Recording the factory's day is production's own work. پشتیبانی signs
    # orders and reads the dashboard — it does not enter production figures,
    # not even an account still filed under the production department.
    if not _production(u) or u.department == "support":
        return False
    if u.is_superuser:
        return True
    from apps.orders.roles import is_in, support_users

    return not is_in(u, support_users())


def _orders(u) -> bool:
    # Sales file the orders, the factory makes them, پشتیبانی and the CEO sign.
    if not _authed(u):
        return False
    if u.is_superuser or u.reads_company or u.role == "executive":
        return True
    if u.department in {"sales_team", "sales_org", "sales_b2b", "production", "support"}:
        return True
    from apps.orders.roles import is_support

    return is_support(u)


def _production_plan(u) -> bool:
    # The factory plans and records the jobs; پشتیبانی splits each order
    # between stock and production. Nobody else, until a switch says so.
    if not _authed(u):
        return False
    from apps.orders.roles import is_factory, is_support

    return is_factory(u) or is_support(u) or u.department == "support"


def _plan_work(u) -> bool:
    # واحد تولید without مدیر پشتیبانی, who reads the plan but does not make it.
    if not _authed(u):
        return False
    from apps.orders.roles import is_factory

    return is_factory(u)


def _plan_manage(u) -> bool:
    if not _authed(u):
        return False
    from apps.orders.roles import factory_users, is_in

    return u.is_superuser or is_in(u, factory_users())


def _stock(u) -> bool:
    # Whoever keeps a store, and whoever reads the company.
    return _authed(u) and (u.is_superuser or u.reads_company or u.role == "executive"
                           or _stock_tehran(u) or _stock_factory(u) or u.department == "support")


def _stock_tehran(u) -> bool:
    if not _authed(u):
        return False
    from apps.orders.roles import is_support

    return is_support(u)


def _stock_factory(u) -> bool:
    return _plan_work(u)


def _commercial(u) -> bool:
    return _authed(u) and (u.reads_company or u.is_superuser or u.department == "commercial")


def _finance(u) -> bool:
    return _authed(u) and (u.is_superuser or u.role == "executive" or u.department == "finance")


def _crm(u) -> bool:
    from apps.crm.views import CRM_DEPARTMENTS

    return _authed(u) and (u.is_superuser or u.role == "executive" or u.department in CRM_DEPARTMENTS)


def _insights(u) -> bool:
    return _authed(u) and (u.is_superuser or u.role in {"executive", "admin", "manager"})


def _admin_panel(u) -> bool:
    # The CEO opens the panel like an administrator does.
    return _authed(u) and (u.is_superuser or u.role in {"admin", "executive"} or u.admin_access)


def _teamyar(u) -> bool:
    return _authed(u) and (u.is_superuser or u.role == "executive" or _admin_panel(u))


def _approver(u) -> bool:
    return _authed(u) and u.can_approve


def _roster(u) -> bool:
    return _authed(u) and (
        _exec(u) or (u.role != "operator" and u.department in {"sales_team", "sales_org", "sales_b2b"})
    )


MODULES: list[Module] = [
    Module("overview", "نمای کلی", "گزارش‌ها", _reads),
    Module("insights", "تحلیل هوشمند", "گزارش‌ها", _insights),
    Module("sales_team", "فروش همکار", "فروش ۱", _channel("sales_team")),
    Module("sales_org", "فروش بانکی", "فروش ۱", _channel("sales_org")),
    Module("sales_b2b", "فروش B2B", "فروش ۱", _channel("sales_b2b")),
    Module("targets", "تارگت", "فروش ۱", _exec, grantable=False,
           hint="تعیین تارگت کار مدیرعامل است؛ فقط می‌شود بست."),
    Module("roster", "تیم فروش", "فروش ۱", _roster, grantable=False,
           hint="لیست کارشناسان بخش خود مدیر؛ فقط می‌شود بست."),
    Module("production", "تولید", "تولید", _production, api=("/api/production/",)),
    Module("production_entry", "ورود اطلاعات تولید", "تولید", _production_entry, api=("/api/production/input/",),
           hint="فرم روزانه‌ی تولید. مدیر پشتیبانی به‌طور پیش‌فرض ندارد."),
    Module("orders", "سفارش‌ها", "سفارش‌ها", _orders, api=("/api/orders/",),
           # The plan's own endpoints, and the two the plan page reads too.
           api_except=("/api/orders/plan/", "/api/orders/me/", "/api/orders/options/"),
           hint="فرم سفارش، امضاها و ارسال."),
    Module("production_plan", "برنامه تولید", "تولید", _production_plan, api=("/api/orders/plan/",),
           hint="دیدن و چاپ برنامه. پیش‌فرض: کارخانه و پشتیبانی."),
    # What one may do on that page. Unlike the rest these open *writing*
    # (apps.orders.planning.can); the page itself is the switch above.
    Module("plan_edit", "برنامه تولید: برنامه‌ریزی", "تولید", _plan_work,
           hint="ساخت و ویرایش نوبت‌ها (برنامه‌ریز). پیش‌فرض: واحد تولید."),
    Module("plan_record", "برنامه تولید: ثبت تولید", "تولید", _plan_work,
           hint="شروع و ثبت تولید واقعی (سرپرست و اپراتور). پیش‌فرض: واحد تولید."),
    Module("plan_manage", "برنامه تولید: مدیریت", "تولید", _plan_manage,
           hint="پایان، بازگشایی، لغو، ابطال ثبت، برنامه‌ی بدون سفارش و تنظیمات. پیش‌فرض: مدیر کارخانه."),
    Module("stock", "انبار", "انبار", _stock, api=("/api/stock/",), api_except=("/api/stock/check/",),
           hint="دیدن موجودی و گردش هر دو انبار. پیش‌فرض: پشتیبانی، کارخانه و مدیرعامل."),
    # These two open *writing* (apps.stock.ledger.can).
    Module("stock_tehran", "ثبت در انبار تهران", "انبار", _stock_tehran,
           hint="رسید، شمارش، انتقال و خروج. پیش‌فرض: مدیر پشتیبانی."),
    Module("stock_factory", "ثبت در انبار کارخانه", "انبار", _stock_factory,
           hint="رسید، شمارش، انتقال و خروج. پیش‌فرض: واحد تولید."),
    Module("hr", "منابع انسانی", "منابع انسانی", _exec, api=("/api/hr/",)),
    Module("commercial", "بازرگانی داخلی", "بازرگانی", _commercial,
           api=("/api/commercial/",), api_except=("/api/commercial/foreign/",)),
    Module("foreign", "بازرگانی خارجی", "بازرگانی", _commercial, api=("/api/commercial/foreign/",)),
    Module("finance_cash", "نقدینگی", "مالی", _finance,
           api=("/api/finance/entry/", "/api/finance/approvals/", "/api/finance/report/",
                "/api/finance/balance-trend/", "/api/finance/executive-summary/")),
    Module("finance_budget", "بودجه", "مالی", _finance,
           api=("/api/finance/budget-",)),
    Module("inbox", "کارتابل تایید", "کار روزانه", _approver, grantable=False,
           hint="تأیید فقط برای مدیر همان بخش معنا دارد؛ فقط می‌شود بست."),
    Module("office", "اتوماسیون اداری", "کار روزانه", _authed, api=("/api/office/",)),
    Module("crm", "CRM", "CRM", _crm, api=("/api/crm/",)),
    # Still being built and open to the system administrator only — until
    # the CEO opens one of them for someone here.
    Module("sales2", "فروش ۲", "فروش ۲", _admin_panel, api=("/api/sales2/",),
           api_except=("/api/sales2/commission/", "/api/sales2/finance/")),
    Module("commission", "پورسانت", "فروش ۲", _admin_panel, api=("/api/sales2/commission/",)),
    Module("sales_receipts", "تأیید دریافت‌های فروش", "فروش ۲",
           lambda u: _admin_panel(u) or (_authed(u) and u.department == "finance"),
           api=("/api/sales2/finance/",)),
    # Under test: a salesperson's آرپا customers and the day-by-day check of
    # the sheet against the invoices, in the sales chart's drill-down. Off for
    # everyone but the system administrator until the CEO opens it for someone.
    Module("arpa_check", "تطبیق فروش کارشناس با آرپا", "فروش ۱",
           lambda u: _authed(u) and (u.is_superuser or u.role == "admin"),
           api=("/api/sales/arpa-check/",),
           hint="آزمایشی: با زدن روی میله‌ی هر کارشناس، مشتری‌ها و مغایرت روزانه با آرپا را نشان می‌دهد."),
    Module("teamyar", "استقرار تیمیار", "مدیریت", _teamyar, api=("/api/teamyar/",)),
    Module("admin", "پنل مدیریت", "مدیریت", _admin_panel, api=("/api/admin/",)),
]
BY_KEY = {m.key: m for m in MODULES}

# What each dashboards section is, as a module.
SECTION_MODULE = {
    "overview": "overview", "sales_team": "sales_team", "sales_org": "sales_org",
    "sales_b2b": "sales_b2b", "production": "production", "finance": "finance_cash",
    "commercial": "commercial", "commercial_foreign": "foreign", "crm": "crm",
}
SALES_MODULES = ("sales_team", "sales_org", "sales_b2b")
CHANNEL_MODULE = {"team": "sales_team", "organizational": "sales_org", "b2b": "sales_b2b"}


# -- reading the settings ----------------------------------------------------

ROLES_VERSION_KEY = "modules:roles:version"


def _cache_key(uid) -> str:
    # The role settings' version is part of the key: changing a role's
    # switch reaches every member at once, without knowing who they are.
    return f"modules:v2:{cache.get(ROLES_VERSION_KEY, 0)}:{uid}"


def role_settings(role: str, department: str) -> dict[str, bool]:
    """{module: open?} set for this role in this department."""
    from apps.accounts.models import RoleModuleAccess

    return dict(RoleModuleAccess.objects.filter(role=role, department=department)
                .values_list("module", "allowed"))


def personal(user) -> dict[str, bool]:
    """This one person's own settings, without their role's."""
    from apps.accounts.models import ModuleAccess

    return dict(ModuleAccess.objects.filter(user_id=user.pk).values_list("module", "allowed"))


def overrides(user) -> dict[str, bool]:
    """{module: open?} for every key set for this account — by role or by name,
    the person's own setting winning."""
    if not _authed(user):
        return {}
    got = getattr(user, "_module_overrides", None)
    if got is not None:
        return got
    got = cache.get(_cache_key(user.pk))
    if got is None:
        got = {**role_settings(user.role, user.department or ""), **personal(user)}
        cache.set(_cache_key(user.pk), got, CACHE_TTL)
    user._module_overrides = got
    return got


def forget(user_id) -> None:
    cache.delete(_cache_key(user_id))


def forget_roles() -> None:
    """A role's switch changed: every account's cached settings are stale."""
    try:
        cache.incr(ROLES_VERSION_KEY)
    except ValueError:
        cache.set(ROLES_VERSION_KEY, 1, None)


def role_default(user, key: str) -> bool:
    """What the account gets before its own setting: its role's, else the rule."""
    o = role_settings(user.role, user.department or "").get(key)
    m = BY_KEY.get(key)
    if o is None or m is None or (o and not m.grantable):
        return default(user, key)
    return o


def default(user, key: str) -> bool:
    m = BY_KEY.get(key)
    return bool(m and m.default(user))


def has(user, key: str) -> bool:
    """Is the module open for this account — its setting, else the old rule."""
    if _authed(user) and user.is_superuser:
        return True
    o = overrides(user).get(key)
    if o is not None:
        m = BY_KEY.get(key)
        if o and m and not m.grantable:
            return default(user, key)
        return o
    return default(user, key)


def allows(user, key: str, fallback: bool) -> bool:
    """For a section's own gate: the setting if there is one, else its rule."""
    if not _authed(user):
        return False
    o = overrides(user).get(key)
    if o is None or (o and not BY_KEY[key].grantable):
        return fallback
    return o


def any_allows(user, keys, fallback: bool) -> bool:
    """A gate shared by two modules (مالی): open if either is open."""
    if not _authed(user):
        return False
    o = overrides(user)
    if not any(k in o for k in keys):
        return fallback
    return any(has(user, k) for k in keys)


def effective(user) -> dict[str, bool]:
    from apps.stock.ledger import is_on

    out = {m.key: has(user, m.key) for m in MODULES}
    # While انبار is off, only whoever can turn it on finds it in the menu.
    out["stock"] = out["stock"] and (can_manage(user) or is_on())
    return out


def granted(user) -> list[str]:
    """Keys opened by a setting rather than by the old rule."""
    o = overrides(user)
    out = [k for k, v in o.items() if v and k in BY_KEY and BY_KEY[k].grantable and not default(user, k)]
    # «کل بخش فروش» opens the other channels the same way: the menu and the
    # router know a section outside one's own department only from this list.
    if _authed(user) and not user.reads_company and sales_scope(user) == "all":
        out += [k for k in SALES_MODULES if k not in out and user.department != k and has(user, k)]
    return out


def closed_by_path(user, path: str) -> Module | None:
    """The closed module whose API this path belongs to, if any."""
    o = overrides(user)
    if not o:
        return None
    for key, allowed in o.items():
        m = BY_KEY.get(key)
        if (m and not allowed and any(path.startswith(p) for p in m.api)
                and not any(path.startswith(p) for p in m.api_except)):
            return m
    return None


def can_manage(user) -> bool:
    """Who sets the switches: the CEO and the system's administrators."""
    return _authed(user) and (user.is_superuser or user.role in {"executive", "admin"})


# -- محدوده‌ی هر بخش ----------------------------------------------------------
# How much an account *reads* in فروش ۱, in فروش ۲ and in سفارش‌ها — three
# settings, none of them touching the others. Like the module switches they
# never open a write: entering figures, the team roster and the signatures
# keep their own rules.

SALES_SCOPES = ("own", "channel", "all")
#: The User field (and RoleSalesScope's) each section's scope is kept in.
SCOPE_FIELDS = ("sales_scope", "sales2_scope", "orders_scope")


def scope_choices(field: str, department: str) -> tuple[str, ...]:
    """What may be set. A seller's orders stay inside their channel: nobody in
    one sales channel reads another's, so «همه» is not theirs to be given."""
    if field == "orders_scope" and department in SALES_MODULES:
        return ("own", "channel")
    return SALES_SCOPES


def default_scope(user, field: str = "sales_scope") -> str:
    """
    The built-in scope when neither the role nor the person has a setting.

    Company readers: 'all'. In a sales department: 'own' for a کارشناس,
    'channel' for everyone above. Anyone else — مالی, پشتیبانی, مدیر سامانه —
    has none (""): each section they are let into keeps its own rule.
    """
    if not _authed(user):
        return "own"
    if user.reads_company:
        return "all"
    if user.department not in SALES_MODULES or user.role == "admin":
        return ""
    return "own" if user.role == "operator" else "channel"


def role_scope_settings(role: str, department: str) -> dict[str, str]:
    """{field: scope} set for this role in this department, "" for none."""
    from apps.accounts.models import RoleSalesScope

    row = RoleSalesScope.objects.filter(role=role, department=department).values(*SCOPE_FIELDS).first()
    return row or dict.fromkeys(SCOPE_FIELDS, "")


def role_scope(user, field: str = "sales_scope") -> str:
    """What the account gets before its own setting: its role's, else the rule."""
    if not _authed(user):
        return "own"
    # Kept on the instance: one request asks this for every sales module.
    got = getattr(user, "_role_scopes", None)
    if got is None:
        got = role_scope_settings(user.role, user.department or "")
        user._role_scopes = got
    return got[field] or default_scope(user, field)


def _scope_of(user, field: str) -> str:
    if not _authed(user):
        return "own"
    if user.is_superuser:
        return "all"
    return getattr(user, field) or role_scope(user, field)


def sales_scope(user) -> str:
    """فروش ۱: 'own' | 'channel' | 'all', or "" for no limit set (see `default_scope`)."""
    return _scope_of(user, "sales_scope")


def sales2_scope(user) -> str:
    """فروش ۲, on its own switch."""
    return _scope_of(user, "sales2_scope")


def orders_scope(user) -> str:
    """سفارش‌ها. Whatever is stored, a seller never reads past their channel."""
    got = _scope_of(user, "orders_scope")
    if got == "all" and not user.reads_company and user.department in SALES_MODULES:
        return "channel"
    return got
