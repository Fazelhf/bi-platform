"""
API for برنامه تولید, under /api/orders/plan/. Shape checks and reading only;
the rules are in `planning`.

Every reply names its fields one by one. The catalogue's product code is in
none of them, and must not be added.
"""
from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import date, timedelta

from django.db.models import Prefetch, Q, Sum
from django.db.models.deletion import ProtectedError
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core import audit, jalali
from apps.core.models import JALALI_MONTHS, AuditLog, PeriodKind
from apps.orders import plan_excel, planning, roles, workflow
from apps.orders.models import (
    PLAIN, JobOutput, OrderLine, PlanOption, PlanSetting, ProductionJob, ProductionRun, Stage, bought_q,
)
from apps.orders.views import PlanAccess, _d, _get_line, visible_sheets
from apps.production.models import DimMachine, FactPrintColor, FactProduction, Shift

S = ProductionJob.Status
P = ProductionJob.Process


class Base(APIView):
    permission_classes = [PlanAccess]


# -- the request -------------------------------------------------------------

def _int(v, field="مقدار"):
    if v in (None, ""):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        raise ValidationError(f"{field} باید عدد باشد.")


def _date(v):
    if not v:
        return None
    try:
        return date.fromisoformat(v)
    except (TypeError, ValueError):
        raise ValidationError("تاریخ نامعتبر است.")


def _uuid(v):
    if not v:
        return None
    try:
        return uuid.UUID(str(v))
    except ValueError:
        raise ValidationError("کلید ثبت نامعتبر است.")


def _ids(v) -> list[int]:
    return [int(x) for x in (v or "").split(",") if x.isdigit()]


def _process(request) -> str:
    p = request.query_params.get("process") or P.SLITTING
    if p not in P.values:
        raise ValidationError("فرایند نامعتبر است.")
    return p


def _machine(v):
    return get_object_or_404(DimMachine, pk=_int(v)) if v else None


def _option(v, kind):
    return get_object_or_404(PlanOption, pk=_int(v), kind=kind) if v else None


def _job_fields(data) -> dict:
    """Only what was sent; a field left out keeps its value."""
    out = {f: (data[f] or "").strip() for f in ("plan_no", "title", "customer_name", "print_design", "note") if f in data}
    for f in ("qty", "color_count"):
        if f in data:
            out[f] = _int(data[f])
    for f in ("paper", "carton"):
        if f in data:
            out[f] = _option(data[f], f)
    return out


def _run_fields(data) -> dict:
    out = {}
    if "date" in data:
        out["date"] = _date(data["date"])
    if "machine" in data:
        out["machine"] = _machine(data["machine"])
    if "shift" in data:
        out["shift"] = data["shift"]
    if "sequence" in data:
        out["sequence"] = max(_int(data["sequence"], "ترتیب") or 0, 0)
    if "target_qty" in data:
        out["target_qty"] = _int(data["target_qty"], "هدف")
    if "note" in data:
        out["note"] = (data["note"] or "")[:300]
    return out


# -- reading -----------------------------------------------------------------

def plan_of(user):
    """برنامه تولید without the «نمابر مهر» jobs this person may not see."""
    return planning.on_plan().exclude(line__sheet__in=roles.hidden_private(user))


def jobs_for(user):
    """Jobs this person may see: everyone's, or only their own orders'."""
    qs = plan_of(user).select_related("line", "line__sheet", "paper", "carton").prefetch_related(
        Prefetch("runs", queryset=ProductionRun.objects.select_related("machine")),
        Prefetch("outputs", queryset=JobOutput.objects.select_related("created_by", "voided_by", "run")),
    )
    if not roles.sees_everything(user):
        qs = qs.filter(line__sheet__in=visible_sheets(user))
    return qs


def plan_lines(user):
    """The factory's order rows in execution that this person may see."""
    lines = OrderLine.objects.filter(stage=Stage.EXECUTION, sheet__is_demo=False).exclude(bought_q()) \
        .exclude(sheet__in=roles.hidden_private(user)).select_related("sheet")
    return lines if roles.sees_everything(user) else lines.filter(sheet__in=visible_sheets(user))


def _unprinted(lines):
    """Printed rows being cut, or waiting to be, that nobody has opened a print job for."""
    has = ProductionJob.objects.filter(process=P.PRINT, line__isnull=False).exclude(status=S.CANCELLED)
    making = ProductionJob.objects.filter(process=P.SLITTING, status__in=ProductionJob.OPEN, line__isnull=False)
    return lines.filter(Q(print_type__contains="چاپ") | ~Q(print_text__in=["", PLAIN]), pk__in=making.values("line_id")) \
        .exclude(pk__in=has.values("line_id"))


