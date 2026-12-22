"""
API for سفارش و تولید. Thin: shape checks here, rules in `workflow`.
"""
from __future__ import annotations

import re
from collections import Counter as Tally
import uuid
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Count, Prefetch, Q, Sum
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.orders import planning, report, roles, workflow
from apps.orders.models import (
    CHANNELS, CLOSED_STAGES, EDITABLE_STAGES, PRIVATE_CHANNEL, REVIEW_STAGES, Dispatch, Item, JobOutput, LineEvent,
    OrderLine, OrderSheet, Priority, ProductionJob, ProductionRun, Source, Stage, bought_q, tidy_counter,
)
from apps.sales.models import SalesChannel
from apps.core.models import Notification

User = get_user_model()

SALES_DEPTS = {"sales_team", "sales_org", "sales_b2b"}


def can_use(user) -> bool:
    from apps.accounts.modules import _orders, allows

    return allows(user, "orders", _orders(user))


def can_create(user) -> bool:
    """Sales file the orders; مدیر پشتیبانی may enter one too — it then goes to
    the مدیر فروش of its channel like any other. مدیرعامل: «فروش نمابر مهر» only."""
    return files_for_sales(user) or roles.sees_private(user)


def files_for_sales(user) -> bool:
    return user.department in SALES_DEPTS or roles.is_support(user)


class OrdersAccess(BasePermission):
    message = "بخش سفارش و تولید برای شما باز نیست."

    def has_permission(self, request, view):
        return can_use(request.user)


class Base(APIView):
    permission_classes = [OrdersAccess]


# -- reading ------------------------------------------------------------------

def visible_sheets(user, demo: bool | None = False):
    """`demo`: False = real sheets only (the default everywhere), True = the
    demo ones only, None = both (opening one sheet by its id)."""
    from apps.accounts.modules import orders_scope

    qs = OrderSheet.objects.all()
    if demo is not None:
        qs = qs.filter(is_demo=demo)
    qs = qs.exclude(pk__in=roles.hidden_private(user))
    # A draft is its writer's alone until it is sent.
    qs = qs.filter(~Q(number="") | Q(created_by=user))
    if roles.sees_everything(user):
        return qs
    scope = orders_scope(user)
    if scope == "all":
        return qs
    # Whatever the scope: what they filed, and what waits for their signature
    # as مدیر فروش — a sheet they must sign cannot be one they cannot open.
    mine = Q(created_by=user) | Q(sales_manager=user)
    if scope == "channel":
        mine |= Q(channel__in=roles.own_channels(user))
    return qs.filter(mine)


def _reach(user, sheet: OrderSheet) -> None:
    """A private sheet does not exist for anyone else, whatever id they send."""
    if sheet.private and roles.hidden_private(user).filter(pk=sheet.pk).exists():
        raise Http404


def _get_line(request, pk) -> OrderLine:
    line = get_object_or_404(OrderLine.objects.select_related("sheet"), pk=pk)  # any sheet: `_reach` decides
    _reach(request.user, line.sheet)
    return line


def _get_dispatch(request, pk) -> Dispatch:
    d = get_object_or_404(Dispatch.objects.select_related("line", "line__sheet"), pk=pk)
    _reach(request.user, d.line.sheet)
    return d


def _d(v):
    """ISO date, or local wall-clock datetime (the screen reads «ساعت» off it)."""
    if not v:
        return None
    if hasattr(v, "tzinfo") and getattr(v, "hour", None) is not None and timezone.is_aware(v):
        v = timezone.localtime(v)
    return v.isoformat()


def _user(u):
    return {"id": u.pk, "name": str(u)} if u else None


def job_dict(j: ProductionJob, with_line=False) -> dict:
    runs = list(j.runs.all())
    outputs = [o for o in j.outputs.all() if not o.voided_at]
    # The order's page wants one line and one day: the first run, and by when
    # it is all made — the promised date, or the last run if that is later.
    first = runs[0] if runs else None
    until = max([x for x in (j.planned_date, *(x.date for x in runs)) if x], default=None)
    out = {
        "id": j.id, "number": j.number, "plan_no": j.plan_no, "process": j.process,
        "qty": j.qty, "status": j.status,
        "status_label": j.status_label, "machine": first and first.machine_id,
        "machine_name": str(first.machine) if first else "",
        "planned_date": _d(until), "sequence": first.sequence if first else 0,
        "started_at": _d(j.started_at), "finished_at": _d(j.finished_at),
        "note": j.note, "produced": sum(o.qty for o in outputs), "has_runs": bool(runs),
        "outputs": [
            {"id": o.id, "date": _d(o.date), "qty": o.qty, "shift": planning.shift_label(o.shift), "note": o.note,
             "by": planning.name_of(o.created_by)}
            for o in outputs
        ],
    }
    if with_line:
        out["line"] = line_brief(j.line) if j.line_id else None
    return out


def _load_can(d: Dispatch, sheet: OrderSheet, hats: roles.Hats) -> list[str]:
    """The buttons this person gets on this load."""
    undo = ["undo"] if hats.user.is_superuser and workflow.load_before(d, sheet) else []
    return _load_steps(d, sheet, hats) + undo


def _load_steps(d: Dispatch, sheet: OrderSheet, hats: roles.Hats) -> list[str]:
    edit = ["edit"] if hats.ships(d.source) else []
    if d.status == Dispatch.Status.SHIPPED:
        return ["deliver", *edit] if edit or sheet.created_by_id == hats.user.pk else []
    if d.status == Dispatch.Status.DELIVERED:
        return edit
    if d.status != Dispatch.Status.READY:
        return []
    if d.release == Dispatch.Release.OK:
        return ["ship"] if hats.ships(d.source) else []
    return ["release"] if hats.releases(sheet) else []


def dispatch_dict(d: Dispatch, with_line=False, hats: roles.Hats | None = None, sheet=None) -> dict:
    out = {
        "id": d.id, "source": d.source, "source_label": d.get_source_display(),
        "from_production": d.from_production, "qty": d.qty, "status": d.status,
        "status_label": d.get_status_display(), "planned_on": _d(d.planned_on),
        "release": d.release, "release_label": d.get_release_display(), "hold_note": d.hold_note,
        "can": _load_can(d, sheet or d.line.sheet, hats) if hats else [],
        "shipped_on": _d(d.shipped_on),
        "delivered_on": _d(d.delivered_on), "carrier": d.carrier, "note": d.note,
        "created_at": _d(d.created_at),
    }
    if with_line:
        out["line"] = line_brief(d.line)
    return out


