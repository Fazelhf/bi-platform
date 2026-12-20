"""
Which cost rows a period's totals read.

Costs are entered once a month and stored on the month itself. Older months
also carry them on their weeks or days, once per shift. A period's costs are
whatever sits on it or anywhere under it: the month gathers everything, a
week or a day only what was entered for it.
"""
from apps.core.models import DimPeriod
from apps.production.models import FactProductionCost, Shift


def cost_period_ids(period: DimPeriod) -> list[int]:
    ids, level = [], [period.id]
    while level:  # a level at a time: month, its weeks, their days
        ids += level
        level = list(DimPeriod.objects.filter(parent_id__in=level).values_list("id", flat=True))
    return ids


def costs_for(period: DimPeriod):
    return FactProductionCost.objects.filter(period_id__in=cost_period_ids(period))


def month_costs(month: DimPeriod, categories) -> list[dict]:
    """The month's figure per category, as the form's «هزینه‌های ماه» shows it."""
    amount: dict[int, object] = {}
    notes: dict[int, list[str]] = {}
    for c in costs_for(month):
        amount[c.category_id] = amount.get(c.category_id, 0) + c.amount_rial
        if c.description.strip() and c.description.strip() not in notes.get(c.category_id, []):
            notes.setdefault(c.category_id, []).append(c.description.strip())
    return [
        {"category": c.id, "category_code": c.code, "category_name": c.name_fa,
         "amount_rial": str(amount.get(c.id, 0)),
         "description": "؛ ".join(notes.get(c.id, []))}
        for c in categories
    ]


def save_month_costs(month: DimPeriod, rows: list[dict]) -> None:
    """
    One row per category on the month. Whatever an older form left on the
    month's weeks and days, or on the night shift, is folded into it (the form
    showed their sum), so nothing is counted twice.
    """
    ids = cost_period_ids(month)
    for r in rows:
        FactProductionCost.objects.filter(period_id__in=ids, category_id=r["category"]).exclude(
            period=month, shift=Shift.DAY,
        ).delete()
        FactProductionCost.objects.update_or_create(
            period=month, category_id=r["category"], shift=Shift.DAY,
            defaults={"amount_rial": r.get("amount_rial") or 0,
                      "description": (r.get("description") or "").strip()},
        )
