"""
Everything that moves a row forward. Views only check the request's shape
and call in here, so the rules live in one place and the tests exercise
exactly what the screens do.
"""
from __future__ import annotations

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.core import audit
from apps.core.models import AuditLog, Notification
from apps.orders import roles
from apps.orders.models import (
    EDITABLE_STAGES, REVIEW_STAGES, Dispatch, LineEvent, OrderLine,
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


def lock_line(pk) -> OrderLine:
    """
    The row, locked. Production, dispatch and cancelling all move the same
    rolls, so each of them takes this lock first and then reads the counts.
    (SQLite has no row locks; there the database itself is the lock.)
    """
    return OrderLine.objects.select_for_update(of=("self",)).select_related("sheet").get(pk=pk)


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
        sheet.number = next_number("SO")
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
            line=line, qty=line.qty_produce, number=next_number("MO"),
        )
        audit.log(actor, job, AuditLog.Action.CREATE, audit.snapshot(job))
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
    line = lock_line(line.pk)
    if line.stage in (Stage.DONE, Stage.CANCELLED, Stage.REJECTED):
        raise ValidationError("این ردیف بسته شده است.")
    own = line.sheet.created_by_id == user.pk and line.stage != Stage.EXECUTION
    if not (own or roles.is_ceo(user) or roles.is_support(user) or user.is_superuser):
        raise PermissionDenied("اجازه‌ی لغو این ردیف را ندارید.")
    if line.stage != Stage.DRAFT and not note.strip():
        raise ValidationError("دلیل لغو را بنویسید.")
    for job in line.jobs.filter(status__in=ProductionJob.OPEN):
        before = job.status
        job.status = ProductionJob.Status.CANCELLED
        job.cancel_reason = (note or "")[:300]
        job.save(update_fields=["status", "cancel_reason", "updated_at"])
        audit.log(user, job, AuditLog.Action.UPDATE,
                  {"status": {"before": before, "after": job.status}, "reason": note})
    line.dispatches.filter(status=Dispatch.Status.READY).update(status=Dispatch.Status.CANCELLED)
    log(line, A.CANCELLED, user, "", note)
    _set_stage(line, Stage.CANCELLED)
    return line


# -- dispatch ---------------------------------------------------------------

def _locked(d: Dispatch) -> Dispatch:
    line = lock_line(d.line_id)
    d = Dispatch.objects.select_for_update().get(pk=d.pk)
    d.line = line
    return d


def sent_up(line: OrderLine) -> int:
    """Rolls already given to پشتیبانی for this row, from stock or production."""
    return line.dispatches.exclude(status=Dispatch.Status.CANCELLED).aggregate(s=Sum("qty"))["s"] or 0


def shortage(line: OrderLine) -> int:
    """
    کسری — rolls ordered that nothing is going to supply: no open job, no
    load, not waived. While a job is open the answer is zero; it may still
    make them.
    """
    if line.stage != Stage.EXECUTION or line.jobs.filter(
            process=ProductionJob.Process.SLITTING, status__in=ProductionJob.OPEN).exists():
        return 0
    return max(line.rolls - line.qty_waived - sent_up(line), 0)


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
    d = _locked(d)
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
    d = _locked(d)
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
    d = _locked(d)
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
    """Close the row once every roll ordered is delivered or waived. A job
    finished short leaves it open — پشتیبانی decides about the rest."""
    if line is None or line.stage != Stage.EXECUTION:
        return
    if line.jobs.filter(process=ProductionJob.Process.SLITTING, status__in=ProductionJob.OPEN).exists():
        return
    live = line.dispatches.exclude(status=Dispatch.Status.CANCELLED)
    if not live.exists() or live.exclude(status=Dispatch.Status.DELIVERED).exists():
        return
    if sent_up(line) + line.qty_waived < line.rolls:
        return
    _set_stage(line, Stage.DONE)
    notify([line.sheet.created_by], user, "approved",
           f"برگه {line.sheet.number} ردیف {line.row} کامل تحویل شد.", line.sheet)
