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
    CHANNELS, PLAIN, EDITABLE_STAGES, PRIVATE_CHANNEL, PRIVATE_PREFIX, REVIEW_STAGES, SHEET_PREFIX, Dispatch, JobOutput,
    LineEvent, OrderLine,
    OrderSheet, ProductionJob, Source, Stage, next_number,
)

A = LineEvent.Action

ROLE_LABEL = {
    Stage.SALES: "مدیر فروش",
    Stage.SUPPORT: "مدیر پشتیبانی",
    Stage.CEO: "مدیرعامل",
}
NEXT_STAGE = {Stage.SALES: Stage.SUPPORT, Stage.SUPPORT: Stage.CEO, Stage.CEO: Stage.EXECUTION}

#: What a row is made of — what the submitter fills.
EDIT_FIELDS = (
    "item", "product", "product_label", "width_mm", "length_m", "height_mm", "label_rows",
    "labels_per_roll", "grammage", "paper_type",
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
            # The bell names who acted; مدیر سامانه is not named.
            recipient=u, actor=None if getattr(actor, "is_superuser", False) else actor, verb=verb, message=message[:300],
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


def maker(line: OrderLine) -> str:
    """Whose word it is for what انبار تهران does not have."""
    return "پشتیبانی" if line.bought else "کارخانه"


def stage_people(line: OrderLine) -> list:
    """Whose signature the row is waiting for."""
    if line.stage == Stage.SALES:
        return [line.sheet.sales_manager] if line.sheet.sales_manager else roles.ceo_users()
    if line.stage == Stage.SUPPORT:
        return roles.support_users()
    if line.stage == Stage.CEO:
        return roles.the_ceo() if line.sheet.private else roles.ceo_users()
    if line.stage == Stage.REVISION:
        return [line.sheet.created_by]
    return []


def acting_role(user, line: OrderLine) -> str | None:
    """The hat `user` signs this row in, or None if it is not theirs to sign.
    مدیر سامانه can stand in for any of them; the name stays off the
    signature (`LineEvent.signer`)."""
    if user.is_superuser:
        return ROLE_LABEL.get(line.stage)
    if line.stage == Stage.SALES:
        if line.sheet.sales_manager_id == user.pk:
            return ROLE_LABEL[Stage.SALES]
        if not line.sheet.sales_manager_id and roles.is_ceo(user):
            return ROLE_LABEL[Stage.SALES]
    elif line.stage == Stage.SUPPORT and roles.is_support(user):
        return ROLE_LABEL[Stage.SUPPORT]
    elif line.stage == Stage.CEO and roles.is_ceo(user):
        return ROLE_LABEL[Stage.CEO]
    return None


def todo(line: OrderLine, hats: roles.Hats) -> list[str]:
    """
    What this row needs from this person, now — the one list behind «منتظر
    من», the menu badge and the کارتابل.
    """
    if line.stage == Stage.REVISION:
        return ["revise"] if line.sheet.created_by_id == hats.user.pk else []
    if line.stage in REVIEW_STAGES:
        return ["sign"] if acting_role(hats.user, line) else []
    if line.stage != Stage.EXECUTION:
        return []
    out = []
    for j in line.jobs.all():
        if j.process != ProductionJob.Process.SLITTING or j.status not in ProductionJob.OPEN or not hats.supplies(line):
            continue
        made = sum(o.qty for o in j.outputs.all() if not o.voided_at)
        if line.on_plan:
            # Rolls wait here until they have a نوبت on برنامه تولید; a date
            # promised, or a «شروع», without one is not a plan.
            if not made and not j.runs.all():
                out.append("supply")
        elif j.status == ProductionJob.Status.QUEUED:
            out.append("supply")
        elif made < j.qty:
            out.append("make")
    if hats.support and shortage(line):
        out.append("shortage")
    for d in line.dispatches.all():
        if d.status != Dispatch.Status.READY:
            continue
        if d.release == Dispatch.Release.WAITING and hats.releases(line.sheet):
            out.append("release")
        elif d.release == Dispatch.Release.OK and hats.ships(d.source):
            out.append("ship")
    return list(dict.fromkeys(out))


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
        if f == "print_text" and (after or "").strip() == PLAIN:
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
    if not (line.product_id or line.product_label or (line.width_mm and (line.length_m or line.height_mm))):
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
        sheet.number = next_number(PRIVATE_PREFIX if sheet.private else SHEET_PREFIX, demo=sheet.is_demo)
    manager = None if sheet.private else roles.sales_manager_for(sheet.created_by, sheet.channel)
    sheet.sales_manager = manager
    sheet.submitted_at = sheet.submitted_at or timezone.now()
    sheet.save()

    for line in lines:
        log(line, A.SUBMITTED, user, "ثبت‌کننده", stage=line.stage)
        _set_stage(line, Stage.SUPPORT if sheet.private else Stage.SALES)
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
           allocation: dict | None = None) -> OrderLine:
    """Sign, return or reject — never change: a wrong quantity goes back to
    the salesperson, so what is signed is what they wrote."""
    line = OrderLine.objects.select_for_update().select_related("sheet").get(pk=line.pk)
    if line.stage not in REVIEW_STAGES:
        raise ValidationError(f"ردیف {line.row} منتظر تأیید نیست.")
    as_role = acting_role(user, line)
    if not as_role:
        raise PermissionDenied(f"ردیف {line.row} منتظر امضای شما نیست.")
    stage = line.stage

    if action in ("reject", "revision") and not note.strip():
        raise ValidationError(f"ردیف {line.row}: دلیل را بنویسید.")

    if action == "approve":
        if stage == Stage.SUPPORT:
            _allocate(line, allocation or {})
        log(line, A.APPROVED, user, as_role, note,
            changes=_alloc_changes(line) if stage == Stage.SUPPORT else None)
        nxt = NEXT_STAGE[stage]
        _set_stage(line, nxt)
        if nxt == Stage.CEO and line.sheet.private and roles.is_ceo(line.sheet.created_by):
            # مدیرعامل filed it: sending it was the signature.
            log(line, A.APPROVED, line.sheet.created_by, ROLE_LABEL[Stage.CEO], "ثبت‌کننده خود مدیرعامل است.")
            nxt = Stage.EXECUTION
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
    """پشتیبانی's whole question: how many does انبار تهران have? The rest is
    the factory's to answer — from its stock or from the line. Of a label or
    a ribbon the rest is hers too, to buy in."""
    raw = allocation.get("tehran")
    if raw in (None, ""):
        raise ValidationError(f"ردیف {line.row}: موجودی انبار تهران را مشخص کنید.")
    try:
        tehran = int(raw)
    except (TypeError, ValueError):
        raise ValidationError(f"ردیف {line.row}: مقدار نامعتبر است.")
    if not 0 <= tehran <= line.rolls:
        raise ValidationError(f"ردیف {line.row}: مقدار انبار تهران باید بین ۰ و {line.rolls} باشد.")
    line.qty_tehran, line.qty_factory, line.qty_produce = tehran, 0, line.rolls - tehran
    line.save(update_fields=["qty_factory", "qty_tehran", "qty_produce", "updated_at"])


