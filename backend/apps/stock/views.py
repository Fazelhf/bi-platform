"""انبار API — /api/stock/."""
from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import date, timedelta

from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.modules import has
from apps.orders import roles
from apps.orders.models import Dispatch, Item, OrderLine, PlanOption, Source
from apps.stock import ledger, spec as sp, sync
from apps.stock.models import StockHold, StockItem, StockMove, StockStore

K = StockMove.Kind
STORES = (Source.TEHRAN.value, Source.FACTORY.value)


class CanSee(IsAuthenticated):
    message = "انبار برای شما باز نیست."

    def has_permission(self, request, view):
        return super().has_permission(request, view) and has(request.user, "stock")


class CanAsk(IsAuthenticated):
    """Whoever files or reads an order may ask whether it is in stock."""

    def has_permission(self, request, view):
        return super().has_permission(request, view) and (has(request.user, "stock") or has(request.user, "orders"))


class Base(APIView):
    permission_classes = [CanSee]
    #: Answers while the module is off too.
    while_off = False

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not self.while_off and not ledger.is_on():
            raise PermissionDenied("انبار خاموش است.")


class SwitchView(Base):
    """POST {on}"""

    while_off = True

    def post(self, request):
        on = request.data.get("on")
        if not isinstance(on, bool):
            raise ValidationError("روشن یا خاموش را انتخاب کنید.")
        ledger.switch(request.user, on)
        return Response({"on": on})


def _int(data, field, label="تعداد"):
    v = data.get(field)
    if v in (None, ""):
        return None
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise ValidationError(f"{label} نامعتبر است.")
    if n < 0 or n > 10_000_000:
        raise ValidationError(f"{label} نامعتبر است.")
    return n


def _date(v):
    if not v:
        return None
    try:
        d = date.fromisoformat(v)
    except (TypeError, ValueError):
        raise ValidationError("تاریخ نامعتبر است.")
    if d > date.today() + timedelta(days=1):
        raise ValidationError("تاریخ در آینده است.")
    return d


_LABEL = {"width_mm": "عرض", "length_m": "متراژ", "height_mm": "ارتفاع", "label_rows": "تعداد ردیف",
          "labels_per_roll": "تعداد در رول", "grammage": "گرماژ", "core_mm": "لوله"}


def _spec(data, base: sp.Spec | None = None) -> dict:
    """The spec fields present in `data`, checked."""
    out = {}
    for f in sp.FIELDS:
        if f not in data:
            continue
        if f in _LABEL:
            n = _int(data, f, _LABEL[f])
            if n and f != "labels_per_roll" and n > 32_000:
                raise ValidationError(f"{_LABEL[f]} نامعتبر است.")
            out[f] = n or None
        elif f == "kind":
            if data[f] not in Item.values:
                raise ValidationError("نوع کالا نامعتبر است.")
            out[f] = data[f]
        else:
            out[f] = sp.norm(data[f])[:StockItem._meta.get_field(f).max_length]
    kind = out.get("kind", base.kind if base else Item.ROLL)
    drop = (("height_mm", "label_rows", "labels_per_roll") if kind != Item.LABEL else ("length_m",)) \
        + (() if kind == Item.ROLL else ("grammage", "core_mm"))
    return {**out, **{f: None for f in drop}}


def _user(u):
    return str(u) if u and not u.is_superuser else ""


def lot_dict(x) -> dict:
    return {"id": x.id, "store": x.store, "carton_type": x.carton_type, "per_carton": x.per_carton,
            "origin": x.origin, "on_hand": x.on_hand, "held": x.held, "free": x.free}


def item_dict(i: StockItem, lots: list) -> dict:
    out = {"id": i.id, "title": sp.title(i), **{f: getattr(i, f) for f in sp.FIELDS},
           "note": i.note, "min_tehran": i.min_tehran, "min_factory": i.min_factory,
           "lots": [lot_dict(x) for x in lots]}
    for s in STORES:
        mine = [x for x in lots if x.store == s]
        sums = {k: sum(getattr(x, k) for x in mine) for k in ("on_hand", "held", "free")}
        least = getattr(i, f"min_{s}")
        out[s] = {**sums, "low": bool(least) and sums["free"] < least}
    return out


def _rights(user) -> dict:
    return {s: ledger.can(user, s) for s in STORES}


