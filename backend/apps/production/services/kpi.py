"""
Production KPI engine — the 7 factory KPIs from the تولید workbook's KPI sheet.

Each KPI is reported the way the workbook frames it:
    واقعی (actual) · مطلوب (desired) · ایده‌آل (ideal) · انحراف · درصد بهره‌وری

CONVENTIONS (uniform, unlike the source sheet which was inconsistent):
  deviation      = actual - desired.  Read it together with `direction`:
                   for higher-is-better KPIs positive is good, for
                   lower-is-better KPIs positive is bad.
  efficiency_pct = performance against IDEAL, normalised so 100 = at ideal
                   and higher is always better:
                       higher-better -> actual / ideal * 100
                       lower-better  -> ideal / actual * 100

CORRECTIONS TO THE SOURCE WORKBOOK (each was a real defect, not a preference):
  1. بهره وری تولید — KPI!G3 was
         (مجموع!C3 * مجموع!C4) / (مجموع!C3 * مجموع!H3)
     where the shift count C3 cancels out of numerator and denominator,
     silently reducing the "efficiency %" to output/16000 (a shift-equivalent
     count, not a percentage). Here it is actual/desired * 100.
  2. نرخ ضایعات — KPI!C5 was missing a closing parenthesis, evaluating to
         ((in1+in2)/out1 + out2) / 1000000
     which is arithmetically meaningless. Waste is computed here from the
     material balance: (input - output) / input * 100.
  3. نرخ توقف خط تولید — KPI!C7 referenced a deleted cell (#REF!). Rebuilt as
     downtime shifts / scheduled shifts * 100.
  4. Ideal/desired constants that were hard-coded in مجموع (16000, 120, 8, 33)
     now live in ProductionBenchmark, per period.

KNOWN AMBIGUITY (surfaced rather than guessed): بهره وری نیروی انسانی.
KPI!C9 divides by منابع!C3 (total headcount, 675 man-days) while the cached
dashboard value implies مجموع!H6 (33 full-system staff) was used instead. The
two differ by ~20x. This engine uses total man-hours = total_headcount ×
hours_per_shift consistently for actual, desired and ideal, which is the
internally coherent reading. Confirm with the plant manager before relying on
the absolute number — the trend is valid either way.
"""
from types import SimpleNamespace
from dataclasses import dataclass, field
from decimal import Decimal

from django.db import transaction

from apps.core.formula import FormulaError, evaluate
from apps.core.models import DimKPI, DimPeriod, FactKPI, KPIScope
from apps.production.models import (
    DimMachine,
    FactMaterialBalance,
    FactProduction,
    FactProductionRevenue,
    ProductionBenchmark,
)
from apps.sales.models import ApprovalStatus

DOMAIN = "production"

# (code, name_fa, name_en, unit, direction, note)
KPI_CATALOG = [
    ("prod_productivity", "بهره وری تولید", "Production productivity", "unit", "higher",
     "Total output vs 16,000/shift benchmark. Source: KPI!B3 (efficiency formula corrected)."),
    ("waste_rate", "نرخ ضایعات", "Waste rate", "%", "lower",
     "(input weight - output weight) / input weight * 100. Source: KPI!B5 (formula rebuilt)."),
    ("line_stoppage_rate", "نرخ توقف خط تولید", "Line stoppage rate", "%", "lower",
     "Downtime shifts / scheduled shifts * 100. Source: KPI!B7 (was #REF!)."),
    ("labor_productivity", "بهره وری نیروی انسانی", "Labour productivity", "unit/man-hour", "higher",
     "Output / (headcount * hours per shift). Source: KPI!B9. See ambiguity note."),
    ("defect_free_rate", "نرخ تولید بدون نقص", "Defect-free rate", "%", "higher",
     "(output - repairs) / output * 100. Source: KPI!B11."),
    ("cost_per_roll", "هزینه تولید به ازای هر رول", "Cost per roll", "rial", "lower",
     "Total production cost / total output. Source: KPI!B13."),
    ("financial_return", "نرخ بازدهی مالی", "Financial return", "rial", "higher",
     "Piece-rate revenue - total cost. Source: KPI!B15."),
    # Machine-scope KPIs (the KPI!B21-25 per-line block).
    ("machine_output", "تولید دستگاه", "Machine output", "unit", "higher",
     "Output per line. Source: KPI!B22."),
    ("machine_output_per_shift", "میانگین تولید در شیفت", "Output per shift", "unit", "higher",
     "Output / active shifts. Source: KPI!B25."),
    ("machine_utilization", "درصد بهره‌برداری دستگاه", "Machine utilisation", "%", "higher",
     "Active shifts / shifts available in month * 100. Derived from KPI!B24."),
]


