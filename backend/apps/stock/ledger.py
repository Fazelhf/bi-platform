"""The store's books: what is on hand, and the only functions that change it."""
from __future__ import annotations

from django.db import transaction
from django.db.models import F, IntegerField, OuterRef, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.core import audit
from apps.core.models import AuditLog
from apps.orders.models import Source
from apps.stock import spec as sp
from apps.stock.models import StockHold, StockItem, StockLot, StockMove, StockStore, StockSwitch

K = StockMove.Kind
MODULE = {Source.TEHRAN: "stock_tehran", Source.FACTORY: "stock_factory"}


def can(user, store: str) -> bool:
    from apps.accounts.modules import has

    return store in Source.values and has(user, MODULE[store])


def is_on() -> bool:
    """The module's own switch. Off, انبار touches nothing and nothing shows it."""
    return StockSwitch.objects.filter(pk=1, on=True).exists()


def can_switch(user) -> bool:
    """Whoever sets who sees what: مدیرعامل and مدیر سامانه."""
    from apps.accounts.modules import can_manage, has

    return can_manage(user) and has(user, "stock")


@transaction.atomic
def switch(user, on: bool) -> None:
    """Off keeps every figure as it is; on again, what the orders did meanwhile is caught up."""
    from apps.stock.sync import catch_up

    if not can_switch(user):
        raise PermissionDenied("روشن و خاموش کردن انبار با مدیرعامل و مدیر سامانه است.")
    s, _ = StockSwitch.objects.select_for_update().get_or_create(pk=1)
    if s.on == on:
        return
    s.on, s.by = on, user
    s.save()
    audit.log(user, s, AuditLog.Action.UPDATE, {"on": on})
    if on:
        catch_up()


def guard(user, store: str) -> None:
    if not is_on():
        raise PermissionDenied("انبار خاموش است.")
    if store not in Source.values:
        raise ValidationError("انبار را انتخاب کنید.")
    if not can(user, store):
        raise PermissionDenied(f"ثبت در {Source(store).label} با شما نیست.")


def live() -> set[str]:
    """The stores that keep books now: none while the module is off."""
    if not is_on():
        return set()
    return set(StockStore.objects.filter(live_at__isnull=False).values_list("code", flat=True))


def _sum(model):
    rows = model.objects.filter(lot=OuterRef("pk")).order_by().values("lot").annotate(s=Sum("qty")).values("s")
    return Coalesce(Subquery(rows, output_field=IntegerField()), Value(0))


def lots(**where):
    """Lots with `on_hand`, `held` and `free`."""
    return (StockLot.objects.filter(**where).select_related("item")
            .annotate(on_hand=_sum(StockMove), held=_sum(StockHold)).annotate(free=F("on_hand") - F("held")))


def lock(pk) -> StockLot:
    """The lot, held for this transaction, with its figures read after the lock."""
    if not StockLot.objects.select_for_update().filter(pk=pk).first():
        raise ValidationError("این پارت پیدا نشد.")
    return lots(pk=pk).get()


def item_for(spec: sp.Spec) -> StockItem:
    if not spec.sized and not spec.name:
        raise ValidationError("اندازه‌ی کالا را کامل کنید.")
    values = {f: getattr(spec, f) for f in sp.FIELDS}
    if spec.kind == "roll" and not any(sp.paper_parts(spec.paper)):
        values["paper"] = ""
    return StockItem.objects.get_or_create(key=spec.key, defaults=values)[0]


def lot_for(item: StockItem, store: str, carton_type="", per_carton=None, origin="") -> StockLot:
    carton_type, origin = sp.norm(carton_type)[:60], sp.norm(origin)[:80]
    key = f"{sp.squash(carton_type)}|{per_carton or ''}|{sp.squash(origin)}"[:200]
    return StockLot.objects.get_or_create(item=item, store=store, key=key, defaults={
        "carton_type": carton_type, "per_carton": per_carton or None, "origin": origin})[0]


def move(lot: StockLot, qty: int, kind: str, user=None, date=None, note="", **links) -> StockMove:
    return StockMove.objects.create(lot=lot, qty=qty, kind=kind, by=user, date=date or timezone.localdate(),
                                    note=(note or "")[:300], **links)


def _qty(value) -> int:
    if not value or value <= 0:
        raise ValidationError("تعداد را وارد کنید.")
    return value


def _reason(text) -> str:
    text = (text or "").strip()
    if not text:
        raise ValidationError("دلیل را بنویسید.")
    return text


@transaction.atomic
def receive(user, store: str, spec: sp.Spec, qty: int, kind=K.RECEIPT, carton_type="", per_carton=None,
            origin="", date=None, note="", client_key=None) -> StockMove:
    guard(user, store)
    if kind not in (K.OPENING, K.RECEIPT, K.RETURN):
        raise ValidationError("نوع ورود نامعتبر است.")
    if client_key:
        again = StockMove.objects.filter(client_key=client_key).first()
        if again:
            return again
    if kind == K.OPENING and store in live():
        kind = K.RECEIPT  # its first count is closed
    lot = lot_for(item_for(spec), store, carton_type, per_carton, origin)
    done = move(lot, _qty(qty), kind, user, date, note, client_key=client_key)
    _refill(store)
    return done


