"""
برنامه‌ریزی تولید — every rule about jobs, runs and outputs.

    OrderLine ─< ProductionJob ─< ProductionRun ─< JobOutput

Views check the request's shape and call in here. Three things hold always:

* **Nothing derived is stored.** Remaining, surplus and shortage are read off
  the live outputs each time.
* **One lock.** Everything that moves a row's rolls (recording, voiding,
  shipping, cancelling) locks the order row first — `workflow.lock_line` —
  then the job, then reads.
* **Rolls are handed over once.** `_hand_over` compares what was made with
  what was already put up as loads and passes on the difference only; مدیر
  فروش then says of each load whether it goes.

A label or a ribbon is bought in by پشتیبانی, not made: the same job and the
same recording, on the order row only — never on the plan (`on_plan`).

See docs/production-planning-design.md.
"""
from __future__ import annotations

from collections import defaultdict

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError

from apps.accounts import modules
from apps.core import audit, jalali
from apps.core.models import AuditLog
from apps.orders import roles
from apps.orders.models import (
    Dispatch, JobOutput, LineEvent, OrderLine, PlanSetting, ProductionJob,
    ProductionRun, Source, Stage, bought_q, next_number,
)
from apps.orders.workflow import (
    jdate, lock_line, log, maker, notify, open_job, ready, refresh_done, releasers, shortage,
)
from apps.production.models import DimMachine, Shift

A = LineEvent.Action
S = ProductionJob.Status
P = ProductionJob.Process

MACHINE_KIND = {P.SLITTING: DimMachine.Kind.CUTTING, P.PRINT: DimMachine.Kind.PRINT}


class NeedsConfirm(APIException):
    """409: allowed after an explicit yes — send it again with `confirm`. With
    code «stale», the screen was out of date and has to be reloaded."""

    status_code = 409

    def __init__(self, message: str, **extra):
        super().__init__({"detail": message, "code": "confirm", **extra})


# -- small helpers ----------------------------------------------------------

DUTIES = {"edit": "برنامه‌ریزی تولید", "record": "ثبت تولید", "manage": "مدیریت برنامه تولید"}


def name_of(user) -> str:
    """Who did it, for showing; مدیر سامانه is in the audit log, not on screen."""
    return "" if user is None or user.is_superuser else str(user)


def can(user, duty: str) -> bool:
    """`edit`, `record` or `manage` — switches of their own in دسترسی‌ها."""
    return modules.has(user, f"plan_{duty}")


def rights(user) -> dict:
    return {**{d: can(user, d) for d in DUTIES}, "shortage": roles.is_support(user)}


def guard(user, duty: str) -> None:
    if not can(user, duty):
        raise PermissionDenied(f"«{DUTIES[duty]}» برای شما باز نیست.")


def _guard_job(user, job, duty: str) -> None:
    """The factory's duty on a roll; پشتیبانی's on what is bought in."""
    if job.line_id and job.line.bought:
        if not roles.is_support(user):
            raise PermissionDenied("تأمین لیبل و ریبون با مدیر پشتیبانی است.")
    else:
        guard(user, duty)


def on_plan():
    """The jobs برنامه تولید is about: not what is bought in, nor demo sheets."""
    return ProductionJob.objects.exclude(bought_q("line__")).exclude(line__sheet__is_demo=True)


PLAN_STATUS = {S.QUEUED: "در صف برنامه‌ریزی", S.SCHEDULED: "برنامه‌ریزی شد"}


def status_label(job) -> str:
    """In the plan's words; the order row has its own (`status_label` there)."""
    return PLAN_STATUS.get(job.status) or job.get_status_display()


def event_label(event, action="") -> str:
    if event in LineEvent.Action.values:
        return str(A(event).label)
    return dict(AuditLog.Action.choices).get(action, "")


def _reason(text, message: str) -> str:
    text = (text or "").strip()
    if not text:
        raise ValidationError(message)
    return text[:300]


def _lock(job_id) -> ProductionJob:
    """The job with its order row, both locked — the row first, always."""
    line_id = ProductionJob.objects.values_list("line_id", flat=True).get(pk=job_id)
    line = lock_line(line_id) if line_id else None
    job = ProductionJob.objects.select_for_update().get(pk=job_id)
    job.line = line
    return job


def _open(job: ProductionJob) -> None:
    if job.status not in ProductionJob.OPEN:
        raise ValidationError("این برنامه تولید بسته شده است.")


def _not_cancelled(job: ProductionJob) -> None:
    """What was typed wrong can be put right after «پایان» too."""
    if job.status == S.CANCELLED:
        raise ValidationError("این برنامه تولید لغو شده است.")


