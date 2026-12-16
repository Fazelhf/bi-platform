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
            recipient=u, actor=actor, verb=verb, message=message[:300],
            target_label="orders.OrderSheet", target_id=str(sheet.pk),
        ))
    Notification.objects.bulk_create(rows)


def _set_stage(line: OrderLine, stage: str) -> None:
    line.stage = stage
    line.stage_since = timezone.now()
    line.save(update_fields=["stage", "stage_since", "updated_at"])


def _maker(line: OrderLine) -> str:
    """Whose word it is for what انبار تهران does not have."""
    return "پشتیبانی" if line.bought else "کارخانه"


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
        if hats.supplies(line) and j.status in ProductionJob.OPEN:
            out.append("supply" if j.status == ProductionJob.Status.QUEUED else "make")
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
            _ready(line, source, qty, actor)
    if line.qty_produce:
        job = ProductionJob.objects.create(
            line=line, qty=line.qty_produce, number=next_number("PO" if line.bought else "MO", demo=line.sheet.is_demo),
        )
        log(line, A.JOB, actor, "", f"{job.number}: {job.qty} رول")
        ask = "در انبار تهران نیست؛ کی تأمین می‌شود؟" if line.bought \
            else "چند رول در انبار دارید و بقیه کی تولید می‌شود؟"
        notify(roles.suppliers(line), actor, "submitted",
               f"سفارش {line.sheet.number} ردیف {line.row}: {job.qty} رول {line.spec} — {ask}", line.sheet)
    notify([line.sheet.created_by], actor, "approved",
           f"برگه سفارش {line.sheet.number} ردیف {line.row} را مدیرعامل تأیید کرد.", line.sheet)


def releasers(sheet: OrderSheet) -> list:
    return [sheet.sales_manager] if sheet.sales_manager else roles.ceo_users()


def _ready(line: OrderLine, source: str, qty: int, actor, from_production=False) -> Dispatch:
    """A load is ready: ask مدیر فروش whether it goes; the salesperson sees it too."""
    d = Dispatch.objects.create(line=line, source=source, qty=qty, from_production=from_production)
    where = Source(source).label + ((" (تأمین‌شده)" if line.bought else " (تولیدشده)") if from_production else "")
    log(line, A.READY, actor, "", f"{qty} رول از {where}")
    text = f"برگه {line.sheet.number} ردیف {line.row}: {qty} رول آماده ارسال از {where} ({line.customer_name})."
    asked = releasers(line.sheet)
    notify(asked, actor, "submitted", f"{text} ارسال شود؟", line.sheet)
    if not roles.is_in(line.sheet.created_by, asked):
        notify([line.sheet.created_by], actor, "approved", f"{text} منتظر تأیید مدیر فروش.", line.sheet)
    return d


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

def _guard_supplier(user, line: OrderLine):
    """What Tehran lacks: the factory's for rolls, پشتیبانی's for labels and ribbons."""
    if line.bought:
        if not roles.is_support(user):
            raise PermissionDenied("تأمین لیبل و ریبون با مدیر پشتیبانی است.")
    elif not roles.is_factory(user):
        raise PermissionDenied("برنامه‌ریزی و ثبت تولید با کارخانه است.")


@transaction.atomic
def schedule(job: ProductionJob, user, machine=None, planned_date=None,
             sequence=None, note=None) -> ProductionJob:
    _guard_supplier(user, job.line)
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
    log(job.line, A.SCHEDULED, user, _maker(job.line), f"{job.number}: {where}")
    return job


@transaction.atomic
def supply(line: OrderLine, user, stock: int = 0, ready_by=None) -> OrderLine:
    """
    The factory's one answer to a signed row: «`stock` رول در انبار داریم،
    بقیه تا `ready_by` تولید می‌شود». The stock becomes a load at once; the
    rest carries its date, on برنامه تولید too for whoever uses it. Sent
    again later, it moves the date or adds stock that turned up.

    پشتیبانی answers the same for a label or a ribbon: how many are in hand
    (they go out from انبار تهران), and by when the rest is bought.
    """
    _guard_supplier(user, line)
    job = line.jobs.select_for_update().filter(status__in=ProductionJob.OPEN).order_by("pk").first()
    if job is None:
        raise ValidationError(f"ردیف {line.row} کار بازی برای {_maker(line)} ندارد.")
    made = "تأمین می‌شود" if line.bought else "تولید می‌شود"
    store = Source.TEHRAN if line.bought else Source.FACTORY
    left = job.qty - job.produced
    if not 0 <= stock <= left:
        raise ValidationError(f"ردیف {line.row}: موجودی انبار باید بین ۰ و {left} باشد.")
    rest = left - stock
    if rest and not ready_by:
        raise ValidationError(f"ردیف {line.row}: {rest} رول دیگر کی {made}؟ تاریخ را مشخص کنید.")

    said = []
    if stock:
        if line.bought:
            line.qty_tehran += stock
        else:
            line.qty_factory += stock
        line.qty_produce = max(line.qty_produce - stock, 0)
        line.save(update_fields=["qty_factory", "qty_tehran", "qty_produce", "updated_at"])
        job.qty -= stock
        said.append(f"{stock} رول در {store.label}")
    if rest:
        job.planned_date = ready_by
        if job.status == ProductionJob.Status.QUEUED:
            job.status = ProductionJob.Status.SCHEDULED
        said.append(f"{rest} رول تا {jdate(ready_by)} {made}")
    elif job.produced:
        job.status, job.finished_at = ProductionJob.Status.DONE, timezone.now()
    else:
        job.status, job.note = ProductionJob.Status.CANCELLED, f"همه از {store.label}"
    job.save()
    log(line, A.SUPPLIED, user, _maker(line), "؛ ".join(said))
    if rest:
        notify([line.sheet.created_by, *releasers(line.sheet)], user, "approved",
               f"برگه {line.sheet.number} ردیف {line.row}: {'؛ '.join(said)}.", line.sheet)
    if stock:
        _ready(line, store, stock, user)
    if not rest:
        _hand_over(line, user)
    return line


