"""
گزارش سفارش‌ها — one reading of the rows and of everything that happened to
them, for the screen and for the Excel. Both come from `build`, so the file
never says something the page does not.
"""
from __future__ import annotations

from collections import defaultdict

from django.utils import timezone

from apps.core import jalali, xlsx
from apps.orders.models import CLOSED_STAGES, LineEvent, OrderSheet, Stage

A = LineEvent.Action
BACK = (A.REVISION, A.REJECTED)


def rep_of(line) -> str:
    """Whose order it is: the row's بازاریاب, else whoever entered it."""
    return line.marketer_name or str(line.sheet.created_by)


def sent_on(line):
    at = line.sheet.submitted_at
    return timezone.localtime(at).date() if at else None


def jday(d) -> str:
    return "%04d/%02d/%02d" % jalali.from_gregorian(d) if d else ""


def jtime(at) -> str:
    at = timezone.localtime(at)
    return f"{jday(at.date())} {at:%H:%M}"


def keep(lines, rep="", stage="", channel="", since=None, until=None) -> list:
    """The list's own filters. `stage` may be «back»: ever returned or rejected."""
    out = []
    for l in lines:
        day = sent_on(l)
        if rep and rep_of(l) != rep:
            continue
        if channel and l.sheet.channel != channel:
            continue
        if (since or until) and not day:
            continue
        if (since and day < since) or (until and day > until):
            continue
        if stage == "back":
            if not any(e.action in BACK for e in l.events.all()):
                continue
        elif stage and l.stage != stage:
            continue
        out.append(l)
    return out


def _days_to_sign(line) -> float | None:
    """From first sent to the CEO's signature."""
    events = list(line.events.all())
    start = next((e.at for e in events if e.action == A.SUBMITTED), None)
    end = next((e.at for e in reversed(events) if e.action == A.APPROVED and e.stage == Stage.CEO), None)
    return (end - start).total_seconds() / 86400 if start and end and end > start else None


def build(lines) -> dict:
    reps: dict[str, dict] = {}
    waits = defaultdict(list)
    stages = {s: {"stage": s, "label": Stage(s).label, "rows": 0, "rolls": 0} for s in Stage.values}
    channels: dict[str, dict] = {}
    events = []
    for l in lines:
        evs = list(l.events.all())
        name = rep_of(l)
        r = reps.setdefault(name, dict(rep=name, rows=0, rolls=0, open=0, done=0, back=0, returns=0,
                                       rejected=0, cancelled=0))
        r["rows"] += 1
        r["rolls"] += l.rolls
        r["open"] += l.stage not in CLOSED_STAGES
        for s in (Stage.DONE, Stage.REJECTED, Stage.CANCELLED):
            r[s.value] += l.stage == s
        r["returns"] += sum(e.action == A.REVISION for e in evs)
        r["back"] += any(e.action in BACK for e in evs)
        days = _days_to_sign(l)
        if days is not None:
            waits[name].append(days)
        c = channels.setdefault(l.sheet.channel, dict(
            channel=l.sheet.channel, label=l.sheet.get_channel_display(), rows=0, rolls=0))
        for box in (stages[l.stage], c):
            box["rows"] += 1
            box["rolls"] += l.rolls
        events += [(e, l) for e in evs]
    for name, r in reps.items():
        r["days_to_sign"] = round(sum(waits[name]) / len(waits[name]), 1) if waits[name] else None
    events.sort(key=lambda x: (x[0].at, x[0].id), reverse=True)
    return {
        "lines": lines,
        "reps": sorted(reps.values(), key=lambda r: -r["rows"]),
        "stages": [s for s in stages.values() if s["rows"]],
        "channels": sorted(channels.values(), key=lambda c: -c["rows"]),
        "events": events,
        "back": [(e, l) for e, l in events if e.action in BACK],
    }


def event_dict(e, l) -> dict:
    return {
        "id": e.id, "line": l.id, "sheet": l.sheet_id, "sheet_number": l.sheet.number, "row": l.row,
        "at": timezone.localtime(e.at).isoformat(), "action": e.action, "action_label": e.get_action_display(),
        "actor": str(e.actor or ""), "as_role": e.as_role, "note": e.note,
        "customer_name": l.customer_name, "rep": rep_of(l),
        "stage": l.stage, "stage_label": l.get_stage_display(),
    }


# -- Excel --------------------------------------------------------------------