def line_brief(l: OrderLine) -> dict:
    return {
        "id": l.id, "bought": l.bought, "on_plan": l.on_plan, "sheet": l.sheet_id, "sheet_number": l.sheet.number, "is_demo": l.sheet.is_demo, "row": l.row,
        "spec": l.spec, "title": l.title, "other_size": l.other_size, "product_label": l.product_label, "rolls": l.rolls,
        "customer_name": l.customer_name, "marketer_name": l.marketer_name,
        "priority": l.priority, "priority_label": l.get_priority_display(),
        "due_date": _d(l.due_date), "stage": l.stage, "stage_label": l.get_stage_display(),
        "print_text": l.print_text, "carton_type": l.carton_type,
        "per_carton": l.per_carton, "cartons": l.cartons,
    }


def ready_by(l: OrderLine) -> date | None:
    """By when what is still to be made will be ready: the factory's answer on
    the row, or its last نوبت on برنامه تولید if that is later or all it gave."""
    if l.stage != Stage.EXECUTION:
        return None
    return max((x for j in l.jobs.all()
                if j.process == ProductionJob.Process.SLITTING and j.status in ProductionJob.OPEN
                for x in (j.planned_date, *(r.date for r in j.runs.all())) if x), default=None)


def parts(l: OrderLine) -> list[dict]:
    """
    What is still to be made (or, bought in, to arrive), part by part: how
    many, and by when — «۲٬۰۰۰ تا ۲۹ آذر، ۸۰۰ تا ۳۰ آذر», never the whole on the
    last day.

    Each نوبت that has not been recorded is a part of its target. What no
    نوبت covers is `planned: False`: it has the promised
    date if that is not before the last of them, and otherwise no date at all
    — which is said, not guessed.
    """
    job = next((j for j in l.jobs.all() if j.process == ProductionJob.Process.SLITTING
                and j.status in ProductionJob.OPEN), None)
    if l.stage != Stage.EXECUTION or job is None or job.status == ProductionJob.Status.QUEUED:
        return []
    today = timezone.localdate()
    made = Tally()
    for o in job.outputs.all():
        if not o.voided_at:
            made[o.run_id] += o.qty
    left = max(job.qty - sum(made.values()), 0)
    # A past نوبت with a figure is over, even if it fell short of its target.
    runs = [r for r in job.runs.all() if r.date >= today or not made[r.pk]]
    out = []

    def add(qty, day, night=False, planned=True):
        nonlocal left
        qty = min(qty, left)
        if qty <= 0:
            return
        left -= qty
        same = next((p for p in out if (p["date"], p["night"], p["planned"]) == (day, night, planned)), None)
        if same:
            same["qty"] += qty
        else:
            out.append({"qty": qty, "date": day, "night": night, "planned": planned})

    whole = [r for r in runs if not r.target_qty]
    for r in runs:
        if r.target_qty:
            add(r.target_qty - made[r.pk], r.date, r.shift == "night")
    if whole:  # no target: whatever is left, by the last of them
        add(left, whole[-1].date, whole[-1].shift == "night")
    last = max((p["date"] for p in out), default=None)
    promised = job.planned_date
    add(left, promised if promised and (last is None or promised >= last) else None,
        planned=not l.on_plan)
    out.sort(key=lambda p: (p["date"] is None, p["date"] or today, p["night"]))
    for p in out:
        # The day itself is not late, and a night shift ends the next morning.
        p["late"] = bool(p["date"]) and p["date"] + timedelta(days=int(p["night"])) < today
    return out


def track_label(l: OrderLine, p: dict, todo_parts: list[dict] | None = None) -> str:
    """One phrase for where an approved row is: what anyone asks first."""
    if l.stage != Stage.EXECUTION:
        return l.get_stage_display()
    jobs = [j for j in l.jobs.all() if j.process == ProductionJob.Process.SLITTING]
    open_jobs = [j for j in jobs if j.status in ProductionJob.OPEN]
    ready = [d for d in l.dispatches.all() if d.status == Dispatch.Status.READY]
    waiting = sum(d.qty for d in ready if d.release == Dispatch.Release.WAITING)
    # No نوبت yet, whatever was promised.
    unplanned = sum(j.qty for j in open_jobs if not j.runs.all()) if l.on_plan and not p["produced"] else 0
    if unplanned:
        return (f"{waiting} رول آماده؛ منتظر تأیید مدیر فروش · {unplanned} رول دیگر بدون برنامه" if waiting
                else "منتظر برنامه‌ریزی کارخانه")
    if any(j.status == ProductionJob.Status.QUEUED for j in open_jobs) and not l.on_plan:
        return "پشتیبانی هنوز سفارش نداده" if l.bought else "منتظر پاسخ کارخانه"
    coming = parts(l) if todo_parts is None else todo_parts
    left = sum(x["qty"] for x in coming)
    if waiting:
        if left:  # one part is ready; the row is not
            return f"{waiting} رول آماده؛ منتظر تأیید مدیر فروش · {left} رول دیگر مانده"
        got = l.bought and any(d.from_production for d in ready)
        return ("تأمین شد، " if got else "") + "آماده؛ منتظر تأیید مدیر فروش"
    days = [x["date"] for x in coming]
    if l.bought and open_jobs:
        got = f" ({p['produced']} از {p['to_produce']} رسیده)" if p["produced"] else ""
        return (f"سفارش داده شد؛ می‌رسد تا {workflow.jdate(max(days))}{got}" if days and all(days)
                else f"سفارش داده شد؛ زمان رسیدن معلوم نیست{got}")
    if any(j.status == ProductionJob.Status.RUNNING for j in open_jobs) and left:
        return f"در حال تولید ({p['produced']} از {p['to_produce']})"
    if open_jobs and left:
        if not days or not any(days):
            return "در برنامه تولید"
        if not all(x["planned"] for x in coming):
            planned = sum(x["qty"] for x in coming if x["planned"])
            return "منتظر برنامه‌ریزی کارخانه" if not planned else f"فقط {planned} از {left} رول برنامه‌ریزی شده"
        by = workflow.jdate(max(days))
        return f"تولید تا {by}" if len(coming) == 1 else f"تولید در {len(coming)} پارت، آخری تا {by}"
    short = workflow.shortage(l)
    if short:
        return f"کسری {'تأمین' if l.bought else 'تولید'} ({short} رول)"
    if p["shipped"] > p["delivered"]:
        return "ارسال شد، در راه"
    if any(d.release == Dispatch.Release.HELD for d in ready):
        return "آماده؛ مدیر فروش نگه داشته"
    if ready and all(d.planned_on for d in ready):
        return f"ارسال در {workflow.jdate(max(d.planned_on for d in ready))}"
    return "آماده ارسال" if l.sheet.private else "ارسال تأیید شد"