class Orders:
    """Order numbers for the screen, a private sheet's kept from whoever may not see it."""

    def __init__(self, user):
        self.hidden = set(roles.hidden_private(user).values_list("pk", flat=True))

    def brief(self, line) -> dict | None:
        if line is None:
            return None
        if line.sheet_id in self.hidden:
            return {"sheet": None, "text": "سفارش", "customer": ""}
        return {"sheet": line.sheet_id, "text": f"{line.sheet.number} ردیف {line.row}", "customer": line.customer_name}

    def note(self, m) -> str:
        return "" if m.line_id and m.line.sheet_id in self.hidden else m.note


def move_dict(m, orders: Orders) -> dict:
    return {"id": m.id, "kind": m.kind, "kind_label": m.get_kind_display(), "qty": m.qty, "date": m.date.isoformat(),
            "at": m.at.isoformat(), "by": _user(m.by), "note": orders.note(m), "order": orders.brief(m.line),
            "store": m.lot.store, "lot": m.lot_id, "item": m.lot.item_id, "title": sp.title(m.lot.item),
            "carton_type": m.lot.carton_type, "per_carton": m.lot.per_carton}


MOVES = StockMove.objects.select_related("lot__item", "by", "line__sheet")


class HomeView(Base):
    """Everything on the shelf: a few hundred lots, searched in the page."""

    while_off = True

    def get(self, request):
        on, switches = ledger.is_on(), ledger.can_switch(request.user)
        if not on:
            return Response({"on": False, "can_switch": switches, "rights": dict.fromkeys(STORES, False),
                             "stores": [], "items": [], "attention": 0})
        by_item = defaultdict(list)
        for x in ledger.lots():
            if x.on_hand or x.held:
                by_item[x.item_id].append(x)
        items = StockItem.objects.filter(Q(pk__in=by_item) | Q(min_tehran__gt=0) | Q(min_factory__gt=0))
        stores = {s.code: s for s in StockStore.objects.select_related("live_by")}
        counted = set(StockMove.objects.order_by().values_list("lot__store", flat=True).distinct())
        return Response({
            "on": True, "can_switch": switches,
            "rights": _rights(request.user),
            "stores": [{"code": s, "label": Source(s).label, "counted": s in counted,
                        "live_at": stores[s].live_at if s in stores else None} for s in STORES],
            "items": [item_dict(i, by_item[i.pk]) for i in items],
            "attention": len(attention(request.user)),
        })


class OptionsView(Base):
    """What to offer while typing, so one brand is not written three ways."""

    def get(self, request):
        def used(qs, f):
            return sorted({v for v in qs.exclude(**{f: ""}).values_list(f, flat=True)})

        items = StockItem.objects.all()
        from apps.stock.models import StockLot

        plan = {k: list(PlanOption.objects.filter(kind=k, is_active=True).values_list("name", flat=True))
                for k in PlanOption.Kind.values}
        return Response({
            "paper": sorted({*used(items.filter(kind=Item.ROLL), "paper"), *plan["paper"]}),
            "material": {"label": ["حرارتی", "کاغذی", "صدفی"], "ribbon": ["وکس", "وکس رزین", "رزین"]},
            "design": used(items, "design"), "model": ["وینکور", "بنکیت", "NCR", "GRG"],
            "carton": sorted({*used(StockLot.objects, "carton_type"), *plan["carton"]}),
            "origin": used(StockLot.objects, "origin"),
        })


class ItemView(Base):
    def get(self, request, pk):
        item = get_object_or_404(StockItem, pk=pk)
        orders = Orders(request.user)
        holds = StockHold.objects.filter(lot__item=item).select_related("line__sheet", "lot")
        return Response({
            **item_dict(item, list(ledger.lots(item=item))), "rights": _rights(request.user),
            "holds": [{"id": h.id, "lot": h.lot_id, "store": h.lot.store, "qty": h.qty, "order": orders.brief(h.line),
                       "signed": h.dispatch_id is not None} for h in holds],
            "moves": [move_dict(m, orders) for m in MOVES.filter(lot__item=item)[:100]],
        })

    def patch(self, request, pk):
        item = get_object_or_404(StockItem, pk=pk)
        data = request.data
        fields = _spec(data, sp.of_item(item)) if any(f in data for f in sp.FIELDS) else {}
        for f in ("min_tehran", "min_factory"):
            if f in data:
                fields[f] = _int(data, f, "حداقل موجودی") or None
        if "note" in data:
            fields["note"] = str(data["note"] or "")[:300]
        item = ledger.edit_item(request.user, item, fields)
        return Response({"id": item.pk})