def printed_without_job(user) -> list:
    return list(_unprinted(plan_lines(user)))


def job_brief(j: ProductionJob, led: dict | None = None) -> dict:
    led = led or planning.ledger(j)
    line = j.line if j.line_id else None
    return {
        "id": j.id, "number": j.number, "plan_no": j.plan_no, "process": j.process, "unit": j.unit,
        "status": j.status, "status_label": planning.status_label(j),
        "qty": j.qty, "produced": led["produced"], "remaining": led["remaining"], "over": led["over"],
        "unmeasured": led["unmeasured"], "from_excel": bool(j.excel_key),
        "title": (line.spec if line else j.title), "customer_name": line.customer_name if line else j.customer_name,
        "line": line.id if line else None, "sheet": line.sheet_id if line else None,
        "order_number": line.sheet.number if line else "", "row": line.row if line else None,
        "order_qty": line.rolls if line else None,
        "priority": line.priority if line else "normal",
        "priority_label": line.get_priority_display() if line else "",
        "due_date": _d(line.due_date) if line else None,
        # By when the factory said, on the order row, that it is made.
        "promised": _d(j.planned_date) if line else None,
        "paper": j.paper_id, "paper_name": j.paper.name if j.paper_id else "",
        "carton": j.carton_id, "carton_name": j.carton.name if j.carton_id else "",
        # What the order itself says, until the planner picks from the lists.
        "order_paper": line.paper_type if line else "", "order_carton": line.carton_type if line else "",
        "per_carton": line.per_carton if line else None,
        "print_text": line.design if line else "",
        "print_design": j.print_design, "color_count": j.color_count, "note": j.note,
        "no_order_reason": j.no_order_reason,
    }


def run_dict(row: dict) -> dict:
    r = row["run"]
    return {
        "id": r.id, "job": r.job_id, "date": _d(r.date), "machine": r.machine_id, "machine_name": str(r.machine),
        "shift": r.shift, "shift_label": planning.shift_label(r.shift), "sequence": r.sequence,
        "target_qty": r.target_qty, "note": r.note, "updated_at": r.updated_at.isoformat(),
        "start": row["start"], "actual": row["actual"], "remaining": row["remaining"],
        "recorded": row["recorded"],
    }


def job_detail(pk, user) -> dict:
    j = get_object_or_404(jobs_for(user), pk=pk)
    led = planning.ledger(j)
    history = AuditLog.objects.filter(
        model_label="orders.ProductionJob", object_id=str(j.pk)).select_related("user").order_by("-id")[:200]
    twins = plan_of(user).filter(plan_no=j.plan_no).exclude(pk=j.pk).exclude(
        line__sheet_id=j.line.sheet_id if j.line_id else None) if j.plan_no else []
    return {
        **job_brief(j, led),
        "started_at": _d(j.started_at), "finished_at": _d(j.finished_at),
        "finished_by": planning.name_of(j.finished_by), "finish_reason": j.finish_reason,
        "cancel_reason": j.cancel_reason, "outside_runs": led["outside_runs"],
        "runs": [run_dict(r) for r in led["runs"]],
        "outputs": [{
            "id": o.id, "run": o.run_id, "date": _d(o.date), "shift": planning.shift_label(o.shift), "qty": o.qty,
            "note": o.note, "by": planning.name_of(o.created_by), "at": _d(o.created_at),
            "voided": bool(o.voided_at), "voided_by": planning.name_of(o.voided_by), "void_reason": o.void_reason,
        } for o in j.outputs.all()],
        "history": [{
            "id": h.id, "at": _d(h.created_at), "by": planning.name_of(h.user),
            "label": planning.event_label(h.changes.get("event"), h.action), "text": h.changes.get("text", ""),
        } for h in history],
        # The same number on another order is usual for the factory, but worth seeing.
        "print_open": j.process == P.SLITTING and bool(j.line_id) and ProductionJob.objects.filter(
            line_id=j.line_id, process=P.PRINT, status__in=ProductionJob.OPEN).exists(),
        "same_plan_no": [f"{t} · {t.line.customer_name if t.line_id else t.title}" for t in twins[:5]],
    }


