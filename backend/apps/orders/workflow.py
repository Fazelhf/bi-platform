"""
Everything that moves a row forward. Views only check the request's shape
and call in here, so the rules live in one place and the tests exercise
exactly what the screens do.
"""
from __future__ import annotations

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.core.models import Notification
from apps.orders import roles
from apps.orders.models import (
    EDITABLE_STAGES, REVIEW_STAGES, Dispatch, JobOutput, LineEvent, OrderLine,
    OrderSheet, ProductionJob, Source, Stage, next_number,
)

A = LineEvent.Action

ROLE_LABEL = {
    Stage.SALES: "مدیر فروش",
    Stage.SUPPORT: "مدیر پشتیبانی",
    Stage.CEO: "مدیرعامل",
}
NEXT_STAGE = {Stage.SALES: Stage.SUPPORT, Stage.SUPPORT: Stage.CEO, Stage.CEO: Stage.EXECUTION}

#: What a row is made of — what the submitter fills and a reviewer may adjust.
EDIT_FIELDS = (
    "product", "product_label", "width_mm", "length_m", "grammage", "paper_type",
    "print_type", "print_text", "carton_type", "per_carton", "cartons", "rolls",
    "customer", "customer_name", "marketer", "marketer_name", "settlement",
    "priority", "due_date", "note",
)


# -- small helpers --------------------------------------------------------

def _name(user) -> str:
    return str(user) if user else ""


def log(line, action, actor=None, as_role="", note="", changes=None, stage=None) -> LineEvent:
    return LineEvent.objects.create(
        line=line, action=action, actor=actor, as_role=as_role, note=note or "",
        changes=changes or {}, stage=stage if stage is not None else line.stage,
    )


def notify(users, actor, verb: str, message: str, sheet: OrderSheet) -> None:
    if sheet.is_demo:  # a demo bothers nobody
        return
    seen = set()
    rows = []
    for u in users:
        if not u or u.pk in seen or u.pk == getattr(actor, "pk", None):
            continue
        seen.add(u.pk)
        rows.append(Notification(
            recipient=u, actor=actor, verb=verb, message=message[:300],
            target_label="orders.OrderSheet", target_id=str(sheet.pk),
        ))
    Notification.objects.bulk_create(rows)


def _set_stage(line: OrderLine, stage: str) -> None:
    line.stage = stage
    line.stage_since = timezone.now()
    line.save(update_fields=["stage", "stage_since", "updated_at"])


def stage_people(line: OrderLine) -> list:
    """Whose signature the row is waiting for."""
    if line.stage == Stage.SALES:
        return [line.sheet.sales_manager] if line.sheet.sales_manager else roles.ceo_users()
    if line.stage == Stage.SUPPORT:
        return roles.support_users()
    if line.stage == Stage.CEO:
        return roles.ceo_users()
    if line.stage == Stage.REVISION:
        return [line.sheet.created_by]
    return []


def acting_role(user, line: OrderLine) -> str | None:
    """The hat `user` signs this row in, or None if it is not theirs to sign."""
    if line.stage == Stage.SALES:
        if line.sheet.sales_manager_id == user.pk or user.is_superuser:
            return ROLE_LABEL[Stage.SALES]
        if not line.sheet.sales_manager_id and roles.is_ceo(user):
            return ROLE_LABEL[Stage.SALES]
    elif line.stage == Stage.SUPPORT and roles.is_support(user):
        return ROLE_LABEL[Stage.SUPPORT]
    elif line.stage == Stage.CEO and roles.is_ceo(user):
        return ROLE_LABEL[Stage.CEO]
    return None


def _plain(v):
    if hasattr(v, "pk"):
        return v.pk
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return v


def apply_edits(line: OrderLine, data: dict) -> dict:
    """Write `data` onto the row; return {field: [before, after]} of real changes."""
    changes = {}
    for f in EDIT_FIELDS:
        if f not in data:
            continue
        before, after = getattr(line, f), data[f]
        if after is None and f in {"product_label", "paper_type", "print_type", "print_text",
                                   "carton_type", "customer_name", "marketer_name",
                                   "settlement", "note"}:
            after = ""
        if _plain(before) != _plain(after):
            changes[f] = [_plain(before), _plain(after)]
            setattr(line, f, after)
    # Cartons × per carton is the roll count, unless rolls were typed outright.
    if "rolls" not in data and line.per_carton and line.cartons:
        total = line.per_carton * line.cartons
        if total != line.rolls:
            changes["rolls"] = [line.rolls, total]
            line.rolls = total
    if line.customer_id and not line.customer_name:
        line.customer_name = line.customer.name_fa
    if line.marketer_id and not line.marketer_name:
        line.marketer_name = _name(line.marketer)
    if line.product_id and not line.product_label:
        line.product_label = line.product.name_fa
    return changes