class ReceiveView(Base):
    """POST {store, kind, …spec, carton_type, per_carton, cartons, loose, origin, date, note}"""

    def post(self, request):
        d = request.data
        if d.get("item"):
            spec = sp.of_item(get_object_or_404(StockItem, pk=_int(d, "item")))
        else:
            spec = sp.Spec(**_spec(d))
            if not spec.sized:
                raise ValidationError("عرض و متراژ (یا ارتفاع لیبل) را وارد کنید.")
        per, cartons, loose = (_int(d, f) or 0 for f in ("per_carton", "cartons", "loose"))
        if cartons and not per:
            raise ValidationError("تعداد در هر کارتن را وارد کنید.")
        try:
            key = uuid.UUID(str(d["client_key"])) if d.get("client_key") else None
        except ValueError:
            raise ValidationError("شناسه‌ی ثبت نامعتبر است.")
        m = ledger.receive(request.user, d.get("store") or "", spec, per * cartons + loose, d.get("receipt") or K.RECEIPT,
                           d.get("carton_type") or "", per or None, d.get("origin") or "", _date(d.get("date")),
                           d.get("note") or "", key)
        return Response({"item": m.lot.item_id, "qty": m.qty}, status=201)


class LotView(Base):
    """POST count {counted, reason} · out {qty, reason} · transfer {qty, date, note}"""

    def post(self, request, pk, action):
        d, user = request.data, request.user
        if action == "count":
            ledger.count(user, pk, _int(d, "counted"), d.get("reason"))
        elif action == "out":
            ledger.take_out(user, pk, _int(d, "qty"), d.get("reason"))
        elif action == "transfer":
            ledger.transfer(user, pk, _int(d, "qty"), _date(d.get("date")), d.get("note") or "")
        else:
            raise ValidationError("کار نامعتبر است.")
        return Response({"ok": True})


class MovesView(Base):
    PAGE = 100

    def get(self, request):
        p, qs = request.query_params, MOVES
        if p.get("store") in STORES:
            qs = qs.filter(lot__store=p["store"])
        if p.get("kind") in K.values:
            qs = qs.filter(kind=p["kind"])
        if p.get("from"):
            qs = qs.filter(date__gte=_date(p["from"]))
        if p.get("to"):
            qs = qs.filter(date__lte=_date(p["to"]))
        if p.get("before"):
            qs = qs.filter(pk__lt=_int(p, "before", "صفحه"))
        rows = list(qs[:self.PAGE + 1])
        orders = Orders(request.user)
        return Response({"moves": [move_dict(m, orders) for m in rows[:self.PAGE]], "more": len(rows) > self.PAGE,
                         "kinds": [{"value": v, "label": l} for v, l in K.choices]})


def attention(user) -> list[dict]:
    """What the books cannot settle by themselves."""
    live = ledger.live()
    if not live:
        return []
    orders, out = Orders(user), []
    loads = (Dispatch.objects.filter(source__in=live, line__sheet__is_demo=False)
             .select_related("line__sheet", "stock_load").order_by("id"))
    ready = loads.filter(status=Dispatch.Status.READY).annotate(kept=Sum("stock_holds__qty"))
    gone = loads.filter(stock_load__short__gt=0)
    for d, short, left in [*((d, d.stock_load.short, True) for d in gone),
                           *((d, d.qty - (d.kept or 0), False) for d in ready)]:
        if short > 0:
            out.append({"type": "gone" if left else "ready", "dispatch": d.id, "store": d.source, "qty": d.qty,
                        "short": short, "order": orders.brief(d.line), "title": sp.title(sp.of_order(d.line)),
                        "carton_type": d.line.carton_type, "shipped_on": d.shipped_on})
    items = defaultdict(list)
    for x in ledger.lots():
        items[x.item_id].append(x)
        if x.free < 0:
            out.append({"type": "negative", "store": x.store, "item": x.item_id, "lot": x.id,
                        "title": sp.title(x.item), "on_hand": x.on_hand, "held": x.held})
    for i in StockItem.objects.filter(Q(min_tehran__gt=0) | Q(min_factory__gt=0)):
        for s in live:
            least = getattr(i, f"min_{s}")
            free = sum(x.free for x in items[i.pk] if x.store == s)
            if least and free < least:
                out.append({"type": "low", "store": s, "item": i.pk, "title": sp.title(i), "free": free, "min": least})
    return out