def ensure_kpi_catalog() -> dict[str, DimKPI]:
    catalog = {}
    for code, fa, en, unit, direction, note in KPI_CATALOG:
        obj, _ = DimKPI.objects.update_or_create(
            code=code,
            defaults=dict(
                name_fa=fa, name_en=en, domain=DOMAIN,
                unit=unit, direction=direction, formula_note=note,
            ),
        )
        catalog[code] = obj
    return catalog


DIRECTION = {code: direction for code, _, _, _, direction, _ in KPI_CATALOG}


def _div(num, den) -> Decimal | None:
    """Safe division — the source workbook is full of live #DIV/0! cells."""
    if not den:
        return None
    return Decimal(num) / Decimal(den)


def _pct(num, den) -> Decimal | None:
    r = _div(num, den)
    return None if r is None else r * 100


@dataclass
class Totals:
    """Aggregated cutting-line measures for a period."""

    output: Decimal = Decimal(0)
    active_shifts: Decimal = Decimal(0)
    repairs: Decimal = Decimal(0)
    downtime: Decimal = Decimal(0)
    waste_kg: Decimal = Decimal(0)
    weighted_equivalent: Decimal = Decimal(0)
    machines: int = 0
    shifts: int = 0  # day/night shifts the lines actually ran in
    print_area: Decimal = Decimal(0)
    per_machine: dict = field(default_factory=dict)


def _units(period: DimPeriod) -> list[int]:
    """The periods تولید's figures for `period` sit on, at its own grain."""
    from apps.core.periods import unit_ids

    return unit_ids(period, "production")


def _collect(period: DimPeriod, only_approved: bool) -> Totals:
    rows = FactProduction.objects.filter(period_id__in=_units(period)).select_related("machine")
    if only_approved:
        rows = rows.filter(status=ApprovalStatus.APPROVED)

    t = Totals()
    cutting_ids: set[int] = set()
    shifts_run: set[str] = set()
    for r in rows:
        # A month recorded week by week has several rows per line: add them.
        m = t.per_machine.get(r.machine_id)
        if m is None:
            t.per_machine[r.machine_id] = SimpleNamespace(
                output_units=r.output_units, active_shifts=r.active_shifts,
            )
        else:
            m.output_units += r.output_units
            m.active_shifts += r.active_shifts
        if r.machine.kind == DimMachine.Kind.PRINT:
            t.print_area += r.output_units
            continue
        t.output += r.output_units
        t.active_shifts += r.active_shifts
        t.repairs += r.repair_count
        t.downtime += r.total_downtime_hours
        t.waste_kg += r.waste_kg
        t.weighted_equivalent += r.weighted_equivalent
        cutting_ids.add(r.machine_id)
        if r.active_shifts:
            shifts_run.add(r.shift)
    # Lines, not rows: a day and a night shift are two rows of one line.
    t.machines = len(cutting_ids)
    t.shifts = len(shifts_run) or 1
    return t


def _efficiency(code: str, actual, ideal) -> Decimal | None:
    if actual is None or ideal in (None, 0):
        return None
    if DIRECTION[code] == "higher":
        return _pct(actual, ideal)
    if not actual:
        return None
    return _pct(ideal, actual)


