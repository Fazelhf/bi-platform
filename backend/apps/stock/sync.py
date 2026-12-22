"""
Orders → انبار, by itself.

`sync_line` and `sync_output` do not follow events; each looks at how the row
(or the production entry) stands now and makes the books agree. Run twice they
do nothing the second time, so a signal may call them after any change — a
split load, a load put back, a cancelled row — in any order.
"""
from __future__ import annotations

from collections import defaultdict

from django.db import transaction
from django.db.models import Sum

from apps.orders.models import Dispatch, JobOutput, OrderLine, ProductionJob, Source, Stage
from apps.stock import ledger, spec as sp
from apps.stock.models import StockHold, StockLoad, StockLot, StockMove, StockStore

K, D = StockMove.Kind, Dispatch.Status
GONE = (D.SHIPPED, D.DELIVERED)


def _where(line) -> str:
    return f"{line.sheet.number or line.sheet} ردیف {line.row}"


@transaction.atomic
def sync_line(line_id: int) -> None:
    live = ledger.live()
    line = OrderLine.objects.select_related("sheet").filter(pk=line_id).first()
    if not live or line is None or line.sheet.is_demo:
        return
    loads = [d for d in line.dispatches.select_related("stock_load").order_by("id") if d.source in live]
    holds = list(StockHold.objects.filter(line=line).select_related("lot__item"))
    if not holds and not loads and line.stage != Stage.CEO:
        return
    want = sp.of_line(line)

    # What each part of the row should have: the loads still here, or — before
    # the CEO signs — پشتیبانی's answer.
    needs = {d.pk: (d, d.source, d.qty) for d in loads if d.status == D.READY}
    if line.stage == Stage.CEO:
        for store, qty in ((Source.TEHRAN, line.qty_tehran), (Source.FACTORY, line.qty_factory)):
            if qty and store in live:
                needs[store] = (None, store, qty)
    leaving = {d.pk: d for d in loads if d.status in GONE and not hasattr(d, "stock_load")}

    # 1. Let go of what is no longer wanted; it is offered to the row's other parts first.
    pool: list[tuple[int, int, bool]] = []
    kept: dict = defaultdict(int)
    for h in holds:
        slot = h.dispatch_id or h.lot.store
        cap = leaving[slot].qty if slot in leaving else needs[slot][2] if slot in needs else 0
        keep = min(h.qty, max(cap - kept[slot], 0))
        fits = h.manual or sp.match(want, sp.of_item(h.lot.item))[0] == sp.SAME
        if not fits:
            keep = 0
        elif keep < h.qty:
            pool.append((h.lot_id, h.qty - keep, h.manual))
        kept[slot] += keep
        if keep != h.qty:
            h.qty = keep
            h.save(update_fields=["qty"]) if keep else h.delete()

    # 2. A load that came back brings its rolls back.
    for d in loads:
        if d.status in GONE or not hasattr(d, "stock_load"):
            continue
        for row in d.stock_moves.order_by().values("lot").annotate(s=Sum("qty")):
            if row["s"] < 0:
                lot = StockLot.objects.get(pk=row["lot"])
                ledger.move(lot, -row["s"], K.UNDO, note=f"برگشت ارسال {_where(line)}", dispatch=d, line=line)
                pool.append((lot.pk, -row["s"], True))
        d.stock_load.delete()

    # 3. A load that left takes its rolls off the shelf; then the rest are held.
    for d in leaving.values():
        short = d.qty - kept[d.pk]
        short -= _hold(line, want, d, d.source, short, pool)
        for h in StockHold.objects.filter(dispatch=d).select_related("lot"):
            ledger.move(h.lot, -h.qty, K.SHIP, date=d.shipped_on, note=_where(line), dispatch=d, line=line)
            h.delete()
        StockLoad.objects.create(dispatch=d, short=max(short, 0))
    for slot, (d, store, qty) in needs.items():
        _hold(line, want, d, store, qty - kept[slot], pool)


def _hold(line, want, d, store: str, qty: int, pool) -> int:
    """Keep up to `qty` rolls of `store` for the load; how many were found."""
    got = 0
    if qty <= 0:
        return 0

    def keep(lot, most, manual=False):
        nonlocal got
        n = min(most, qty - got, lot.free)
        if n > 0:
            StockHold.objects.create(lot=lot, line=line, dispatch=d, qty=n, manual=manual)
            got += n
        return max(n, 0)

    for i, (lot_id, n, manual) in enumerate(pool):
        lot = ledger.lots(pk=lot_id).first()
        if n and lot and lot.store == store:
            pool[i] = (lot_id, n - keep(lot, n, manual), manual)
    if got >= qty:
        return got
    # Only the very same item, and of it what the row asked for first: its own
    # production, its carton, its paper by name.
    carton, paper = sp.squash(line.carton_type), sp.squash(want.paper)
    found = [x for x in ledger.lots(store=store, item__kind=want.kind).filter(free__gt=0)
             if sp.match(want, sp.of_item(x.item))[0] == sp.SAME]
    found.sort(key=lambda x: (x.item.key != want.key, sp.squash(x.carton_type) != carton,
                              sp.squash(x.item.paper) != paper, x.pk))
    for lot in found:
        if got >= qty:
            break
        keep(ledger.lock(lot.pk), qty)
    return got