class OptionsView(Base):
    def get(self, request):
        rule = PlanSetting.load()
        used = set(ProductionRun.objects.order_by().values_list("machine_id", flat=True).distinct())
        return Response({
            "rights": planning.rights(request.user),
            "machines": [{"id": m.id, "name": m.name_fa, "kind": m.kind, "is_active": m.is_active, "used": m.id in used}
                         for m in DimMachine.objects.all()],
            "shifts": [{"value": v, "label": planning.shift_label(v)} for v in Shift.values],
            "options": [{"id": o.id, "kind": o.kind, "name": o.name, "is_active": o.is_active,
                         "sort_order": o.sort_order} for o in PlanOption.objects.all()],
            "settings": {"over_policy": rule.over_policy, "over_tolerance_pct": rule.over_tolerance_pct},
        })

    def post(self, request):
        planning.guard(request.user, "manage")
        kind, name = request.data.get("kind"), (request.data.get("name") or "").strip()[:80]
        if kind not in PlanOption.Kind.values or not name:
            raise ValidationError("نام را بنویسید.")
        if PlanOption.objects.filter(kind=kind, name=name).exists():
            raise ValidationError("این نام در لیست هست.")
        o = PlanOption.objects.create(kind=kind, name=name, sort_order=PlanOption.objects.filter(kind=kind).count())
        audit.log(request.user, o, AuditLog.Action.CREATE, audit.snapshot(o))
        return self.get(request)


class OptionView(Base):
    def patch(self, request, pk):
        planning.guard(request.user, "manage")
        o = get_object_or_404(PlanOption, pk=pk)
        before = audit.snapshot(o)
        if "name" in request.data:
            name = (request.data["name"] or "").strip()[:80]
            if not name or PlanOption.objects.filter(kind=o.kind, name=name).exclude(pk=pk).exists():
                raise ValidationError("نام خالی یا تکراری است.")
            o.name = name
        if "is_active" in request.data:
            o.is_active = bool(request.data["is_active"])
        o.save()
        audit.log(request.user, o, AuditLog.Action.UPDATE, audit.diff(before, audit.snapshot(o)))
        return Response({"ok": True})

    def delete(self, request, pk):
        planning.guard(request.user, "manage")
        o = get_object_or_404(PlanOption, pk=pk)
        gone = audit.snapshot(o)
        try:
            o.delete()
        except ProtectedError:
            raise ValidationError("در برنامه‌ها به کار رفته است؛ به‌جای حذف غیرفعالش کنید.")
        o.pk = pk
        audit.log(request.user, o, AuditLog.Action.DELETE, gone)
        return Response(status=204)


class SettingsView(Base):
    def patch(self, request):
        planning.guard(request.user, "manage")
        rule = PlanSetting.load()
        before = audit.snapshot(rule)
        policy = request.data.get("over_policy", rule.over_policy)
        pct = _int(request.data.get("over_tolerance_pct", rule.over_tolerance_pct), "درصد")
        if policy not in PlanSetting.OverPolicy.values or pct is None or not 0 <= pct <= 100:
            raise ValidationError("تنظیم نامعتبر است؛ درصد بین ۰ و ۱۰۰ است.")
        rule.over_policy, rule.over_tolerance_pct = policy, pct
        rule.save()
        audit.log(request.user, rule, AuditLog.Action.UPDATE, audit.diff(before, audit.snapshot(rule)))
        return Response({"over_policy": policy, "over_tolerance_pct": pct})


class ExcelView(Base):
    """The factory's Excel plan. Says what it would add; with `save=1`, adds it."""

    def post(self, request):
        f = request.FILES.get("file")
        if not f:
            raise ValidationError("فایل اکسل را انتخاب کنید.")
        if f.size > 10 * 1024 * 1024:
            raise ValidationError("فایل بزرگ‌تر از ۱۰ مگابایت است.")
        return Response(plan_excel.load(f, request.user, f.name, save=request.data.get("save") == "1"))