def validate_line(line: OrderLine) -> None:
    errors = {}
    if not (line.product_id or line.product_label or (line.width_mm and line.length_m)):
        errors["product"] = "کالا را انتخاب کنید."
    if not line.rolls:
        errors["rolls"] = "تعداد رول را وارد کنید."
    if not (line.customer_id or line.customer_name):
        errors["customer"] = "خریدار را مشخص کنید."
    if errors:
        raise ValidationError({"row": line.row, **errors})


# -- the submitter ---------------------------------------------------------

@transaction.atomic
def submit(sheet: OrderSheet, user) -> list[OrderLine]:
    """Send every draft (or returned) row of the sheet up for signatures."""
    if sheet.created_by_id != user.pk and not user.is_superuser:
        raise PermissionDenied("فقط ثبت‌کننده‌ی برگه می‌تواند آن را ارسال کند.")
    lines = list(sheet.lines.filter(stage__in=EDITABLE_STAGES))
    if not lines:
        raise ValidationError("ردیفی برای ارسال نیست.")
    for line in lines:
        validate_line(line)
    if not sheet.number:
        sheet.number = next_number("SO", demo=sheet.is_demo)
    manager = roles.sales_manager_for(sheet.created_by, sheet.channel)
    sheet.sales_manager = manager
    sheet.submitted_at = sheet.submitted_at or timezone.now()
    sheet.save()

    for line in lines:
        log(line, A.SUBMITTED, user, "ثبت‌کننده", stage=line.stage)
        _set_stage(line, Stage.SALES)
        if manager and manager.pk == sheet.created_by_id:
            # The head of the unit sent it: their signature as مدیر فروش is
            # the act of sending.
            log(line, A.APPROVED, user, ROLE_LABEL[Stage.SALES], "ثبت‌کننده خود مدیر فروش است.")
            _set_stage(line, Stage.SUPPORT)

    stage = lines[0].stage
    notify(stage_people(lines[0]), user, "submitted",
           f"برگه سفارش {sheet.number}: {len(lines)} ردیف منتظر تأیید شماست.", sheet)
    return lines


# -- the reviewers ---------------------------------------------------------

@transaction.atomic
def decide(line: OrderLine, user, action: str, note: str = "",
           edits: dict | None = None, allocation: dict | None = None) -> OrderLine:
    line = OrderLine.objects.select_for_update().select_related("sheet").get(pk=line.pk)
    if line.stage not in REVIEW_STAGES:
        raise ValidationError(f"ردیف {line.row} منتظر تأیید نیست.")
    as_role = acting_role(user, line)
    if not as_role:
        raise PermissionDenied(f"ردیف {line.row} منتظر امضای شما نیست.")
    stage = line.stage

    if edits:
        changes = apply_edits(line, edits)
        if changes:
            validate_line(line)
            line.save()
            log(line, A.EDITED, user, as_role, changes=changes)

    if action in ("reject", "revision") and not note.strip():
        raise ValidationError(f"ردیف {line.row}: دلیل را بنویسید.")

    if action == "approve":
        if stage == Stage.SUPPORT:
            _allocate(line, allocation or {})
        log(line, A.APPROVED, user, as_role, note,
            changes=_alloc_changes(line) if stage == Stage.SUPPORT else None)
        nxt = NEXT_STAGE[stage]
        _set_stage(line, nxt)
        if nxt == Stage.EXECUTION:
            execute(line, user)
        else:
            notify(stage_people(line), user, "submitted",
                   f"برگه سفارش {line.sheet.number} ردیف {line.row}: منتظر تأیید شما.", line.sheet)
    elif action == "reject":
        log(line, A.REJECTED, user, as_role, note)
        _set_stage(line, Stage.REJECTED)
        notify([line.sheet.created_by], user, "rejected",
               f"برگه سفارش {line.sheet.number} ردیف {line.row} رد شد: {note}", line.sheet)
    elif action == "revision":
        log(line, A.REVISION, user, as_role, note)
        _set_stage(line, Stage.REVISION)
        notify([line.sheet.created_by], user, "revision",
               f"برگه سفارش {line.sheet.number} ردیف {line.row} برای اصلاح برگشت: {note}", line.sheet)
    else:
        raise ValidationError("تصمیم نامعتبر است.")
    return line


