"""شمارش انبار از اکسل — one row per lot. Sending the file again changes only
the lots whose count differs, so a correction is the same file, corrected."""
from __future__ import annotations

from apps.core.excel_import import Col, Importer
from apps.orders.models import Item, Source
from apps.stock import ledger, spec as sp
from apps.stock.models import StockLot, StockMove

S = {"تهران": "tehran", "کارخانه": "factory", "انبار تهران": "tehran", "انبار کارخانه": "factory"}


class CountImporter(Importer):
    key = "stock-count"
    title = "شمارش انبار"
    section = "stock"
    description = ("هر ردیف یک پارت است: یک کالا، در یک نوع کارتن. موجودی همان پارت با عدد فایل یکی می‌شود؛ "
                   "پارت‌هایی که در فایل نیستند دست نمی‌خورند.")
    columns = [
        Col("انبار", "choice", True, choices=S),
        Col("نوع", "choice", True, choices={"رول": "roll", "لیبل": "label", "ریبون": "ribbon"}),
        Col("عرض", "int", True, "میلی‌متر", aliases=("سایز",)),
        Col("متراژ", "int", help="رول و ریبون"),
        Col("ارتفاع", "int", help="لیبل، میلی‌متر"),
        Col("ردیفه", "int", help="لیبل چند ردیفه است"),
        Col("تعداد در رول", "int", help="چند لیبل در هر رول"),
        Col("گرماژ", "int", help="رول"),
        Col("کاغذ", help="برند و کد، مثل «کانارکس 04»؛ برای لیبل و ریبون جنس آن"),
        Col("رنگ یا طرح", help="خالی یعنی ساده"),
        Col("دستگاه", help="وینکور، بنکیت، NCR، GRG"),
        Col("لوله", "int"),
        Col("کارتن", aliases=("نوع کارتن",)),
        Col("در هر کارتن", "int"),
        Col("تعداد کارتن", "int"),
        Col("رول خرد", "int", help="رول‌های بیرون از کارتن کامل"),
        Col("منبع", help="دریافت از…"),
    ]
    sample = [["تهران", "رول", 57, 12, None, None, None, 48, "کانارکس", None, None, None, "سفید عمومی", 140, 80, None, None],
              ["تهران", "لیبل", 57, None, 40, 1, 750, None, "حرارتی", None, None, None, None, 60, 12, 25, "حکیم"]]

    def allowed(self, user) -> bool:
        return ledger.is_on() and any(ledger.can(user, s) for s in Source.values)

    def context(self, params, user):
        return {"params": params, "user": user}

    def check(self, row, ctx) -> None:
        v = row.values
        fail = None
        kind = v["نوع"]
        per, cartons, loose = v["در هر کارتن"] or 0, v["تعداد کارتن"], v["رول خرد"]
        spec = sp.Spec(
            kind=kind, width_mm=v["عرض"], length_m=v["متراژ"] if kind != Item.LABEL else None,
            height_mm=v["ارتفاع"] if kind == Item.LABEL else None, label_rows=v["ردیفه"] if kind == Item.LABEL else None,
            labels_per_roll=v["تعداد در رول"] if kind == Item.LABEL else None,
            grammage=v["گرماژ"] if kind == Item.ROLL else None, core_mm=v["لوله"] if kind == Item.ROLL else None,
            paper=v["کاغذ"] or "", design="" if not sp.design_key(v["رنگ یا طرح"]) else v["رنگ یا طرح"],
            model=v["دستگاه"] or "")
        if not ledger.can(ctx["user"], v["انبار"]):
            fail = "ثبت در این انبار با شما نیست"
        elif not spec.sized:
            fail = "ارتفاع خالی است" if kind == Item.LABEL else "متراژ خالی است"
        elif cartons is None and loose is None:
            fail = "تعداد کارتن یا رول خرد خالی است"
        elif cartons and not per:
            fail = "تعداد در هر کارتن خالی است"
        elif max(v["عرض"], v["متراژ"] or 0, v["ارتفاع"] or 0) > 32_000:
            fail = "اندازه نامعتبر است"
        if fail:
            row.status, row.message = "error", fail
            return
        qty = per * (cartons or 0) + (loose or 0)
        lot = {"carton_type": v["کارتن"] or "", "per_carton": per or None, "origin": v["منبع"] or ""}
        row.key = "|".join((v["انبار"], spec.key, sp.squash(lot["carton_type"]), str(per), sp.squash(lot["origin"])))
        row.data = {"store": v["انبار"], "spec": spec, "qty": qty, "lot": lot}
        old = StockLot.objects.filter(
            store=v["انبار"], item__key=spec.key,
            key=f"{sp.squash(lot['carton_type'])}|{per or ''}|{sp.squash(lot['origin'])}").first()
        have = ledger.lots(pk=old.pk).get().on_hand if old else None
        if have == qty or (old is None and not qty):
            row.status = "same"
        elif old is not None:
            row.status, row.message = "changed", f"از {have} به {qty}"

    def write(self, rows, ctx, user) -> int:
        live = ledger.live()
        for r in rows:
            d = r.data
            ledger.guard(user, d["store"])
            lot = ledger.lock(ledger.lot_for(ledger.item_for(d["spec"]), d["store"], **d["lot"]).pk)
            diff = d["qty"] - lot.on_hand
            if diff:
                first = d["store"] not in live and not lot.moves.exists()
                ledger.move(lot, diff, StockMove.Kind.OPENING if first else StockMove.Kind.COUNT, user, note="شمارش از اکسل")
        for s in {r.data["store"] for r in rows}:
            ledger._refill(s)
        return len(rows)


IMPORTERS = [CountImporter()]