def line_dict(l: OrderLine, user, detail=False, hats: roles.Hats | None = None) -> dict:
    hats = hats or roles.Hats(user)
    p, coming = l.progress(), parts(l)
    out = {
        **line_brief(l),
        "product": l.product_id, "item": l.item, "item_label": l.get_item_display(),
        "width_mm": l.width_mm, "length_m": l.length_m, "height_mm": l.height_mm,
        "label_rows": l.label_rows, "labels_per_roll": l.labels_per_roll,
        "grammage": l.grammage, "paper_type": l.paper_type, "print_type": l.print_type,
        "customer": l.customer_id, "marketer": l.marketer_id, "settlement": l.settlement,
        "note": l.note, "stage_since": _d(l.stage_since),
        "allocation": {"factory": l.qty_factory, "tehran": l.qty_tehran, "produce": l.qty_produce},
        "progress": p, "track_label": track_label(l, p, coming), "shortage": workflow.shortage(l),
        "parts": [{**x, "date": _d(x["date"])} for x in coming],
        "ready_by": _d(ready_by(l)), "qty_waived": l.qty_waived,
        "waiting_for": hats.signers(l) if l.stage in REVIEW_STAGES else [],
        "my_role": workflow.acting_role(user, l) if l.stage in REVIEW_STAGES else None,
        "todo": workflow.todo(l, hats), "can_make": hats.supplies(l), "can_finish": hats.closes(l), "can_decide": hats.support,
        "submitted_at": _d(l.sheet.submitted_at), "rep": report.rep_of(l), "channel": l.sheet.channel,
        "returns": sum(e.action == LineEvent.Action.REVISION for e in l.events.all()),
        "was_back": any(e.action in report.BACK for e in l.events.all()),
        "created_by_name": str(l.sheet.created_by), "channel_label": l.sheet.get_channel_display(),
        # مدیر سامانه may change a row wherever it is, and send it back.
        "editable": user.is_superuser or (l.stage in EDITABLE_STAGES and l.sheet.created_by_id == user.pk),
        "back_to": [{"value": s, "label": workflow.BACK_LABEL[s]} for s in workflow.back_stages(l)]
        if user.is_superuser else [],
        "can_cancel": l.stage not in CLOSED_STAGES and (
            (l.sheet.created_by_id == user.pk and l.stage != Stage.EXECUTION)
            or hats.ceo or hats.support or user.is_superuser
        ),
    }
    if detail:
        out["events"] = [
            {"id": e.id, "action": e.action, "action_label": e.label(l),
             "stage": e.stage, "actor": str(e.signer or ""), "as_role": e.as_role,
             "actor_id": e.signer.pk if e.signer else None,
             "note": e.note, "changes": e.changes, "at": _d(e.at)}
            for e in l.events.all()
        ]
        out["jobs"] = [job_dict(j) for j in l.jobs.all()]
        out["dispatches"] = [dispatch_dict(d, hats=hats, sheet=l.sheet) for d in l.dispatches.all()]
    return out


def sheet_summary(s: OrderSheet) -> dict:
    lines = list(s.lines.all())
    stages = Tally(l.stage for l in lines)
    return {
        "id": s.id, "number": s.number, "is_demo": s.is_demo, "form": s.form, "form_label": s.get_form_display(),
        "channel": s.channel,
        "channel_label": s.get_channel_display(), "created_by": _user(s.created_by),
        "sales_manager": _user(s.sales_manager), "submitted_at": _d(s.submitted_at),
        "created_at": _d(s.created_at), "note": s.note, "line_count": len(lines),
        "rolls": sum(l.rolls for l in lines),
        "customers": sorted({l.customer_name for l in lines if l.customer_name}),
        "stages": [{"stage": k, "label": Stage(k).label, "count": v} for k, v in stages.items()],
    }


def _sheet_qs():
    return OrderSheet.objects.select_related("created_by", "sales_manager").prefetch_related(
        Prefetch("lines", queryset=OrderLine.objects.select_related("sheet", "sheet__sales_manager"))
    )


_JOB_PARTS = (
    Prefetch("outputs", queryset=JobOutput.objects.select_related("created_by")),
    Prefetch("runs", queryset=ProductionRun.objects.select_related("machine")),
)


def _line_qs():
    return OrderLine.objects.select_related(
        "sheet", "sheet__created_by", "sheet__sales_manager", "product", "customer", "marketer"
    ).prefetch_related(
        Prefetch("events", queryset=LineEvent.objects.select_related("actor")),
        Prefetch("jobs", queryset=ProductionJob.objects.prefetch_related(*_JOB_PARTS)),
        "dispatches",
    )


# -- writing ------------------------------------------------------------------

_FK = {"product": ("crm", "Product"), "customer": ("crm", "Customer")}