def _record(job, user, action, text, changes=None) -> None:
    """The audit log always; the order row's own history when there is one."""
    audit.log(user, job, AuditLog.Action.UPDATE, {"event": str(action), "text": text, **(changes or {})})
    if job.line_id:
        log(job.line, action, user, maker(job.line), f"{job}: {text}" if text else str(job))


def _set_status(job, user, status, action, text="", **fields) -> None:
    before = job.status
    job.status = status
    for k, v in fields.items():
        setattr(job, k, v)
    job.save()
    _record(job, user, action, text, {"status": {"before": before, "after": str(status)}})


def shift_code(text: str) -> str | None:
    """The shift an entry names. Entries used to carry free text."""
    return {"day": Shift.DAY, "روز": Shift.DAY, "صبح": Shift.DAY, "عصر": Shift.DAY,
            "night": Shift.NIGHT, "شب": Shift.NIGHT}.get((text or "").strip())


def shift_label(text: str) -> str:
    return {"day": "روز", "night": "شب"}.get(text, text)


# -- the arithmetic ---------------------------------------------------------

def _slot(out: JobOutput) -> tuple:
    if out.run_id:
        return out.run.date, out.run.shift
    # An entry that names no shift counts at the end of its day.
    return out.date, shift_code(out.shift) or Shift.NIGHT


def ledger(job: ProductionJob) -> dict:
    """
    The job's remaining, run by run.

    Counted per **shift**, not per line: two lines working the same job in
    the same shift work side by side, so both open on the same remaining and
    both show the same figure after the shift. No line order can change that.

        start     = qty − everything made in earlier shifts
        remaining = start − everything made in this shift, on all lines
    """
    made = defaultdict(int)
    by_run = defaultdict(int)
    touched = set()
    # Read whole and sorted here, so a list of jobs can prefetch both.
    for out in job.outputs.all():
        touched.add(out.run_id)
        if out.voided_at:
            continue
        made[_slot(out)] += out.qty
        if out.run_id:
            by_run[out.run_id] += out.qty
    total = sum(made.values())
    # Done in the old Excel, which says «OK» and no figure: nothing is left,
    # and how many were made is not known.
    unmeasured = bool(job.excel_key) and job.status == S.DONE and not total
    runs = []
    for run in job.runs.all():
        slot = (run.date, run.shift)
        # «day» < «night», so plain comparison is the calendar's order.
        before = sum(q for k, q in made.items() if k < slot)
        runs.append({
            "run": run, "actual": by_run[run.pk], "recorded": run.pk in touched,
            "start": max(job.qty - before, 0),
            "remaining": 0 if unmeasured else max(job.qty - before - made[slot], 0),
        })
    return {
        "qty": job.qty, "produced": total, "remaining": 0 if unmeasured else max(job.qty - total, 0),
        "unmeasured": unmeasured,
        "over": max(total - job.qty, 0), "runs": runs,
        # Counted above, but belonging to no run.
        "outside_runs": total - sum(by_run.values()),
    }


def _check_over(job: ProductionJob, qty: int, confirm: bool) -> None:
    """The limit is on the whole job's total, so runs cannot each use it up."""
    total = job.produced + qty
    if total <= job.qty:
        return
    over, left = total - job.qty, max(job.qty - job.produced, 0)
    rule = PlanSetting.load()
    if rule.over_policy == PlanSetting.OverPolicy.BLOCK:
        raise ValidationError(f"بیش از مانده‌ی تولید ({left} {job.unit}) است.")
    if rule.over_policy == PlanSetting.OverPolicy.TOLERANCE:
        limit = job.qty * (100 + rule.over_tolerance_pct) // 100
        if total > limit:
            raise ValidationError(
                f"بیش از مانده‌ی تولید ({left} {job.unit}) و بالاتر از سقف مجاز "
                f"{rule.over_tolerance_pct}٪ کل برنامه ({limit} {job.unit}) است."
            )
    if not confirm:
        raise NeedsConfirm(f"{over} {job.unit} بیش از مقدار برنامه است. ثبت شود؟", over=over)


# -- planning ---------------------------------------------------------------

def _check_machine(job, machine) -> None:
    if machine is None:
        raise ValidationError("خط تولید را انتخاب کنید.")
    if machine.kind != MACHINE_KIND[job.process]:
        raise ValidationError(f"{machine} برای {job.get_process_display()} نیست.")
    if not machine.is_active:
        raise ValidationError(f"{machine} غیرفعال است.")