class QueueView(Base):
    """
    «سفارش‌های منتظر برنامه‌ریزی», in three parts: `new` (no run yet), `rest`
    (begun, something left, no run ahead) and — for slitting — `short`
    (closed short, waiting for پشتیبانی). For print, `orders` are printed
    rows nobody has opened a print job for.
    """

    def get(self, request):
        process, user = _process(request), request.user
        today = timezone.localdate()
        new, rest = [], []
        for j in jobs_for(user).filter(process=process, status__in=ProductionJob.OPEN):
            led = planning.ledger(j)
            if j.status == S.QUEUED or not led["runs"]:
                line = j.line
                new.append({**job_brief(j, led), "ordered_on": _d(line.sheet.submitted_at) if line else _d(j.created_at),
                            "order_stage": line.get_stage_display() if line else "بدون سفارش",
                            "from_factory": line.qty_factory if line else 0, "from_tehran": line.qty_tehran if line else 0})
            elif led["remaining"] and not any(r["run"].date >= today and not r["actual"] for r in led["runs"]):
                rest.append(job_brief(j, led))
        rank = {"critical": 0, "urgent": 1}
        new.sort(key=lambda j: (rank.get(j["priority"], 2), j["due_date"] or "9999", j["id"]))
        out = {"new": new, "rest": rest, "short": [], "orders": []}

        lines = plan_lines(user)
        if process == P.SLITTING:
            open_ = ProductionJob.objects.filter(process=P.SLITTING, status__in=ProductionJob.OPEN, line__isnull=False)
            for line in lines.exclude(pk__in=open_.values("line_id")):
                n = workflow.shortage(line)
                if n:
                    out["short"].append({**self._line(line), "shortage": n})
        else:
            out["orders"] = [self._line(x) for x in _unprinted(lines)]
        return Response(out)

    @staticmethod
    def _line(line):
        return {"line": line.id, "sheet": line.sheet_id, "order_number": line.sheet.number, "row": line.row,
                "title": line.spec, "customer_name": line.customer_name, "order_qty": line.rolls,
                "print_text": line.design, "priority": line.priority,
                "priority_label": line.get_priority_display(), "due_date": _d(line.due_date)}


class RunListView(Base):
    """The grid and the printed plan: runs in a range, each with its job."""

    def get(self, request):
        p, user = request.query_params, request.user
        runs = ProductionRun.objects.filter(job__in=plan_of(user).filter(process=_process(request)))
        if p.get("q"):
            for word in p["q"].split():
                runs = runs.filter(
                    Q(job__plan_no__icontains=word) | Q(job__number__icontains=word)
                    | Q(job__line__sheet__number__icontains=word) | Q(job__title__icontains=word)
                    | Q(job__line__customer_name__icontains=word) | Q(job__customer_name__icontains=word)
                    | Q(job__line__product_label__icontains=word))
        if p.get("from"):
            runs = runs.filter(date__gte=_date(p["from"]))
        if p.get("to"):
            runs = runs.filter(date__lte=_date(p["to"]))
        if p.get("machines"):
            runs = runs.filter(machine_id__in=_ids(p["machines"]))
        if p.get("shift"):
            runs = runs.filter(shift=p["shift"])
        if p.get("status"):
            runs = runs.filter(job__status__in=p["status"].split(","))
        else:
            runs = runs.exclude(job__status=S.CANCELLED, outputs__isnull=True)
        # A search reaches all dates; newest first, so the cap drops the oldest.
        keep = list(runs.order_by("-date", "-id").values_list("id", "job_id").distinct()[:1000])
        want = {r for r, _ in keep}
        jobs, rows = {}, []
        for j in jobs_for(user).filter(pk__in={j for _, j in keep}):
            led = planning.ledger(j)
            jobs[j.pk] = job_brief(j, led)
            rows += [(r["run"], run_dict(r)) for r in led["runs"] if r["run"].pk in want]
        rows.sort(key=lambda x: (x[0].date, x[0].shift, x[0].machine.sort_order, x[0].machine_id, x[0].sequence, x[0].pk))
        return Response({"runs": [r for _, r in rows], "jobs": jobs, "capped": len(keep) == 1000})


def _run(request, pk) -> ProductionRun:
    return get_object_or_404(ProductionRun.objects.select_related("job"), pk=pk, job__in=jobs_for(request.user))


class RunView(Base):
    def patch(self, request, pk):
        run = _run(request, pk)
        seen = parse_datetime(request.data["seen_at"]) if request.data.get("seen_at") else None
        planning.update_run(run, request.user, seen_at=seen, **_run_fields(request.data))
        return Response(job_detail(run.job_id, request.user))

    def delete(self, request, pk):
        planning.delete_run(_run(request, pk), request.user)
        return Response(status=204)


class RunOutputView(Base):
    def post(self, request, pk):
        run = _run(request, pk)
        d = request.data
        planning.add_output(run.job, request.user, _int(d.get("qty")), run=run, note=d.get("note", ""),
                            client_key=_uuid(d.get("client_key")), confirm=d.get("confirm") is True)
        return Response(job_detail(run.job_id, request.user))