class AttentionView(Base):
    def get(self, request):
        return Response(attention(request.user))


class LoadView(Base):
    """GET the lots a load could be taken from; POST assign {lots} · settle {note}."""

    def get(self, request, pk):
        d = get_object_or_404(Dispatch.objects.select_related("line__sheet"), pk=pk)
        want = sp.of_line(d.line)
        mine = dict(StockHold.objects.filter(dispatch=d).order_by().values_list("lot").annotate(s=Sum("qty")))
        out = []
        for x in ledger.lots(store=d.source, item__kind=want.kind):
            free = x.free + mine.get(x.pk, 0)
            if free <= 0 or x.item.width_mm != want.width_mm:
                continue
            level, diff = sp.match(want, sp.of_item(x.item))
            out.append({**lot_dict(x), "free": free, "title": sp.title(x.item), "level": level, "diff": diff,
                        "picked": mine.get(x.pk, 0)})
        out.sort(key=lambda r: ({"same": 0, "similar": 1}.get(r["level"], 2), -r["free"]))
        return Response(out)

    def post(self, request, pk, action):
        d = get_object_or_404(Dispatch, pk=pk)
        if action == "assign":
            try:
                picks = [(int(r["lot"]), int(r["qty"])) for r in request.data.get("lots") or []]
            except (TypeError, ValueError, KeyError):
                raise ValidationError("پارت‌ها نامعتبرند.")
            sync.assign(request.user, d, picks)
        elif action == "settle":
            sync.settle(request.user, d, request.data.get("note"))
        else:
            raise ValidationError("کار نامعتبر است.")
        return Response({"ok": True})


class LiveView(Base):
    def post(self, request, store):
        ledger.go_live(request.user, store)
        return Response({"ok": True})


class CheckView(APIView):
    """
    «همین را داریم؟» — POST {rows: [order-form rows]} or {lines: [order row ids]}.

    Counts only what is free and only in stores that keep books; a store not
    started is left out of `stores`, so the page can say nothing instead of «نداریم».
    """

    permission_classes = [CanAsk]
    MOST = 600

    def post(self, request):
        live = ledger.live()
        ids, rows = request.data.get("lines"), request.data.get("rows")
        if ids is not None:
            from apps.orders.views import visible_sheets

            try:
                ids = [int(x) for x in ids][:self.MOST]
            except (TypeError, ValueError):
                raise ValidationError("ردیف‌ها نامعتبرند.")
            wants = {l.pk: sp.of_line(l) for l in OrderLine.objects.select_related("sheet").filter(
                pk__in=ids, sheet__in=visible_sheets(request.user))}
        elif isinstance(rows, list) and all(isinstance(r, dict) for r in rows):
            wants = {i: sp.of_order(r) for i, r in enumerate(rows[:50])}
        else:
            raise PermissionDenied("چیزی برای بررسی نیامده است.")
        have = [x for x in ledger.lots(store__in=live) if x.free > 0] if live and wants else []
        specs = {x.item_id: sp.of_item(x.item) for x in have}
        return Response({"stores": sorted(live), "rows": {k: self._answer(w, have, specs) for k, w in wants.items()}})

    @staticmethod
    def _answer(want: sp.Spec, have: list, specs: dict) -> dict:
        found: dict[str, dict] = {sp.SAME: {}, sp.SIMILAR: {}}
        levels = {}
        for x in have:
            if x.item_id not in levels:
                levels[x.item_id] = sp.match(want, specs[x.item_id])
            level, diff = levels[x.item_id]
            if not level:
                continue
            it = found[level].setdefault(x.item_id, {
                "title": sp.title(x.item), "paper": x.item.paper, "diff": diff, "tehran": 0, "factory": 0, "cartons": []})
            it[x.store] += x.free
            if x.carton_type and x.carton_type not in it["cartons"]:
                it["cartons"].append(x.carton_type)
        same = sorted(found[sp.SAME].values(), key=lambda r: -(r["tehran"] + r["factory"]))
        near = sorted(found[sp.SIMILAR].values(), key=lambda r: (len(r["diff"]), -(r["tehran"] + r["factory"])))
        return {"ready": want.sized, "level": sp.SAME if same else sp.SIMILAR if near else "",
                "tehran": sum(r["tehran"] for r in same), "factory": sum(r["factory"] for r in same),
                "same": same, "similar": near[:4]}