def _clean_line(data: dict) -> dict:
    """The request's row → model values (ids to objects, '' to None)."""
    from django.apps import apps

    out = {}
    for f in workflow.EDIT_FIELDS:
        if f not in data:
            continue
        v = data[f]
        if f in _FK:
            v = apps.get_model(*_FK[f]).objects.filter(pk=v).first() if v else None
        elif f == "marketer":
            v = User.objects.filter(pk=v).first() if v else None
        elif f == "item":
            v = v if v in Item.values else Item.ROLL
        elif f in {"width_mm", "length_m", "height_mm", "label_rows", "labels_per_roll", "grammage", "per_carton", "cartons", "rolls"}:
            try:
                v = int(v) if v not in (None, "") else (0 if f == "rolls" else None)
            except (TypeError, ValueError):
                raise ValidationError({f: "عدد وارد کنید."})
            if v is not None and v < 0:
                raise ValidationError({f: "عدد منفی مجاز نیست."})
        elif f == "due_date":
            v = date.fromisoformat(v) if v else None
        elif f == "priority":
            v = v if v in Priority.values else Priority.NORMAL
        else:
            v = (v or "").strip() if isinstance(v, str) or v is None else v
        out[f] = v
    return out


def _write_lines(sheet: OrderSheet, rows: list, user) -> None:
    allowed = {Item.ROLL} if sheet.form == OrderSheet.Form.ROLL else {Item.LABEL, Item.RIBBON}
    default = Item.ROLL if sheet.form == OrderSheet.Form.ROLL else Item.LABEL

    def clean(data):
        out = _clean_line(data)
        if out.get("item") not in allowed:
            out["item"] = default
        return out

    keep = set()
    nxt = (max([l.row for l in sheet.lines.all()] or [0]) + 1)
    for data in rows:
        lid = data.get("id")
        if lid:
            line = sheet.lines.filter(pk=lid).first()
            if not line:
                raise ValidationError("ردیف پیدا نشد.")
            keep.add(line.pk)
            if line.stage not in EDITABLE_STAGES:
                if user.is_superuser and len(data) > 1:
                    workflow.admin_edit(line, user, clean(data))
                continue  # signed rows are changed by their signers, not here
            changes = workflow.apply_edits(line, clean(data))
            if changes:
                line.save()
                if line.stage != Stage.DRAFT:
                    workflow.log(line, LineEvent.Action.EDITED, user, "ثبت‌کننده", changes=changes)
        else:
            line = OrderLine(sheet=sheet, row=nxt, stage=Stage.DRAFT, stage_since=timezone.now())
            nxt += 1
            workflow.apply_edits(line, clean(data))
            line.save()
            workflow.log(line, LineEvent.Action.CREATED, user, "ثبت‌کننده")
            keep.add(line.pk)
    # Rows dropped from the form go — but only drafts; a sent row is cancelled instead.
    sheet.lines.filter(stage=Stage.DRAFT).exclude(pk__in=keep).delete()
    for i, line in enumerate(sheet.lines.order_by("row", "id"), start=1):
        if line.row != i:
            line.row = i
            line.save(update_fields=["row"])


class OrdersOrPlan(BasePermission):
    message = "بخش سفارش‌ها برای شما باز نیست."

    def has_permission(self, request, view):
        return can_use(request.user) or can_plan(request.user)


class MeView(Base):
    permission_classes = [OrdersOrPlan]

    def get(self, request):
        u = request.user
        return Response({
            "can_create": can_create(u),
            "channels": [{"value": c, "label": dict(CHANNELS)[c]} for c in open_channels(u)]
            if can_create(u) else [],
            # Theirs if they sell in one; null = follow the rows' بازاریاب.
            "channel": own_channel(u),
            "is_ceo": roles.is_ceo(u), "is_support": roles.is_support(u),
            "is_factory": roles.is_factory(u),
            "can_plan": can_plan(u), "rights": planning.rights(u),
            "sales_manager": _user(roles.sales_manager_for(u)) if can_create(u) else None,
            # Who signs first, per channel the sheet can be in.
            "sales_managers": {c: None if c == PRIVATE_CHANNEL else _user(roles.sales_manager_for(u, c))
                               for c in open_channels(u)}
            if can_create(u) else {},
            "sees_all": roles.sees_everything(u), "sees_private": roles.sees_private(u),
        })


PRESETS = {
    "paper_type": ["حرارتی", "تحریر", "کاربنلس"],
    "print_type": ["ساده", "چاپی", "بلک"],
    "carton_type": ["سفید عمومی", "قهوه‌ای", "اختصاصی"],
    "settlement": ["نقد", "چک ۳۰ روزه", "چک ۶۰ روزه", "۶۰ روزه", "۹۰ روزه"],
}
#: «فرم لیبل»: the face stock of a label, the ink of a ribbon.
LABEL_PRESETS = {"label": ["کاغذی", "حرارتی", "صدفی"], "ribbon": ["وکس", "وکس رزین", "رزین"]}


def open_channels(user) -> list[str]:
    """A seller's own channel first, then the others they may enter a sheet
    in: the sheet then goes to *that* channel's مدیر فروش. «فروش نمابر مهر»
    comes last, for the two people it is open to."""
    private = [PRIVATE_CHANNEL] if roles.sees_private(user) else []
    if not files_for_sales(user):
        return private
    base = [SalesChannel.TEAM.value, SalesChannel.B2B.value, SalesChannel.ORGANIZATIONAL.value]
    mine = roles.channels_for(user)
    if len(mine) > 1:
        return base + private
    return mine + [c for c in base if c not in mine] + private


def own_channel(user) -> str | None:
    """The one they sell in, or the only one open to them."""
    mine = roles.channels_for(user) if files_for_sales(user) else open_channels(user)
    return mine[0] if len(mine) == 1 else None


class OptionsView(Base):
    permission_classes = [OrdersOrPlan]

    def get(self, request):
        from apps.production.models import DimMachine

        presets = {}
        rows = OrderLine.objects.exclude(sheet__in=roles.hidden_private(request.user))
        for f, base in PRESETS.items():
            used = [v for v in rows.exclude(**{f: ""}).values_list(f, flat=True)
                    .order_by(f).distinct()[:30]]
            presets[f] = list(dict.fromkeys(base + used))
        marketers = User.objects.filter(is_active=True, department__in=SALES_DEPTS).order_by("display_name_fa")
        return Response({
            "machines": [{"id": m.id, "name": m.name_fa, "kind": m.kind}
                         for m in DimMachine.objects.filter(is_active=True)],
            "priorities": [{"value": v, "label": l} for v, l in Priority.choices],
            "stages": [{"value": v, "label": l} for v, l in Stage.choices],
            "sources": [{"value": v, "label": l} for v, l in Source.choices],
            "presets": presets,
            "label_presets": LABEL_PRESETS,
            "marketers": [{"id": u.id, "name": str(u), "channels": roles.channels_for(u)} for u in marketers],
            "grammages": [48, 55, 60, 65, 70, 80],
        })