def _alloc_changes(line) -> dict:
    return {"allocation": {"factory": line.qty_factory, "tehran": line.qty_tehran,
                           "produce": line.qty_produce}}


def execute(line: OrderLine, actor) -> None:
    """The CEO signed: what Tehran has is ready; the rest is asked of the
    factory — or of پشتیبانی, for what the factory does not make."""
    for source, qty in ((Source.FACTORY, line.qty_factory), (Source.TEHRAN, line.qty_tehran)):
        if qty:
            ready(line, source, qty, actor)
    # Rolls already made for this row before مدیر سامانه sent it back: they
    # are there, so they go up as a load and only the rest is asked for.
    made = JobOutput.objects.filter(
        job__line=line, job__process=ProductionJob.Process.SLITTING, voided_at__isnull=True,
    ).aggregate(s=Sum("qty"))["s"] or 0
    have = min(made, line.qty_produce)
    if have:
        ready(line, Source.TEHRAN if line.bought else Source.FACTORY, have, actor, from_production=True)
    if line.qty_produce - have:
        open_job(line, line.qty_produce - have, actor)
    notify([line.sheet.created_by], actor, "approved",
           f"برگه سفارش {line.sheet.number} ردیف {line.row} را مدیرعامل تأیید کرد.", line.sheet)