def _check_free(job, date, machine, shift, but=None) -> None:
    if not date:
        raise ValidationError("روز تولید را مشخص کنید.")
    if shift not in Shift.values:
        raise ValidationError("شیفت نامعتبر است.")
    if job.runs.filter(date=date, machine=machine, shift=shift).exclude(pk=but).exists():
        raise ValidationError("این برنامه در همین روز، خط و شیفت نوبت دارد.")


def _check_target(target):
    if target is not None and target <= 0:
        raise ValidationError("هدف نوبت باید بیشتر از صفر باشد.")


def _where(run: ProductionRun) -> str:
    return f"{run.machine} · {jalali.format_day(*jalali.from_gregorian(run.date))} · {shift_label(run.shift)}"


@transaction.atomic
def add_run(job, user, date, machine, shift=Shift.DAY, sequence=0, target_qty=None, note="") -> ProductionRun:
    guard(user, "edit")
    job = _lock(job.pk)
    _open(job)
    if job.line_id and job.line.bought:
        raise ValidationError("لیبل و ریبون در کارخانه تولید نمی‌شود.")
    _check_machine(job, machine)
    _check_free(job, date, machine, shift)
    _check_target(target_qty)
    run = ProductionRun.objects.create(
        job=job, date=date, machine=machine, shift=shift, sequence=sequence or 0,
        target_qty=target_qty, note=(note or "")[:300], created_by=user,
    )
    if job.status == S.QUEUED:
        _set_status(job, user, S.SCHEDULED, A.SCHEDULED, _where(run))
    else:
        _record(job, user, A.SCHEDULED, _where(run))
    if job.line_id and job.process == P.SLITTING and job.runs.count() == 1:
        # Its first نوبت: this is how فروش hears when.
        sheet = job.line.sheet
        notify([sheet.created_by, *releasers(sheet)], user, "approved",
               f"برگه {sheet.number} ردیف {job.line.row}: در برنامه تولید، {_where(run)}.", sheet)
    return run


@transaction.atomic
def update_run(run, user, seen_at=None, **data) -> ProductionRun:
    """
    Change a run, its day, line and shift too: what was recorded on it moves
    along, and the audit log keeps where it was. `seen_at` is the `updated_at`
    the form was opened with; a run changed since then is refused.
    """
    guard(user, "edit")
    job = _lock(run.job_id)
    _not_cancelled(job)
    run = ProductionRun.objects.select_for_update().get(pk=run.pk)
    if seen_at is not None and run.updated_at != seen_at:
        raise NeedsConfirm("این نوبت را کس دیگری تغییر داده است؛ صفحه را تازه کنید.", code="stale")
    before = audit.snapshot(run)
    for f in ("date", "machine", "shift", "sequence", "target_qty", "note"):
        if f in data:
            setattr(run, f, data[f])
    after = audit.snapshot(run)
    if before["machine"] != after["machine"]:
        _check_machine(job, run.machine if run.machine_id else None)
    _check_free(job, run.date, run.machine, run.shift, but=run.pk)
    _check_target(run.target_qty)
    run.save()
    run.outputs.update(date=run.date, shift=run.shift)
    _record(job, user, A.SCHEDULED, _where(run), audit.diff(before, after))
    return run


@transaction.atomic
def delete_run(run, user) -> None:
    guard(user, "edit")
    job = _lock(run.job_id)
    _not_cancelled(job)
    if run.outputs.filter(voided_at__isnull=True).exists():
        raise ValidationError("برای این نوبت تولید ثبت شده است؛ اول آن ثبت را باطل کنید یا به نوبت دیگری ببرید.")
    run.outputs.update(run=None)
    where, gone = _where(run), audit.snapshot(run)
    run.delete()
    if job.status == S.SCHEDULED and not job.planned_date and not job.runs.exists():
        _set_status(job, user, S.QUEUED, A.SCHEDULED, f"حذف نوبت {where}")
    else:
        _record(job, user, A.SCHEDULED, f"حذف نوبت {where}", {"deleted": gone})


# What may be edited on a job, with the word the history uses for it.
EDITABLE = {
    "plan_no": "شماره کارخانه", "title": "شرح", "customer_name": "مشتری", "qty": "مقدار", "paper": "کاغذ",
    "carton": "کارتن", "print_design": "طرح چاپ", "color_count": "تعداد رنگ", "note": "توضیح",
}