_FA = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩يك", "01234567890123456789یک")
_SIZE = re.compile(r"(\d{2,3})\s*[-×x*\s]\s*(\d{1,3})")


def _norm(s: str) -> str:
    return (s or "").translate(_FA)


def _parse_size(name: str):
    m = _SIZE.search(_norm(name))
    if not m:
        return None, None
    a, b = int(m.group(1)), int(m.group(2))
    # «240 - 79» and «79 - 240» both appear; width is the roll's narrow side
    # in the catalogue's usual sizes (44…110 mm).
    if a > 120 and b <= 120:
        a, b = b, a
    return a, b


_ROWS = {"تک": 1, "یک": 1, "دو": 2, "سه": 3, "چهار": 4}


def _parse_label(name: str) -> dict:
    """«لیبل 25*12 - کاغذی - 4 ردیف - 10000 - ساده» / «ریبون - 300*110 - وکس»."""
    n = _norm(name)
    ribbon = "ریبون" in n
    out = {"item": Item.RIBBON if ribbon else Item.LABEL, "width_mm": None, "length_m": None,
           "height_mm": None, "label_rows": None, "labels_per_roll": None, "paper_type": ""}
    m = re.search(r"(\d{2,3})\s*[*×x]\s*(\d{2,3})", n)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        if ribbon:  # the length (75, 300, 450 m) may come first
            out["width_mm"], out["length_m"] = (b, a) if a >= 200 else (a, b)
        else:
            out["width_mm"], out["height_mm"] = a, b
        n = n[:m.start()] + " " + n[m.end():]
    r = re.search(r"(تک|یک|دو|سه|چهار|\d)\s*ردیف", n)
    if r:
        out["label_rows"] = _ROWS.get(r.group(1)) or int(r.group(1))
    c = re.search(r"\d{3,5}", n)
    if c and not ribbon:
        out["labels_per_roll"] = int(c.group())
    out["paper_type"] = next((v for v in sorted(LABEL_PRESETS[out["item"]], key=len, reverse=True) if v in n), "")
    return out


class ProductsView(Base):
    """Search the catalogue. «رول ۷۹ ۲۴» finds 79×240; each hit carries its
    spec and what the last order of that same product used, to prefill the row."""

    def get(self, request):
        from apps.crm.models import Product

        q = _norm(request.query_params.get("q", "")).replace("رول", " ")
        terms = [t for t in re.split(r"[\s\-×x*]+", q) if t]
        qs = Product.objects.filter(dataset="real", is_active=True).select_related("sales2_profile")
        hits = []
        seen = set()
        label_form = request.query_params.get("form") == OrderSheet.Form.LABEL
        for p in qs:
            name = _norm(p.name_fa)
            # Each form offers its own goods; a جمبو is raw stock, never ordered.
            if label_form != ("لیبل" in name or "ریبون" in name) or (label_form and "جمبو" in name):
                continue
            if any(t not in name for t in terms):
                continue
            if label_form:
                key = re.sub(r"\s+", "", name)
                if key not in seen:
                    seen.add(key)
                    hits.append({"id": p.id, "label": p.name_fa, **_parse_label(p.name_fa),
                                 "print_type": "چاپی" if "چاپ" in name else "ساده"})
                continue
            prof = getattr(p, "sales2_profile", None)
            w, ln = (prof.width_mm, prof.length_m) if prof and prof.width_mm else _parse_size(p.name_fa)
            printed = bool(prof and prof.is_printed) or "چاپ" in name
            key = (w, ln, printed, re.sub(r"\s+", "", name))
            if key in seen:
                continue  # آرپا brought the same product in twice
            seen.add(key)
            hits.append({"id": p.id, "label": p.name_fa, "width_mm": w, "length_m": ln,
                         "print_type": "چاپی" if printed else "ساده"})
        # Exact size first, then shorter names (the plain product before variants).
        def rank(h):
            starts = 0 if terms and h["width_mm"] and str(h["width_mm"]) == terms[0] else 1
            return (starts, h["width_mm"] or 999, h["length_m"] or 999, len(h["label"]))
        hits.sort(key=rank)
        hits = hits[:25]
        for h in hits:
            # The very same product only: a وینکور must not take a بنکیت's paper
            # or carton. By name too, since آرپا holds some products twice.
            last = OrderLine.objects.filter(Q(product_id=h["id"]) | Q(product_label=h["label"]), sheet__is_demo=False) \
                .exclude(stage=Stage.DRAFT).exclude(sheet__channel=PRIVATE_CHANNEL).order_by("-id").first()
            h["last"] = {
                "grammage": last.grammage, "paper_type": last.paper_type,
                "carton_type": last.carton_type, "per_carton": last.per_carton,
            } if last else None
        return Response(hits)


class CustomersView(Base):
    def get(self, request):
        from apps.crm.models import Customer

        q = (request.query_params.get("q") or "").strip()
        qs = Customer.objects.filter(dataset="real")
        if q:
            for t in q.split():
                qs = qs.filter(Q(name_fa__icontains=t) | Q(city__icontains=t) | Q(code__icontains=t))
        rows = qs.select_related("owner").order_by("name_fa")[:20]
        return Response([
            {"id": c.id, "name": c.name_fa, "city": c.city, "owner": c.owner_id,
             "owner_name": str(c.owner or ""), "payment_terms": c.payment_terms}
            for c in rows
        ])


