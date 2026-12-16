from decimal import Decimal

from django.db.models import F, Sum
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.permissions import SAFE_METHODS, BasePermission
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.models import DimPeriod, FactKPI, KPIScope
from apps.production.models import (
    DimCostCategory,
    DimMachine,
    DimProduct,
    FactMaterialBalance,
    FactPrintColor,
    FactProduction,
    FactProductionCost,
    FactProductionRevenue,
    PRINT_SQM_PER_METRE,
    ProductionBenchmark,
    Shift,
    downtime_pct_of,
    index_output_of,
    waste_pct_of,
    weighted_equivalent_of,
)
from apps.production.serializers import (
    BenchmarkSerializer,
    CostCategorySerializer,
    MachineSerializer,
    MaterialBalanceSerializer,
    PrintColorSerializer,
    ProductSerializer,
    ProductionCostSerializer,
    ProductionRevenueSerializer,
    ProductionSerializer,
)
from apps.core.audit import diff as audit_diff, log as audit_log, snapshot
from apps.core.models import AuditLog
from apps.core.approval import approves, submission_status
from apps.core.notify import notify_decision, notify_submitted
from apps.core.permissions import ApprovalPermission, DepartmentEntryPermission
from apps.production.services.kpi import compute_period_kpis
from apps.sales.models import ApprovalStatus
from apps.sales.permissions import CanApprove, CanEnterData
from apps.sales.serializers import KPIResultSerializer, PeriodSerializer


class DimensionPermission(BasePermission):
    """Everyone signed in reads the lines, products and cost headings; only
    the administrators, the CEO and the factory's head change them — a piece
    rate or a line switched off moves every report."""

    message = "تغییر این فهرست با مدیر سامانه، مدیرعامل و مدیر کارخانه است."

    def has_permission(self, request, view):
        from apps.accounts.modules import can_manage
        from apps.orders.roles import factory_users, is_in

        u = request.user
        if not (u and u.is_authenticated):
            return False
        return request.method in SAFE_METHODS or can_manage(u) or is_in(u, factory_users())


# -------------------- Dimensions --------------------
class MachineViewSet(viewsets.ModelViewSet):
    queryset = DimMachine.objects.all()
    serializer_class = MachineSerializer
    permission_classes = [DimensionPermission]
    filterset_fields = ["kind", "is_active"]


class ProductViewSet(viewsets.ModelViewSet):
    queryset = DimProduct.objects.all()
    serializer_class = ProductSerializer
    permission_classes = [DimensionPermission]


class CostCategoryViewSet(viewsets.ModelViewSet):
    queryset = DimCostCategory.objects.all()
    serializer_class = CostCategorySerializer
    permission_classes = [DimensionPermission]


class BenchmarkViewSet(viewsets.ModelViewSet):
    queryset = ProductionBenchmark.objects.select_related("period").all()
    serializer_class = BenchmarkSerializer
    permission_classes = [CanApprove]
    filterset_fields = ["period"]