@transaction.atomic
def start(job: ProductionJob, user) -> ProductionJob:
    _guard_supplier(user, job.line)
    if job.status not in (ProductionJob.Status.QUEUED, ProductionJob.Status.SCHEDULED):
        raise ValidationError("این دستور تولید قابل شروع نیست.")
    job.status = ProductionJob.Status.RUNNING
    job.started_at = timezone.now()
    job.save()
    log(job.line, A.STARTED, user, _maker(job.line), job.number)
    return job


@transaction.atomic
def add_output(job: ProductionJob, user, qty: int, date, shift="", note="") -> JobOutput:
    _guard_supplier(user, job.line)
    if job.status not in ProductionJob.OPEN:
        raise ValidationError("این دستور تولید بسته شده است.")
    if not qty or qty <= 0:
        raise ValidationError("مقدار تولید را وارد کنید.")
    if job.status != ProductionJob.Status.RUNNING:
        job.status = ProductionJob.Status.RUNNING
        job.started_at = job.started_at or timezone.now()
        job.save()
    out = JobOutput.objects.create(job=job, qty=qty, date=date, shift=shift, note=note, created_by=user)
    log(job.line, A.OUTPUT, user, _maker(job.line), f"{job.number}: {qty} رول")
    return out


@transaction.atomic
def finish(job: ProductionJob, user, note="") -> ProductionJob:
    _guard_supplier(user, job.line)
    if job.status not in ProductionJob.OPEN:
        raise ValidationError("این دستور تولید بسته شده است.")
    made = job.produced
    if not made:
        raise ValidationError("هنوز تولیدی ثبت نشده است.")
    job.status = ProductionJob.Status.DONE
    job.finished_at = timezone.now()
    job.save()
    short = f" (کمتر از دستور: {job.qty})" if made < job.qty else ""
    log(job.line, A.PRODUCED, user, _maker(job.line), f"{job.number}: {made} رول{short} {note}".strip())
    _hand_over(job.line, user)
    return job


def _hand_over(line: OrderLine, user) -> int:
    """
    What the factory has made and not yet put up as a load becomes one, and
    مدیر فروش is asked whether it goes. Returns how many rolls.
    """
    from django.db.models import Sum

    made = JobOutput.objects.filter(job__line=line).exclude(job__status=ProductionJob.Status.CANCELLED) \
        .aggregate(s=Sum("qty"))["s"] or 0
    handed = line.dispatches.filter(from_production=True).exclude(status=Dispatch.Status.CANCELLED) \
        .aggregate(s=Sum("qty"))["s"] or 0
    qty = made - handed
    if qty <= 0:
        return 0
    _ready(line, Source.TEHRAN if line.bought else Source.FACTORY, qty, user, from_production=True)
    return qty


@transaction.atomic
def record_produced(line: OrderLine, user, qty: int, date, note: str = "") -> OrderLine:
    """
    The factory says «تولید شد» on the row itself — no برنامه تولید needed —
    or پشتیبانی «رسید» for what she bought in.
    The rolls become a load مدیر فروش is asked about; once the whole order
    is made, the production job closes.
    """
    _guard_supplier(user, line)
    job = line.jobs.select_for_update().filter(status__in=ProductionJob.OPEN).order_by("pk").first()
    if job is None:
        raise ValidationError("این ردیف چیزی برای تأمین ندارد." if line.bought else "این ردیف تولید باز ندارد.")
    if not qty or qty <= 0:
        raise ValidationError("تعداد را وارد کنید.")
    left = job.qty - job.produced
    if qty > left:
        raise ValidationError(f"بیش از مانده ({left} رول) است.")
    JobOutput.objects.create(job=job, qty=qty, date=date, note=note, created_by=user)
    log(line, A.OUTPUT, user, _maker(line), f"{job.number}: {qty} رول" + (f" · {note}" if note else ""))
    job.started_at = job.started_at or timezone.now()
    if job.produced >= job.qty:
        job.status = ProductionJob.Status.DONE
        job.finished_at = timezone.now()
        log(line, A.PRODUCED, user, _maker(line), f"{job.number}: {job.produced} رول")
    else:
        job.status = ProductionJob.Status.RUNNING
    job.save()
    _hand_over(line, user)
    return line


@transaction.atomic
def cancel_job(job: ProductionJob, user, note: str) -> ProductionJob:
    if not (roles.Hats(user).supplies(job.line) or roles.is_ceo(user)):
        raise PermissionDenied("اجازه‌ی لغو دستور تولید را ندارید.")
    if job.status not in ProductionJob.OPEN:
        raise ValidationError("این دستور تولید بسته شده است.")
    if not note.strip():
        raise ValidationError("دلیل لغو را بنویسید.")
    job.status = ProductionJob.Status.CANCELLED
    job.save()
    log(job.line, A.CANCELLED, user, _maker(job.line), f"{job.number}: {note}")
    return job


# -- dispatch ---------------------------------------------------------------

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
    d = Dispatch.objects.select_for_update().get(pk=d.pk)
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
def deliver(d: Dispatch, user, date, note="") -> Dispatch:
    if not (_ships(user, d) or d.line.sheet.created_by_id == user.pk):
        raise PermissionDenied("ثبت تحویل با انبار فرستنده یا کارشناس فروش است.")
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
