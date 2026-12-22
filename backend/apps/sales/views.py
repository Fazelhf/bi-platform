from decimal import Decimal, InvalidOperation

from django.db.models import Count, Exists, Max, OuterRef, Q, Sum
from django.utils import timezone
from drf_spectacular.utils import extend_schema, OpenApiParameter
from rest_framework import status as http_status
from rest_framework import viewsets
from rest_framework.permissions import SAFE_METHODS, BasePermission, IsAuthenticated
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.jalali import from_gregorian
from apps.core.models import DimKPI, DimPeriod, FactKPI, KPIScope, PeriodKind
from apps.core.periods import month_of
from apps.sales.models import (
    ApprovalStatus,
    DimBank,
    DimCustomerGroup,
    DimEmployee,
    EmployeeChannel,
    DimProvince,
    DimTeam,
    FactCollection,
    FactSalesByCustomerGroup,
    FactSalesMonthly,
    FactSalesProvince,
    SalesChannel,
)
from apps.core.audit import diff as audit_diff, log as audit_log, snapshot
from apps.core.models import AuditLog
from apps.core.approval import submission_status
from apps.core.notify import notify_decision, notify_submitted
from apps.core.permissions import (
    CHANNEL_DEPARTMENT,
    ApprovalPermission,
    DepartmentEntryPermission,
    IsExecutiveOrAdmin,
    SalesChannelOwnership,
)
def _period_param(raw) -> DimPeriod:
    """
    The period a request is about.

    A blank, stale or malformed id is the caller's mistake — an old bookmark,
    a period someone deleted — so it comes back as a readable 400. It used to
    raise DoesNotExist and reach the user as «خطای سرور».
    """
    try:
        return DimPeriod.objects.get(pk=raw)
    except (DimPeriod.DoesNotExist, ValueError, TypeError):
        raise ValidationError({"period": "دوره انتخاب نشده یا معتبر نیست."})


def _amount(value, label: str) -> Decimal:
    """
    A figure typed into a sheet, as a Decimal — or a 400 naming the cell.

    Stored raw, «۱۲۳abc» reached the model field, which raised Django's own
    ValidationError: not a DRF one, so the user got «خطای سرور» and lost the
    whole sheet instead of being told which cell to fix.
    """
    try:
        return Decimal(str(value if value not in (None, "") else 0))
    except (InvalidOperation, ValueError, TypeError):
        raise ValidationError({"detail": f"مقدار «{label}» عدد معتبری نیست."})


def _valid_channel(channel: str) -> str:
    """A channel from the fixed list, or a 400 — never figures filed under a typo."""
    if channel not in SalesChannel.values:
        raise ValidationError({"channel": "کانال فروش نامعتبر است."})
    return channel


from apps.sales.permissions import (
    CanApprove,
    CanEnterData,
    CanManageCustomerGroups,
)
from rest_framework.exceptions import PermissionDenied, ValidationError
from apps.sales.serializers import (
    BankSerializer,
    CollectionSerializer,
    CustomerGroupSerializer,
    EmployeeSerializer,
    KPIDefinitionSerializer,
    KPIResultSerializer,
    PeriodSerializer,
    ProvinceSerializer,
    RosterMemberSerializer,
    SalesMonthlySerializer,
    SalesProvinceSerializer,
    TeamSerializer,
)
from apps.sales.services import approval_sheets
from apps.sales.services.kpi import compute_period_kpis


def assert_channel_visible(user, channel: str) -> None:
    """
    A sales channel is only visible to the department that owns it.

    Reads were wide open: any signed-in user could pull فروش بانکی or B2B
    figures by changing `?channel=` or typing the dashboard URL, even though
    the sidebar only ever offered them their own. The menu was the whole
    boundary, which is no boundary at all.

    The CEO, the finance manager and superusers see every channel — that is
    the point of the overview (see User.reads_company).
    """
    if not (user and user.is_authenticated):
        raise PermissionDenied("وارد نشده‌اید.")
    if not channel_readable(user, channel):
        raise PermissionDenied("این بخش فروش متعلق به شما نیست.")


def channel_readable(user, channel: str) -> bool:
    from apps.accounts.modules import CHANNEL_MODULE, allows, sales_scope

    owner = CHANNEL_DEPARTMENT.get(channel)
    rule = bool(user.reads_company or sales_scope(user) == "all" or (owner and user.department == owner))
    key = CHANNEL_MODULE.get(channel)
    return allows(user, key, rule) if key else rule


def channel_units(period, channel: str) -> list[int]:
    """
    Ids of the periods a channel's figures for `period` are stored on — at
    that channel's own grain (apps.core.periods.units_of), not the raw tree.
    """
    from apps.core.periods import channel_department, unit_ids

    return unit_ids(period, channel_department(channel))


def current_jalali_year() -> int:
    """The Jalali year we are in right now."""
    return from_gregorian(timezone.localdate())[0]


def own_employee(user, write=False):
    """
    The salesperson a کارشناس account *is*, or None for anyone who works the
    whole sheet (a department manager, the CEO, a superuser).

    A rep used to open the same sheet as their manager — every colleague's
    column, every figure — and could type into any of them. A rep's account
    now reaches only its own column. One that is not linked to a person has
    no column at all, which is refused rather than guessed at.

    `sales_scope` («دسترسی‌ها») widens or narrows what is *read*. With
    `write` — the entry sheet, the Excel import, the roster — a کارشناس stays
    on their own column however much they may see.
    """
    from apps.accounts.modules import sales_scope

    if user.is_superuser:
        return None
    scope = sales_scope(user)
    if scope != "own" and not (user.role == "operator" and (write or not scope)):
        return None
    employee = DimEmployee.objects.filter(user=user).first()
    if employee is None:
        raise PermissionDenied(
            "حساب شما به هیچ کارشناس فروشی وصل نیست؛ با مدیر بخش تماس بگیرید."
        )
    return employee


def entry_block(user, period, channel: str, employee=None, also_filled=frozenset()) -> str:
    """
    Why this sheet cannot be filled in right now — or "" when it can.

    Weekly entry exists so the month is recorded as it happens. Nothing
    enforced that: a rep could leave هفته ۱ to ۳ empty and, in the last week,
    type the whole month into هفته ۴ — the month total came out right and
    every weekly figure was fiction. Two rules close that:

    * a period cannot be filled before it has started;
    * the first figures for a week (or day) need every earlier one in the
      same month to hold figures already. Editing a period that already has
      them is always allowed, so fixing last week's typo is never blocked.

    The CEO and superusers are not held to either — they correct history.

    `also_filled` are periods about to be filled in the same write — an Excel
    file that carries days 1 to 5 at once is not «skipping» day 1.
    """
    if user.is_superuser or user.role == "executive":
        return ""
    today = timezone.localdate()
    if period.start_date and period.start_date > today:
        return "این دوره هنوز شروع نشده است؛ ارقام هر دوره از شروع همان دوره وارد می‌شود."
    if period.parent_id is None or not period.start_date:
        return ""

    from apps.core.periods import channel_department, units_of

    def filled(ids):
        qs = FactSalesMonthly.objects.filter(period_id__in=ids, channel=channel)
        if employee is not None:
            qs = qs.filter(employee=employee)
        return set(qs.values_list("period_id", flat=True)) | (set(ids) & set(also_filled))

    if filled([period.id]):
        return ""
    earlier = [
        p for p in units_of(month_of(period), channel_department(channel))
        if p.start_date and p.start_date < period.start_date
    ]
    done = filled([p.id for p in earlier])
    missing = [p for p in earlier if p.id not in done]
    if not missing:
        return ""
    names = "، ".join(
        f"هفته {p.seq}" if p.kind == PeriodKind.WEEK else p.label for p in missing
    )
    return (
        f"اول {names} را ثبت کنید. ارقام هر هفته در همان هفته وارد می‌شود، "
        "نه یک‌جا در هفته‌ی آخر."
    )


#: Departments whose people are never salespeople — the factory, finance, …
NON_SALES_DEPARTMENTS = ("production", "finance", "commercial")


def sales_eligible_ids(channel: str) -> set[int]:
    """
    The people who may appear as a column on this channel's sheet.

    The «افزودن فروشنده» picker used to list every DimEmployee — and that table
    is the whole company since منابع انسانی took it over, so a manager could
    put a machine operator from the factory floor on the sales sheet. Now:

    * a channel the chart has claimed takes only its own people: the roster
      plus anyone seated in a unit that sells for this channel;
    * an unclaimed channel also takes anyone not placed elsewhere — nobody
      seated only in non-sales units, nobody whose login belongs to a
      non-sales department.
    """
    from apps.hr.models import Position
    from apps.hr.services.rosters import unit_channels

    roster = set(
        EmployeeChannel.objects.filter(channel=channel, is_active=True)
        .values_list("employee_id", flat=True)
    )
    channels = unit_channels()
    seats = list(
        Position.objects.filter(holder__isnull=False, holder__is_active=True)
        .values_list("unit_id", "holder_id")
    )
    in_channel = {h for u, h in seats if channels.get(u) == channel}
    if _chart_owns(channel):
        return roster | in_channel
    seated = {h for _, h in seats}
    seated_in_sales = {h for u, h in seats if channels.get(u)}
    others = set(
        DimEmployee.objects.filter(is_active=True, is_placeholder=False)
        .exclude(id__in=seated - seated_in_sales)
        .exclude(user__department__in=NON_SALES_DEPARTMENTS)
        .values_list("id", flat=True)
    )
    return roster | in_channel | others