@transaction.atomic
def count(user, lot_id, counted: int, reason: str) -> StockLot:
    """«الان شمردم، این‌قدر است»: the difference goes in as a move of its own."""
    lot = lock(lot_id)
    guard(user, lot.store)
    if counted is None or counted < 0:
        raise ValidationError("تعداد شمرده‌شده را وارد کنید.")
    if counted == lot.on_hand:
        raise ValidationError("با موجودی ثبت‌شده یکی است؛ چیزی برای اصلاح نیست.")
    move(lot, counted - lot.on_hand, K.COUNT, user, note=_reason(reason))
    _refill(lot.store)
    return lot


def _spend(lot, qty: int) -> None:
    if _qty(qty) > lot.free:
        raise ValidationError(f"از این پارت {max(lot.free, 0)} رول آزاد است"
                              + (f"؛ {lot.held} رول برای سفارش‌ها رزرو شده." if lot.held else "."))


@transaction.atomic
def take_out(user, lot_id, qty: int, reason: str) -> StockMove:
    """Out, and not on an order: a sample, waste, own use."""
    lot = lock(lot_id)
    guard(user, lot.store)
    _spend(lot, qty)
    return move(lot, -qty, K.OUT, user, note=_reason(reason))


@transaction.atomic
def transfer(user, lot_id, qty: int, date=None, note="") -> StockLot:
    lot = lock(lot_id)
    to = Source.TEHRAN if lot.store == Source.FACTORY else Source.FACTORY
    if not (can(user, lot.store) or can(user, to)):
        raise PermissionDenied("ثبت انتقال با انباردار است.")
    if to not in live():
        raise ValidationError(f"{to.label} هنوز شروع نشده است؛ اول موجودی اولیه‌ی آن را ثبت کنید.")
    _spend(lot, qty)
    other = lot_for(lot.item, to, lot.carton_type, lot.per_carton, lot.origin)
    move(lot, -qty, K.TRANSFER, user, date, f"به {to.label}" + (f" — {note}" if note else ""))
    move(other, qty, K.TRANSFER, user, date, f"از {lot.get_store_display()}" + (f" — {note}" if note else ""))
    _refill(to)
    return other


@transaction.atomic
def edit_item(user, item: StockItem, data: dict) -> StockItem:
    """Put a card right. Corrected into one that exists already, the two become one."""
    if not any(can(user, s) for s in Source.values):
        raise PermissionDenied("ویرایش کالا با انباردار است.")
    before = audit.snapshot(item)
    for f in ("min_tehran", "min_factory", "note"):
        if f in data:
            store = f[4:] if f.startswith("min_") else None
            if store:
                guard(user, store)
            setattr(item, f, data[f])
    if any(f in data for f in sp.FIELDS):
        spec = sp.Spec(**{f: data.get(f, getattr(item, f)) for f in sp.FIELDS})
        if not spec.sized and not spec.name:
            raise ValidationError("اندازه‌ی کالا را کامل کنید.")
        if spec.key != item.key:
            for store in item.lots.values_list("store", flat=True).distinct():
                guard(user, store)
        twin = StockItem.objects.filter(key=spec.key).exclude(pk=item.pk).first()
        if twin:
            _merge(item, twin)
            audit.log(user, twin, AuditLog.Action.UPDATE, {"merged": str(item), "id": item.pk})
            item.delete()
            return twin
        for f in sp.FIELDS:
            setattr(item, f, getattr(spec, f))
        item.key = spec.key
    item.save()
    audit.log(user, item, AuditLog.Action.UPDATE, audit.diff(before, audit.snapshot(item)))
    return item


def _merge(item: StockItem, into: StockItem) -> None:
    for lot in item.lots.all():
        twin = into.lots.filter(store=lot.store, key=lot.key).first()
        if twin is None:
            lot.item = into
            lot.save(update_fields=["item", "updated_at"])
            continue
        lot.moves.update(lot=twin)
        lot.holds.update(lot=twin)
        lot.delete()


@transaction.atomic
def go_live(user, store: str) -> StockStore:
    """The first count is in: from now on orders and production write here.
    What had left before is not taken off again."""
    from apps.orders.models import Dispatch, OrderLine, Stage
    from apps.stock.models import StockLoad
    from apps.stock.sync import sync_line

    guard(user, store)
    s, _ = StockStore.objects.select_for_update().get_or_create(code=store)
    if s.live_at:
        raise ValidationError(f"{s} قبلاً شروع شده است.")
    if not StockMove.objects.filter(lot__store=store).exists():
        raise ValidationError("اول موجودی اولیه را ثبت کنید؛ انبار خالی شروع نمی‌شود.")
    s.live_at, s.live_by = timezone.now(), user
    s.save()
    gone = Dispatch.objects.filter(
        source=store, status__in=(Dispatch.Status.SHIPPED, Dispatch.Status.DELIVERED), stock_load__isnull=True)
    StockLoad.objects.bulk_create([StockLoad(dispatch=d, settled_note="پیش از شروع انبار") for d in gone])
    for pk in OrderLine.objects.filter(stage__in=(Stage.CEO, Stage.EXECUTION)).order_by("id").values_list("pk", flat=True):
        sync_line(pk)
    audit.log(user, s, AuditLog.Action.UPDATE, {"live": store})
    return s


def _refill(store: str) -> None:
    from apps.stock.sync import refill

    if store in live():
        refill(store)