EVENT_HEADS = ["زمان", "برگه", "ردیف", "کارشناس", "خریدار", "کالا", "اتفاق", "چه کسی", "سمت", "توضیح", "وضعیت الان"]
ROW_HEADS = [
    "برگه", "ردیف", "تاریخ ارسال", "کارشناس", "ثبت‌کننده", "کانال", "نوع", "کالا", "مشخصات", "کارتن",
    "تعداد کارتن", "در کارتن", "رول", "خریدار", "تسویه", "اولویت", "تحویل تا", "وضعیت", "دفعات برگشت",
    "انبار تهران", "انبار کارخانه", "تولید", "تولیدشده", "ارسال‌شده", "تحویل‌شده", "آخرین اتفاق", "توضیحات",
]


def _text(v):
    """Typed text must not open as a formula."""
    return "'" + v if isinstance(v, str) and v.startswith("=") else v


def _event_row(e, l) -> list:
    return [jtime(e.at), l.sheet.number, l.row, rep_of(l), l.customer_name, l.spec, e.get_action_display(),
            str(e.actor or ""), e.as_role, e.note, l.get_stage_display()]


def _line_row(l) -> list:
    p = l.progress()
    evs = list(l.events.all())
    last = f"{evs[-1].get_action_display()} {jtime(evs[-1].at)}" if evs else ""
    return [
        l.sheet.number, l.row, jday(sent_on(l)), rep_of(l), str(l.sheet.created_by),
        l.sheet.get_channel_display(), l.get_item_display(), l.product_label, l.spec, l.carton_type,
        l.cartons, l.per_carton, l.rolls, l.customer_name, l.settlement, l.get_priority_display(),
        jday(l.due_date), l.get_stage_display(), sum(e.action == A.REVISION for e in evs),
        l.qty_tehran, l.qty_factory, l.qty_produce, p["produced"], p["shipped"], p["delivered"], last, l.note,
    ]


def workbook(data: dict, sub: str):
    from openpyxl import Workbook
    from openpyxl.utils import get_column_letter

    wb = Workbook()

    def page(name, heading, headers, rows, total=None, numbers=(), formats=None):
        ws = xlsx.sheet(wb, name, first=len(wb.sheetnames) == 1 and wb.active.title == "Sheet")
        head = xlsx.title(ws, heading, sub, len(headers))
        rows = [[_text(v) for v in r] for r in rows]
        _, last, _ = xlsx.table(ws, head, headers, rows, total=total,
                                formats={**{i: xlsx.NUM for i in numbers}, **(formats or {})})
        ws.freeze_panes = ws.cell(row=head + 1, column=1)
        if rows:
            ws.auto_filter.ref = f"A{head}:{get_column_letter(len(headers))}{last}"

    cols = ["rows", "rolls", "open", "done", "back", "returns", "rejected", "cancelled"]
    page("کارشناسان", "گزارش سفارش‌ها به تفکیک کارشناس",
         ["کارشناس", "ردیف", "رول", "در جریان", "تحویل شد", "برگشتی یا ردشده", "دفعات برگشت", "رد شد", "لغو شد",
          "میانگین روز تا امضای مدیرعامل"],
         [[r["rep"], *(r[c] for c in cols), r["days_to_sign"]] for r in data["reps"]],
         total=["جمع", *(sum(r[c] for r in data["reps"]) for c in cols), None],
         numbers=range(1, 9), formats={9: xlsx.DEC})
    for name, key in (("وضعیت", "stages"), ("کانال", "channels")):
        page(name, f"سفارش‌ها به تفکیک {name}", [name, "ردیف", "رول"],
             [[x["label"], x["rows"], x["rolls"]] for x in data[key]],
             total=["جمع", sum(x["rows"] for x in data[key]), sum(x["rolls"] for x in data[key])], numbers=(1, 2))
    page("ردیف‌ها", "همه‌ی ردیف‌های سفارش", ROW_HEADS, [_line_row(l) for l in data["lines"]],
         numbers=(10, 11, 12, 18, 19, 20, 21, 22, 23, 24))
    page("برگشتی و ردشده", "ردیف‌های برگشتی و ردشده، با دلیل", EVENT_HEADS,
         [_event_row(e, l) for e, l in data["back"]])
    page("اتفاقات", "همه‌ی اتفاقات، تازه‌ترین اول", EVENT_HEADS, [_event_row(e, l) for e, l in data["events"]])
    return wb


def describe(p: dict) -> str:
    """The filters in words, under every sheet's title."""
    stage = "برگشتی یا ردشده" if p["stage"] == "back" else Stage(p["stage"]).label if p["stage"] else ""
    channel = dict(OrderSheet._meta.get_field("channel").choices).get(p["channel"], "")
    bits = [p["rep"], stage, channel,
            f"از {jday(p['since'])}" if p["since"] else "", f"تا {jday(p['until'])}" if p["until"] else ""]
    return " · ".join(b for b in bits if b) or "همه‌ی سفارش‌ها"