# -------------------- Facts --------------------
class ProductionViewSet(viewsets.ModelViewSet):
    """Excel-like production entry grid, with the same approval workflow as sales."""

    queryset = FactProduction.objects.select_related("machine", "period").all()
    serializer_class = ProductionSerializer
    permission_classes = [DepartmentEntryPermission]
    entry_department = "production"
    filterset_fields = ["period", "machine", "status", "shift"]

    def get_queryset(self):
        # The submitted list is the production manager's کارتابل queue. Read
        # access is open to everyone signed in, so without this every other
        # department's manager saw production's pending count on their own
        # کارتابل badge — work they cannot act on.
        qs = super().get_queryset()
        if (
            self.request.query_params.get("status") == ApprovalStatus.SUBMITTED
            and not approves(self.request.user, "production")
        ):
            return qs.none()
        return qs

    def perform_update(self, serializer):
        before = snapshot(serializer.instance)
        instance = serializer.save(status=ApprovalStatus.DRAFT)
        audit_log(self.request.user, instance, AuditLog.Action.UPDATE,
                  audit_diff(before, snapshot(instance)))

    def _detail(self, fact) -> str:
        return f"تولید {fact.machine.name_fa} ({fact.get_shift_display()}) · {fact.period.label}"

    @action(detail=True, methods=["post"])
    def submit(self, request, pk=None):
        fact = self.get_object()
        fact.status = submission_status(request.user, "production", True)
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
            notify_submitted(request.user, fact, "production", self._detail(fact))
        return Response(self.get_serializer(fact).data)

    @action(detail=True, methods=["post"], permission_classes=[ApprovalPermission])
    def approve(self, request, pk=None):
        fact = self.get_object()
        fact.status = ApprovalStatus.APPROVED
        fact.approved_by = request.user
        fact.save(update_fields=["status", "approved_by", "updated_at"])
        audit_log(request.user, fact, AuditLog.Action.APPROVE)
        notify_decision(request.user, fact, "approved", self._detail(fact))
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

    @action(detail=False, methods=["post"], permission_classes=[ApprovalPermission], url_path="decide")
    def decide(self, request):
        """
        کارتابل decides a day at once: {ids, action: approve|reject|request-revision,
        note}. Each row as if decided on its own, but the person who entered
        them gets one message for the day, not one per برش / چاپ.
        """
        from django.db import transaction

        ids = request.data.get("ids") or []
        verb = request.data.get("action")
        note = (request.data.get("note") or "").strip()
        status, audit_action, word = {
            "approve": (ApprovalStatus.APPROVED, AuditLog.Action.APPROVE, "approved"),
            "reject": (ApprovalStatus.REJECTED, AuditLog.Action.REJECT, "rejected"),
            "request-revision": (ApprovalStatus.NEEDS_REVISION, AuditLog.Action.REVISION, "revision"),
        }.get(verb, (None, None, None))
        if status is None or not ids:
            return Response({"detail": "ردیف یا اقدام مشخص نیست."}, status=400)
        facts = list(FactProduction.objects.select_related("machine", "period", "submitted_by")
                     .filter(pk__in=ids, status=ApprovalStatus.SUBMITTED))
        for f in facts:
            self.check_object_permissions(request, f)
        groups: dict = {}
        with transaction.atomic():
            for f in facts:
                f.status = status
                fields = ["status", "updated_at"]
                if status == ApprovalStatus.APPROVED:
                    f.approved_by = request.user
                    fields.append("approved_by")
                f.save(update_fields=fields)
                audit_log(request.user, f, audit_action,
                          {"note": {"before": None, "after": note}} if note else None)
                groups.setdefault((f.submitted_by_id, f.period_id), []).append(f)
        for rows in groups.values():
            first = rows[0]
            what = "، ".join(dict.fromkeys(f"{r.machine.name_fa}" for r in rows))
            detail = f"تولید {first.period.label} ({what})" + (f" — {note}" if note else "")
            notify_decision(request.user, first, word, detail)
        if status == ApprovalStatus.APPROVED:
            for period in {f.period for f in facts}:
                compute_period_kpis(period)
        return Response({"decided": len(facts)})

    @action(detail=True, methods=["post"], permission_classes=[ApprovalPermission],
            url_path="request-revision")
    def request_revision(self, request, pk=None):
        fact = self.get_object()
        fact.status = ApprovalStatus.NEEDS_REVISION
        fact.save(update_fields=["status", "updated_at"])
        audit_log(request.user, fact, AuditLog.Action.REVISION,
                  {"note": {"before": None, "after": request.data.get("note", "")}})
        note = (request.data.get("note") or "").strip()
        notify_decision(request.user, fact, "revision", self._detail(fact) + (f" — {note}" if note else ""))
        return Response(self.get_serializer(fact).data)


class ProductionCostViewSet(viewsets.ModelViewSet):
    queryset = FactProductionCost.objects.select_related("category", "period").all()
    serializer_class = ProductionCostSerializer
    permission_classes = [DepartmentEntryPermission]
    entry_department = "production"
    filterset_fields = ["period", "category"]


class ProductionRevenueViewSet(viewsets.ModelViewSet):
    queryset = FactProductionRevenue.objects.select_related("product", "period").all()
    serializer_class = ProductionRevenueSerializer
    permission_classes = [DepartmentEntryPermission]
    entry_department = "production"
    filterset_fields = ["period", "product"]


class PrintColorViewSet(viewsets.ModelViewSet):
    queryset = FactPrintColor.objects.select_related("period").all()
    serializer_class = PrintColorSerializer
    permission_classes = [DepartmentEntryPermission]
    entry_department = "production"
    filterset_fields = ["period"]