def _check_job(job) -> None:
    if not job.qty or job.qty <= 0:
        raise ValidationError("مقدار برنامه را وارد کنید.")
    if job.process == P.PRINT:
        if job.color_count is not None and not 1 <= job.color_count <= 8:
            raise ValidationError("تعداد رنگ باید بین ۱ و ۸ باشد.")
    elif job.print_design or job.color_count is not None:
        raise ValidationError("طرح و تعداد رنگ فقط برای برنامه‌ی چاپ است.")
    for opt in (job.paper, job.carton):
        if opt is not None and not opt.is_active and opt.pk not in _options_before(job):
            raise ValidationError(f"«{opt}» غیرفعال است.")


def _options_before(job) -> tuple:
    return ProductionJob.objects.filter(pk=job.pk).values_list("paper_id", "carton_id").first() or ()


def _fill(job, data) -> None:
    for f, v in data.items():
        if f not in EDITABLE:
            continue
        if isinstance(v, str):
            v = v[:ProductionJob._meta.get_field(f).max_length]
        setattr(job, f, v)


@transaction.atomic
def update_job(job, user, **data) -> ProductionJob:
    """Plan number, paper, carton, design… The quantity of an order's slitting
    job is پشتیبانی's decision on the order and does not change here."""
    guard(user, "edit")
    job = _lock(job.pk)
    _not_cancelled(job)
    if job.status == S.DONE and data.get("qty", job.qty) != job.qty:
        raise ValidationError("برنامه پایان یافته است؛ برای تغییر مقدار اول بازگشایی‌اش کنید.")
    before = audit.snapshot(job)
    if job.line_id:
        data.pop("title", None), data.pop("customer_name", None)
        if job.process == P.SLITTING and data.get("qty", job.qty) != job.qty:
            raise ValidationError("مقدار برنامه‌ی برش از سفارش می‌آید و این‌جا عوض نمی‌شود.")
    _fill(job, data)
    _check_job(job)
    if job.qty < job.produced:
        raise ValidationError(f"تا حالا {job.produced} {job.unit} تولید شده؛ مقدار برنامه کمتر از آن نمی‌شود.")
    if not job.line_id and not job.title:
        raise ValidationError("شرح محصول را بنویسید.")
    job.save()
    changes = audit.diff(before, audit.snapshot(job))
    if changes:
        audit.log(user, job, AuditLog.Action.UPDATE, {
            "text": "، ".join(EDITABLE.get(f.removesuffix("_id"), f) for f in changes), **changes})
    return job


@transaction.atomic
def create_print(line, user, qty=None, **data) -> ProductionJob:
    """The print job of an order row. Metres are the planner's to enter."""
    guard(user, "edit")
    line = lock_line(line.pk)
    if line.stage != Stage.EXECUTION:
        raise ValidationError("این سفارش در حال اجرا نیست.")
    if line.bought:
        raise ValidationError("لیبل و ریبون در کارخانه تولید نمی‌شود.")
    if line.jobs.filter(process=P.PRINT, status__in=ProductionJob.OPEN).exists():
        raise ValidationError("این سفارش برنامه‌ی چاپ باز دارد.")
    job = ProductionJob(line=line, process=P.PRINT, qty=qty or 0)
    _fill(job, {"print_design": line.print_text, **{k: v for k, v in data.items() if k not in ("title", "customer_name")}})
    _check_job(job)
    job.number = next_number("MO", demo=line.sheet.is_demo)
    job.save()
    audit.log(user, job, AuditLog.Action.CREATE, audit.snapshot(job))
    log(line, A.JOB, user, "کارخانه", f"{job}: چاپ {job.qty} متر")
    return job


@transaction.atomic
def delete_job(job, user) -> None:
    """Only a job made here and never worked on. An order's slitting job is
    cancelled, not deleted."""
    guard(user, "manage")
    job = _lock(job.pk)
    if job.line_id and job.process == P.SLITTING:
        raise ValidationError("برنامه‌ی برشِ سفارش حذف نمی‌شود؛ لغوش کنید.")
    if job.outputs.exists():
        raise ValidationError("برنامه‌ای که سابقه‌ی تولید دارد حذف نمی‌شود؛ لغوش کنید.")
    audit.log(user, job, AuditLog.Action.DELETE, audit.snapshot(job))
    if job.line_id:
        log(job.line, A.CANCELLED, user, "کارخانه", f"{job}: حذف برنامه‌ی چاپ")
    job.delete()