@transaction.atomic
def compute_period_kpis(period: DimPeriod, *, only_approved: bool = True) -> int:
    """
    (Re)compute all production KPIs for a period. Idempotent: replaces this
    period's production rows only, leaving sales KPIs untouched.
    """
    from apps.core.periods import month_of

    catalog = ensure_kpi_catalog()
    # The benchmark is set for the month; a week or a day gets its share of
    # it by length, so a weekly line is judged against a week's capacity.
    month = month_of(period)
    bench, _ = ProductionBenchmark.objects.get_or_create(period=month)
    share = Decimal(1)
    if period.pk != month.pk and period.days and month.days:
        share = Decimal(period.days) / Decimal(month.days)
    days_in_period = Decimal(bench.days_in_month) * share
    units = _units(period)
    t = _collect(period, only_approved)

    # --- Cost & revenue ---
    from apps.production.services.costs import costs_for

    # Entered once a month, on the month (see services.costs).
    total_cost = sum((c.amount_rial for c in costs_for(period)), Decimal(0))
    total_revenue = sum(
        (r.amount_rial for r in FactProductionRevenue.objects.filter(
            period_id__in=units).select_related("product")),
        Decimal(0),
    )

    # --- Waste: waste_kg / weighted_equivalent * 100 (fallback to material balance) ---
    balances = list(FactMaterialBalance.objects.filter(period_id__in=units))
    total_in = sum((b.input_weight for b in balances), Decimal(0))
    total_out = sum((b.output_weight for b in balances), Decimal(0))
    waste_actual = (
        _pct(t.waste_kg, t.weighted_equivalent)
        if t.weighted_equivalent
        else _pct(total_in - total_out, total_in)
    )

    # --- Benchmark-derived denominators ---
    per_shift = Decimal(bench.ideal_output_per_shift)
    desired_output = per_shift * t.active_shifts
    ideal_output = per_shift * Decimal(bench.ideal_shift_count) * share
    man_hours = Decimal(bench.total_headcount) * Decimal(bench.hours_per_shift)
    # A line runs once a day per shift worked: two shifts double its schedule.
    scheduled_shifts = Decimal(t.machines or 0) * days_in_period * t.shifts
    scheduled_hours = scheduled_shifts * Decimal(bench.hours_per_shift or 8)
    capacity_output = per_shift * Decimal(bench.monthly_shift_capacity) * share

    # --- The 7 company-level KPIs: (code, actual, desired, ideal) ---
    # Built-in fallbacks; an active DB formula for (kpi, slot) overrides.
    company: list[tuple[str, Decimal | None, Decimal | None, Decimal | None]] = [
        ("prod_productivity", t.output, desired_output or None, ideal_output),
        ("waste_rate", waste_actual, Decimal(1), Decimal(1)),
        ("line_stoppage_rate", _pct(t.downtime, scheduled_hours), Decimal(0), Decimal(0)),
        ("labor_productivity",
         _div(t.output, man_hours),
         _div(desired_output, man_hours),
         _div(ideal_output, man_hours)),
        ("defect_free_rate",
         _pct(t.output - t.repairs, t.output), Decimal(100), Decimal(100)),
        # No cost entered is "not recorded", not "free": left empty, not ۰.
        ("cost_per_roll",
         _div(total_cost, t.output) if total_cost else None,
         _div(total_cost, desired_output) if total_cost else None,
         _div(total_cost, capacity_output) if total_cost else None),
        ("financial_return", total_revenue - total_cost if total_cost else None, None, None),
    ]

    # Variables available to production formulas (EN + FA vocabulary).
    ctx = {
        "output": t.output, "active_shifts": t.active_shifts,
        "repairs": t.repairs, "downtime": t.downtime,
        "scheduled_shifts": scheduled_shifts,
        "desired_output": desired_output, "ideal_output": ideal_output,
        "capacity_output": capacity_output, "man_hours": man_hours,
        "total_cost": total_cost, "total_revenue": total_revenue,
        "input_weight": total_in, "output_weight": total_out,
        "تولید": t.output, "شیفت_فعال": t.active_shifts,
        "تعمیری": t.repairs, "توقف": t.downtime,
        "شیفت_برنامه": scheduled_shifts,
        "تولید_مطلوب": desired_output, "تولید_ایده_آل": ideal_output,
        "ظرفیت_تولید": capacity_output, "نفر_ساعت": man_hours,
        "هزینه_کل": total_cost, "درآمد_کل": total_revenue,
        "وزن_ورودی": total_in, "وزن_خروجی": total_out,
    }
    from apps.sales.services.kpi import active_formula_map

    formulas = active_formula_map(DOMAIN)

    def resolved(code, slot, fallback):
        expr = formulas.get((code, slot))
        if expr:
            try:
                return evaluate(expr, ctx)
            except FormulaError:
                pass  # broken formula never blanks the dashboard
        return fallback

    company = [
        (
            code,
            resolved(code, "actual", actual),
            resolved(code, "target", desired),
            resolved(code, "ideal", ideal),
        )
        for code, actual, desired, ideal in company
    ]

    # Replace this period's production KPI rows only.
    FactKPI.objects.filter(period=period, kpi__domain=DOMAIN).delete()
    rows: list[FactKPI] = []

    for code, actual, desired, ideal in company:
        rows.append(
            FactKPI(
                period=period, kpi=catalog[code],
                scope=KPIScope.COMPANY, scope_id=None, scope_label="کل کارخانه",
                actual=actual, target=desired, ideal=ideal,
                deviation=(actual - desired) if (actual is not None and desired is not None) else None,
                efficiency_pct=_efficiency(code, actual, ideal),
            )
        )

    # --- Per-machine KPIs ---
    for machine in DimMachine.objects.all():
        r = t.per_machine.get(machine.id)
        if r is None:
            continue
        avg = _div(r.output_units, r.active_shifts)
        util = _pct(r.active_shifts, days_in_period)
        for code, actual, desired, ideal in (
            ("machine_output", r.output_units, desired_output and per_shift * r.active_shifts, None),
            ("machine_output_per_shift", avg, per_shift, per_shift),
            ("machine_utilization", util, Decimal(100), Decimal(100)),
        ):
            rows.append(
                FactKPI(
                    period=period, kpi=catalog[code],
                    scope=KPIScope.MACHINE, scope_id=machine.id,
                    scope_label=machine.name_fa,
                    actual=actual, target=desired, ideal=ideal,
                    deviation=(actual - desired) if (actual is not None and desired is not None) else None,
                    efficiency_pct=_efficiency(code, actual, ideal),
                )
            )

    FactKPI.objects.bulk_create(rows)

    # A week's figures change its month's totals too.
    if period.parent_id:
        compute_period_kpis(period.parent, only_approved=only_approved)
    return len(rows)