def open_job(line: OrderLine, qty: int, actor) -> ProductionJob:
    """Ask for `qty` rolls: of the factory, or of پشتیبانی for what is bought in."""
    job = ProductionJob.objects.create(
        line=line, qty=qty, number=next_number("PO" if line.bought else "MO", demo=line.sheet.is_demo),
    )
    audit.log(actor, job, AuditLog.Action.CREATE, audit.snapshot(job))
    log(line, A.JOB, actor, "", f"{job.number}: {job.qty} رول")
    ask = "در انبار تهران نیست؛ کی تأمین می‌شود؟" if line.bought \
        else "چند رول در انبار دارید و بقیه کی تولید می‌شود؟"
    notify(roles.suppliers(line), actor, "submitted",
           f"سفارش {line.sheet.number} ردیف {line.row}: {job.qty} رول {line.spec} — {ask}", line.sheet)
    return job


def releasers(sheet: OrderSheet) -> list:
    if sheet.private:
        return roles.the_ceo()
    return [sheet.sales_manager] if sheet.sales_manager else roles.ceo_users()


def ready(line: OrderLine, source: str, qty: int, actor, from_production=False) -> Dispatch:
    """A load is ready: ask مدیر فروش whether it goes; the salesperson sees it too."""
    private = line.sheet.private
    d = Dispatch.objects.create(line=line, source=source, qty=qty, from_production=from_production,
                                release=Dispatch.Release.OK if private else Dispatch.Release.WAITING)
    where = Source(source).label + ((" (تأمین‌شده)" if line.bought else " (تولیدشده)") if from_production else "")
    # One part of several: whoever is told of it is told what is still to come.
    left = sum(max(j.qty - j.produced, 0) for j in line.jobs.filter(
        process=ProductionJob.Process.SLITTING, status__in=ProductionJob.OPEN))
    more = f"؛ {left} رول دیگر مانده" if left else ""
    log(line, A.READY, actor, "", f"{qty} رول از {where}{more}")
    text = f"برگه {line.sheet.number} ردیف {line.row}: {qty} رول آماده ارسال از {where} ({line.customer_name}){more}."
    if private:  # no مدیر فروش to ask: straight to the warehouse that has it
        shippers = roles.support_users() if source == Source.TEHRAN else roles.factory_users()
        notify([*shippers, line.sheet.created_by], actor, "submitted", text, line.sheet)
        return d
    asked = releasers(line.sheet)
    notify(asked, actor, "submitted", f"{text} ارسال شود؟", line.sheet)
    if not roles.is_in(line.sheet.created_by, asked):
        notify([line.sheet.created_by], actor, "approved", f"{text} منتظر تأیید مدیر فروش.", line.sheet)
    return d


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
    _withdraw(line, user, note)
    log(line, A.CANCELLED, user, "", note)
    _set_stage(line, Stage.CANCELLED)
    return line


def _withdraw(line: OrderLine, user, note: str) -> None:
    """Call off the open jobs and the loads that have not left."""
    for job in line.jobs.filter(status__in=ProductionJob.OPEN):
        before = job.status
        job.status = ProductionJob.Status.CANCELLED
        job.cancel_reason = (note or "")[:300]
        job.save(update_fields=["status", "cancel_reason", "updated_at"])
        audit.log(user, job, AuditLog.Action.UPDATE,
                  {"status": {"before": before, "after": job.status}, "reason": note})
    line.dispatches.filter(status=Dispatch.Status.READY).update(status=Dispatch.Status.CANCELLED)


# -- مدیر سامانه: back a step, or a change at any stage ----------------------

#: Where a row can be sent back to, in order.
BACK_LABEL = {
    Stage.REVISION: "ثبت‌کننده (اصلاح)", Stage.SALES: "مدیر فروش",
    Stage.SUPPORT: "مدیر پشتیبانی", Stage.CEO: "مدیرعامل",
}


def back_stages(line: OrderLine) -> list[str]:
    order = list(BACK_LABEL)
    if line.stage == Stage.DRAFT:
        return []
    upto = order.index(line.stage) if line.stage in order else len(order)
    return [s for s in order[:upto] if not (s == Stage.SALES and line.sheet.private)
            # Nothing for مدیرعامل to sign before پشتیبانی has answered.
            and not (s == Stage.CEO and line.qty_factory + line.qty_tehran + line.qty_produce != line.rolls)]


def _admin(user) -> None:
    if not user.is_superuser:
        raise PermissionDenied("این کار فقط با مدیر سامانه است.")