class SheetListView(Base):
    def get(self, request):
        p = request.query_params
        qs = visible_sheets(request.user, demo=p.get("demo") == "1")
        if p.get("mine"):
            qs = qs.filter(created_by=request.user)
        if p.get("stage"):
            qs = qs.filter(lines__stage=p["stage"]).distinct()
        if p.get("channel"):
            qs = qs.filter(channel=p["channel"])
        if p.get("q"):
            q = p["q"].strip()
            qs = qs.filter(Q(number__icontains=q) | Q(lines__customer_name__icontains=q)
                           | Q(lines__product_label__icontains=q) | Q(note__icontains=q)).distinct()
        qs = _sheet_qs().filter(pk__in=qs.values("pk"))[:300]
        return Response([sheet_summary(s) for s in qs])

    @transaction.atomic
    def post(self, request):
        u = request.user
        if not can_create(u):
            raise PermissionDenied("ثبت سفارش با کارشناسان و مدیران فروش و مدیر پشتیبانی است.")
        data = request.data
        channel = data.get("channel") or open_channels(u)[0]
        if channel not in open_channels(u):
            raise ValidationError({"channel": "کانال نامعتبر است."})
        sheet = OrderSheet.objects.create(channel=channel, created_by=u, note=data.get("note", "")[:300],
                                          form=_form(data),
                                          is_demo=bool(data.get("is_demo")))
        _write_lines(sheet, data.get("lines") or [], u)
        if not data.get("channel"):
            settle_channel(sheet, u)
        if data.get("submit"):
            workflow.submit(sheet, u)
        return Response(sheet_detail(sheet.pk, u), status=201)


def _form(data) -> str:
    return OrderSheet.Form.LABEL if data.get("form") == OrderSheet.Form.LABEL else OrderSheet.Form.ROLL


def settle_channel(sheet: OrderSheet, user) -> None:
    """No channel chosen: the seller's own, or — someone outside sales
    entering for a کارشناس — the channel of the rows' بازاریاب."""
    if sheet.private or len(roles.channels_for(user)) == 1:
        return
    marketer = next((l.marketer for l in sheet.lines.select_related("marketer").order_by("row")
                     if l.marketer_id), None)
    theirs = roles.channels_for(marketer) if marketer else []
    if len(theirs) == 1 and theirs[0] != sheet.channel:
        sheet.channel = theirs[0]
        sheet.save(update_fields=["channel"])


def sheet_detail(pk, user) -> dict:
    s = get_object_or_404(_sheet_qs(), pk=pk)
    lines = _line_qs().filter(sheet=s)
    hats = roles.Hats(user)
    signers = set(LineEvent.objects.filter(line__sheet=s, action="approved").values_list("actor_id", flat=True))
    return {**sheet_summary(s), "lines": [line_dict(l, user, detail=True, hats=hats) for l in lines],
            # Each signer's handwritten signature, once — for the printed form.
            "signatures": {str(pk): img for pk, img in User.objects.filter(pk__in=signers, signature_active=True, is_superuser=False)
                           .exclude(signature_image="").values_list("pk", "signature_image")},
            "editable": user.is_superuser
            or (s.created_by_id == user.pk and any(l.stage in EDITABLE_STAGES for l in s.lines.all()))}


class SheetDetailView(Base):
    def _get(self, request, pk):
        return get_object_or_404(visible_sheets(request.user, demo=None), pk=pk)

    def get(self, request, pk):
        self._get(request, pk)
        return Response(sheet_detail(pk, request.user))

    @transaction.atomic
    def patch(self, request, pk):
        s = self._get(request, pk)
        if s.created_by_id != request.user.pk and not request.user.is_superuser:
            raise PermissionDenied("فقط ثبت‌کننده برگه را ویرایش می‌کند.")
        data = request.data
        if "note" in data:
            s.note = (data["note"] or "")[:300]
        if data.get("channel") in open_channels(request.user) and not s.number:
            s.channel = data["channel"]
        elif request.user.is_superuser and s.number and data.get("channel") not in (None, "", s.channel):
            workflow.move_channel(s, data["channel"])
        if "is_demo" in data and not s.number:
            s.is_demo = bool(data["is_demo"])
        s.save()
        if "lines" in data:
            _write_lines(s, data["lines"], request.user)
        if data.get("submit"):
            workflow.submit(s, request.user)
        return Response(sheet_detail(pk, request.user))

    @transaction.atomic
    def delete(self, request, pk):
        """A sent sheet — real or demo — is deleted by the system admin only,
        with everything hanging off it: rows, production orders, loads and
        their notices. An unsent draft still goes with its own writer."""
        s = self._get(request, pk)
        u = request.user
        if s.created_by_id != u.pk and not u.is_superuser:
            raise PermissionDenied("فقط ثبت‌کننده برگه را حذف می‌کند.")
        sent = s.lines.exclude(stage=Stage.DRAFT).exists()
        if sent and not u.is_superuser:
            raise PermissionDenied("حذف برگه‌ی ارسال‌شده فقط با مدیر سامانه است.")
        numbers = [s.number, *ProductionJob.objects.filter(line__sheet=s).values_list("number", flat=True)]
        Notification.objects.filter(target_label="orders.OrderSheet", target_id=str(s.pk)).delete()
        s.delete()
        for n in numbers:
            tidy_counter(n)
        return Response(status=204)


class SubmitView(Base):
    def post(self, request, pk):
        s = get_object_or_404(visible_sheets(request.user), pk=pk)
        workflow.submit(s, request.user)
        return Response(sheet_detail(pk, request.user))


class DecideView(Base):
    """
    Several rows at once — the CEO signs everything but two in one go.
    `items` are signatures, `releases` («ارسال شود») loads: one button, and
    either all of it is recorded or none.
    """

    @transaction.atomic
    def post(self, request):
        items = request.data.get("items") or []
        releases = request.data.get("releases") or []
        if not items and not releases:
            raise ValidationError("ردیفی انتخاب نشده است.")
        sheets = set()
        for it in items:
            line = _get_line(request, it.get("line"))
            workflow.decide(line, request.user, it.get("action", ""), it.get("note", "") or "",
                            allocation=it.get("allocation"))
            sheets.add(line.sheet_id)
        for it in releases:
            d = _get_dispatch(request, it.get("dispatch"))
            workflow.release(d, request.user, bool(it.get("ok", True)), it.get("note", "") or "")
            sheets.add(d.line.sheet_id)
        return Response({"ok": True, "sheets": sorted(sheets)})