class MaterialBalanceViewSet(viewsets.ModelViewSet):
    queryset = FactMaterialBalance.objects.select_related("period").all()
    serializer_class = MaterialBalanceSerializer
    permission_classes = [DepartmentEntryPermission]
    entry_department = "production"
    filterset_fields = ["period", "stream"]


# -------------------- Daily production --------------------
class ProductionDailyView(APIView):
    """
    تولید روزانه — a month day by day, and one day machine by machine.

    Each day carries whether it is a working day (`apps.office.workdays`: the
    weekly days off and the admin's holidays), so a holiday with no figures
    reads as a holiday and a working day with none reads as «ثبت نشده».
    `?day=<period id>` adds that day's lines and shifts.
    """

    @extend_schema(parameters=[OpenApiParameter("month", int, required=True),
                               OpenApiParameter("day", int)], responses=dict)
    def get(self, request):
        from datetime import timedelta

        from django.db.models import Count
        from django.utils import timezone

        from apps.core import jalali
        from apps.core.models import PeriodKind
        from apps.core.periods import grain_of, month_of
        from apps.office.workdays import day_info

        month = month_of(DimPeriod.objects.get(pk=request.query_params.get("month")))
        start = month.start_date or jalali.to_gregorian(month.jalali_year, month.jalali_month, 1)
        end = (month.end_date + timedelta(days=1)) if month.end_date else (
            start + timedelta(days=jalali.month_days(month.jalali_year, month.jalali_month)))
        info = day_info(start, end, scope="factory")
        today = timezone.localdate()
        # A month production records weekly or monthly has no days to miss.
        daily = grain_of(month, "production") == PeriodKind.DAY
        day_periods = {p.start_date: p for p in DimPeriod.objects.filter(
            kind=PeriodKind.DAY, start_date__gte=start, start_date__lt=end)}

        cutting = FactProduction.objects.filter(
            period__kind=PeriodKind.DAY, period__start_date__gte=start, period__start_date__lt=end,
            machine__kind=DimMachine.Kind.CUTTING,
        )
        per_day = {
            r["period__start_date"]: r for r in cutting.values("period__start_date").annotate(
                output=Sum("output_units"), journal=Sum("actual_journal"), pos=Sum("actual_pos"),
                receipt=Sum("actual_receipt"), active_shifts=Sum("active_shifts"), waste_kg=Sum("waste_kg"),
                rows=Count("id"),
                downtime=Sum(F("downtime_breakdown_hours") + F("downtime_sizechange_hours")
                             + F("downtime_nowork_hours")),
            )
        }
        per_shift = {}
        for r in cutting.values("period__start_date", "shift").annotate(output=Sum("output_units")):
            per_shift.setdefault(r["period__start_date"], {})[r["shift"]] = float(r["output"] or 0)
        entered = set(FactProduction.objects.filter(
            period__kind=PeriodKind.DAY, period__start_date__gte=start, period__start_date__lt=end,
        ).values_list("period__start_date", flat=True))

        days = []
        for d in sorted(info):
            worked, off = info[d]
            r = per_day.get(d, {})
            jy, jm, jd = jalali.from_gregorian(d)
            j_val = float(r.get("journal") or 0)
            p_val = float(r.get("pos") or 0)
            rec_val = float(r.get("receipt") or 0)
            w_equiv = float(weighted_equivalent_of(
                {"actual_journal": j_val, "actual_pos": p_val, "actual_receipt": rec_val}))
            w_kg = float(r.get("waste_kg") or 0)
            waste_pct_calc = round(float(waste_pct_of(w_kg, w_equiv)), 2)
            days.append({
                "date": d.isoformat(), "label": jalali.format_day(jy, jm, jd), "day": jd,
                "weekday": jalali.weekday(d), "period": day_periods[d].pk if d in day_periods else None,
                "workday": worked, "off": off, "entered": d in entered,
                # A working day nobody entered — not a holiday, a gap.
                "missing": daily and worked and d not in entered and d <= today,
                "output": float(r.get("output") or 0), "journal": j_val,
                "pos": p_val, "receipt": rec_val,
                "weighted_equivalent": round(w_equiv, 2),
                "active_shifts": float(r.get("active_shifts") or 0), "downtime": float(r.get("downtime") or 0),
                "downtime_pct": round(float(downtime_pct_of(
                    r.get("downtime"), max(float(r.get("active_shifts") or 0), r.get("rows") or 0))), 1),
                "waste_kg": w_kg,
                "waste_pct": waste_pct_calc,
                "day_shift": per_shift.get(d, {}).get(Shift.DAY, 0.0),
                "night_shift": per_shift.get(d, {}).get(Shift.NIGHT, 0.0),
            })

        worked_days = [x for x in days if x["workday"] and x["entered"]]
        total = sum(x["output"] for x in days)
        shifts = sum(x["active_shifts"] for x in days)
        bench = ProductionBenchmark.objects.filter(period=month).first()
        out = {
            "month": month.pk, "label": month.label,
            "daily": daily,
            "days": days,
            "summary": {
                "output": total,
                "workdays": sum(1 for x in days if x["workday"]),
                "entered_workdays": len(worked_days),
                "missing": sum(1 for x in days if x["missing"]),
                "per_workday": round(total / len(worked_days)) if worked_days else 0,
                "per_shift": round(total / shifts) if shifts else 0,
                "ideal_per_shift": bench.ideal_output_per_shift if bench else 0,
            },
        }
        day_id = request.query_params.get("day")
        if day_id:
            out["detail"] = [
                {"machine": f.machine.name_fa, "kind": f.machine.kind, "shift": f.shift,
                 "shift_label": f.get_shift_display(), "output": float(f.output_units),
                 "journal": float(f.actual_journal), "pos": float(f.actual_pos), "receipt": float(f.actual_receipt),
                 "active_shifts": float(f.active_shifts),
                 "waste_kg": float(f.waste_kg), "waste_pct": float(f.waste_pct),
                 "weighted_equivalent": float(f.weighted_equivalent),
                 "downtime_breakdown": float(f.downtime_breakdown_hours),
                 "downtime_sizechange": float(f.downtime_sizechange_hours),
                 "downtime_nowork": float(f.downtime_nowork_hours),
                 "total_downtime": float(f.total_downtime_hours),
                 "description": f.description.strip(), "print_design": f.print_design.strip()}
                for f in FactProduction.objects.filter(period_id=day_id).select_related("machine")
                .order_by("machine__sort_order", "shift")
            ]
        return Response(out)