@transaction.atomic
def send_back(line: OrderLine, user, stage: str, note: str = "") -> OrderLine:
    """The row waits again for an earlier signature. What was open for it is
    called off; rolls already made are kept and count when it is signed again."""
    _admin(user)
    line = lock_line(line.pk)
    if stage not in back_stages(line):
        raise ValidationError(f"ردیف {line.row} به این مرحله برنمی‌گردد.")
    if line.dispatches.filter(status__in=(Dispatch.Status.SHIPPED, Dispatch.Status.DELIVERED)).exists():
        raise ValidationError(f"بخشی از ردیف {line.row} ارسال شده است؛ اول ارسال آن را برگردانید.")
    text = f"برگشت به {BACK_LABEL[stage]}" + (f" — {note.strip()}" if note.strip() else "")
    _withdraw(line, user, text)
    line.qty_waived = 0
    if stage != Stage.CEO:
        line.qty_factory = line.qty_tehran = line.qty_produce = 0
    line.save(update_fields=["qty_waived", "qty_factory", "qty_tehran", "qty_produce", "updated_at"])
    log(line, A.REVISION if stage == Stage.REVISION else A.EDITED, user, "", text, changes={"back_to": stage})
    _set_stage(line, stage)
    notify(stage_people(line), user, "revision" if stage == Stage.REVISION else "submitted",
           f"برگه سفارش {line.sheet.number} ردیف {line.row}: {text}", line.sheet)
    return line


def load_before(d: Dispatch, sheet: OrderSheet) -> str:
    """The step a load can go back to, or ''."""
    if d.status == Dispatch.Status.DELIVERED:
        return "ارسال‌شده"
    if d.status == Dispatch.Status.SHIPPED:
        return "آماده ارسال"
    if d.status == Dispatch.Status.READY and d.release != Dispatch.Release.WAITING and not sheet.private:
        return "منتظر تأیید مدیر فروش"
    return ""


@transaction.atomic
def undo_load(d: Dispatch, user) -> Dispatch:
    """One step back for a load: تحویل → ارسال → آماده → منتظر مدیر فروش."""
    _admin(user)
    d = _locked(d)
    line = d.line
    to = load_before(d, line.sheet)
    if not to:
        raise ValidationError("این محموله مرحله‌ی قبلی ندارد.")
    if d.status == Dispatch.Status.DELIVERED:
        d.status, d.delivered_on = Dispatch.Status.SHIPPED, None
    elif d.status == Dispatch.Status.SHIPPED:
        # On a cancelled row it does not wait to be sent again.
        live = line.stage in (Stage.EXECUTION, Stage.DONE)
        d.status, d.shipped_on = Dispatch.Status.READY if live else Dispatch.Status.CANCELLED, None
    else:
        d.release, d.released_by, d.released_at, d.hold_note = Dispatch.Release.WAITING, None, None, ""
    d.save()
    log(line, A.EDITED, user, "", f"{d.qty} رول از {d.get_source_display()}: برگشت به «{to}»")
    if line.stage == Stage.DONE:
        _set_stage(line, Stage.EXECUTION)
    return d


@transaction.atomic
def admin_edit(line: OrderLine, user, data: dict) -> None:
    """Change a row that is already on its way, whatever its stage."""
    _admin(user)
    line = lock_line(line.pk)
    changes = apply_edits(line, data)
    if not changes:
        return
    validate_line(line)
    line.save()
    if "rolls" in changes:
        _resize(line, user)
    log(line, A.EDITED, user, "", changes=changes)
    refresh_done(line, user)


def _resize(line: OrderLine, user) -> None:
    """The quantity of a signed row changed: its split, its open job and
    what is still owed follow."""
    if line.stage not in (Stage.CEO, Stage.EXECUTION, Stage.DONE):
        return
    line.qty_tehran = min(line.qty_tehran, line.rolls)
    line.qty_factory = min(line.qty_factory, line.rolls - line.qty_tehran)
    line.qty_produce = line.rolls - line.qty_tehran - line.qty_factory
    line.save(update_fields=["qty_factory", "qty_tehran", "qty_produce", "updated_at"])
    if line.stage == Stage.CEO:
        return
    owed = line.rolls - line.qty_waived - sent_up(line)
    if owed < 0:
        raise ValidationError(
            f"ردیف {line.row}: {sent_up(line) + line.qty_waived} رول آن آماده یا ارسال شده است؛ "
            "برای تعداد کمتر اول ردیف را به مرحله‌ی قبل برگردانید.")
    job = line.jobs.filter(process=ProductionJob.Process.SLITTING, status__in=ProductionJob.OPEN).first()
    if job:
        before = audit.snapshot(job)
        if owed:
            job.qty = job.produced + owed
        elif job.produced:
            job.qty, job.status = job.produced, ProductionJob.Status.DONE
            job.finished_at, job.finished_by = timezone.now(), user
        else:
            job.status, job.cancel_reason = ProductionJob.Status.CANCELLED, "تعداد سفارش کم شد"
        job.save()
        audit.log(user, job, AuditLog.Action.UPDATE, audit.diff(before, audit.snapshot(job)))
    if line.stage == Stage.DONE and owed:
        _set_stage(line, Stage.EXECUTION)  # more was asked: پشتیبانی decides about the rest