@transaction.atomic
def create_without_order(user, title, qty, reason, process=P.SLITTING, **data) -> ProductionJob:
    """A job no order asked for — for stock, or work already open when the
    Excel file was retired."""
    guard(user, "manage")
    if process not in P.values:
        raise ValidationError("فرایند نامعتبر است.")
    if not qty or qty <= 0:
        raise ValidationError("مقدار برنامه را وارد کنید.")
    job = ProductionJob(
        process=process, qty=qty, title=_reason(title, "شرح محصول را بنویسید.")[:150],
        no_order_reason=_reason(reason, "دلیل برنامه‌ی بدون سفارش را بنویسید."),
    )
    _fill(job, data)
    _check_job(job)
    job.number = next_number("MO")
    job.save()
    audit.log(user, job, AuditLog.Action.CREATE, audit.snapshot(job))
    return job


# -- making -----------------------------------------------------------------

@transaction.atomic
def supply(line: OrderLine, user, stock: int = 0, ready_by=None) -> OrderLine:
    """
    The factory's answer to a signed row: «`stock` رول در انبار داریم». That
    becomes a load at once; the rest waits for its نوبت on برنامه تولید, the
    only place that says when — a date given here would go around the plan.
    (A demo row is not on the plan, so it does take its date here.)

    پشتیبانی answers the same for a label or a ribbon: how many are in hand
    (they go out from انبار تهران), and that the rest is ordered — with the day
    it arrives, once the supplier has given one.
    """
    job = _row_job(line)
    _guard_job(user, job, "record")
    job = _lock(job.pk)
    _open(job)
    line = job.line
    store = Source.TEHRAN if line.bought else Source.FACTORY
    left = job.qty - job.produced
    if left <= 0:
        raise ValidationError(f"ردیف {line.row}: چیزی نمانده است؛ فقط پایان آن را ثبت کنید.")
    if not 0 <= stock <= left:
        raise ValidationError(f"ردیف {line.row}: موجودی انبار باید بین ۰ و {left} باشد.")
    rest = left - stock
    if line.on_plan and ready_by:
        raise ValidationError(f"ردیف {line.row}: زمان تولید در «برنامه تولید» مشخص می‌شود؛ اینجا فقط موجودی انبار را ثبت کنید.")
    if line.on_plan and not stock:
        raise ValidationError(f"ردیف {line.row}: موجودی انبار را وارد کنید، یا در «برنامه تولید» برایش نوبت بگذارید.")
    # A supplier's day may not be known yet; that the order is placed, is.
    if rest and not ready_by and not line.on_plan and not line.bought:
        raise ValidationError(f"ردیف {line.row}: {rest} رول دیگر کی تولید می‌شود؟ تاریخ را مشخص کنید.")

    before = audit.snapshot(job)
    said = []
    if stock:
        field = "qty_tehran" if line.bought else "qty_factory"
        setattr(line, field, getattr(line, field) + stock)
        line.qty_produce = max(line.qty_produce - stock, 0)
        line.save(update_fields=["qty_factory", "qty_tehran", "qty_produce", "updated_at"])
        job.qty -= stock
        said.append(f"{stock} رول در {store.label}")
    if rest and line.on_plan:
        said.append(f"{rest} رول دیگر منتظر برنامه تولید")
    elif rest:
        job.planned_date = ready_by
        if job.status == S.QUEUED:
            job.status = S.SCHEDULED
        if line.bought:
            said.append(f"{rest} رول سفارش داده شد؛ " + (f"تا {jdate(ready_by)} می‌رسد" if ready_by else "زمان رسیدن معلوم نیست"))
        else:
            said.append(f"{rest} رول تا {jdate(ready_by)} تولید می‌شود")
    elif job.produced:
        job.status, job.finished_at, job.finished_by = S.DONE, timezone.now(), user
    else:
        job.status = S.CANCELLED
        job.note = job.cancel_reason = f"همه از {store.label}"
    job.save()
    text = "؛ ".join(said)
    audit.log(user, job, AuditLog.Action.UPDATE,
              {"event": str(A.SUPPLIED), "text": text, **audit.diff(before, audit.snapshot(job))})
    log(line, A.SUPPLIED, user, maker(line), text)
    if rest:
        notify([line.sheet.created_by, *releasers(line.sheet)], user, "approved",
               f"برگه {line.sheet.number} ردیف {line.row}: {text}.", line.sheet)
    if stock:
        ready(line, store, stock, user)
    return line


def _row_job(line: OrderLine) -> ProductionJob:
    job = line.jobs.filter(process=P.SLITTING, status__in=ProductionJob.OPEN).first()
    if job is None:
        raise ValidationError("این ردیف چیزی برای تأمین ندارد." if line.bought else "این ردیف تولید باز ندارد.")
    return job


@transaction.atomic
def start(job, user) -> ProductionJob:
    _guard_job(user, job, "record")
    job = _lock(job.pk)
    if job.status not in (S.QUEUED, S.SCHEDULED):
        raise ValidationError("این برنامه تولید قابل شروع نیست.")
    _set_status(job, user, S.RUNNING, A.STARTED, started_at=timezone.now())
    return job