def _allocate(line: OrderLine, allocation: dict) -> None:
    def n(k):
        try:
            return max(int(allocation.get(k) or 0), 0)
        except (TypeError, ValueError):
            raise ValidationError(f"ردیف {line.row}: مقدار نامعتبر است.")

    if allocation:
        line.qty_factory, line.qty_tehran, line.qty_produce = n("factory"), n("tehran"), n("produce")
    total = line.qty_factory + line.qty_tehran + line.qty_produce
    if total != line.rolls:
        raise ValidationError(
            f"ردیف {line.row}: جمع انبار کارخانه، انبار تهران و تولید ({total}) "
            f"باید برابر تعداد سفارش ({line.rolls}) باشد."
        )
    line.save(update_fields=["qty_factory", "qty_tehran", "qty_produce", "updated_at"])


def _alloc_changes(line) -> dict:
    return {"allocation": {"factory": line.qty_factory, "tehran": line.qty_tehran,
                           "produce": line.qty_produce}}


def execute(line: OrderLine, actor) -> None:
    """The CEO signed: open a production job and the dispatches from stock."""
    for source, qty in ((Source.FACTORY, line.qty_factory), (Source.TEHRAN, line.qty_tehran)):
        if qty:
            Dispatch.objects.create(line=line, source=source, qty=qty)
            log(line, A.READY, actor, "", f"{qty} رول از {Source(source).label}")
    if line.qty_produce:
        job = ProductionJob.objects.create(
            line=line, qty=line.qty_produce, number=next_number("MO", demo=line.sheet.is_demo),
        )
        log(line, A.JOB, actor, "", f"{job.number}: {job.qty} رول")
        notify(roles.factory_users(), actor, "submitted",
               f"دستور تولید {job.number}: {job.qty} رول {line.spec} — در صف برنامه‌ریزی.", line.sheet)
    if line.qty_factory or line.qty_tehran:
        notify(roles.support_users(), actor, "approved",
               f"برگه سفارش {line.sheet.number} ردیف {line.row}: آماده ارسال از انبار.", line.sheet)
    notify([line.sheet.created_by], actor, "approved",
           f"برگه سفارش {line.sheet.number} ردیف {line.row} را مدیرعامل تأیید کرد.", line.sheet)


@transaction.atomic
def cancel(line: OrderLine, user, note: str) -> OrderLine:
    if line.stage in (Stage.DONE, Stage.CANCELLED, Stage.REJECTED):
        raise ValidationError("این ردیف بسته شده است.")
    own = line.sheet.created_by_id == user.pk and line.stage != Stage.EXECUTION
    if not (own or roles.is_ceo(user) or roles.is_support(user) or user.is_superuser):
        raise PermissionDenied("اجازه‌ی لغو این ردیف را ندارید.")
    if line.stage != Stage.DRAFT and not note.strip():
        raise ValidationError("دلیل لغو را بنویسید.")
    line.jobs.filter(status__in=ProductionJob.OPEN).update(status=ProductionJob.Status.CANCELLED)
    line.dispatches.filter(status=Dispatch.Status.READY).update(status=Dispatch.Status.CANCELLED)
    log(line, A.CANCELLED, user, "", note)
    _set_stage(line, Stage.CANCELLED)
    return line


# -- production -------------------------------------------------------------

def _guard_factory(user):
    if not roles.is_factory(user):
        raise PermissionDenied("برنامه‌ریزی و ثبت تولید با کارخانه است.")


@transaction.atomic
def schedule(job: ProductionJob, user, machine=None, planned_date=None,
             sequence=None, note=None) -> ProductionJob:
    _guard_factory(user)
    if job.status not in ProductionJob.OPEN:
        raise ValidationError("این دستور تولید بسته شده است.")
    job.machine = machine
    job.planned_date = planned_date
    if sequence is not None:
        job.sequence = sequence
    if note is not None:
        job.note = note
    if job.status == ProductionJob.Status.QUEUED and planned_date:
        job.status = ProductionJob.Status.SCHEDULED
    if not planned_date and job.status == ProductionJob.Status.SCHEDULED:
        job.status = ProductionJob.Status.QUEUED
    job.save()
    where = " · ".join(x for x in (str(machine or ""), str(planned_date or "")) if x)
    log(job.line, A.SCHEDULED, user, "کارخانه", f"{job.number}: {where}")
    return job


@transaction.atomic
def start(job: ProductionJob, user) -> ProductionJob:
    _guard_factory(user)
    if job.status not in (ProductionJob.Status.QUEUED, ProductionJob.Status.SCHEDULED):
        raise ValidationError("این دستور تولید قابل شروع نیست.")
    job.status = ProductionJob.Status.RUNNING
    job.started_at = timezone.now()
    job.save()
    log(job.line, A.STARTED, user, "کارخانه", job.number)
    return job