def move_channel(sheet: OrderSheet, channel: str) -> None:
    """A sent sheet put in its right channel: that channel's مدیر فروش has it."""
    if channel not in dict(CHANNELS):
        raise ValidationError("کانال نامعتبر است.")
    if PRIVATE_CHANNEL in (channel, sheet.channel):
        raise ValidationError("کانال نمابر مهر شماره‌ی جدا دارد و بعد از ارسال عوض نمی‌شود.")
    sheet.channel = channel
    sheet.sales_manager = roles.sales_manager_for(sheet.created_by, channel)


# -- dispatch ---------------------------------------------------------------

def _locked(d: Dispatch) -> Dispatch:
    line = lock_line(d.line_id)
    d = Dispatch.objects.select_for_update().get(pk=d.pk)
    d.line = line
    return d


def sent_up(line: OrderLine) -> int:
    """Rolls already put up as loads for this row, from stock or production."""
    return sum(d.qty for d in line.dispatches.all() if d.status != Dispatch.Status.CANCELLED)


def shortage(line: OrderLine) -> int:
    """
    کسری — rolls ordered that nothing is going to supply: no open job, no
    load, not waived. While a job is open the answer is zero; it may still
    make them. Reads whole relations, so a list can prefetch them.
    """
    if line.stage != Stage.EXECUTION or any(
            j.process == ProductionJob.Process.SLITTING and j.status in ProductionJob.OPEN for j in line.jobs.all()):
        return 0
    return max(line.rolls - line.qty_waived - sent_up(line), 0)


def _ships(user, d: Dispatch) -> bool:
    return roles.Hats(user).ships(d.source)


def _guard_dispatch(user, d: Dispatch):
    if not _ships(user, d):
        raise PermissionDenied("ارسال از انبار تهران با پشتیبانی است." if d.source == Source.TEHRAN
                               else "ارسال از انبار کارخانه با کارخانه است.")
    if d.status != Dispatch.Status.READY:
        raise ValidationError("این محموله آماده ارسال نیست.")
    if d.release != Dispatch.Release.OK:
        raise ValidationError("مدیر فروش هنوز ارسال این محموله را تأیید نکرده است.")


def _warehouse(d: Dispatch) -> str:
    return "پشتیبانی" if d.source == Source.TEHRAN else "کارخانه"


def _split(d: Dispatch, qty: int) -> None:
    """`qty` goes on as this load; the rest stays a load of its own, on the
    same permission."""
    if qty < d.qty:
        Dispatch.objects.create(
            line=d.line, source=d.source, from_production=d.from_production, qty=d.qty - qty,
            release=d.release, released_by=d.released_by, released_at=d.released_at)
        d.qty = qty


@transaction.atomic
def release(d: Dispatch, user, ok: bool, note: str = "") -> Dispatch:
    """مدیر فروش: «ارسال شود» — or «فعلاً نه», which can be turned round later."""
    d = _locked(d)
    sheet = d.line.sheet
    if not roles.Hats(user).releases(sheet):
        raise PermissionDenied("تأیید ارسال با مدیر فروش است.")
    if d.status != Dispatch.Status.READY:
        raise ValidationError(f"ردیف {d.line.row}: این محموله دیگر منتظر ارسال نیست.")
    d.release = Dispatch.Release.OK if ok else Dispatch.Release.HELD
    d.released_by, d.released_at = user, timezone.now()
    d.hold_note = "" if ok else note[:300]
    d.save()
    what = f"{d.qty} رول از {d.get_source_display()}"
    log(d.line, A.RELEASED if ok else A.HELD, user, "مدیر فروش", what + (f" · {note}" if note else ""))
    where = f"برگه {sheet.number} ردیف {d.line.row}: {what} ({d.line.customer_name})"
    if ok:
        shippers = roles.support_users() if d.source == Source.TEHRAN else roles.factory_users()
        notify(shippers, user, "submitted", f"{where} ارسال شود.", sheet)
        notify([sheet.created_by], user, "approved", f"{where}: مدیر فروش ارسال را تأیید کرد.", sheet)
    else:
        notify([sheet.created_by], user, "revision",
               f"{where}: مدیر فروش گفت فعلاً ارسال نشود" + (f" — {note}" if note else "."), sheet)
    return d