class LineProducedView(Base):
    """POST {qty, date?, note?} — پشتیبانی: «رسید», for a label or a ribbon.
    What the factory makes is recorded in one place only: برنامه تولید (a demo
    row is not on it, so it is recorded here)."""

    def post(self, request, pk):
        line = _get_line(request, pk)
        if line.on_plan:
            raise ValidationError("تولید رول در «برنامه تولید» ثبت می‌شود، نه روی سفارش.")
        try:
            qty = int(request.data.get("qty") or 0)
        except (TypeError, ValueError):
            raise ValidationError("مقدار نامعتبر است.")
        raw, key = request.data.get("date"), request.data.get("client_key")
        try:
            when = date.fromisoformat(raw) if raw else timezone.localdate()
            key = uuid.UUID(key) if key else None
        except (TypeError, ValueError, AttributeError):
            raise ValidationError("تاریخ یا کلید ثبت نامعتبر است.")
        planning.record_produced(line, request.user, qty, when, (request.data.get("note") or "")[:200],
                                 client_key=key, confirm=request.data.get("confirm") is True)
        return Response(sheet_detail(line.sheet_id, request.user))


class LineShortageView(Base):
    """POST {action: produce | stock | waive, qty?, source?, note?} — پشتیبانی."""

    def post(self, request, pk):
        line = _get_line(request, pk)
        d = request.data
        try:
            qty = int(d["qty"]) if d.get("qty") not in (None, "") else None
        except (TypeError, ValueError):
            raise ValidationError("مقدار نامعتبر است.")
        planning.resolve_shortage(line, request.user, d.get("action"), qty, d.get("source"), d.get("note", "") or "")
        return Response(sheet_detail(line.sheet_id, request.user))


class LineSupplyView(Base):
    """POST {stock, date?} — کارخانه: how many are in its store. `date` is for what is bought in."""

    def post(self, request, pk):
        line = _get_line(request, pk)
        raw = request.data.get("date")
        try:
            stock = int(request.data.get("stock") or 0)
            when = date.fromisoformat(raw) if raw else None
        except (TypeError, ValueError):
            raise ValidationError("مقدار نامعتبر است.")
        planning.supply(line, request.user, stock, when)
        return Response(sheet_detail(line.sheet_id, request.user))


class LineCancelView(Base):
    def post(self, request, pk):
        line = _get_line(request, pk)
        if not visible_sheets(request.user).filter(pk=line.sheet_id).exists():
            raise PermissionDenied()
        workflow.cancel(line, request.user, request.data.get("note", "") or "")
        return Response(sheet_detail(line.sheet_id, request.user))


class LineBackView(Base):
    """POST {stage, note} — مدیر سامانه sends a row back to an earlier stage."""

    def post(self, request, pk):
        line = _get_line(request, pk)
        workflow.send_back(line, request.user, request.data.get("stage"), request.data.get("note", "") or "")
        return Response(sheet_detail(line.sheet_id, request.user))


class LineListView(Base):
    """Every row, across sheets — the tracking list."""

    def get(self, request):
        p = request.query_params
        qs = _line_qs().filter(sheet__in=visible_sheets(request.user, demo=p.get("demo") == "1")) \
            .exclude(sheet__number="")
        if p.get("stage"):
            qs = qs.filter(stage__in=p["stage"].split(","))
        if p.get("open"):
            qs = qs.exclude(stage__in=CLOSED_STAGES)
        if p.get("q"):
            q = p["q"].strip()
            qs = qs.filter(Q(sheet__number__icontains=q) | Q(customer_name__icontains=q)
                           | Q(product_label__icontains=q) | Q(marketer_name__icontains=q))
        qs = qs.order_by("-sheet_id", "row")[:500]
        hats = roles.Hats(request.user)
        return Response([line_dict(l, request.user, detail=True, hats=hats) for l in qs])


def _report_day(raw):
    try:
        return date.fromisoformat(raw) if raw else None
    except ValueError:
        raise ValidationError("تاریخ نامعتبر است.")