# -------------------- Production dashboard --------------------
class ProductionDashboardView(APIView):
    """Everything the production dashboard needs, in one call."""

    @extend_schema(
        parameters=[OpenApiParameter("period", int, required=True)],
        responses=dict,
    )
    def get(self, request):
        period = DimPeriod.objects.get(pk=request.query_params.get("period"))

        company_kpis = FactKPI.objects.filter(
            period=period, scope=KPIScope.COMPANY, kpi__domain="production"
        ).select_related("kpi")

        machine_kpis = FactKPI.objects.filter(
            period=period, scope=KPIScope.MACHINE
        ).select_related("kpi")

        from django.db.models import Count

        from apps.core.periods import month_of, unit_ids

        # At تولید's own grain: a month recorded week by week is its weeks.
        units = unit_ids(period, "production")
        machines = (
            FactProduction.objects.filter(period_id__in=units)
            .values("machine__name_fa", "machine__kind", "machine__sort_order")
            .annotate(
                active_shifts=Sum("active_shifts"),
                output_units=Sum("output_units"),
                actual_journal=Sum("actual_journal"),
                actual_pos=Sum("actual_pos"),
                actual_receipt=Sum("actual_receipt"),
                waste_kg=Sum("waste_kg"),
                downtime_breakdown_hours=Sum("downtime_breakdown_hours"),
                downtime_sizechange_hours=Sum("downtime_sizechange_hours"),
                downtime_nowork_hours=Sum("downtime_nowork_hours"),
                repair_count=Sum("repair_count"),
            )
            .order_by("machine__sort_order")
        )

        cutting_rows = FactProduction.objects.filter(
            period_id__in=units, machine__kind=DimMachine.Kind.CUTTING
        )
        shifts_by_machine = list(
            cutting_rows.values("machine__name_fa", "machine__sort_order", "shift")
            .annotate(
                output_units=Sum("output_units"),
                actual_journal=Sum("actual_journal"),
                actual_pos=Sum("actual_pos"),
                actual_receipt=Sum("actual_receipt"),
                active_shifts=Sum("active_shifts"),
            )
            .order_by("machine__sort_order", "shift")
        )

        from apps.production.services.costs import costs_for

        # Costs are the month's (entered once, on the month): not per shift.
        cost_rows = costs_for(period)
        costs = list(
            cost_rows
            .values("category__name_fa")
            .annotate(amount=Sum("amount_rial"))
            .order_by("-amount")
        )

        # «سایر» says what it was for — one note per shift that wrote one.
        other_notes = [
            {"shift": c.shift, "shift_label": c.get_shift_display(),
             "description": c.description.strip(), "amount_rial": c.amount_rial}
            for c in cost_rows.filter(category__code="cost-other")
            .exclude(description="").order_by("shift")
            if c.description.strip()
        ]

        # What the form's notes said: each line's remarks and the press's
        # design, per shift and per week/day the month was recorded at.
        line_notes = [
            {"machine": f.machine.name_fa, "kind": f.machine.kind,
             "shift": f.shift, "shift_label": f.get_shift_display(),
             "period_label": f.period.label,
             "description": f.description.strip(), "print_design": f.print_design.strip()}
            for f in FactProduction.objects.filter(period_id__in=units)
            .exclude(description="", print_design="")
            .select_related("machine", "period")
            .order_by("period__start_date", "machine__sort_order", "shift")
            if f.description.strip() or f.print_design.strip()
        ]

        # Roll counts: one line per product, both shifts (and every week or
        # day of the month) added together.
        revenue_by_product: dict[str, dict] = {}
        revenue_by_shift = {Shift.DAY: 0, Shift.NIGHT: 0}
        for r in FactProductionRevenue.objects.filter(
            period_id__in=units
        ).select_related("product").order_by("product__sort_order"):
            row = revenue_by_product.setdefault(
                r.product.name_fa,
                {"product": r.product.name_fa, "unit": r.product.unit,
                 "piece_rate_rial": r.product.piece_rate_rial,
                 "quantity": 0, "amount": 0, "day": 0, "night": 0},
            )
            row["quantity"] += r.quantity
            row["amount"] += r.amount_rial
            row[r.shift] += r.quantity
            revenue_by_shift[r.shift] += r.amount_rial
        revenue = list(revenue_by_product.values())

        print_colors = (
            FactPrintColor.objects.filter(period_id__in=units)
            .values("color_count").annotate(length_m=Sum("length_m"))
            .order_by("color_count")
        )
        print_colors = [{**c, "area_sqm": (c["length_m"] or 0) * PRINT_SQM_PER_METRE}
                        for c in print_colors]

        # Day against night, section by section — the input form's four
        # tables, summed per shift.
        def per_shift(qs, **agg):
            return {r["shift"]: r for r in qs.values("shift").annotate(**agg)}

        cut = per_shift(
            cutting_rows,
            index_output=Sum("output_units"), journal=Sum("actual_journal"),
            pos=Sum("actual_pos"), receipt=Sum("actual_receipt"),
            waste_kg=Sum("waste_kg"), rows=Count("id"),
            active_shifts=Sum("active_shifts"),
            downtime=Sum(F("downtime_breakdown_hours") + F("downtime_sizechange_hours")
                         + F("downtime_nowork_hours")),
        )
        printed = per_shift(FactPrintColor.objects.filter(period_id__in=units), length=Sum("length_m"))
        spent = per_shift(cost_rows, amount=Sum("amount_rial"))

        bench, _ = ProductionBenchmark.objects.get_or_create(period=month_of(period))
        shift_summary = []
        for shift, label in Shift.choices:
            c = cut.get(shift, {})
            journal, pos, receipt = (c.get(k) or 0 for k in ("journal", "pos", "receipt"))
            weighted = round(float(weighted_equivalent_of(
                {"actual_journal": journal, "actual_pos": pos, "actual_receipt": receipt})), 2)
            w_kg = float(c.get("waste_kg") or 0)
            waste_pct = round(float(waste_pct_of(w_kg, weighted)), 2)
            # The shifts downtime is a share of: one per row at the least.
            ran = max(float(c.get("active_shifts") or 0), c.get("rows") or 0)
            shift_summary.append({
                "shift": shift,
                "label": label,
                "index_output": c.get("index_output") or 0,
                "journal": journal,
                "pos": pos,
                "receipt": receipt,
                "actual_total": journal + pos + receipt,
                "weighted_equivalent": weighted,
                "waste_kg": w_kg,
                "waste_pct": waste_pct,
                "active_shifts": c.get("active_shifts") or 0,
                "downtime": c.get("downtime") or 0,
                "shifts": ran,
                "downtime_pct": round(float(downtime_pct_of(c.get("downtime"), ran)), 1),
                "print_area": round(float((printed.get(shift, {}).get("length") or 0) * PRINT_SQM_PER_METRE), 2),
                "cost": spent.get(shift, {}).get("amount") or 0,
                "revenue": revenue_by_shift[shift],
                "headcount": bench.headcount_night if shift == Shift.NIGHT else bench.headcount_day,
            })

        total_cost = sum((c["amount"] for c in costs), 0)
        total_revenue = sum((r["amount"] for r in revenue), 0)

        return Response(
            {
                "period": PeriodSerializer(period).data,
                "kpis": KPIResultSerializer(company_kpis, many=True).data,
                "machine_kpis": KPIResultSerializer(machine_kpis, many=True).data,
                "machines": list(machines),
                "shift_summary": shift_summary,
                "shifts_by_machine": shifts_by_machine,
                "costs": costs,
                "other_cost_notes": other_notes,
                "line_notes": line_notes,
                "revenue": revenue,
                "print_colors": list(print_colors),
                "days_in_month": bench.days_in_month,
                "financials": {
                    "revenue": total_revenue,      # درآمد
                    "cost": total_cost,            # هزینه
                    "net": total_revenue - total_cost,  # کارکرد / سود
                    # No cost entered yet: the net is not a profit, just the piece-rate.
                    "cost_recorded": bool(total_cost),
                },
            }
        )