@transaction.atomic
def plan_dispatch(d: Dispatch, user, date, note="", qty=None) -> Dispatch:
    """
    The warehouse says when it leaves; the salesperson sees it on the row. With
    `qty` below the load, only that part is planned — the rest stays a load
    of its own, for its own date (ارسال در چند پارت).
    """
    d = _locked(d)
    _guard_dispatch(user, d)
    if not date:
        raise ValidationError("تاریخ ارسال را مشخص کنید.")
    if qty not in (None, ""):
        try:
            qty = int(qty)
        except (TypeError, ValueError):
            raise ValidationError("مقدار نامعتبر است.")
        if qty <= 0 or qty > d.qty:
            raise ValidationError(f"مقدار این پارت باید بین ۱ و {d.qty} باشد.")
        _split(d, qty)
    d.planned_on = date
    if note:
        d.note = note
    d.save()
    log(d.line, A.PLANNED, user, _warehouse(d), f"{d.qty} رول — ارسال در {jdate(date)}" + (f" · {note}" if note else ""))
    notify([d.line.sheet.created_by], user, "approved",
           f"برگه {d.line.sheet.number} ردیف {d.line.row}: ارسال {d.qty} رول در {jdate(date)}.", d.line.sheet)
    return d


def jdate(d) -> str:
    from apps.core import jalali

    y, m, dd = jalali.from_gregorian(d)
    return f"{y}/{m:02d}/{dd:02d}"


@transaction.atomic
def ship(d: Dispatch, user, date, qty=None, carrier="", note="") -> Dispatch:
    d = _locked(d)
    _guard_dispatch(user, d)
    qty = int(qty or d.qty)
    if qty <= 0 or qty > d.qty:
        raise ValidationError(f"مقدار ارسال باید بین ۱ و {d.qty} باشد.")
    _split(d, qty)
    d.status = Dispatch.Status.SHIPPED
    d.shipped_on, d.carrier, d.note = date, carrier, note
    d.save()
    log(d.line, A.SHIPPED, user, _warehouse(d),
        f"{qty} رول از {d.get_source_display()}" + (f" · {carrier}" if carrier else ""))
    notify([d.line.sheet.created_by], user, "approved",
           f"برگه {d.line.sheet.number} ردیف {d.line.row}: {qty} رول ارسال شد.", d.line.sheet)
    return d


@transaction.atomic
def edit_sent(d: Dispatch, user, shipped_on=None, delivered_on=None, carrier=None) -> Dispatch:
    """The warehouse puts right the day or the driver of a load already gone."""
    d = _locked(d)
    if not _ships(user, d):
        raise PermissionDenied("اصلاح ارسال با انبار فرستنده است.")
    if d.status not in (Dispatch.Status.SHIPPED, Dispatch.Status.DELIVERED):
        raise ValidationError("این محموله هنوز ارسال نشده است.")
    said = []
    if shipped_on and shipped_on != d.shipped_on:
        d.shipped_on = shipped_on
        said.append(f"تاریخ ارسال {jdate(shipped_on)}")
    if delivered_on and d.status == Dispatch.Status.DELIVERED and delivered_on != d.delivered_on:
        d.delivered_on = delivered_on
        said.append(f"تاریخ تحویل {jdate(delivered_on)}")
    if carrier is not None and carrier != d.carrier:
        d.carrier = carrier[:Dispatch._meta.get_field("carrier").max_length]
        said.append(f"راننده / بارنامه {d.carrier or '—'}")
    if d.delivered_on and d.shipped_on and d.delivered_on < d.shipped_on:
        raise ValidationError("تاریخ تحویل پیش از تاریخ ارسال است.")
    if said:
        d.save()
        log(d.line, A.EDITED, user, _warehouse(d), f"{d.qty} رول: " + "، ".join(said))
    return d


@transaction.atomic
def deliver(d: Dispatch, user, date, note="") -> Dispatch:
    if not (_ships(user, d) or d.line.sheet.created_by_id == user.pk):
        raise PermissionDenied("ثبت تحویل با انبار فرستنده یا کارشناس فروش است.")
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