@transaction.atomic
def add_output(job, user, qty: int, date=None, shift="", note="", run=None,
               client_key=None, confirm=False) -> JobOutput:
    """
    Record what was made, and put it up as a load at once.

    With `run`, the day and shift are the run's. Without it, the entry joins
    the job's only run of that day (and shift, if named), or stands alone.
    Never creates a run, never closes the job.
    """
    _guard_job(user, job, "record")
    job = _lock(job.pk)
    if client_key:
        again = JobOutput.objects.filter(client_key=client_key).first()
        if again:
            if (again.job_id, again.qty) != (job.pk, qty):
                raise ValidationError("این ثبت قبلاً با مقدار دیگری انجام شده است.")
            return again
    _open(job)
    if not qty or qty <= 0:
        raise ValidationError("مقدار تولید را وارد کنید.")
    if run is not None:
        if run.job_id != job.pk:
            raise ValidationError("این نوبت مال این برنامه نیست.")
    else:
        date = date or timezone.localdate()
        code = shift_code(shift)
        same = list(job.runs.filter(date=date, **({"shift": code} if code else {}))[:2])
        run = same[0] if len(same) == 1 else None
    if run is not None:
        date, shift = run.date, run.shift
    if job.line_id and job.line.bought and qty > job.qty - job.produced:
        raise ValidationError(f"بیش از مانده ({max(job.qty - job.produced, 0)} رول) است.")
    _check_over(job, qty, confirm)

    out = JobOutput.objects.create(
        job=job, run=run, qty=qty, date=date, shift=shift_code(shift) or shift or "",
        note=(note or "")[:200], client_key=client_key, created_by=user,
    )
    text = f"{qty} {job.unit}" + (f" · {note}" if note else "")
    facts = {"output": out.pk, "qty": qty, "run": out.run_id}
    if job.status == S.RUNNING:
        _record(job, user, A.OUTPUT, text, facts)
    else:
        _set_status(job, user, S.RUNNING, A.OUTPUT, text, started_at=job.started_at or timezone.now())
    _hand_over(job, user)
    return out


@transaction.atomic
def record_produced(line: OrderLine, user, qty: int, date, note="", **kw) -> OrderLine:
    """
    «تولید شد» on the order row itself — or «رسید» for what پشتیبانی bought
    in. Same rules, same record; only the job is found from the row.

    A job with no نوبت is followed from its row alone, so there the last roll
    closes it. One on برنامه تولید waits for «پایان تولید».
    """
    job = _row_job(line)
    add_output(job, user, qty, date, note=note, **kw)
    job = _lock(job.pk)
    if job.status == S.RUNNING and job.produced >= job.qty and not job.runs.exists():
        _set_status(job, user, S.DONE, A.PRODUCED, f"{job.produced} {job.unit}",
                    finished_at=timezone.now(), finished_by=user)
    return line


@transaction.atomic
def void_output(out, user, reason) -> JobOutput:
    """Take an entry back. Its rolls leave the loads still waiting to ship;
    if they have already shipped, it cannot be taken back."""
    _guard_job(user, out.job, "manage")
    reason = _reason(reason, "دلیل ابطال را بنویسید.")
    job = _lock(out.job_id)
    out = JobOutput.objects.select_for_update().get(pk=out.pk)
    if out.voided_at:
        raise ValidationError("این ثبت قبلاً باطل شده است.")
    if job.line_id and job.line.stage != Stage.EXECUTION:
        raise ValidationError("سفارش این برنامه بسته شده است.")
    out.voided_at, out.voided_by, out.void_reason = timezone.now(), user, reason
    out.save(update_fields=["voided_at", "voided_by", "void_reason"])
    _take_back(job, user, out.qty)
    _record(job, user, A.VOIDED, f"{out.qty} {job.unit} — {reason}", {"output": out.pk, "qty": out.qty})
    return out