class RecomputeProductionView(APIView):
    permission_classes = [CanApprove]

    @extend_schema(parameters=[OpenApiParameter("period", int)], responses=dict)
    def post(self, request):
        period_id = request.data.get("period") or request.query_params.get("period")
        period = DimPeriod.objects.get(pk=period_id)
        n = compute_period_kpis(period)
        return Response({"period": period.label, "rows_written": n})


# --------------------------------------------------------------------------
# Combined production INPUT — the manager fills all four Excel tables here
# --------------------------------------------------------------------------
CUT_FIELDS = [
    "active_shifts", "output_units",
    "actual_journal", "actual_pos", "actual_receipt",
    "waste_kg", "repair_count",
    "downtime_breakdown_hours", "downtime_sizechange_hours", "downtime_nowork_hours",
]
# Free text on a line's row: notes on any line, and the print unit's design.
TEXT_FIELDS = ["description", "print_design"]
# Table 4 is not typed: each product's count is a total from table 1 (or, for
# چاپ, table 3's area). 57 is پوز, 79 is ژورنال. By product code, so renaming
# a product doesn't break it.
ROLL_SOURCE = {"prod-57": "actual_pos", "prod-79": "actual_journal",
               "prod-receipt": "actual_receipt", "prod-print": "print_sqm"}