def refill(store: str) -> None:
    """Something came in: loads that were short of a lot get theirs, the
    urgent and the older first."""
    rank = {"critical": 0, "urgent": 1}
    waiting = []
    ready = (Dispatch.objects.filter(source=store, status=D.READY, line__sheet__is_demo=False)
             .annotate(h=Sum("stock_holds__qty")).select_related("line"))
    for d in ready:
        if (d.h or 0) < d.qty:
            waiting.append((rank.get(d.line.priority, 2), d.pk, d.line_id))
    for line_id in dict.fromkeys(w[2] for w in sorted(waiting)):
        sync_line(line_id)


@transaction.atomic
def sync_output(output_id: int) -> None:
    """What came off the line goes on the shelf: a roll into کارخانه, a label
    or ribbon that arrived into تهران."""
    out = JobOutput.objects.select_related("job__line__sheet", "job__paper", "job__carton").filter(pk=output_id).first()
    if out is None or out.job.process != ProductionJob.Process.SLITTING:
        return
    job, line = out.job, out.job.line
    if line is not None and line.sheet.is_demo:
        return
    code = Source.TEHRAN if line is not None and line.bought else Source.FACTORY
    store = StockStore.objects.filter(code=code).first() if code in ledger.live() else None
    # Made before the first count: already counted.
    if store is None or out.created_at < store.live_at:
        return
    in_books = out.stock_moves.aggregate(s=Sum("qty"))["s"] or 0
    due = (0 if out.voided_at else out.qty) - in_books
    if not due:
        return
    before = out.stock_moves.select_related("lot").order_by("id").first()
    if before:
        lot = before.lot
    else:
        paper = job.paper.name if job.paper else ""
        if line is not None:
            want = sp.of_line(line)
            if paper and want.kind == "roll":
                want = sp.Spec(**{**want.__dict__, "paper": paper})
        else:
            want = sp.of_title(job.title, paper)
        lot = ledger.lot_for(ledger.item_for(want), code,
                             job.carton.name if job.carton else line.carton_type if line is not None else "",
                             line.per_carton if line is not None else None)
    ledger.move(lot, due, K.PRODUCTION if due > 0 else K.UNDO, user=out.created_by if due > 0 else out.voided_by,
                date=out.date, note=f"{job}" + (f" · {_where(line)}" if line is not None else f" · {job.title}"),
                output=out, line=line)
    if due > 0:
        refill(code)


def catch_up() -> tuple[int, int]:
    """Make the books agree with every order and output since the stores began."""
    from apps.stock.signals import _quietly

    live = ledger.live()
    if not live:
        return 0, 0
    since = StockStore.objects.filter(code__in=live).order_by("live_at").values_list("live_at", flat=True).first()
    outs = list(JobOutput.objects.filter(created_at__gte=since).order_by("id").values_list("pk", flat=True))
    lines = list(OrderLine.objects.exclude(stage=Stage.DRAFT).order_by("id").values_list("pk", flat=True))
    for pk in outs:
        _quietly(sync_output, pk)
    for pk in lines:
        _quietly(sync_line, pk)
    return len(outs), len(lines)


# -- by the storekeeper's hand ------------------------------------------------

@transaction.atomic
def assign(user, d: Dispatch, picks: list[tuple[int, int]]) -> None:
    """«این بار از این پارت‌ها»: before it leaves, or for a load that left short."""
    from rest_framework.exceptions import ValidationError

    d = Dispatch.objects.select_for_update().select_related("line__sheet").get(pk=d.pk)
    ledger.guard(user, d.source)
    gone = d.status in GONE
    load = StockLoad.objects.filter(dispatch=d).first()
    if d.source not in ledger.live() or d.status not in (D.READY, *GONE) or (gone and not (load and load.short)):
        raise ValidationError("این محموله پارت لازم ندارد.")
    limit = load.short if gone else d.qty
    if not picks or sum(q for _, q in picks) > limit or any(q <= 0 for _, q in picks):
        raise ValidationError(f"جمع پارت‌ها باید بین ۱ و {limit} باشد.")
    if not gone:
        StockHold.objects.filter(dispatch=d).delete()
    for lot_id, qty in picks:
        lot = ledger.lock(lot_id)
        if lot.store != d.source:
            raise ValidationError("پارت از همان انبار فرستنده انتخاب شود.")
        ledger._spend(lot, qty)
        if gone:
            ledger.move(lot, -qty, K.SHIP, user, d.shipped_on, _where(d.line), dispatch=d, line=d.line)
            load.short -= qty
        else:
            StockHold.objects.create(lot=lot, line=d.line, dispatch=d, qty=qty, manual=True)
    if gone:
        load.save(update_fields=["short"])
    else:
        sync_line(d.line_id)


@transaction.atomic
def settle(user, d: Dispatch, note: str) -> None:
    """It left, and the count already has it so: nothing more to take off."""
    from rest_framework.exceptions import ValidationError

    ledger.guard(user, d.source)
    load = StockLoad.objects.select_for_update().filter(dispatch=d, short__gt=0).first()
    if load is None:
        raise ValidationError("این محموله کسری پارت ندارد.")
    load.settled_note = f"{ledger._reason(note)} ({load.short} رول)"[:300]
    load.short, load.settled_by = 0, user
    load.save()