# -------------------- Dimensions (read-mostly) --------------------
class PeriodViewSet(viewsets.ModelViewSet):
    """
    Months by default — the dropdowns everywhere expect months, so weeks must
    not leak into them. Pass ?kind=week to list the children instead.

    Also scoped to the CURRENT Jalali year by default. Every dashboard and
    entry sheet reads this one endpoint, so last year's months were appearing
    in nine different dropdowns and burying the months anyone actually works
    in. Scoped to the current year rather than pinned to 1405, otherwise the
    dashboards would keep showing 1405 and hide the new year the moment
    Nowruz passes — the exact opposite of what the scoping is for.

    `?year=1404` reads a specific year and `?year=all` reads every year, so
    nothing is unreachable; the CEO's «دوره‌ها» panel uses its own year-grain
    action and is unaffected.
    """

    # Kept so the router can still derive a basename; the real filtering
    # happens in get_queryset().
    queryset = DimPeriod.objects.all()
    serializer_class = PeriodSerializer

    def get_queryset(self):
        params = self.request.query_params
        qs = DimPeriod.objects.all()

        # Detail routes (and writes) must reach ANY period — any kind, any
        # year. Both filters below are listing conveniences, not permissions:
        # leaving the kind filter in place made /periods/<week>/unsplit/ and
        # every day-level action return 404, because the default kind is month.
        if self.detail:
            return qs

        # `has_data` for every row in this one query, rather than per row in
        # the serializer. Below a month means its weeks and their days — the
        # same tree apps.core.periods.month_nodes walks.
        approved = FactSalesMonthly.objects.filter(status=ApprovalStatus.APPROVED)
        qs = qs.annotate(
            _has_kpi=Exists(FactKPI.objects.filter(period=OuterRef("pk"))),
            _has_sales_self=Exists(approved.filter(period=OuterRef("pk"))),
            _has_sales_below=Exists(approved.filter(
                Q(period__parent=OuterRef("pk")) | Q(period__parent__parent=OuterRef("pk"))
            )),
        )

        kind = params.get("kind", "month")
        if kind != "all":
            qs = qs.filter(kind=kind)

        year = (params.get("year") or "").strip()
        if year == "all":
            return qs
        if year.isdigit():
            return qs.filter(jalali_year=int(year))
        return qs.filter(jalali_year=current_jalali_year())

    @staticmethod
    def _department(request) -> str:
        """The section a request is about: ?department=, else ?channel='s."""
        from apps.core.periods import channel_department

        dept = (request.query_params.get("department") or "").strip()
        if dept:
            return dept
        channel = (request.query_params.get("channel") or "").strip()
        return channel_department(channel) if channel else ""

    @action(detail=True, methods=["get"])
    def weeks(self, request, pk=None):
        """
        The month's weeks plus how far through it we are — this is what draws
        the progress dots and the «داده تا …» / «ماه کامل نشده» badge.

        At the grain of the section asked for (?channel= or ?department=):
        a monthly section sees one «week», the month itself.
        """
        from apps.core.periods import calendar, grain_of, progress, reconciliation

        month = self.get_object()
        dept = self._department(request)
        data = progress(month, dept)
        data["period"] = self.get_serializer(month).data
        data["grain"] = grain_of(month, dept) if dept else None
        # The calendar lets the UI show which days each week covers, and the
        # reconciliation proves جمع هفته‌ها == ماه instead of just claiming it.
        data["calendar"] = calendar(month)
        data["reconciliation"] = reconciliation(month, dept)
        return Response(data)

    @action(detail=False, methods=["get"], url_path="grains",
            permission_classes=[IsExecutiveOrAdmin])
    def grains(self, request):
        """
        «دوره‌ها» — every month of a year, and for each section the grain it
        records at and whether that can still change. The CEO's panel.
        """
        from apps.core.models import GRAIN_DEPARTMENTS, GRAINS, GrainDefault
        from apps.core.periods import department_has_facts, grain_of

        year = (request.query_params.get("year") or "").strip()
        months = DimPeriod.objects.filter(kind="month")
        months = months.filter(jalali_year=int(year) if year.isdigit() else current_jalali_year())

        out = []
        for m in months.order_by("jalali_month"):
            sections = []
            for dept, label in GRAIN_DEPARTMENTS:
                locked = department_has_facts(m, dept)
                sections.append({
                    "department": dept,
                    "label": label,
                    "grain": grain_of(m, dept),
                    "locked": locked,
                })
            out.append({
                "id": m.id, "label": m.label,
                "jalali_year": m.jalali_year, "jalali_month": m.jalali_month,
                "days": m.days, "sections": sections,
            })
        return Response({
            "months": out,
            "departments": [{"key": k, "label": v} for k, v in GRAIN_DEPARTMENTS],
            "grains": [{"key": k, "label": v} for k, v in GRAINS],
            "defaults": {
                dept: GrainDefault.for_department(dept) for dept, _ in GRAIN_DEPARTMENTS
            },
        })

    @action(detail=True, methods=["post"], permission_classes=[IsExecutiveOrAdmin])
    def grain(self, request, pk=None):
        """
        Set one section's grain for one month — CEO only. Refused once that
        section has figures in the month; other sections are never affected.
        """
        from apps.core.periods import set_grain

        month = self.get_object()
        dept = (request.data.get("department") or "").strip()
        grain = (request.data.get("grain") or "").strip()
        try:
            set_grain(month, dept, grain)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=http_status.HTTP_400_BAD_REQUEST)
        audit_log(request.user, month, AuditLog.Action.UPDATE,
                  {"grain": {"before": None, "after": f"{dept} · {grain}"}})
        return Response({"month": month.id, "department": dept, "grain": grain})

    @action(detail=False, methods=["post"], url_path="grain-defaults",
            permission_classes=[IsExecutiveOrAdmin])
    def grain_defaults(self, request):
        """
        The grain each section's *new* months start at. Months already set
        keep theirs; to change those, set them one by one (or with
        «از این ماه به بعد» in the panel).
        """
        from apps.core.models import GRAIN_DEPARTMENTS, GrainDefault
        from apps.core.periods import LEVEL

        dept = (request.data.get("department") or "").strip()
        grain = (request.data.get("grain") or "").strip()
        if dept not in dict(GRAIN_DEPARTMENTS) or grain not in LEVEL:
            raise ValidationError({"detail": "بخش یا دانه‌بندی نامعتبر است."})
        GrainDefault.objects.update_or_create(department=dept, defaults={"grain": grain})
        return Response({"department": dept, "grain": grain})

class TeamManagePermission(BasePermission):
    """Read for anyone signed in; only the CEO, an admin or a sales department
    manager may reshape the teams themselves."""

    message = "شما مجاز به تغییر تیم‌ها نیستید."

    def has_permission(self, request, view):
        u = request.user
        if not (u and u.is_authenticated):
            return False
        if request.method in SAFE_METHODS:
            return True
        return bool(
            u.is_superuser
            or u.role == "executive"
            or u.department in CHANNEL_DEPARTMENT.values()
        )


class TeamViewSet(viewsets.ModelViewSet):
    """
    گروه‌های فروش (ایران غرب، تهران، …) — now editable from «تیم من» rather
    than only through the Django admin.
    """

    queryset = DimTeam.objects.all().order_by("name_fa")
    serializer_class = TeamSerializer
    permission_classes = [TeamManagePermission]

    def perform_create(self, serializer):
        # `code` is a slug nobody wants to invent when adding «ایران غرب».
        import uuid

        code = (serializer.validated_data.get("code") or "").strip()
        serializer.save(code=code or f"team-{uuid.uuid4().hex[:8]}")

    def destroy(self, request, *args, **kwargs):
        """
        Refused while anyone is still in the team. `team` is SET_NULL, so
        deleting it would quietly strip the grouping off every member and the
        team dashboards would lose a column with no warning.
        """
        team = self.get_object()
        members = DimEmployee.objects.filter(team=team)
        if members.exists():
            names = "، ".join(members.values_list("full_name_fa", flat=True)[:5])
            return Response(
                {"detail": f"این تیم {members.count()} عضو دارد و حذف نمی‌شود: {names}"},
                status=http_status.HTTP_400_BAD_REQUEST,
            )
        return super().destroy(request, *args, **kwargs)


class EmployeeViewSet(viewsets.ModelViewSet):
    queryset = DimEmployee.objects.select_related("team").order_by("full_name_fa", "id")
    serializer_class = EmployeeSerializer
    filterset_fields = ["team", "is_active"]


class ProvinceViewSet(viewsets.ModelViewSet):
    queryset = DimProvince.objects.order_by("name_fa", "id")
    serializer_class = ProvinceSerializer


class BankViewSet(viewsets.ModelViewSet):
    queryset = DimBank.objects.order_by("name_fa", "id")
    serializer_class = BankSerializer
    filterset_fields = ["kind"]


# -------------------- Facts (data entry) --------------------
class SalesMonthlyViewSet(viewsets.ModelViewSet):
    """Excel-like grid backs onto this. Supports approval transitions."""

    queryset = FactSalesMonthly.objects.select_related("employee", "period").all()
    serializer_class = SalesMonthlySerializer
    permission_classes = [SalesChannelOwnership]
    filterset_fields = ["period", "employee", "status", "channel"]

    def get_queryset(self):
        # A کارشناس reaches their own rows only — reads and writes alike.
        qs = super().get_queryset()
        own = own_employee(self.request.user, write=self.request.method not in SAFE_METHODS)
        return qs.filter(employee=own) if own is not None else qs

    def _assert_owns_channel(self, channel):
        user = self.request.user
        if user.is_superuser:
            return
        if user.department != CHANNEL_DEPARTMENT.get(channel):
            raise PermissionDenied("این ردیف متعلق به کانال فروش دیگری است.")

    def perform_create(self, serializer):
        self._assert_owns_channel(serializer.validated_data.get("channel", "team"))
        own = own_employee(self.request.user, write=True)
        if own is not None and serializer.validated_data.get("employee") != own:
            raise PermissionDenied("فقط ارقام خودتان را می‌توانید ثبت کنید.")
        instance = serializer.save()
        audit_log(self.request.user, instance, AuditLog.Action.CREATE)

    def perform_update(self, serializer):
        own = own_employee(self.request.user, write=True)
        if own is not None and serializer.validated_data.get("employee", own) != own:
            raise PermissionDenied("فقط ارقام خودتان را می‌توانید ثبت کنید.")
        before = snapshot(serializer.instance)
        # Any edit to an approved row sends it back to draft.
        instance = serializer.save(status=ApprovalStatus.DRAFT)
        audit_log(self.request.user, instance, AuditLog.Action.UPDATE,
                  audit_diff(before, snapshot(instance)))

    def _detail(self, fact) -> str:
        return f"فروش {fact.employee.full_name_fa} · {fact.period.label}"

    @action(detail=True, methods=["post"])
    def submit(self, request, pk=None):
        fact = self.get_object()
        dept = CHANNEL_DEPARTMENT.get(fact.channel, "")
        fact.status = submission_status(request.user, dept, True)
        fact.submitted_by = request.user
        fields = ["status", "submitted_by", "updated_at"]
        if fact.status == ApprovalStatus.APPROVED:
            fact.approved_by = request.user
            fields.append("approved_by")
        fact.save(update_fields=fields)
        audit_log(request.user, fact, AuditLog.Action.SUBMIT)
        if fact.status == ApprovalStatus.APPROVED:
            compute_period_kpis(fact.period)
        else:
            notify_submitted(request.user, fact, dept, self._detail(fact))
        return Response(self.get_serializer(fact).data)

    @action(detail=True, methods=["post"], permission_classes=[ApprovalPermission])
    def approve(self, request, pk=None):
        fact = self.get_object()
        fact.status = ApprovalStatus.APPROVED
        fact.approved_by = request.user
        fact.save(update_fields=["status", "approved_by", "updated_at"])
        audit_log(request.user, fact, AuditLog.Action.APPROVE)
        notify_decision(request.user, fact, "approved", self._detail(fact))
        # Recompute KPIs for the affected period.
        compute_period_kpis(fact.period)
        return Response(self.get_serializer(fact).data)

    @action(detail=True, methods=["post"], permission_classes=[ApprovalPermission])
    def reject(self, request, pk=None):
        fact = self.get_object()
        fact.status = ApprovalStatus.REJECTED
        fact.save(update_fields=["status", "updated_at"])
        audit_log(request.user, fact, AuditLog.Action.REJECT)
        notify_decision(request.user, fact, "rejected", self._detail(fact))
        return Response(self.get_serializer(fact).data)

    @action(detail=True, methods=["post"], permission_classes=[ApprovalPermission],
            url_path="request-revision")
    def request_revision(self, request, pk=None):
        """ارسال برای اصلاح — back to the submitter with a note."""
        fact = self.get_object()
        fact.status = ApprovalStatus.NEEDS_REVISION
        fact.save(update_fields=["status", "updated_at"])
        audit_log(request.user, fact, AuditLog.Action.REVISION,
                  {"note": {"before": None, "after": request.data.get("note", "")}})
        notify_decision(request.user, fact, "revision", self._detail(fact))
        return Response(self.get_serializer(fact).data)