class ProductionEntryModule(BasePermission):
    """«ورود اطلاعات تولید» as a module: closed by default for مدیر پشتیبانی."""

    message = "ورود اطلاعات تولید برای شما باز نیست."

    def has_permission(self, request, view):
        from apps.accounts.modules import has

        return has(request.user, "production_entry")


class ProductionInputView(APIView):
    """
    One endpoint that mirrors the production workbook's four input tables:
      1) cutting lines (برش ۱–۵) · 2) resources & costs (منابع) ·
      3) print by colour (چاپ) · 4) roll counts (تعداد رول).
    GET returns everything for a period; POST upserts everything at once.
    """

    permission_classes = [DepartmentEntryPermission, ProductionEntryModule]
    entry_department = "production"

    def _bench(self, period):
        # The benchmark (headcount, capacity) is the month's, whatever grain
        # the lines are recorded at.
        from apps.core.periods import month_of

        b, _ = ProductionBenchmark.objects.get_or_create(period=month_of(period))
        return b

    @extend_schema(parameters=[OpenApiParameter("period", int, required=True)], responses=dict)
    def get(self, request):
        """Everything for the period, once per shift: {shifts: {day: {...}, night: {...}}}."""
        from apps.core.periods import grain_of, is_unit

        period = DimPeriod.objects.get(pk=request.query_params.get("period"))
        bench = self._bench(period)

        from apps.core.periods import month_of
        from apps.production.services.costs import month_costs

        machines = list(DimMachine.objects.all())
        categories = list(DimCostCategory.objects.all())
        month = month_of(period)
        products = list(DimProduct.objects.all())
        facts = {(f.machine_id, f.shift): f for f in FactProduction.objects.filter(period=period)}
        colors = {(c.color_count, c.shift): c for c in FactPrintColor.objects.filter(period=period)}
        rolls = {(r.product_id, r.shift): r for r in FactProductionRevenue.objects.filter(period=period)}

        def machine_row(m, shift):
            f = facts.get((m.id, shift))
            row = {"machine": m.id, "machine_name": m.name_fa, "kind": m.kind,
                   "status": f.status if f else "draft"}
            for fld in CUT_FIELDS:
                row[fld] = str(getattr(f, fld)) if f else "0"
            for fld in TEXT_FIELDS:
                row[fld] = getattr(f, fld) if f else ""
            if f:
                row["waste_pct"] = str(round(f.waste_pct, 2))
                row["weighted_equivalent"] = str(round(f.weighted_equivalent, 4))
                row["total_downtime_hours"] = str(round(f.total_downtime_hours, 2))
            else:
                row["waste_pct"] = "0"
                row["weighted_equivalent"] = "0"
                row["total_downtime_hours"] = "0"
            return row

        def block(shift):
            print_machine = next((m for m in machines if m.kind == DimMachine.Kind.PRINT), None)
            return {
                "headcount": bench.headcount_night if shift == Shift.NIGHT else bench.headcount_day,
                "cutting": [machine_row(m, shift) for m in machines
                            if m.kind == DimMachine.Kind.CUTTING],
                "print": machine_row(print_machine, shift) if print_machine else None,
                "print_colors": [
                    {"color_count": n,
                     "length_m": str(colors[(n, shift)].length_m) if (n, shift) in colors else "0"}
                    for n in (1, 2, 3, 4)
                ],
                "rolls": [
                    {"product": p.id, "product_code": p.code, "product_name": p.name_fa,
                     "source": ROLL_SOURCE.get(p.code),
                     "piece_rate_rial": str(p.piece_rate_rial),
                     "quantity": str(rolls[(p.id, shift)].quantity) if (p.id, shift) in rolls else "0"}
                    for p in products
                ],
            }

        return Response({
            "period": PeriodSerializer(period).data,
            # تولید records at its own grain (set by the CEO); the page picks a
            # week or a day when it is finer than the month.
            "grain": grain_of(period, "production"),
            "is_unit": is_unit(period, "production"),
            "benchmark": BenchmarkSerializer(bench).data,
            "shifts": {Shift.DAY: block(Shift.DAY), Shift.NIGHT: block(Shift.NIGHT)},
            # Costs are the month's, entered once — not per day or shift.
            "month": {"id": month.id, "label": month.label},
            "month_costs": month_costs(month, categories),
        })

    def post(self, request):
        from apps.core.periods import grain_of, is_unit

        period = DimPeriod.objects.get(pk=request.data.get("period"))
        if not is_unit(period, "production"):
            unit = {"month": "ماه", "week": "هفته", "day": "روز"}[grain_of(period, "production")]
            return Response(
                {"detail": f"اطلاعات تولید برای هر {unit} جداگانه وارد می‌شود؛ یک {unit} را انتخاب کنید."},
                status=400,
            )
        data = request.data
        user = request.user
        submit = bool(data.get("submit"))
        # An operator's submission waits for the production manager; the
        # manager's own is final as sent (apps.core.approval).
        status = submission_status(user, "production", submit)
        approved = status == ApprovalStatus.APPROVED

        # {day: {...}, night: {...}}. A flat body (the pre-shift format, and
        # what older clients still send) is the day shift's.
        shifts = data.get("shifts") or {Shift.DAY: data}
        bench = self._bench(period)

        for shift, block in shifts.items():
            if shift not in Shift.values:
                continue

            # 1) Headcount — total stays the sum the KPIs read.
            hc = block.get("headcount", block.get("total_headcount"))
            if hc is not None:
                setattr(bench, f"headcount_{shift}", int(float(hc or 0)))

            # 2) Machines (cutting + print)
            cutting_list = list(block.get("cutting", []))
            for row in cutting_list:
                # شاخص is worked out from the real output, never typed.
                if any(row.get(k) not in (None, "", 0, "0") for k in ("actual_journal", "actual_pos", "actual_receipt")):
                    row["output_units"] = index_output_of(row).quantize(Decimal("0.01"))

            rows = cutting_list + ([block["print"]] if block.get("print") else [])
            for row in rows:
                defaults = {f: (row.get(f) or 0) for f in CUT_FIELDS}
                # Sent only by clients that know the fields; older ones keep what is stored.
                defaults.update({f: (row[f] or "").strip() for f in TEXT_FIELDS if f in row})
                defaults["status"] = status
                if submit:
                    defaults["submitted_by"] = user
                if approved:
                    defaults["approved_by"] = user
                obj, _ = FactProduction.objects.update_or_create(
                    period=period, machine_id=row["machine"], shift=shift, defaults=defaults
                )
                audit_log(user, obj, AuditLog.Action.UPDATE)

            # 3) Print colours
            for c in block.get("print_colors", []):
                FactPrintColor.objects.update_or_create(
                    period=period, color_count=int(c["color_count"]), shift=shift,
                    defaults={"length_m": c.get("length_m") or 0},
                )

            # 4) Costs per shift — only older clients still send them; the
            # form now sends the month's once (month_costs, below).
            for c in block.get("costs", []):
                FactProductionCost.objects.update_or_create(
                    period=period, category_id=c["category"], shift=shift,
                    defaults={"amount_rial": c.get("amount_rial") or 0,
                              "description": c.get("description") or ""},
                )

            # 5) Roll counts (revenue) - auto-filled from cutting lines & print section
            totals = {k: sum((Decimal(str(r.get(k) or 0)) for r in cutting_list), Decimal(0))
                      for k in ("actual_pos", "actual_journal", "actual_receipt")}
            totals["print_sqm"] = (sum((Decimal(str(c.get("length_m") or 0))
                                        for c in block.get("print_colors", [])), Decimal(0))
                                   * PRINT_SQM_PER_METRE).quantize(Decimal("0.01"))

            for r in block.get("rolls", []):
                product = DimProduct.objects.get(pk=r["product"])
                src = ROLL_SOURCE.get(product.code)
                qty = totals[src] if src else (r.get("quantity") or 0)
                FactProductionRevenue.objects.update_or_create(
                    period=period, product=product, shift=shift,
                    defaults={"quantity": qty,
                              "piece_rate_rial": product.piece_rate_rial},
                )

        if bench.headcount_day or bench.headcount_night:
            bench.total_headcount = bench.headcount_day + bench.headcount_night
        bench.save(update_fields=["headcount_day", "headcount_night", "total_headcount"])

        # Material balance from paper weights (optional inputs)
        if "input_weight" in data or "output_weight" in data:
            FactMaterialBalance.objects.update_or_create(
                period=period, stream=FactMaterialBalance.Stream.CUTTING,
                defaults={"input_weight": data.get("input_weight") or 0,
                          "output_weight": data.get("output_weight") or 0},
            )

        from apps.core.periods import month_of
        from apps.production.services.costs import save_month_costs

        month = month_of(period)
        if "month_costs" in data:
            save_month_costs(month, data["month_costs"] or [])

        if approved:
            compute_period_kpis(period)  # walks up to the month
        elif "month_costs" in data:
            # The month's costs feed its cost-per-roll whatever the lines' state.
            compute_period_kpis(month)
        if submit and not approved:
            # Tell the production manager that figures are pending.
            first = FactProduction.objects.filter(period=period).first()
            if first:
                notify_submitted(user, first, "production", f"اطلاعات تولید · {period.label}")

        return Response({"ok": True, "submitted": submit, "status": status, "period": period.label})