@transaction.atomic
def add_output(job: ProductionJob, user, qty: int, date, shift="", note="") -> JobOutput:
    _guard_factory(user)
    if job.status not in ProductionJob.OPEN:
        raise ValidationError("این دستور تولید بسته شده است.")
    if not qty or qty <= 0:
        raise ValidationError("مقدار تولید را وارد کنید.")
    if job.status != ProductionJob.Status.RUNNING:
        job.status = ProductionJob.Status.RUNNING
        job.started_at = job.started_at or timezone.now()
        job.save()
    out = JobOutput.objects.create(job=job, qty=qty, date=date, shift=shift, note=note, created_by=user)
    log(job.line, A.OUTPUT, user, "کارخانه", f"{job.number}: {qty} رول")
    return out


@transaction.atomic
def finish(job: ProductionJob, user, note="") -> ProductionJob:
    _guard_factory(user)
    if job.status not in ProductionJob.OPEN:
        raise ValidationError("این دستور تولید بسته شده است.")
    made = job.produced
    if not made:
        raise ValidationError("هنوز تولیدی ثبت نشده است.")
    job.status = ProductionJob.Status.DONE
    job.finished_at = timezone.now()
    job.save()
    short = f" (کمتر از دستور: {job.qty})" if made < job.qty else ""
    log(job.line, A.PRODUCED, user, "کارخانه", f"{job.number}: {made} رول{short} {note}".strip())
    _hand_over(job.line, user, f"{job.number} تولید شد")
    return job


def _hand_over(line: OrderLine, user, what: str) -> int:
    """
    What the factory has made and not yet handed to پشتیبانی becomes a load
    ready to ship from the factory's store. Returns how many rolls.
    """
    from django.db.models import Sum

    made = JobOutput.objects.filter(job__line=line).exclude(job__status=ProductionJob.Status.CANCELLED) \
        .aggregate(s=Sum("qty"))["s"] or 0
    handed = line.dispatches.filter(from_production=True).exclude(status=Dispatch.Status.CANCELLED) \
        .aggregate(s=Sum("qty"))["s"] or 0
    qty = made - handed
    if qty <= 0:
        return 0
    Dispatch.objects.create(line=line, source=Source.FACTORY, from_production=True, qty=qty)
    log(line, A.READY, user, "", f"{qty} رول تولیدشده در انبار کارخانه")
    notify(roles.support_users() + [line.sheet.created_by], user, "approved",
           f"{what}: {qty} رول آماده ارسال ({line.customer_name}).", line.sheet)
    return qty


@transaction.atomic
def record_produced(line: OrderLine, user, qty: int, date, note: str = "") -> OrderLine:
    """
    The factory says «تولید شد» on the row itself — no برنامه تولید needed.
    The rolls go straight to پشتیبانی as a load ready to ship; once the
    whole order is made, the production job closes.
    """
    _guard_factory(user)
    job = line.jobs.filter(status__in=ProductionJob.OPEN).order_by("pk").first()
    if job is None:
        raise ValidationError("این ردیف تولید باز ندارد.")
    if not qty or qty <= 0:
        raise ValidationError("مقدار تولید را وارد کنید.")
    left = job.qty - job.produced
    if qty > left:
        raise ValidationError(f"بیش از مانده‌ی تولید ({left} رول) است.")
    JobOutput.objects.create(job=job, qty=qty, date=date, note=note, created_by=user)
    log(line, A.OUTPUT, user, "کارخانه", f"{job.number}: {qty} رول" + (f" · {note}" if note else ""))
    job.started_at = job.started_at or timezone.now()
    if job.produced >= job.qty:
        job.status = ProductionJob.Status.DONE
        job.finished_at = timezone.now()
        log(line, A.PRODUCED, user, "کارخانه", f"{job.number}: {job.produced} رول")
    else:
        job.status = ProductionJob.Status.RUNNING
    job.save()
    _hand_over(line, user, f"{job.number} تولید شد")
    return line


@transaction.atomic
def cancel_job(job: ProductionJob, user, note: str) -> ProductionJob:
    if not (roles.is_factory(user) or roles.is_ceo(user) or user.is_superuser):
        raise PermissionDenied("اجازه‌ی لغو دستور تولید را ندارید.")
    if job.status not in ProductionJob.OPEN:
        raise ValidationError("این دستور تولید بسته شده است.")
    if not note.strip():
        raise ValidationError("دلیل لغو را بنویسید.")
    job.status = ProductionJob.Status.CANCELLED
    job.save()
    log(job.line, A.CANCELLED, user, "کارخانه", f"{job.number}: {note}")
    return job