class SalesProvinceViewSet(viewsets.ModelViewSet):
    queryset = FactSalesProvince.objects.select_related("province", "period").order_by(
        "-period__start_date", "province__name_fa", "id"
    )
    serializer_class = SalesProvinceSerializer
    permission_classes = [DepartmentEntryPermission]
    entry_department = "sales_org"
    filterset_fields = ["period", "province"]

    def perform_update(self, serializer):
        # Same rule as a salesperson row: once edited, the figure is no longer
        # the one that was approved, so it goes back to draft.
        serializer.save(status=ApprovalStatus.DRAFT)


class CollectionViewSet(viewsets.ModelViewSet):
    queryset = FactCollection.objects.select_related("bank", "period").order_by(
        "-period__start_date", "bank__name_fa", "id"
    )
    serializer_class = CollectionSerializer
    permission_classes = [DepartmentEntryPermission]
    entry_department = "sales_org"
    filterset_fields = ["period", "bank"]


# -------------------- KPI catalog + results --------------------
class KPIDefinitionViewSet(viewsets.ModelViewSet):
    """Everyone reads the catalog; only executives edit display metadata."""

    queryset = DimKPI.objects.all()
    serializer_class = KPIDefinitionSerializer
    filterset_fields = ["domain"]
    http_method_names = ["get", "patch", "head", "options"]

    def get_permissions(self):
        from apps.core.permissions import IsExecutiveOrAdmin
        from rest_framework.permissions import IsAuthenticated

        if self.request.method in ("PATCH",):
            return [IsExecutiveOrAdmin()]
        return [IsAuthenticated()]


class KPIResultViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = FactKPI.objects.select_related("kpi", "period").all()
    serializer_class = KPIResultSerializer
    filterset_fields = ["period", "scope", "kpi__code", "channel", "kpi__domain"]

    @extend_schema(
        parameters=[OpenApiParameter("period", int, description="Period id to recompute")],
    )
    @action(detail=False, methods=["post"], permission_classes=[CanApprove])
    def recompute(self, request):
        period_id = request.data.get("period") or request.query_params.get("period")
        period = _period_param(period_id)
        n = compute_period_kpis(period)
        return Response({"period": period.label, "rows_written": n})


# -------------------- Executive dashboard summary --------------------
class DashboardSummaryView(APIView):
    """One call that returns everything the executive sales dashboard needs."""

    @extend_schema(
        parameters=[
            OpenApiParameter("period", int, required=True),
            OpenApiParameter(
                "channel", str,
                description="team | organizational (default: team)",
            ),
        ],
        responses=dict,
    )
    def get(self, request):
        from apps.sales.models import SalesChannel

        period = _period_param(request.query_params.get("period"))
        channel = request.query_params.get("channel", SalesChannel.TEAM)
        assert_channel_visible(request.user, channel)

        company_kpis = FactKPI.objects.filter(
            period=period, scope=KPIScope.COMPANY, kpi__domain="sales", channel=channel
        ).select_related("kpi")

        team_revenue = (
            FactKPI.objects.filter(
                period=period, scope=KPIScope.TEAM, kpi__code="revenue", channel=channel
            )
            .select_related("kpi")
            .values("scope_label", "actual")
            .order_by("-actual")
        )

        # Province + collections belong to the organizational channel's detail,
        # but province sales are merged, so we scope province to the channel's
        # own facts.
        province = [
            {"province__name_fa": r["name"], "sales": r["sales"], "target": r["target"]}
            for r in _province_rows(period, channel, month_plans(period, channel)[1])
        ]

        collections = (
            FactCollection.objects.filter(
                period_id__in=channel_units(period, SalesChannel.ORGANIZATIONAL)
            )
            .select_related("bank")
            .values("bank__name_fa")
            .annotate(amount=Sum("amount_rial"))
            .order_by("-amount")
        )

        leaderboard = (
            FactKPI.objects.filter(
                period=period, scope=KPIScope.EMPLOYEE,
                kpi__code="target_achievement", channel=channel,
            )
            .values("scope_label", "actual")
            .order_by("-actual")
        )

        return Response(
            {
                "period": PeriodSerializer(period).data,
                "channel": channel,
                "kpis": KPIResultSerializer(company_kpis, many=True).data,
                "team_revenue": list(team_revenue),
                "province_sales": list(province),
                "collections": list(collections),
                "leaderboard": list(leaderboard),
            }
        )


# --------------------------------------------------------------------------
# Combined SALES INPUT — the Excel single-sheet table (salespeople as columns)
# --------------------------------------------------------------------------
# Targets are set by the CEO in the «تارگت» section, never by the department
# manager filling in the month's actuals. They still appear as a row on the
# sheet (managers need to see what they are aiming at) but read-only, and the
# server strips them from a non-executive's payload — see TARGET_FIELDS.
TARGET_FIELDS = {"target_rial"}


def _nonzero(value) -> bool:
    """True when a submitted cell holds a real number other than zero."""
    try:
        return Decimal(str(value or 0)) != 0
    except (InvalidOperation, ValueError):
        return False

# Row labels, in the exact order of the source workbook.
_BASE_ROWS = [
    ("revenue_rial", "فروش ریالی"),
    ("invoice_count", "تعداد فاکتور فروش"),
    ("active_customers", "تعداد مشتری فعال"),
    ("new_customers", "تعداد مشتری جدید"),
    ("profit_rial", "سود فروش"),
    ("cost_rial", "هزینه فروش"),
    ("target_rial", "تارگت فروش"),
    ("calls", "تعداد تماس"),
]

# فروش همکار — the field team quotes before it invoices, so proforma issued
# vs cancelled is its leading indicator.
TEAM_METRIC_ROWS = _BASE_ROWS + [
    ("proforma_issued_rial", "مبلغ پیش‌فاکتورهای صادره"),
    ("proforma_cancelled_rial", "مبلغ پیش‌فاکتورهای کنسل‌شده"),
]

# فروش بانکی — its original rows, then what the bank desk asked to track
# every day: inquiries and quotes registered, quotes cancelled, and cash
# collected. «فروش روز طبق فاکتورهای ثبت‌شده», «تعداد فروش» and «مشتری جدید»
# are rows it already had (revenue, invoices, new customers). The target is
# read-only here, so it goes last, out of the way of the rows being typed.
ORG_METRIC_ROWS = [r for r in _BASE_ROWS if r[0] != "target_rial"] + [
    ("inquiries_rial", "مبلغ استعلام‌های ثبت‌شده"),
    ("proforma_issued_rial", "مبلغ پیش‌فاکتورهای صادره"),
    ("proforma_cancelled_rial", "مبلغ پیش‌فاکتورهای کنسل‌شده"),
    ("collected_rial", "وصول نقدی"),
    ("target_rial", "تارگت فروش"),
]

# B2B (فروش شرکت‌به‌شرکت / عمده) is a different business: paper is sold by
# tonnage to companies on credit terms, so the sheet tracks volume, collection
# and tender wins instead of call activity. Its provinces are tracked
# separately too (FactSalesProvince is channel-scoped).
B2B_METRIC_ROWS = [
    ("revenue_rial", "فروش ریالی"),
    ("quantity_ton", "مقدار فروش (تن)"),
    ("invoice_count", "تعداد قرارداد / فاکتور"),
    ("active_customers", "تعداد شرکت فعال"),
    ("new_customers", "تعداد شرکت جدید"),
    ("profit_rial", "سود فروش"),
    ("cost_rial", "هزینه فروش"),
    ("target_rial", "تارگت فروش"),
    ("collected_rial", "مبلغ وصول‌شده"),
    ("receivables_rial", "مانده مطالبات"),
    ("won_invoices_rial", "مبلغ فاکتورهای برنده‌شده"),
]

# Kept for backwards compatibility with anything importing the old name.
SALES_METRIC_ROWS = list(_BASE_ROWS)
SALES_METRIC_FIELDS = [f for f, _ in _BASE_ROWS]


def metric_rows_for(channel: str):
    """The input sheet's rows for a channel — each one has its own set."""
    from apps.sales.models import SalesChannel

    if channel == SalesChannel.B2B:
        return B2B_METRIC_ROWS
    if channel == SalesChannel.TEAM:
        return TEAM_METRIC_ROWS
    return ORG_METRIC_ROWS


def metric_fields_for(channel: str) -> list[str]:
    return [f for f, _ in metric_rows_for(channel)]


# What each row holds, so the sheet, the Excel import and the server agree on
# what may be typed: counts are whole numbers, tonnage takes decimals, money is
# whole rials. Only profit may go below zero — a loss is a real figure, a
# negative invoice count is a typo (and used to reach the database as a 500).
COUNT_FIELDS = {"invoice_count", "active_customers", "new_customers", "calls"}
DECIMAL_FIELDS = {"quantity_ton"}
SIGNED_FIELDS = {"profit_rial"}


def metric_kind(field: str) -> str:
    """int | decimal | money — the kind of number a sheet row holds."""
    if field in COUNT_FIELDS:
        return "int"
    if field in DECIMAL_FIELDS:
        return "decimal"
    return "money"


def metric_label(channel: str, field: str) -> str:
    return dict(metric_rows_for(channel)).get(field, field)


def _figure(value, field: str, label: str) -> Decimal:
    """
    One cell of the sheet, checked against its row's kind — or a 400 that
    names the cell. Persian digits and thousands separators are accepted.
    """
    from apps.core.excel_import import fold

    raw = fold(value if value not in (None, "") else 0).replace(",", "").replace("٬", "")
    number = _amount(raw, label)
    if not number.is_finite():
        raise ValidationError({"detail": f"مقدار «{label}» عدد معتبری نیست."})
    if number < 0 and field not in SIGNED_FIELDS:
        raise ValidationError({"detail": f"مقدار «{label}» نمی‌تواند منفی باشد."})
    kind = metric_kind(field)
    if kind == "int" and number != number.to_integral_value():
        raise ValidationError({"detail": f"مقدار «{label}» باید عدد صحیح باشد."})
    if kind == "money" and number != number.to_integral_value():
        raise ValidationError({"detail": f"مقدار «{label}» باید به ریال و بدون اعشار باشد."})
    return number


def _breakdown(period, facts, fields, stock_fields, channel: str = "") -> list[dict]:
    """
    One entry per child of a split period — the weeks of a month, or the days
    of a week — holding that child's sheet totals alone, so the page can put
    «هفته ۱ … ۴» beside «ماه» and show the month is exactly their sum.

    Flow measures add up. Stock measures («مشتری فعال», «مانده مطالبات») take
    each salesperson's latest value inside the child, the same rule the
    approval sheets use; their weeks are not expected to add up to the month,
    and the page says so rather than showing a false mismatch.
    """
    from apps.core.periods import channel_department, children_for, units_of

    dept = channel_department(channel)
    children = children_for(period, dept)
    owner = {leaf.id: child.id for child in children for leaf in units_of(child, dept)}
    per_child: dict[int, dict[int, dict]] = {child.id: {} for child in children}

    for fact in facts:  # oldest leaf first
        child_id = owner.get(fact.period_id)
        if child_id is None:
            continue
        person = per_child[child_id].setdefault(fact.employee_id, {})
        for m in fields:
            value = Decimal(getattr(fact, m) or 0)
            person[m] = value if m in stock_fields else person.get(m, Decimal(0)) + value

    out = []
    for child in children:
        people = list(per_child[child.id].values())
        out.append({
            "period_id": child.id,
            "seq": child.seq,
            "label": f"هفته {child.seq}" if child.kind == "week" else child.label,
            "totals": {
                m: str(sum((p.get(m, Decimal(0)) for p in people), Decimal(0)))
                for m in fields
            },
        })
    return out