class OutputView(Base):
    def patch(self, request, pk):
        out = get_object_or_404(JobOutput, pk=pk, job__in=jobs_for(request.user))
        d, data = request.data, {}
        if "qty" in d:
            data["qty"] = _int(d["qty"])
        if "run" in d:
            data["run"] = _run(request, _int(d["run"])) if d["run"] else None
        if d.get("date"):
            data["date"] = _date(d["date"])
        data.update({k: d[k] for k in ("shift", "note") if k in d})
        planning.edit_output(out, request.user, confirm=d.get("confirm") is True, **data)
        return Response(job_detail(out.job_id, request.user))


class OutputVoidView(Base):
    def post(self, request, pk):
        out = get_object_or_404(JobOutput, pk=pk, job__in=jobs_for(request.user))
        planning.void_output(out, request.user, request.data.get("note"))
        return Response(job_detail(out.job_id, request.user))


class JobListView(Base):
    """GET: open jobs, for the «+» picker. POST: a job without an order, or a
    print job for an order row."""

    def get(self, request):
        qs = jobs_for(request.user).filter(process=_process(request), status__in=ProductionJob.OPEN)
        return Response([job_brief(j) for j in qs[:500]])

    def post(self, request):
        d, u = request.data, request.user
        f = _job_fields(d)
        process = d.get("process") or P.SLITTING
        if d.get("line"):
            if process != P.PRINT:
                raise ValidationError("برنامه‌ی برش سفارش با امضای مدیرعامل ساخته می‌شود.")
            job = planning.create_print(_get_line(request, _int(d["line"])), u, **f)
        else:
            job = planning.create_without_order(
                u, f.pop("title", ""), f.pop("qty", None), d.get("no_order_reason"), process=process, **f)
        return Response(job_detail(job.pk, u), status=201)


class JobView(Base):
    def get(self, request, pk):
        return Response(job_detail(pk, request.user))

    def patch(self, request, pk):
        planning.update_job(get_object_or_404(jobs_for(request.user), pk=pk), request.user, **_job_fields(request.data))
        return Response(job_detail(pk, request.user))

    def delete(self, request, pk):
        planning.delete_job(get_object_or_404(jobs_for(request.user), pk=pk), request.user)
        return Response(status=204)


class JobActionView(Base):
    def post(self, request, pk, action):
        job, d, u = get_object_or_404(jobs_for(request.user), pk=pk), request.data, request.user
        note, yes = d.get("note", "") or "", d.get("confirm") is True
        if action == "runs":
            f = _run_fields(d)
            planning.add_run(job, u, f.pop("date", None), f.pop("machine", None), **f)
        elif action == "start":
            planning.start(job, u)
        elif action == "output":
            planning.add_output(job, u, _int(d.get("qty")), _date(d.get("date")), d.get("shift", ""), note,
                                client_key=_uuid(d.get("client_key")), confirm=yes)
        elif action == "finish":
            planning.finish(job, u, note, confirm=yes)
        elif action == "reopen":
            planning.reopen(job, u, note)
        elif action == "cancel":
            planning.cancel_job(job, u, note)
        else:
            raise ValidationError("عمل نامعتبر است.")
        return Response(job_detail(pk, u))


# -- the dashboard -------------------------------------------------------------

def _bucket(day: date, by: str) -> tuple[str, str]:
    """(sort key, label) of the day, its week (from شنبه) or its Jalali month."""
    if by == "week":
        day -= timedelta(days=(day.weekday() + 2) % 7)
    y, m, d = jalali.from_gregorian(day)
    if by == "month":
        return f"{y}-{m:02d}", f"{JALALI_MONTHS[m]} {y}"
    label = f"{d} {JALALI_MONTHS[m]}"
    return day.isoformat(), f"هفته‌ی {label}" if by == "week" else label