# -- dispatch ---------------------------------------------------------------

def _guard_dispatch(user):
    if not roles.is_dispatcher(user):
        raise PermissionDenied("ثبت ارسال با پشتیبانی است.")


@transaction.atomic
def plan_dispatch(d: Dispatch, user, date, note="", qty=None) -> Dispatch:
    """
    پشتیبانی says when it leaves; the salesperson sees it on the row. With
    `qty` below the load, only that part is planned — the rest stays a load
    of its own, for its own date (ارسال در چند پارت).
    """
    _guard_dispatch(user)
    if d.status != Dispatch.Status.READY:
        raise ValidationError("این محموله آماده ارسال نیست.")
    if not date:
        raise ValidationError("تاریخ ارسال را مشخص کنید.")
    if qty not in (None, ""):
        try:
            qty = int(qty)
        except (TypeError, ValueError):
            raise ValidationError("مقدار نامعتبر است.")
        if qty <= 0 or qty > d.qty:
            raise ValidationError(f"مقدار این پارت باید بین ۱ و {d.qty} باشد.")
        if qty < d.qty:
            Dispatch.objects.create(line=d.line, source=d.source, from_production=d.from_production,
                                    qty=d.qty - qty)
            d.qty = qty
    d.planned_on = date
    if note:
        d.note = note
    d.save()
    log(d.line, A.PLANNED, user, "پشتیبانی", f"{d.qty} رول — ارسال در {_jdate(date)}" + (f" · {note}" if note else ""))
    notify([d.line.sheet.created_by], user, "approved",
           f"برگه {d.line.sheet.number} ردیف {d.line.row}: ارسال {d.qty} رول در {_jdate(date)}.", d.line.sheet)
    return d


def _jdate(d) -> str:
    from apps.core import jalali

    y, m, dd = jalali.from_gregorian(d)
    return f"{y}/{m:02d}/{dd:02d}"


@transaction.atomic
def ship(d: Dispatch, user, date, qty=None, carrier="", note="") -> Dispatch:
    _guard_dispatch(user)
    if d.status != Dispatch.Status.READY:
        raise ValidationError("این محموله آماده ارسال نیست.")
    qty = int(qty or d.qty)
    if qty <= 0 or qty > d.qty:
        raise ValidationError(f"مقدار ارسال باید بین ۱ و {d.qty} باشد.")
    if qty < d.qty:
        # Part goes now; the rest stays ready on a row of its own.
        Dispatch.objects.create(line=d.line, source=d.source, from_production=d.from_production,
                                qty=d.qty - qty)
        d.qty = qty
    d.status = Dispatch.Status.SHIPPED
    d.shipped_on, d.carrier, d.note = date, carrier, note
    d.save()
    log(d.line, A.SHIPPED, user, "پشتیبانی",
        f"{qty} رول از {d.get_source_display()}" + (f" · {carrier}" if carrier else ""))
    notify([d.line.sheet.created_by], user, "approved",
           f"برگه {d.line.sheet.number} ردیف {d.line.row}: {qty} رول ارسال شد.", d.line.sheet)
    return d


@transaction.atomic
def deliver(d: Dispatch, user, date, note="") -> Dispatch:
    if not (roles.is_dispatcher(user) or d.line.sheet.created_by_id == user.pk):
        raise PermissionDenied("ثبت تحویل با پشتیبانی یا کارشناس فروش است.")
    if d.status != Dispatch.Status.SHIPPED:
        raise ValidationError("این محموله هنوز ارسال نشده است.")
    d.status = Dispatch.Status.DELIVERED
    d.delivered_on = date
    if note:
        d.note = f"{d.note} · {note}".strip(" ·")
    d.save()
    log(d.line, A.DELIVERED, user, "", f"{d.qty} رول")
    refresh_done(d.line, user)
    return d


def refresh_done(line: OrderLine, user=None) -> None:
    """Close the row once nothing is left to make or to deliver."""
    if line.stage != Stage.EXECUTION:
        return
    if line.jobs.filter(status__in=ProductionJob.OPEN).exists():
        return
    live = line.dispatches.exclude(status=Dispatch.Status.CANCELLED)
    if not live.exists() or live.exclude(status=Dispatch.Status.DELIVERED).exists():
        return
    _set_stage(line, Stage.DONE)
    notify([line.sheet.created_by], user, "approved",
           f"برگه {line.sheet.number} ردیف {line.row} کامل تحویل شد.", line.sheet)