class SalesInputView(APIView):
    """
    Mirrors the sales workbook's single input sheet: one column per
    salesperson (کارشناس), the 8 metric rows, plus the provincial block.
    Managers may add/rename/remove salespeople by hand (not tied to a fixed
    DB list). GET returns the table; POST syncs it (upsert + prune).
    """

    permission_classes = [SalesChannelOwnership]

    def _channel(self, request):
        return _valid_channel(
            request.query_params.get("channel") or request.data.get("channel") or "team"
        )

    def _assert_owner(self, request, channel):
        u = request.user
        if u.is_superuser or u.role == "executive":
            return
        if u.department != CHANNEL_DEPARTMENT.get(channel):
            raise PermissionDenied("این کانال فروش متعلق به بخش شما نیست.")

    @extend_schema(parameters=[OpenApiParameter("period", int, required=True),
                              OpenApiParameter("channel", str)], responses=dict)
    def get(self, request):
        period = _period_param(request.query_params.get("period"))
        channel = self._channel(request)
        # Only POST used to be checked, so another department's sheet — names,
        # figures and all — could simply be read.
        self._assert_owner(request, channel)
        # A کارشناس gets their own column and nothing else: this is the form
        # they fill in, whatever they may read on the dashboards.
        own = own_employee(request.user, write=True)
        # A month cut into weeks (or a week cut into days) holds no figures
        # of its own, so reading it used to return an empty sheet. It now
        # returns the roll-up of its leaves, read-only — the manager sees the
        # month as the sum of the weeks without adding four sheets by hand.
        from apps.sales.services.approval_sheets import STOCK_FIELDS

        from apps.core.periods import channel_department, is_unit

        # At this channel's own grain: a weekly channel's month rolls up its
        # weeks, whatever other sections have made of the calendar below.
        is_rollup = not is_unit(period, channel_department(channel))
        leaf_ids = channel_units(period, channel)
        facts = FactSalesMonthly.objects.filter(
            period_id__in=leaf_ids, channel=channel,
            **({"employee": own} if own else {}),
        ).select_related("employee", "period").order_by(
            # Oldest leaf first, so a stock measure ends on its latest value.
            "period__start_date", "period_id", "employee__id",
        )

        from apps.sales.models import SalesTarget

        # Targets are the CEO's monthly plan and live in their own table now;
        # the sheet shows them read-only for context.
        # month_of, not `parent`: a day's parent is its week, so `parent`
        # would look targets up against a week and find none.
        month = month_of(period)
        plans = {
            t.employee_id: t.target_rial
            for t in SalesTarget.objects.filter(
                period=month, channel=channel, province__isnull=True
            )
        }
        prov_plans = {
            t.province_id: t.target_rial
            for t in SalesTarget.objects.filter(
                period=month, channel=channel, employee__isnull=True
            )
        }

        fields = [m for m in metric_fields_for(channel) if m not in TARGET_FIELDS]

        people: dict[int, dict] = {}
        for f in facts:
            person = people.setdefault(f.employee_id, {
                "employee_id": f.employee_id,
                "name": f.employee.full_name_fa,
                "status": f.status,
                "values": {},
            })
            for m in fields:
                value = Decimal(getattr(f, m) or 0)
                person["values"][m] = (
                    value if m in STOCK_FIELDS
                    else person["values"].get(m, Decimal(0)) + value
                )
            # Weeks in different states: the roll-up has no single status.
            if person["status"] != f.status:
                person["status"] = "mixed"
        columns = [{
            "employee_id": p["employee_id"],
            "name": p["name"],
            "status": p["status"],
            **{m: str(p["values"].get(m, Decimal(0))) for m in fields},
            "target_rial": str(plans.get(p["employee_id"], 0)),
        } for p in people.values()]

        # Then everyone on the roster who has no row yet, as blank columns.
        #
        # The sheet used to be built from the facts alone, so a new period
        # opened empty and the manager retyped the same names every time —
        # and anyone who sold nothing simply disappeared instead of showing a
        # zero, which is a different statement entirely.
        entered = {c["employee_id"] for c in columns}
        roster = (
            EmployeeChannel.objects.filter(channel=channel, is_active=True)
            .select_related("employee")
            .order_by("employee__full_name_fa")
        )
        blanks = [own] if own else [member.employee for member in roster]
        for employee in blanks:
            if employee.id in entered:
                continue
            columns.append({
                "employee_id": employee.id,
                "name": employee.full_name_fa,
                "status": ApprovalStatus.DRAFT,
                **{m: "0" for m in fields},
                "target_rial": str(plans.get(employee.id, 0)),
            })

        # Every province is listed from the start — managers fill in the ones
        # they sold to instead of hunting for them in an "add" dropdown. Rows
        # that have no fact yet come back as zeros.
        saved: dict[int, Decimal] = {}
        for p in FactSalesProvince.objects.filter(period_id__in=leaf_ids, channel=channel):
            saved[p.province_id] = saved.get(p.province_id, Decimal(0)) + (p.sales_rial or 0)
        provinces = []
        # The provincial and segment blocks are the whole channel's, so they
        # stay with the manager; a rep's sheet is their own column only.
        for prov in ([] if own else DimProvince.objects.all().order_by("id")):
            provinces.append({
                "province_id": prov.id,
                "name": prov.name_fa,
                "sales_rial": str(saved.get(prov.id, 0)),
                "target_rial": str(prov_plans.get(prov.id, 0)),
            })

        all_provinces = [{"id": p.id, "name": p.name_fa}
                         for p in DimProvince.objects.all()]

        # Customer segments, same treatment as provinces: every active group
        # is listed so the manager fills the ones that sold, and untouched
        # rows come back as zeros rather than as gaps. B2B only — the other
        # channels do not report a segment split.
        customer_groups = []
        if channel == SalesChannel.B2B and not own:
            stored: dict[int, dict] = {}
            for g in FactSalesByCustomerGroup.objects.filter(
                period_id__in=leaf_ids, channel=channel
            ):
                acc = stored.setdefault(g.customer_group_id, {
                    "sales_rial": Decimal(0), "profit_rial": Decimal(0), "invoice_count": 0,
                })
                acc["sales_rial"] += g.sales_rial or 0
                acc["profit_rial"] += g.profit_rial or 0
                acc["invoice_count"] += g.invoice_count or 0
            for group in DimCustomerGroup.objects.filter(is_active=True):
                row = stored.get(group.id)
                customer_groups.append({
                    "group_id": group.id,
                    "name": group.name_fa,
                    "sales_rial": str(row["sales_rial"]) if row else "0",
                    "profit_rial": str(row["profit_rial"]) if row else "0",
                    "invoice_count": row["invoice_count"] if row else 0,
                })

        return Response({
            "period": PeriodSerializer(period).data,
            "channel": channel,
            # Each row says what it holds, so the page draws one kind of input
            # per kind of number instead of guessing from the field name.
            "metric_rows": [
                {"field": f, "label": l, "kind": metric_kind(f), "signed": f in SIGNED_FIELDS}
                for f, l in metric_rows_for(channel)
            ],
            # Targets belong to the CEO; the sheet shows them read-only.
            "readonly_fields": sorted(TARGET_FIELDS),
            "can_edit_targets": bool(
                request.user.is_superuser or request.user.role == "executive"
            ),
            "columns": columns,
            "provinces": provinces,
            "all_provinces": all_provinces,
            "customer_groups": customer_groups,
            # A split period is shown as the read-only roll-up of its leaves,
            # with the per-week totals that prove the month is their sum.
            "is_rollup": is_rollup,
            "stock_fields": sorted(STOCK_FIELDS),
            "breakdown": _breakdown(period, facts, fields, STOCK_FIELDS, channel) if is_rollup else [],
            # A rep's sheet: one column, no adding or removing people.
            "own_only": own is not None,
            # Why the sheet is closed for entry right now (future week, or an
            # earlier week still empty) — the page shows it and locks inputs.
            "entry_block": "" if is_rollup else entry_block(request.user, period, channel, own),
        })

    def post(self, request):
        import uuid
        period = _period_param(request.data.get("period"))
        channel = self._channel(request)
        self._assert_owner(request, channel)

        # Hard stop: figures go only on the periods this channel records at.
        # If a weekly channel's month held its own numbers *and* its weeks
        # held theirs, the two would drift apart and every total would be
        # ambiguous — the week-by-week rule is what keeps جمع هفته‌ها == ماه
        # true by construction rather than by hope.
        from apps.core.periods import channel_department, grain_of, is_unit

        dept = channel_department(channel)
        if not is_unit(period, dept):
            unit = {"month": "ماه", "week": "هفته", "day": "روز"}[grain_of(period, dept)]
            raise ValidationError(
                f"اطلاعات این بخش برای هر {unit} جداگانه وارد می‌شود؛ "
                f"یک {unit} را انتخاب کنید."
            )
        own = own_employee(request.user, write=True)
        block = entry_block(request.user, period, channel, own)
        if block:
            raise ValidationError({"detail": block})
        submit = bool(request.data.get("submit"))
        user = request.user
        # A کارشناس's submission waits for their manager; the manager's own
        # is final as sent (apps.core.approval).
        status = submission_status(user, CHANNEL_DEPARTMENT.get(channel, ""), submit)
        approved = status == ApprovalStatus.APPROVED
        # Provinces and segments are part of the same sheet and carry its
        # status. They used to carry none, which put them on the dashboards
        # the moment they were saved — before anyone had approved them.
        sheet_state = {
            "status": status,
            **({"submitted_by": user} if submit else {}),
            **({"approved_by": user} if approved else {}),
        }

        # Targets live in SalesTarget at month grain and are set only in the
        # «تارگت» section — never through this sheet, whoever is posting.
        editable = [f for f in metric_fields_for(channel) if f not in TARGET_FIELDS]

        if own is not None:
            return self._post_own(request, period, channel, own, editable, submit, status)

        # Once منابع انسانی owns this channel, the sheet only takes people who
        # already exist. A typed name used to create a new person on the spot,
        # which is exactly how «شیما نظام آبادی» and «شیما نظام ابادی» became
        # two people — and names are renamed in HR, not in a column header.
        chart_owned = _chart_owns(channel)
        eligible = None  # built on first need: most saves add nobody new
        already = set(
            FactSalesMonthly.objects.filter(period=period, channel=channel)
            .values_list("employee_id", flat=True)
        )
        kept_employee_ids = set()
        for row in request.data.get("columns", []):
            name = (row.get("name") or "").strip()
            if not name:
                continue
            emp_id = row.get("employee_id")
            if emp_id:
                employee = DimEmployee.objects.filter(pk=emp_id).first()
                if employee and employee.full_name_fa != name and not chart_owned:
                    employee.full_name_fa = name
                    employee.save(update_fields=["full_name_fa"])
            else:
                employee = DimEmployee.objects.filter(full_name_fa=name).first()
            if employee is None:
                if chart_owned:
                    raise ValidationError(
                        f"«{name}» در منابع انسانی ثبت نشده است؛ اول او را در چارت سازمانی اضافه کنید."
                    )
                employee = DimEmployee.objects.create(
                    full_name_fa=name, code=f"emp-{uuid.uuid4().hex[:8]}"
                )
            elif employee.id not in already:
                # Someone new to this sheet must be a salesperson: the picker
                # once offered the whole company, factory floor included.
                if eligible is None:
                    eligible = sales_eligible_ids(channel)
                if employee.id not in eligible:
                    raise ValidationError({"detail": f"«{name}» کارشناس فروش این بخش نیست."})
            values = {
                m: _figure(row.get(m), m, f"{name} · {metric_label(channel, m)}") for m in editable
            }
            values.update(sheet_state)
            obj, _ = FactSalesMonthly.objects.update_or_create(
                period=period, employee=employee, channel=channel, defaults=values
            )
            kept_employee_ids.add(employee.id)

        # Prune salespeople the manager removed from the table.
        FactSalesMonthly.objects.filter(period=period, channel=channel).exclude(
            employee_id__in=kept_employee_ids
        ).delete()

        # Removing a column has to take the person off the channel roster too.
        # Deleting only the fact row looked like it worked and then undid
        # itself: the roster is what re-lists everyone on the next load, so
        # the column came straight back as a blank one.
        #
        # Explicit ids rather than "anyone missing from the payload", because
        # a half-loaded sheet posting a short column list would otherwise
        # empty the roster.
        removed = request.data.get("remove_employee_ids") or []
        if removed:
            # With the chart in charge the column is only this period's
            # figures; the person stays on the team until HR moves them.
            if not chart_owned:
                EmployeeChannel.objects.filter(
                    channel=channel, employee_id__in=removed
                ).delete()
            FactSalesMonthly.objects.filter(
                period=period, channel=channel, employee_id__in=removed
            ).delete()

        # Provinces. Every province is sent back, so skip untouched empty rows
        # to avoid creating 31 zero facts per channel per month. The province
        # target is the CEO's too.
        known_provinces = set(DimProvince.objects.values_list("id", flat=True))
        for p in request.data.get("provinces", []):
            pid = p.get("province_id")
            if not pid:
                continue
            if pid not in known_provinces:
                raise ValidationError({"detail": "استان انتخاب‌شده وجود ندارد."})
            sales = _figure(p.get("sales_rial"), "sales_rial", "فروش استان")
            existing = FactSalesProvince.objects.filter(
                period=period, province_id=pid, channel=channel
            ).first()
            if existing is None and not _nonzero(sales):
                continue  # nothing entered for this province — don't store it
            FactSalesProvince.objects.update_or_create(
                period=period, province_id=pid, channel=channel,
                defaults={"sales_rial": sales, **sheet_state},
            )

        # Customer segments — same rule as provinces: an all-zero row that was
        # never stored stays unstored, so an untouched sheet does not litter
        # the table with empty facts.
        for g in request.data.get("customer_groups", []):
            gid = g.get("group_id")
            if not gid:
                continue
            values = {
                "sales_rial": _figure(g.get("sales_rial"), "sales_rial", "فروش گروه مشتری"),
                "profit_rial": _figure(g.get("profit_rial"), "profit_rial", "سود گروه مشتری"),
                "invoice_count": _figure(g.get("invoice_count"), "invoice_count", "تعداد فاکتور گروه مشتری"),
            }
            existing = FactSalesByCustomerGroup.objects.filter(
                period=period, customer_group_id=gid, channel=channel
            ).first()
            if existing is None and not any(_nonzero(v) for v in values.values()):
                continue
            FactSalesByCustomerGroup.objects.update_or_create(
                period=period, customer_group_id=gid, channel=channel,
                defaults={**values, **sheet_state},
            )

        audit_log(user, period, AuditLog.Action.UPDATE,
                  {"sales_input": {"before": None, "after": f"{channel} · {len(kept_employee_ids)} کارشناس"}})

        if approved:
            # The manager's own submission is final: onto the dashboards now.
            compute_period_kpis(period)
        elif submit:
            # A sheet with only a provincial block is still a submission.
            first = (
                FactSalesMonthly.objects.filter(period=period, channel=channel).first()
                or FactSalesProvince.objects.filter(period=period, channel=channel).first()
            )
            if first:
                notify_submitted(user, first, CHANNEL_DEPARTMENT.get(channel, ""),
                                 f"فروش {SalesChannel(channel).label} · {period.label}")

        return Response({
            "ok": True, "submitted": submit, "status": status,
            "salespeople": len(kept_employee_ids),
        })

    def _post_own(self, request, period, channel, own, editable, submit, status):
        """
        A کارشناس saving their own column. Only that row is written: nobody
        else's figures, no pruning, no roster changes, and not the channel's
        provincial or segment blocks, which are the manager's.
        """
        row = next(
            (r for r in request.data.get("columns", []) if r.get("employee_id") == own.id),
            None,
        )
        if row is None:
            raise ValidationError({"detail": "ستون شما در این برگه پیدا نشد."})
        values = {m: _figure(row.get(m), m, metric_label(channel, m)) for m in editable}
        values["status"] = status
        if submit:
            values["submitted_by"] = request.user
        fact, _ = FactSalesMonthly.objects.update_or_create(
            period=period, employee=own, channel=channel, defaults=values
        )
        audit_log(request.user, period, AuditLog.Action.UPDATE,
                  {"sales_input": {"before": None, "after": f"{channel} · {own.full_name_fa}"}})
        if submit:
            # A کارشناس is never their own approver: this goes to the manager.
            notify_submitted(request.user, fact, CHANNEL_DEPARTMENT.get(channel, ""),
                             f"فروش {SalesChannel(channel).label} · {own.full_name_fa} · {period.label}")
        return Response({"ok": True, "submitted": submit, "status": status, "salespeople": 1})