class ReportView(Base):
    """
    Every sent row this person may see, narrowed by ?rep&stage&channel&from&to,
    summed by کارشناس, وضعیت and کانال, with everything that happened to them.
    report/ is the page, report/excel/ the same as a workbook, log in full.
    """

    SCREEN_EVENTS = 300
    excel = False

    def get(self, request):
        q = request.query_params
        p = {"rep": q.get("rep", ""), "stage": q.get("stage", ""), "channel": q.get("channel", ""),
             "since": _report_day(q.get("from")), "until": _report_day(q.get("to"))}
        if p["stage"] and p["stage"] != "back" and p["stage"] not in Stage.values:
            raise ValidationError("وضعیت نامعتبر است.")
        everything = list(_line_qs().filter(sheet__in=visible_sheets(request.user)).exclude(sheet__number="")
                          .order_by("-sheet_id", "row"))
        data = report.build(report.keep(everything, **p))
        if self.excel:
            return self._workbook(data, p)
        return Response({
            "rows": len(data["lines"]), "rolls": sum(l.rolls for l in data["lines"]),
            "reps": data["reps"], "stages": data["stages"], "channels": data["channels"],
            "events": [report.event_dict(e, l) for e, l in data["events"][:self.SCREEN_EVENTS]],
            "event_count": len(data["events"]),
            "back": [report.event_dict(e, l) for e, l in data["back"]],
            "rep_names": sorted({report.rep_of(l) for l in everything}),
            "sees_private": roles.sees_private(request.user),
        })

    @staticmethod
    def _workbook(data, p):
        from io import BytesIO

        from django.http import HttpResponse

        buf = BytesIO()
        report.workbook(data, report.describe(p)).save(buf)
        r = HttpResponse(buf.getvalue(),
                         content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        r["Content-Disposition"] = 'attachment; filename="orders-report.xlsx"'
        return r


def _waiting(user):
    """Every row that could be waiting on `user`; `workflow.todo` says if it is."""
    rows = OrderLine.objects.filter(stage__in=REVIEW_STAGES + (Stage.REVISION, Stage.EXECUTION),
                                    sheet__is_demo=False)
    return rows.exclude(sheet__in=roles.hidden_private(user))


def review_count(user) -> int:
    """The menu badge: `InboxView`'s count without building its rows."""
    hats = roles.Hats(user)
    rows = _waiting(user).select_related("sheet").prefetch_related("jobs__outputs", "dispatches")
    return sum(1 for l in rows if workflow.todo(l, hats))


class InboxView(Base):
    """What is waiting on me: to sign, correct, release, make or ship. One
    count — the badge, the کارتابل and «منتظر من» all say the same number."""

    def get(self, request):
        u = request.user
        hats = roles.Hats(u)
        if request.query_params.get("count") == "1":
            return Response({"review_count": review_count(u)})
        # `sheet_summary` reads each sheet's rows.
        open_lines = _line_qs().filter(pk__in=_waiting(u).values("pk")).prefetch_related("sheet__lines")
        mine = [l for l in open_lines if workflow.todo(l, hats)]
        by_sheet: dict[int, dict] = {}
        for l in mine:
            s = by_sheet.setdefault(l.sheet_id, {**sheet_summary(l.sheet), "lines": []})
            s["lines"].append(line_dict(l, u, detail=True, hats=hats))
        drafts = OrderSheet.objects.filter(created_by=u, number="", is_demo=False).count()
        return Response({
            "sheets": sorted(by_sheet.values(), key=lambda s: s["id"]),
            "review_count": len(mine), "drafts": drafts, "total": len(mine),
        })


# -- production ---------------------------------------------------------------

def can_plan(user) -> bool:
    """Seeing the production plan: the factory's and پشتیبانی's page by default
    (module «برنامه تولید»), opened or closed for anyone in دسترسی‌ها."""
    from apps.accounts.modules import _production_plan, allows

    return allows(user, "production_plan", _production_plan(user))


class PlanAccess(BasePermission):
    message = "برنامه تولید برای شما باز نیست."

    def has_permission(self, request, view):
        return can_plan(request.user)


class DispatchListView(Base):
    def get(self, request):
        qs = Dispatch.objects.select_related("line", "line__sheet") \
            .filter(line__sheet__is_demo=request.query_params.get("demo") == "1")
        qs = qs.exclude(line__sheet__in=roles.hidden_private(request.user))
        p = request.query_params
        if p.get("status"):
            qs = qs.filter(status__in=p["status"].split(","))
        if not roles.sees_everything(request.user):
            qs = qs.filter(line__sheet__in=visible_sheets(request.user, demo=None))
        return Response([dispatch_dict(x, with_line=True) for x in qs[:500]])


class DispatchActionView(Base):
    def post(self, request, pk, action):
        disp = _get_dispatch(request, pk)
        d, u = request.data, request.user
        try:
            days = {k: date.fromisoformat(d[k]) if d.get(k) else None for k in ("date", "shipped_on", "delivered_on")}
        except (TypeError, ValueError):
            raise ValidationError("تاریخ نامعتبر است.")
        when = days["date"] or timezone.localdate()
        if action == "release":
            workflow.release(disp, u, bool(d.get("ok", True)), d.get("note", "") or "")
        elif action == "plan":
            workflow.plan_dispatch(disp, u, days["date"],
                                   d.get("note", ""), d.get("qty"))
        elif action == "ship":
            workflow.ship(disp, u, when, d.get("qty"), d.get("carrier", ""), d.get("note", ""))
        elif action == "deliver":
            workflow.deliver(disp, u, when, d.get("note", ""))
        elif action == "undo":
            workflow.undo_load(disp, u)
        elif action == "edit":
            workflow.edit_sent(disp, u, days["shipped_on"], days["delivered_on"], d.get("carrier"))
        else:
            raise ValidationError("عمل نامعتبر است.")
        return Response(dispatch_dict(Dispatch.objects.select_related("line", "line__sheet").get(pk=pk),
                                      with_line=True))


class SummaryView(Base):
    """The section's front page: where every open row is, and what is late."""

    def get(self, request):
        u = request.user
        sheets = visible_sheets(u).exclude(number="")
        lines = OrderLine.objects.filter(sheet__in=sheets)
        by_stage = {k: {"count": 0, "rolls": 0} for k in Stage.values}
        for row in lines.values("stage").annotate(n=Count("id"), r=Sum("rolls")):
            by_stage[row["stage"]] = {"count": row["n"], "rolls": row["r"] or 0}
        now = timezone.now()
        late = lines.filter(stage__in=REVIEW_STAGES, stage_since__lt=now - timedelta(days=2))
        jobs = ProductionJob.objects.filter(
            line__sheet__in=sheets, process=ProductionJob.Process.SLITTING).exclude(bought_q("line__"))
        job_stats = {s: jobs.filter(status=s).aggregate(n=Count("id"), q=Sum("qty")) for s in ProductionJob.OPEN}
        disp = Dispatch.objects.filter(line__sheet__in=sheets)
        today = timezone.localdate()
        month_start = today.replace(day=1)
        return Response({
            "stages": [{"stage": k, "label": Stage(k).label, **by_stage[k]} for k in Stage.values
                       if k != Stage.DRAFT],
            "late_reviews": [line_brief(l) | {"stage_since": _d(l.stage_since),
                                              "waiting_for": [str(x) for x in workflow.stage_people(l)]}
                             for l in late.select_related("sheet", "sheet__sales_manager")[:30]],
            "jobs": {s: {"count": v["n"] or 0, "rolls": v["q"] or 0} for s, v in job_stats.items()},
            "ready_rolls": disp.filter(status=Dispatch.Status.READY).aggregate(s=Sum("qty"))["s"] or 0,
            "in_transit_rolls": disp.filter(status=Dispatch.Status.SHIPPED).aggregate(s=Sum("qty"))["s"] or 0,
            "produced_month": JobOutput.objects.filter(
                job__line__sheet__in=sheets, job__process=ProductionJob.Process.SLITTING,
                voided_at__isnull=True, date__gte=month_start)
            .exclude(bought_q("job__line__"))
            .aggregate(s=Sum("qty"))["s"] or 0,
            "delivered_month": disp.filter(status=Dispatch.Status.DELIVERED, delivered_on__gte=month_start)
            .aggregate(s=Sum("qty"))["s"] or 0,
        })