class DashboardView(Base):
    """
    Rolls or metres, never both: one process per call.

    Jobs counted are those with a run or an output in the range. Fulfilment
    is per job and capped at 100%, so one job's surplus cannot hide another's
    shortfall. Plan against actual by day and line compares only runs that
    have a target; `untargeted` says how many had none.
    """

    def get(self, request):
        p, user, process = request.query_params, request.user, _process(request)
        today = timezone.localdate()
        end = _date(p.get("to")) or today
        begin = _date(p.get("from")) or end - timedelta(days=29)
        if begin > end:
            raise ValidationError("شروع بازه بعد از پایان آن است.")
        by = p.get("by") if p.get("by") in ("day", "week", "month") else "day"
        span = (begin, end)

        def empty():
            return {"target": 0, "on_target": 0, "actual": 0}

        times, machines = defaultdict(empty), defaultdict(empty)
        labels, names, counts = {}, {}, defaultdict(int)
        planned = produced = remaining = counted = jobs_n = untargeted = 0
        touched = jobs_for(user).filter(process=process).filter(
            Q(runs__date__range=span) | Q(outputs__date__range=span, outputs__voided_at__isnull=True)).distinct()
        for j in touched:
            led = planning.ledger(j)
            if j.status != S.CANCELLED or led["produced"]:
                jobs_n += 1
                counts[j.status] += 1
            # Excel's «OK» carries no figure: in the sum it would read as a shortfall.
            if j.status != S.CANCELLED and not led["unmeasured"]:
                planned += j.qty
                produced += led["produced"]
                counted += min(led["produced"], j.qty)
                if j.status in ProductionJob.OPEN:
                    remaining += led["remaining"]
            for row in led["runs"]:
                r = row["run"]
                if not begin <= r.date <= end or (j.status == S.CANCELLED and not row["actual"]):
                    continue
                key, labels[key] = (b := _bucket(r.date, by))[0], b[1]
                names[r.machine_id] = (r.machine.sort_order, str(r.machine))
                for box in (times[key], machines[r.machine_id]):
                    box["actual"] += row["actual"]
                    if r.target_qty:
                        box["target"] += r.target_qty
                        box["on_target"] += row["actual"]
                untargeted += not r.target_qty and not led["unmeasured"]
            for o in j.outputs.all():
                if not o.run_id and not o.voided_at and begin <= o.date <= end:
                    key, labels[key] = (b := _bucket(o.date, by))[0], b[1]
                    times[key]["actual"] += o.qty
                    machines[0]["actual"] += o.qty
                    names[0] = (999, "بدون نوبت")
        waiting = jobs_for(user).filter(process=process, status=S.QUEUED).count()
        return Response({
            "process": process, "unit": ProductionJob(process=process).unit,
            "from": begin.isoformat(), "to": end.isoformat(), "by": by,
            "kpi": {
                "jobs": jobs_n, "waiting": waiting, "scheduled": counts[S.SCHEDULED], "running": counts[S.RUNNING],
                "done": counts[S.DONE], "planned": planned, "produced": produced, "remaining": remaining,
                "made_in_range": sum(t["actual"] for t in times.values()),
                "fulfilment_pct": round(counted / planned * 100, 1) if planned else None,
            },
            "times": [{"label": labels[k], **times[k]} for k in sorted(times)],
            "machines": [{"label": names[k][1], **machines[k]} for k in sorted(machines, key=lambda k: names[k])],
            "untargeted": untargeted,
            "differences": self.differences(process, begin, end) if roles.sees_everything(user) else [],
        })

    @staticmethod
    def differences(process, begin, end) -> list[dict]:
        """Where the daily production form and the runs disagree — days the
        form was filled in only. Neither side changes the other."""
        day = {"period__kind": PeriodKind.DAY, "period__start_date__range": (begin, end)}
        form: dict[tuple, int] = defaultdict(int)
        if process == P.SLITTING:
            for f in FactProduction.objects.filter(machine__kind=DimMachine.Kind.CUTTING, **day).select_related("period"):
                form[(f.period.start_date, f.shift, f.machine_id)] += int(f.total_actual_output)
        else:
            for c in FactPrintColor.objects.filter(**day).select_related("period"):
                form[(c.period.start_date, c.shift, 0)] += int(c.length_m)
        days = {k[0] for k, v in form.items() if v}
        plan: dict[tuple, int] = defaultdict(int)
        rows = JobOutput.objects.filter(
            job__process=process, voided_at__isnull=True, run__date__in=days).order_by().values(
            "run__date", "run__shift", "run__machine_id").annotate(s=Sum("qty"))
        for r in rows:
            plan[(r["run__date"], r["run__shift"], r["run__machine_id"] if process == P.SLITTING else 0)] += r["s"]
        names = dict(DimMachine.objects.values_list("id", "name_fa"))
        out = []
        for k in sorted({*form, *plan}, reverse=True):
            if k[0] in days and form.get(k, 0) != plan.get(k, 0):
                out.append({"date": k[0].isoformat(), "shift": planning.shift_label(k[1]),
                            "machine": names.get(k[2], "چاپ"), "form": form.get(k, 0), "plan": plan.get(k, 0)})
        return out[:100]