class SalesApprovalSheetsView(APIView):
    """
    کارتابل — the sales half, one item per submitted sheet (channel × period).

    See `apps.sales.services.approval_sheets` for why the unit is the sheet.
    Managers see their own channel's sheets and their status; the list is
    scoped on the server rather than filtered in the page, so a manager's
    browser is never sent another department's figures to hide.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        status = request.query_params.get("status") or ApprovalStatus.SUBMITTED
        if status not in ApprovalStatus.values:
            raise ValidationError({"status": "وضعیت نامعتبر است."})
        return Response({"sheets": approval_sheets.list_sheets(request.user, status)})


class SalesApprovalDecideView(APIView):
    """Approve, reject or return one whole sheet. The channel's manager decides."""

    permission_classes = [ApprovalPermission]

    def post(self, request):
        return Response(approval_sheets.decide_sheet(
            request.user,
            period_id=request.data.get("period"),
            channel=(request.data.get("channel") or "").strip(),
            action=(request.data.get("action") or "").strip(),
            note=request.data.get("note") or "",
        ))


# --------------------------------------------------------------------------
# TARGETS — the CEO's own section (بخش تارگت)
# --------------------------------------------------------------------------
class SalesTargetView(APIView):
    """
    Set the month's targets for one sales channel: a figure per salesperson
    and a figure per province. Department managers see these on their entry
    sheet but cannot change them — only the CEO/admin can write here.
    """

    permission_classes = [IsExecutiveOrAdmin]

    @extend_schema(parameters=[OpenApiParameter("period", int, required=True),
                              OpenApiParameter("channel", str)], responses=dict)
    def get(self, request):
        from apps.sales.models import SalesTarget

        period = _period_param(request.query_params.get("period"))
        month = month_of(period)  # plans are always held on the month
        channel = request.query_params.get("channel", "team")
        leaves = channel_units(month, channel)

        plans = {
            (t.employee_id, t.province_id): t.target_rial
            for t in SalesTarget.objects.filter(period=month, channel=channel)
        }

        # Actuals come from the leaves so the CEO sees month-to-date beside
        # the plan, whatever grain the month is recorded at.
        actual_by_emp: dict[int, Decimal] = {}
        names: dict[int, str] = {}
        for f in FactSalesMonthly.objects.filter(
            period_id__in=leaves, channel=channel
        ).select_related("employee"):
            actual_by_emp[f.employee_id] = (
                actual_by_emp.get(f.employee_id, Decimal(0)) + f.revenue_rial
            )
            names[f.employee_id] = f.employee.full_name_fa

        # Every salesperson, not only the ones already on the entry sheet.
        # Building this list from the month's facts meant the CEO could not
        # set a plan until the sales manager had added that person — plans are
        # made before the month starts, so the list has to come from the
        # employee dimension, exactly as the province list does.
        #
        # Union rather than a plain filter: someone deactivated mid-year who
        # still has figures or a plan for this month must not vanish from it.
        #
        # Only this channel's salespeople — its roster, the same people who
        # have a column on the entry sheet. DimEmployee is the whole company
        # since منابع انسانی took it over, and the looser «may be added to the
        # sheet» rule still let everyone without a seat through on a channel
        # the chart has not claimed.
        roster = set(
            EmployeeChannel.objects.filter(channel=channel, is_active=True)
            .values_list("employee_id", flat=True)
        )
        employees = list(
            DimEmployee.objects.filter(is_active=True, id__in=roster)
            .exclude(full_name_fa__in=["", "0"])
            .select_related("team")
        )
        seen = {e.id for e in employees}
        # Anyone else only for a real reason: figures this month, or a plan
        # that is not zero. The page used to save a 0 for every name it
        # listed, so a zero plan says nothing about who sells.
        planned = {e for (e, prov), t in plans.items() if e and prov is None and t}
        extra_ids = (set(actual_by_emp) | planned) - seen
        employees += list(
            DimEmployee.objects.filter(id__in=extra_ids).select_related("team")
        )
        employees.sort(key=lambda e: e.id)

        people = [{
            "employee_id": e.id,
            "name": e.full_name_fa,
            "team": e.team.name_fa if e.team else "",
            "is_active": e.is_active,
            "target_rial": str(plans.get((e.id, None), 0)),
            "revenue_rial": str(actual_by_emp.get(e.id, 0)),
        } for e in employees]

        actual_by_prov: dict[int, Decimal] = {}
        for p in FactSalesProvince.objects.filter(
            period_id__in=leaves, channel=channel
        ):
            actual_by_prov[p.province_id] = (
                actual_by_prov.get(p.province_id, Decimal(0)) + p.sales_rial
            )

        provinces = [{
            "province_id": prov.id,
            "name": prov.name_fa,
            "target_rial": str(plans.get((None, prov.id), 0)),
            "sales_rial": str(actual_by_prov.get(prov.id, 0)),
        } for prov in DimProvince.objects.all().order_by("id")]

        return Response({
            "period": PeriodSerializer(month).data,
            "channel": channel,
            "people": people,
            "provinces": provinces,
        })

    def post(self, request):
        from apps.sales.models import SalesTarget

        period = _period_param(request.data.get("period"))
        month = month_of(period)
        channel = _valid_channel(request.data.get("channel", "team"))
        known_people = set(DimEmployee.objects.values_list("id", flat=True))
        known_provinces = set(DimProvince.objects.values_list("id", flat=True))
        eligible = None  # built on first need

        for row in request.data.get("people", []):
            emp_id = row.get("employee_id")
            if not emp_id:
                continue
            # A target for someone who does not exist is saved against nobody
            # and counted by nothing; refuse it instead of storing a ghost.
            if emp_id not in known_people:
                raise ValidationError({"detail": "کارشناس انتخاب‌شده وجود ندارد."})
            # A new plan only for this channel's salespeople; one already
            # stored (or someone with figures this month) stays editable even
            # if they have since moved out of the channel.
            target = _amount(row.get("target_rial"), "تارگت")
            stored = SalesTarget.objects.filter(
                period=month, channel=channel, employee_id=emp_id, province=None
            ).exists()
            if not stored and not _nonzero(target):
                continue  # no plan set and none stored — nothing to do
            has_history = stored or FactSalesMonthly.objects.filter(
                period_id__in=channel_units(month, channel), channel=channel, employee_id=emp_id
            ).exists()
            if not has_history:
                if eligible is None:
                    eligible = set(
                        EmployeeChannel.objects.filter(channel=channel, is_active=True)
                        .values_list("employee_id", flat=True)
                    )
                if emp_id not in eligible:
                    raise ValidationError({"detail": "این شخص کارشناس فروش این بخش نیست."})
            SalesTarget.objects.update_or_create(
                period=month, channel=channel, employee_id=emp_id, province=None,
                defaults={"target_rial": target},
            )

        for row in request.data.get("provinces", []):
            pid = row.get("province_id")
            if not pid:
                continue
            if pid not in known_provinces:
                raise ValidationError({"detail": "استان انتخاب‌شده وجود ندارد."})
            target = _amount(row.get("target_rial"), "تارگت استان")
            exists = SalesTarget.objects.filter(
                period=month, channel=channel, province_id=pid
            ).exists()
            if not exists and not _nonzero(target):
                continue  # no plan set and none stored — nothing to do
            SalesTarget.objects.update_or_create(
                period=month, channel=channel, province_id=pid, employee=None,
                defaults={"target_rial": target},
            )

        audit_log(request.user, month, AuditLog.Action.UPDATE,
                  {"targets": {"before": None, "after": f"{channel} · {month.label}"}})
        # Target changes move تحقق تارگت everywhere under this month — every
        # level of the tree, not just the weeks, now that days exist.
        compute_period_kpis(month)
        for wk in month.children.all():
            compute_period_kpis(wk, cascade=False)
            for day in wk.children.all():
                compute_period_kpis(day, cascade=False)
        return Response({"ok": True})