@transaction.atomic
def edit_output(out, user, confirm=False, **data) -> JobOutput:
    """
    Put a wrong entry right: how many, on which run or day, the note. More
    rolls go up as a load of their own; fewer leave the loads not yet shipped.
    """
    _guard_job(user, out.job, "manage")
    job = _lock(out.job_id)
    _not_cancelled(job)
    out = JobOutput.objects.select_for_update().get(pk=out.pk)
    if out.voided_at:
        raise ValidationError("این ثبت باطل شده است.")
    before, had = audit.snapshot(out), out.qty
    if "run" in data:
        out.run = data["run"]
        if out.run and out.run.job_id != job.pk:
            raise ValidationError("این نوبت مال این برنامه نیست.")
    if out.run:
        out.date, out.shift = out.run.date, out.run.shift
    else:
        out.date = data.get("date") or out.date
        out.shift = shift_code(data.get("shift")) or out.shift
    if "note" in data:
        out.note = (data["note"] or "")[:200]
    qty = data.get("qty", had)
    if qty != had:
        _open(job)
        if not qty or qty <= 0:
            raise ValidationError("مقدار تولید را وارد کنید؛ برای پاک کردن، ابطال را بزنید.")
        if job.line_id and job.line.stage != Stage.EXECUTION:
            raise ValidationError("سفارش این برنامه بسته شده است.")
        if qty > had:
            _check_over(job, qty - had, confirm)
        out.qty = qty
    out.save()
    changes = audit.diff(before, audit.snapshot(out))
    if not changes:
        return out
    if qty > had:
        _hand_over(job, user)
    elif qty < had:
        _take_back(job, user, had - qty)
    day = jalali.format_day(*jalali.from_gregorian(out.date))
    text = f"اصلاح ثبت: {had} به {qty} {job.unit}" if qty != had else f"اصلاح ثبت {qty} {job.unit}"
    _record(job, user, A.OUTPUT, f"{text} · {day}", {"output": out.pk, **changes})
    return out


# -- closing ----------------------------------------------------------------

@transaction.atomic
def finish(job, user, note="", confirm=False) -> ProductionJob:
    """
    «پایان تولید»: every run of the job goes green. Reaching zero never does
    this by itself. With something left it takes a yes and a reason.
    """
    _guard_job(user, job, "manage")
    job = _lock(job.pk)
    _open(job)
    made = job.produced
    if not made and not job.excel_key:
        raise ValidationError("هنوز تولیدی ثبت نشده است.")
    left = max(job.qty - made, 0)
    if left:
        if not confirm:
            raise NeedsConfirm(f"{left} {job.unit} از برنامه مانده است. با همین مقدار بسته شود؟", remaining=left)
        note = _reason(note, "دلیل پایان با مانده را بنویسید.")
    text = f"{made} {job.unit}" + (f"، با {left} مانده — {note}" if left else "")
    _set_status(job, user, S.DONE, A.PRODUCED, text, finished_at=timezone.now(), finished_by=user,
                finish_reason=(note or "")[:300])
    _hand_over(job, user)
    _tell_shortage(job, user)
    refresh_done(job.line, user)
    return job


@transaction.atomic
def reopen(job, user, reason) -> ProductionJob:
    """Undo a mistaken «پایان» — unless the rest was settled some other way."""
    _guard_job(user, job, "manage")
    reason = _reason(reason, "دلیل بازگشایی را بنویسید.")
    job = _lock(job.pk)
    if job.status != S.DONE:
        raise ValidationError("فقط برنامه‌ی پایان‌یافته بازگشایی می‌شود.")
    if job.line_id:
        if job.line.stage != Stage.EXECUTION:
            raise ValidationError("سفارش این برنامه بسته شده است.")
        if job.line.jobs.filter(process=job.process, status__in=ProductionJob.OPEN).exists():
            raise ValidationError("برای این ردیف برنامه‌ی باز دیگری هست.")
        if job.process == P.SLITTING and shortage(job.line) < job.qty - job.produced:
            raise ValidationError("درباره‌ی کسری این سفارش تصمیم گرفته شده؛ بازگشایی ممکن نیست.")
    _set_status(job, user, S.RUNNING, A.REOPENED, reason, finished_at=None, finished_by=None, finish_reason="")
    return job


@transaction.atomic
def cancel_job(job, user, note) -> ProductionJob:
    """Stop the job. What it already made is real and stays on its way."""
    if not roles.is_ceo(user):
        _guard_job(user, job, "manage")
    note = _reason(note, "دلیل لغو را بنویسید.")
    job = _lock(job.pk)
    _open(job)
    _set_status(job, user, S.CANCELLED, A.CANCELLED, note, cancel_reason=note)
    _hand_over(job, user)
    _tell_shortage(job, user)
    refresh_done(job.line, user)
    return job


# -- the rolls' way to the customer -----------------------------------------