# --------------------------------------------------------------------------
# DETAILED SALES DASHBOARD — mirrors the workbook's two chart sheets:
#   داشبورد فروشنده (11 charts, per salesperson + provinces)
#   داشبورد تیم     (9 charts, per team across the 5 teams)
# --------------------------------------------------------------------------
def _ratio(num, den):
    return float(num) / float(den) if den else None


def _rolled_up_facts(period, channel):
    """
    One approved row per salesperson for a period, whatever grain it was entered at.

    Figures live only on leaf periods. A month entered week by week holds
    nothing of its own, so filtering on `period=month` returned an empty
    dashboard for exactly the months kept most carefully. The weeks are summed
    here instead — stock measures (a balance, not a flow) take the latest
    week's value, the same rule the entry sheet's roll-up uses.
    """
    from types import SimpleNamespace

    from apps.sales.services.approval_sheets import STOCK_FIELDS

    numeric = [
        f.name for f in FactSalesMonthly._meta.concrete_fields
        if f.get_internal_type() in {
            "DecimalField", "IntegerField", "PositiveIntegerField",
            "PositiveSmallIntegerField", "BigIntegerField", "SmallIntegerField",
        }
    ]
    rows: dict[int, SimpleNamespace] = {}
    facts = (
        FactSalesMonthly.objects.filter(
            period_id__in=channel_units(period, channel), channel=channel,
            status=ApprovalStatus.APPROVED,
        )
        .select_related("employee", "employee__team")
        .order_by("period__start_date", "period_id", "employee__id")
    )
    for f in facts:
        row = rows.get(f.employee_id)
        if row is None:
            row = rows[f.employee_id] = SimpleNamespace(
                employee=f.employee, **{n: 0 for n in numeric}
            )
        for n in numeric:
            value = getattr(f, n) or 0
            setattr(row, n, value if n in STOCK_FIELDS else getattr(row, n) + value)
    return sorted(rows.values(), key=lambda r: r.employee.id)


def _province_rows(
    period, channel: str, plans: dict[int, Decimal], include_all: bool = False,
) -> list[dict]:
    """
    Approved sales per province beside the month's provincial plan — and the
    provinces that have a plan but no sales yet, which are the ones to chase.
    With `include_all`, every province: a province that sold nothing is a
    finding the chart has to show, not leave out.
    """
    rows: dict[int, dict] = {}
    for p in (
        FactSalesProvince.objects.filter(
            period_id__in=channel_units(period, channel), channel=channel,
            status=ApprovalStatus.APPROVED,
        ).values("province_id", "province__name_fa").annotate(sales=Sum("sales_rial"))
    ):
        rows[p["province_id"]] = {"name": p["province__name_fa"],
                                  "sales": float(p["sales"] or 0), "target": 0.0}
    planned = [pid for pid, t in plans.items() if t]
    others = DimProvince.objects.all() if include_all else DimProvince.objects.filter(id__in=planned)
    for prov in others:
        rows.setdefault(prov.id, {"name": prov.name_fa, "sales": 0.0, "target": 0.0})
    for pid, row in rows.items():
        row["target"] = float(plans.get(pid, 0))
    # Biggest sellers first; among the ones that sold nothing, the biggest plans.
    return sorted(rows.values(), key=lambda r: (-r["sales"], -r["target"], r["name"]))


def month_plans(period, channel: str) -> tuple[dict[int, Decimal], dict[int, Decimal]]:
    """
    The month's تارگت for a channel: ({employee_id: plan}, {province_id: plan}).

    Plans live in SalesTarget, set on «تعیین تارگت», at month grain — a week
    or a day reads its month's. The fact rows still carry a `target_rial`
    column from before the plans moved, but nothing writes it any more; every
    chart that read it showed «تحقق تارگت» as nothing at all.
    """
    from apps.sales.models import SalesTarget

    people: dict[int, Decimal] = {}
    provinces: dict[int, Decimal] = {}
    for t in SalesTarget.objects.filter(period=month_of(period), channel=channel):
        if t.employee_id and t.province_id is None:
            people[t.employee_id] = people.get(t.employee_id, Decimal(0)) + t.target_rial
        elif t.province_id and t.employee_id is None:
            provinces[t.province_id] = provinces.get(t.province_id, Decimal(0)) + t.target_rial
    return people, provinces


#: The daily figures a channel's dashboard leads with: (key, field) pairs.
#: فروش بانکی asked for exactly these seven, as entered each day.
DAILY_MEASURES = (
    ("revenue", "revenue_rial"),
    ("invoices", "invoice_count"),
    ("new_customers", "new_customers"),
    ("inquiries", "inquiries_rial"),
    ("proforma_issued", "proforma_issued_rial"),
    ("proforma_cancelled", "proforma_cancelled_rial"),
    ("collected", "collected_rial"),
)


def _daily_block(period, channel: str, own=None) -> dict:
    """
    The period's headline totals and, for each period it is entered in (the
    days of a daily month, the weeks of a weekly one), the same figures — so
    the dashboard can show the month day by day, exactly as it was typed.
    Approved figures only, like every other chart on the page.
    """
    from apps.core.periods import channel_department, units_of

    units = units_of(period, channel_department(channel))
    facts = FactSalesMonthly.objects.filter(
        period__in=units, channel=channel, status=ApprovalStatus.APPROVED,
    )
    if own is not None:
        facts = facts.filter(employee=own)
    sums = {
        row["period_id"]: row
        for row in facts.values("period_id").annotate(
            **{key: Sum(field) for key, field in DAILY_MEASURES}
        )
    }

    def clean(row) -> dict:
        return {key: float((row or {}).get(key) or 0) for key, _ in DAILY_MEASURES}

    series = []
    for unit in units:
        if unit.kind == PeriodKind.DAY:
            label = str(from_gregorian(unit.start_date)[2]) if unit.start_date else unit.label
        elif unit.kind == PeriodKind.WEEK:
            label = f"هفته {unit.seq}"
        else:
            label = unit.label
        series.append({"period_id": unit.id, "label": label, **clean(sums.get(unit.id))})
    totals = {key: sum(day[key] for day in series) for key, _ in DAILY_MEASURES}
    return {
        "totals": totals,
        # One point per entry period; a monthly channel has a single point,
        # which is no series at all, so the page hides the chart then.
        "daily": series if len(series) > 1 else [],
    }


class SalesArpaCheckView(APIView):
    """
    One salesperson in one period, as آرپا has them: their customers and, day
    by day, what was entered on the sheet against the invoices issued.
    See apps.sales.services.arpa_check.
    """

    @extend_schema(parameters=[OpenApiParameter("employee", int, required=True),
                              OpenApiParameter("period", int, required=True),
                              OpenApiParameter("channel", str)], responses=dict)
    def get(self, request):
        from apps.accounts.modules import has
        from apps.sales.services.arpa_check import check

        # Under test: only for the accounts it has been opened for
        # («تنظیمات سایت › دسترسی‌ها»), not for everyone who reads the channel.
        if not has(request.user, "arpa_check"):
            raise PermissionDenied("تطبیق با آرپا برای حساب شما فعال نشده است.")
        period = _period_param(request.query_params.get("period"))
        channel = _valid_channel(request.query_params.get("channel") or "team")
        assert_channel_visible(request.user, channel)
        employee = self._employee(request.query_params.get("employee"), channel)
        # A کارشناس sees their own invoices and no one else's.
        own = own_employee(request.user)
        if own is not None and own.id != employee.id:
            raise PermissionDenied("فقط فروش خودتان را می‌توانید ببینید.")
        return Response(check(employee, period, channel))

    @staticmethod
    def _employee(raw, channel: str) -> DimEmployee:
        """
        By id, or by the name a chart bar carries (the board groups by the
        person's label). A name two people share is refused, not guessed —
        unless only one of them is on this channel's sheet.
        """
        bad = ValidationError({"employee": "کارشناس انتخاب نشده یا معتبر نیست."})
        raw = str(raw or "").strip()
        if not raw:
            raise bad
        if raw.isdigit():
            found = DimEmployee.objects.filter(pk=int(raw)).first()
            if found:
                return found
        named = list(DimEmployee.objects.filter(full_name_fa=raw))
        if len(named) > 1:
            on_channel = [
                e for e in named
                if FactSalesMonthly.objects.filter(employee=e, channel=channel).exists()
            ]
            if len(on_channel) == 1:
                return on_channel[0]
            raise ValidationError({"employee": f"بیش از یک کارشناس با نام «{raw}» هست."})
        if not named:
            raise bad
        return named[0]


class SalesDashboardDetailView(APIView):
    """Per-salesperson and per-team series for the sales chart dashboards."""

    @extend_schema(parameters=[OpenApiParameter("period", int, required=True),
                              OpenApiParameter("channel", str)], responses=dict)
    def get(self, request):
        period = _period_param(request.query_params.get("period"))
        channel = request.query_params.get("channel", "team")
        assert_channel_visible(request.user, channel)

        # ---- Salesperson block (channel-scoped) — Sheet3 rows 18-30 ----
        facts = _rolled_up_facts(period, channel)
        plans, province_plans = month_plans(period, channel)

        # Someone with a plan and no approved sales yet is 0% of target, not
        # absent from the chart — that is the bar a manager is looking for.
        from types import SimpleNamespace

        seen = {f.employee.id for f in facts}
        missing = [e for e, t in plans.items() if t and e not in seen]
        if missing:
            template = {
                f.name: 0 for f in FactSalesMonthly._meta.concrete_fields
                if f.get_internal_type() in {
                    "DecimalField", "IntegerField", "PositiveIntegerField",
                    "PositiveSmallIntegerField", "BigIntegerField", "SmallIntegerField",
                }
            }
            for emp in DimEmployee.objects.filter(id__in=missing).select_related("team"):
                facts.append(SimpleNamespace(employee=emp, **template))
        # The plan, not the fact rows' stale column.
        for f in facts:
            f.target_rial = plans.get(f.employee.id, Decimal(0))
        facts.sort(key=lambda f: f.employee.id)

        # A کارشناس sees their own figures, not their colleagues'.
        own = own_employee(request.user)
        if own is not None:
            facts = [f for f in facts if f.employee.id == own.id]
        channel_revenue = sum(float(f.revenue_rial) for f in facts)

        salespeople = []
        for f in facts:
            rev = float(f.revenue_rial)
            salespeople.append({
                "name": f.employee.full_name_fa,
                "revenue": rev,
                "invoices": f.invoice_count,
                "active_customers": f.active_customers,
                "new_customers": f.new_customers,
                "profit": float(f.profit_rial),
                "cost": float(f.cost_rial),
                "target": float(f.target_rial),
                "calls": f.calls,
                # Quote funnel — team and banking (0 for B2B)
                "inquiries": float(f.inquiries_rial),
                "proforma_issued": float(f.proforma_issued_rial),
                "proforma_cancelled": float(f.proforma_cancelled_rial),
                # B2B-only measures (0 elsewhere)
                "quantity_ton": float(f.quantity_ton),
                "collected": float(f.collected_rial),
                "receivables": float(f.receivables_rial),
                # derived (Sheet3 rows 28-30)
                "volume_share": _ratio(rev, channel_revenue) and _ratio(rev, channel_revenue) * 100,
                # درصد سود فروش — profit per rial sold; «سود فروش» alone rewards
                # whoever simply sold the most.
                "profit_margin": _ratio(f.profit_rial, rev) and _ratio(f.profit_rial, rev) * 100,
                "target_achievement": _ratio(rev, f.target_rial) and _ratio(rev, f.target_rial) * 100,
                "call_conversion": _ratio(f.invoice_count, f.calls) and _ratio(f.invoice_count, f.calls) * 100,
                # derived B2B
                "collection_rate": _ratio(f.collected_rial, rev) and _ratio(f.collected_rial, rev) * 100,
                "price_per_ton": _ratio(rev, f.quantity_ton),
            })

        # ---- Team block — Sheet3 rows 47-59 ----
        # Scoped to THIS channel so the team charts match the channel the user is
        # viewing (previously this aggregated across all channels, so the B2B and
        # banking dashboards showed company-wide team totals that did not match
        # their own recorded figures).
        all_facts = facts

        agg: dict[int, dict] = {}
        for f in all_facts:
            t = f.employee.team
            if t is None:
                continue
            a = agg.setdefault(t.id, {
                "name": t.name_fa, "revenue": 0.0, "invoices": 0, "active_customers": 0,
                "new_customers": 0, "profit": 0.0, "cost": 0.0, "target": 0.0, "calls": 0,
            })
            a["revenue"] += float(f.revenue_rial)
            a["invoices"] += f.invoice_count
            a["active_customers"] += f.active_customers
            a["new_customers"] += f.new_customers
            a["profit"] += float(f.profit_rial)
            a["cost"] += float(f.cost_rial)
            a["target"] += float(f.target_rial)
            a["calls"] += f.calls

        total_target = sum(a["target"] for a in agg.values())
        teams = []
        for t in DimTeam.objects.all().order_by("id"):
            a = agg.get(t.id)
            if a is None:
                a = {"name": t.name_fa, "revenue": 0.0, "invoices": 0, "active_customers": 0,
                     "new_customers": 0, "profit": 0.0, "cost": 0.0, "target": 0.0, "calls": 0}
            r = _ratio(a["calls"], a["invoices"])            # نسبت تماس موفق
            tp = _ratio(a["revenue"], a["target"])            # درصد تحقق تارگت
            share = _ratio(a["revenue"], total_target)        # سهم تیم از فروش به تارگت
            c2s = _ratio(a["cost"], a["revenue"])             # هزینه به فروش
            margin = _ratio(a["profit"], a["revenue"])        # درصد سود فروش
            teams.append({
                **a,
                "success_call_ratio": r,
                "target_achievement": tp and tp * 100,
                "share_of_total_target": share and share * 100,
                "cost_to_sales": c2s and c2s * 100,
                "profit_margin": margin and margin * 100,
            })

        # ---- Provinces (channel-scoped) ----
        provinces = [] if own is not None else _province_rows(
            period, channel, province_plans, include_all=True,
        )

        # What has been entered for this period but is not on the charts yet.
        # The dashboard reads approved figures only, so a saved draft or a
        # sheet awaiting approval used to make the two pages simply disagree,
        # with nothing saying why.
        waiting = FactSalesMonthly.objects.filter(
            period_id__in=channel_units(period, channel), channel=channel,
        ).exclude(status=ApprovalStatus.APPROVED)
        if own is not None:
            waiting = waiting.filter(employee=own)
        by_status = {
            row["status"]: row
            for row in waiting.values("status").annotate(n=Count("id"), revenue=Sum("revenue_rial"))
        }
        pending = {
            "rows": sum(r["n"] for r in by_status.values()),
            "revenue": float(sum((r["revenue"] or 0) for r in by_status.values())),
            "draft": sum(r["n"] for s, r in by_status.items()
                         if s in (ApprovalStatus.DRAFT, ApprovalStatus.NEEDS_REVISION, ApprovalStatus.REJECTED)),
            "submitted": by_status.get(ApprovalStatus.SUBMITTED, {}).get("n", 0),
        }

        return Response({
            "period": PeriodSerializer(period).data,
            "channel": channel,
            "salespeople": salespeople,
            "teams": teams,
            "provinces": provinces,
            "pending": pending,
            **_daily_block(period, channel, own),
        })


def _chart_owns(channel: str) -> bool:
    """Whether منابع انسانی decides who is on this channel's roster."""
    from apps.hr.models import OrgUnit

    return OrgUnit.objects.filter(sales_channel=channel).exists()


def _refuse_if_chart_owns(channel: str) -> None:
    if _chart_owns(channel):
        raise PermissionDenied(
            "کارشناسان این بخش از «منابع انسانی» خوانده می‌شوند؛ "
            "افزودن، حذف یا تغییر نام را از چارت سازمانی انجام دهید."
        )