def _counts(line: OrderLine) -> tuple[int, int, int]:
    """(made, handed over, the most production may hand over) for a row."""
    made = JobOutput.objects.filter(
        job__line=line, job__process=P.SLITTING, voided_at__isnull=True,
    ).aggregate(s=Sum("qty"))["s"] or 0
    live = line.dispatches.exclude(status=Dispatch.Status.CANCELLED)
    handed = live.filter(from_production=True).aggregate(s=Sum("qty"))["s"] or 0
    stock = live.filter(from_production=False).aggregate(s=Sum("qty"))["s"] or 0
    return made, handed, max(line.rolls - line.qty_waived - stock, 0)


def _hand_over(job, user) -> int:
    """
    Put up as a load what was made and not put up yet — of every job of the
    row, cancelled ones too — and مدیر فروش is asked whether it goes. Surplus
    beyond the order is not sent. Always a load of its own: one already asked
    about must not grow under the answer.
    """
    line = job.line
    if line is None or job.process != P.SLITTING or line.stage != Stage.EXECUTION:
        return 0
    made, handed, cap = _counts(line)
    qty = min(made, cap) - handed
    if qty <= 0:
        return 0
    ready(line, Source.TEHRAN if line.bought else Source.FACTORY, qty, user, from_production=True)
    return qty


def _take_back(job, user, voided: int) -> None:
    """A voided entry's rolls leave the waiting loads, undated ones first."""
    line = job.line
    if line is None or job.process != P.SLITTING:
        return
    made, handed, cap = _counts(line)
    # Never more than this entry put in: surplus was not handed over, and an
    # older mismatch is not this entry's to fix.
    back = min(voided, max(handed - min(made, cap), 0))
    if not back:
        return
    loads = list(line.dispatches.select_for_update().filter(
        from_production=True, status=Dispatch.Status.READY))
    waiting = sum(d.qty for d in loads)
    if waiting < back:
        raise ValidationError(
            f"{back - waiting} رول از این ثبت ارسال شده است؛ ابطال ممکن نیست.")
    for d in sorted(loads, key=lambda d: (d.planned_on is not None, -d.pk)):
        take = min(back, d.qty)
        if take == d.qty:
            d.status = Dispatch.Status.CANCELLED
        else:
            d.qty -= take
        d.save(update_fields=["qty", "status", "updated_at"])
        back -= take
        if not back:
            break


# -- کسری ---------------------------------------------------------------------

def _tell_shortage(job, user) -> None:
    line = job.line
    short = shortage(line) if line is not None and job.process == P.SLITTING else 0
    if short:
        log(line, A.SHORTAGE, user, "", f"{short} رول")
        notify(roles.support_users(), user, "submitted",
               f"برگه {line.sheet.number} ردیف {line.row}: {short} رول کسری {'تأمین' if line.bought else 'تولید'} — منتظر تصمیم شما.", line.sheet)


@transaction.atomic
def resolve_shortage(line, user, action: str, qty=None, source=None, note="") -> OrderLine:
    """
    پشتیبانی decides about rolls that were ordered and not made:
    `produce` (a new job), `stock` (from a warehouse) or `waive` (the
    customer takes less — needs a reason). Part by part is fine.
    """
    if not roles.is_support(user):
        raise PermissionDenied("تصمیم درباره‌ی کسری با پشتیبانی است.")
    line = lock_line(line.pk)
    short = shortage(line)
    if not short:
        raise ValidationError("این ردیف کسری ندارد.")
    qty = short if qty is None else qty
    if qty <= 0 or qty > short:
        raise ValidationError(f"مقدار باید بین ۱ و {short} باشد.")
    if action == "produce":
        job = open_job(line, qty, user)
        text = f"{qty} رول دوباره به {'تأمین' if line.bought else 'تولید'} رفت ({job})"
    elif action == "stock":
        if source not in Source.values:
            raise ValidationError("انبار را انتخاب کنید.")
        ready(line, source, qty, user)
        text = f"{qty} رول از {Source(source).label}"
    elif action == "waive":
        note = _reason(note, "دلیل پذیرش کسری را بنویسید.")
        if not line.dispatches.exclude(status=Dispatch.Status.CANCELLED).exists() and qty == line.rolls - line.qty_waived:
            raise ValidationError("چیزی برای تحویل نمانده است؛ خود ردیف را لغو کنید.")
        line.qty_waived += qty
        line.save(update_fields=["qty_waived", "updated_at"])
        text = f"{qty} رول کسری پذیرفته شد"
    else:
        raise ValidationError("تصمیم نامعتبر است.")
    log(line, A.SHORTAGE, user, "پشتیبانی", text + (f" — {note}" if note else ""))
    audit.log(user, line, AuditLog.Action.UPDATE, {"shortage": action, "qty": qty, "reason": note})
    refresh_done(line, user)
    return line