class RosterViewSet(viewsets.ModelViewSet):
    """
    «کارشناسان بخش» — each department manager's own roster.

    Until now nothing said which salespeople belong to a channel: the entry
    sheet listed whoever already had figures, so a new month opened blank and
    a rep who sold nothing simply disappeared. This is the list the manager
    maintains, and the entry sheet is built from it.

    Scoped by channel, and a manager only ever sees and edits their own —
    the CEO and superusers see any of them.
    """

    serializer_class = RosterMemberSerializer
    permission_classes = [SalesChannelOwnership]
    queryset = EmployeeChannel.objects.select_related("employee", "employee__team", "employee__user")

    def _channel(self):
        return (
            self.request.query_params.get("channel")
            or self.request.data.get("channel")
            or self._own_channel()
            or "team"
        )

    def _own_channel(self):
        """The channel this user's department owns, if any."""
        dept = getattr(self.request.user, "department", "")
        for channel, d in CHANNEL_DEPARTMENT.items():
            if d == dept:
                return channel
        return None

    def _assert_owner(self, channel):
        u = self.request.user
        if u.is_superuser or u.role == "executive":
            return
        if u.department != CHANNEL_DEPARTMENT.get(channel):
            raise PermissionDenied("این بخش متعلق به شما نیست.")
        # Who is on the team is the manager's call, never a rep's.
        if self.request.method not in SAFE_METHODS and own_employee(u, write=True) is not None:
            raise PermissionDenied("تغییر اعضای تیم فقط با مدیر بخش است.")

    def get_queryset(self):
        qs = super().get_queryset()
        own = own_employee(self.request.user)
        if own is not None:
            qs = qs.filter(employee=own)
        if self.detail:
            return qs
        channel = self._channel()
        self._assert_owner(channel)
        qs = qs.filter(channel=channel)
        if self.request.query_params.get("active") == "1":
            qs = qs.filter(is_active=True)
        return qs

    def list(self, request, *args, **kwargs):
        members = list(self.filter_queryset(self.get_queryset()))
        channel = self._channel()

        # One pass over the facts instead of three queries per member.
        stats = (
            FactSalesMonthly.objects.filter(
                channel=channel, employee_id__in=[m.employee_id for m in members]
            )
            .values("employee_id")
            .annotate(
                periods_filled=Count("id", distinct=True),
                total_revenue=Sum("revenue_rial"),
                last_seen=Max("period__end_date"),
            )
        )
        by_employee = {s["employee_id"]: s for s in stats}

        # Resolve "last month with data" by DATE RANGE, not by matching the
        # end date to a month row. Figures live on leaves, so once a month is
        # entered weekly or daily the latest fact sits on a week or a day and
        # would never line up with any month's end date — the column just came
        # back empty for exactly the people who report most often.
        months = list(
            DimPeriod.objects.filter(kind=PeriodKind.MONTH)
            .exclude(start_date=None).exclude(end_date=None)
            .order_by("start_date")
        )

        def month_label_for(day):
            if not day:
                return ""
            for p in months:
                if p.start_date <= day <= p.end_date:
                    return p.label
            return ""

        for m in members:
            s = by_employee.get(m.employee_id, {})
            m.periods_filled = s.get("periods_filled", 0)
            m.total_revenue = s.get("total_revenue") or 0
            m.last_period = month_label_for(s.get("last_seen"))

        return Response(self.get_serializer(members, many=True).data)

    def create(self, request, *args, **kwargs):
        """
        Who is on a roster is decided in منابع انسانی once the chart claims the
        channel. Until then this still works, so a channel nobody has placed
        on the chart is not left with no way to add anyone.
        """
        import uuid

        channel = self._channel()
        self._assert_owner(channel)
        _refuse_if_chart_owns(channel)

        employee_id = request.data.get("employee")
        name = (request.data.get("name") or "").strip()

        if employee_id:
            employee = DimEmployee.objects.filter(pk=employee_id).first()
            if not employee:
                return Response({"detail": "کارشناس پیدا نشد."},
                                status=http_status.HTTP_400_BAD_REQUEST)
            if employee.id not in sales_eligible_ids(channel):
                return Response({"detail": f"«{employee.full_name_fa}» کارشناس فروش نیست."},
                                status=http_status.HTTP_400_BAD_REQUEST)
        elif name:
            employee = DimEmployee.objects.filter(full_name_fa=name).first()
            if employee and employee.id not in sales_eligible_ids(channel):
                return Response({"detail": f"«{name}» کارشناس فروش نیست."},
                                status=http_status.HTTP_400_BAD_REQUEST)
            if not employee:
                employee = DimEmployee.objects.create(
                    code=f"emp-{uuid.uuid4().hex[:8]}", full_name_fa=name,
                )
        else:
            return Response({"detail": "نام کارشناس را وارد کنید."},
                            status=http_status.HTTP_400_BAD_REQUEST)

        if request.data.get("team"):
            employee.team_id = request.data["team"]
            employee.save(update_fields=["team"])

        member, created = EmployeeChannel.objects.get_or_create(
            employee=employee, channel=channel,
            defaults={"note": request.data.get("note", "")},
        )
        if not created and not member.is_active:
            member.is_active = True
            member.left_at = None
            member.save(update_fields=["is_active", "left_at"])
        return Response(self.get_serializer(member).data,
                        status=http_status.HTTP_201_CREATED if created else http_status.HTTP_200_OK)

    def perform_update(self, serializer):
        self._assert_owner(serializer.instance.channel)
        # The regional team and the note stay the manager's; membership and
        # the person's name belong to منابع انسانی once it owns the channel.
        if {"is_active", "employee_name"} & set(self.request.data):
            _refuse_if_chart_owns(serializer.instance.channel)
        member = serializer.save()
        # The name and team live on the employee, not the membership, but the
        # manager edits them from this one screen.
        emp = member.employee
        changed = []
        name = (self.request.data.get("employee_name") or "").strip()
        if name and name != emp.full_name_fa:
            emp.full_name_fa = name
            changed.append("full_name_fa")
        if "team" in self.request.data:
            emp.team_id = self.request.data["team"] or None
            changed.append("team")
        if changed:
            emp.save(update_fields=changed)

    def destroy(self, request, *args, **kwargs):
        """
        Remove from the roster — but only while the person has no figures in
        this channel. Deleting someone who has sold would strip their history
        out of every past dashboard, so they are deactivated instead: gone
        from the sheet, still in the reports they earned.
        """
        member = self.get_object()
        self._assert_owner(member.channel)
        _refuse_if_chart_owns(member.channel)
        if FactSalesMonthly.objects.filter(
            employee_id=member.employee_id, channel=member.channel
        ).exists():
            member.is_active = False
            member.left_at = member.left_at or timezone.localdate()
            member.save(update_fields=["is_active", "left_at"])
            return Response(
                {"detail": "این کارشناس سابقه فروش دارد؛ به‌جای حذف، غیرفعال شد.",
                 "deactivated": True},
                status=http_status.HTTP_200_OK,
            )
        member.delete()
        return Response(status=http_status.HTTP_204_NO_CONTENT)

    @action(detail=False, methods=["get"], url_path="available")
    def available(self, request):
        """کارشناسانی که در این بخش نیستند — برای افزودن از میان افراد موجود."""
        channel = self._channel()
        self._assert_owner(channel)
        if own_employee(request.user, write=True) is not None:
            raise PermissionDenied("تغییر اعضای تیم فقط با مدیر بخش است.")
        taken = EmployeeChannel.objects.filter(
            channel=channel, is_active=True
        ).values_list("employee_id", flat=True)
        # Salespeople only — never the whole company (see sales_eligible_ids).
        rows = (
            DimEmployee.objects.filter(is_active=True, id__in=sales_eligible_ids(channel))
            .exclude(id__in=taken)
            .exclude(full_name_fa__in=["", "0"])
            .select_related("team")
            .order_by("full_name_fa")
        )
        return Response([
            {"id": e.id, "name": e.full_name_fa,
             "team": e.team_id, "team_name": e.team.name_fa if e.team else "",
             "channels": list(
                 EmployeeChannel.objects.filter(employee=e).values_list("channel", flat=True)
             )}
            for e in rows
        ])


# --------------------------------------------------------------------------
# PERIOD REPORT — a range of months, next to the range before it
# --------------------------------------------------------------------------
class SalesPeriodReportView(APIView):
    """
    Quarter / half-year / custom-span reporting: ?from=<period>&to=<period>.

    Read-only and derived entirely from facts already stored, so it needs no
    approval workflow of its own — it shows whatever the entry sheets hold.
    Access follows the same channel ownership rule as the dashboards: the
    department that owns the channel, plus the CEO and admins.
    """

    permission_classes = [SalesChannelOwnership]

    @extend_schema(
        parameters=[
            OpenApiParameter("from", int, required=True, description="شناسه ماه شروع"),
            OpenApiParameter("to", int, required=True, description="شناسه ماه پایان"),
            OpenApiParameter("channel", str),
        ],
        responses=dict,
    )
    def get(self, request):
        from apps.sales.services.period_report import PeriodRangeError, build

        channel = request.query_params.get("channel", SalesChannel.B2B)
        # Reading another department's numbers is the same disclosure as
        # reading their entry sheet, so the same check applies.
        user = request.user
        if not channel_readable(user, channel):
            raise PermissionDenied("این کانال فروش متعلق به بخش شما نیست.")

        try:
            start = DimPeriod.objects.get(pk=request.query_params.get("from"))
            end = DimPeriod.objects.get(pk=request.query_params.get("to"))
        except (DimPeriod.DoesNotExist, ValueError, TypeError):
            raise ValidationError({"detail": "ماه شروع و پایان را انتخاب کنید."})

        # The range is expressed in months; a week or a day is coerced up to
        # its month so the picker can pass whatever the caller has.
        start, end = month_of(start), month_of(end)

        # A کارشناس gets a report on themselves, never on their colleagues —
        # the department check above let any rep read every row.
        own = own_employee(user)

        try:
            report = build(start, end, channel, employee=own)
        except PeriodRangeError as exc:
            raise ValidationError({"detail": str(exc)})
        if request.query_params.get("export") != "xlsx":
            return Response(report)

        # The same report as a workbook — built from this very dict, so the
        # file and the screen cannot disagree.
        from io import BytesIO
        from urllib.parse import quote

        from django.http import HttpResponse

        from apps.sales.export import period_report_workbook

        wb, label = period_report_workbook(report)
        stream = BytesIO()
        wb.save(stream)
        response = HttpResponse(
            stream.getvalue(),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response["Content-Disposition"] = (
            f"attachment; filename=\"period-report.xlsx\"; filename*=UTF-8''{quote(label + '.xlsx')}"
        )
        return response


class SalesPeriodPresetView(APIView):
    """
    The ready-made spans the workbook lists — quarters and halves of a Jalali
    year — resolved to real period ids so the UI does not have to know the
    calendar.
    """

    permission_classes = [SalesChannelOwnership]

    PRESETS = [
        ("q1", "بهار (فروردین–خرداد)", 1, 3),
        ("q2", "تابستان (تیر–شهریور)", 4, 6),
        ("q3", "پاییز (مهر–آذر)", 7, 9),
        ("q4", "زمستان (دی–اسفند)", 10, 12),
        ("h1", "نیمه اول سال", 1, 6),
        ("h2", "نیمه دوم سال", 7, 12),
        ("year", "کل سال", 1, 12),
    ]

    def get(self, request):
        months = list(
            DimPeriod.objects.filter(kind=PeriodKind.MONTH).order_by(
                "jalali_year", "jalali_month"
            )
        )
        if not months:
            return Response({"years": [], "presets": []})

        years = sorted({m.jalali_year for m in months}, reverse=True)
        try:
            year = int(request.query_params.get("year") or years[0])
        except (TypeError, ValueError):
            year = years[0]

        in_year = {m.jalali_month: m for m in months if m.jalali_year == year}

        # Which months actually hold figures for this channel. Without it the
        # UI opens on the newest quarter, which for most of the year is the
        # future — an empty report that looks like a broken one.
        channel = request.query_params.get("channel", SalesChannel.B2B)
        recorded = set()
        for month in in_year.values():
            leaves = channel_units(month, channel)
            if FactSalesMonthly.objects.filter(
                period_id__in=leaves, channel=channel
            ).exclude(revenue_rial=0).exists():
                recorded.add(month.jalali_month)

        presets = []
        for key, label, first, last in self.PRESETS:
            start, end = in_year.get(first), in_year.get(last)
            if start and end:
                presets.append({
                    "key": key, "label": label,
                    "from": start.id, "to": end.id,
                    "from_label": start.label, "to_label": end.label,
                    "has_data": any(first <= m <= last for m in recorded),
                })
        return Response({
            "year": year,
            "years": years,
            "months": [
                {"id": m.id, "label": m.label, "jalali_month": m.jalali_month,
                 "has_data": m.jalali_month in recorded}
                for m in months if m.jalali_year == year
            ],
            "presets": presets,
        })


# --------------------------------------------------------------------------
# CUSTOMER SEGMENTS — the B2B manager's own reference list
# --------------------------------------------------------------------------
class CustomerGroupViewSet(viewsets.ModelViewSet):
    """
    «گروه‌های مشتری» — maintained by the department manager, not the admin.

    The segments a B2B department sells into are a business fact its manager
    owns and changes as the market does; routing every rename through a system
    administrator would have made the list go stale. Reads are open to any
    signed-in user (the dashboards label figures with these names); writes are
    the B2B manager's, plus the CEO and superusers.

    A group that already has figures recorded against it is deactivated rather
    than deleted, so historical reports keep their labels.
    """

    queryset = DimCustomerGroup.objects.all()
    serializer_class = CustomerGroupSerializer

    def get_permissions(self):
        from rest_framework.permissions import IsAuthenticated

        if self.request.method in SAFE_METHODS:
            return [IsAuthenticated()]
        return [CanManageCustomerGroups()]

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request.query_params.get("all") != "1":
            qs = qs.filter(is_active=True)
        return qs

    def perform_create(self, serializer):
        instance = serializer.save()
        audit_log(self.request.user, instance, AuditLog.Action.CREATE,
                  {"name_fa": {"before": None, "after": instance.name_fa}})

    def perform_update(self, serializer):
        before = snapshot(serializer.instance)
        instance = serializer.save()
        audit_log(self.request.user, instance, AuditLog.Action.UPDATE,
                  audit_diff(before, snapshot(instance)))

    def perform_destroy(self, instance):
        used = FactSalesByCustomerGroup.objects.filter(customer_group=instance).exists()
        if used:
            # Keep the row so past months keep their label; drop it from the
            # entry sheet and every picker instead.
            instance.is_active = False
            instance.save(update_fields=["is_active", "updated_at"])
            audit_log(self.request.user, instance, AuditLog.Action.UPDATE,
                      {"is_active": {"before": "True", "after": "False"}})
            return
        audit_log(self.request.user, instance, AuditLog.Action.DELETE,
                  {"name_fa": {"before": instance.name_fa, "after": None}})
        instance.delete()
