"""
انبار: what counts as the same item, books that only move, and orders,
production and loads that write into them without being asked.
"""
from io import BytesIO, StringIO
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import SimpleTestCase
from django.utils import timezone
from openpyxl import Workbook
from rest_framework.test import APITestCase

from apps.orders import planning, tests as orders, workflow
from apps.orders.models import Dispatch, JobOutput, OrderLine, OrderSheet, ProductionJob, Stage
from apps.stock import ledger, spec as sp
from apps.stock.importers import CountImporter
from apps.stock.models import StockHold, StockItem, StockLoad, StockLot, StockMove, StockStore, StockSwitch

S = sp.Spec
K = StockMove.Kind


class SpecTests(SimpleTestCase):
    def level(self, want, **have):
        return sp.match(want if isinstance(want, S) else sp.of_order(want), S(**have))

    def test_one_item_typed_three_ways(self):
        a = S(width_mm=79, length_m=35, grammage=48, paper="کانارکس 04")
        b = S(width_mm=79, length_m=35, grammage=48, paper="كانارکس۰۴")
        self.assertEqual(a.key, b.key)
        self.assertEqual(sp.design_key("طرح داروخانه آبی"), sp.design_key("داروخانه -رنگ آبی"))
        self.assertEqual(sp.design_key("ساده"), "")
        self.assertEqual(sp.squash("هانسل"), sp.squash("هانسول"))
        self.assertEqual(sp.squash("سورمه ای"), sp.squash("سرمه‌ای"))
        self.assertNotEqual(a.key, S(width_mm=79, length_m=35, grammage=48, paper="کانارکس 04n").key)

    def test_no_brand_asked_means_any_brand(self):
        want = {"width_mm": 79, "length_m": 35, "grammage": 48, "paper_type": "حرارتی", "print_type": "ساده"}
        roll = {"width_mm": 79, "length_m": 35, "grammage": 48}
        self.assertEqual(self.level(want, **roll, paper="کانارکس 04"), ("same", []))
        self.assertEqual(self.level({**want, "paper_type": "کانارکس"}, **roll, paper="کانارکس 04")[0], "same")
        level, diff = self.level({**want, "paper_type": "جیانگ"}, **roll, paper="کانارکس 04")
        self.assertEqual((level, len(diff)), ("similar", 1))
        self.assertEqual(self.level({**want, "paper_type": "تحریر"}, **roll)[0], "")

    def test_near_is_said_to_be_near(self):
        want = {"width_mm": 79, "length_m": 35, "grammage": 48}
        self.assertEqual(self.level(want, width_mm=79, length_m=36, grammage=48)[0], "similar")
        self.assertEqual(self.level(want, width_mm=79, length_m=35, grammage=55), ("similar", ["گرماژ 55 به‌جای 48"]))
        self.assertEqual(self.level({**want, "grammage": None}, width_mm=79, length_m=35, grammage=55)[0], "similar")
        self.assertEqual(self.level(want, width_mm=79, length_m=60, grammage=48)[0], "")
        self.assertEqual(self.level(want, width_mm=57, length_m=35, grammage=48)[0], "")

    def test_a_print_is_offered_only_to_itself(self):
        roll = {"width_mm": 79, "length_m": 35, "grammage": 48}
        yellow = {**roll, "print_type": "چاپی", "product_label": "79 - 35 چاپی زرد"}
        self.assertEqual(self.level(yellow, **roll, design="رنگ زرد")[0], "same")
        for want, design in ((yellow, "داروخانه سبز"), (yellow, ""), (roll, "زرد"),
                             ({**roll, "print_type": "چاپی", "product_label": "79 - 35 چاپی"}, "زرد")):
            self.assertEqual(self.level(want, **roll, design=design)[0], "")

    def test_machine_and_core_come_from_the_name(self):
        want = sp.of_order({"width_mm": 79, "length_m": 240, "grammage": 55, "product_label": "79 - 240 - بنكيت - ساده"})
        self.assertEqual((want.model, want.design), ("بنکیت", ""))
        roll = {"width_mm": 79, "length_m": 240, "grammage": 55}
        self.assertEqual(sp.match(want, S(**roll, model="وینکور"))[0], "")
        self.assertEqual(sp.match(want, S(**roll))[0], "similar")
        self.assertEqual(sp.of_order({"width_mm": 57, "length_m": 40, "product_label": "57 - 40 - لوله 40 - ساده"}).core_mm, 40)

    def test_labels(self):
        want = {"item": "label", "width_mm": 57, "height_mm": 40, "label_rows": 1, "labels_per_roll": 750,
                "paper_type": "حرارتی", "print_type": "ساده"}
        have = {"kind": "label", "width_mm": 57, "height_mm": 40, "label_rows": 1, "labels_per_roll": 750, "paper": "حرارتی"}
        self.assertEqual(self.level(want, **have)[0], "same")
        self.assertEqual(self.level(want, **{**have, "paper": "کاغذی"})[0], "")
        self.assertEqual(self.level(want, **{**have, "label_rows": 2})[0], "")
        self.assertEqual(self.level(want, **{**have, "labels_per_roll": 700})[0], "similar")
        old = sp.of_order({"item": "roll", "product_label": "لیبل 57*40 - حرارتی - تک ردیف - 750 - ساده", "paper_type": "حرارتی"})
        self.assertEqual(sp.match(old, S(**have))[0], "same")


class StockCase(APITestCase):
    """The orders' own company and helpers, without running its tests again."""

    base = orders.OrdersTestCase
    for _n in ("as_", "new_sheet", "decide", "supply", "signed"):
        locals()[_n] = getattr(base, _n)

    ROLL = {"kind": "roll", "width_mm": 79, "length_m": 240, "grammage": 55}

    def setUp(self):
        self.base.setUp(self)
        StockSwitch.objects.create(pk=1, on=True)

    def post(self, path, body=None, who=None, code=200):
        if who:
            self.as_(who)
        r = self.client.post(f"/api/stock/{path}", body or {}, format="json")
        self.assertEqual(r.status_code, code, r.data)
        return r.data

    def put(self, qty, store="tehran", who=None, **more):
        """`qty` rolls onto a shelf, by hand."""
        body = {**self.ROLL, "store": store, "loose": qty, **more}
        return self.post("receive/", body, who or (self.support if store == "tehran" else self.factory), 201)

    def open(self, *stores, qty=5000):
        for s in stores or ("tehran", "factory"):
            self.put(qty, s)
            self.post(f"stores/{s}/live/")

    def sums(self, store="tehran"):
        x = [(l.on_hand, l.held) for l in ledger.lots(store=store)]
        return sum(a for a, _ in x), sum(b for _, b in x)

    def act(self, d, action, who, **body):
        self.as_(who)
        r = self.client.post(f"/api/orders/dispatches/{d.pk}/{action}/", body, format="json")
        self.assertEqual(r.status_code, 200, r.data)

    def ship(self, d, qty=None, who=None):
        if d.release != "ok":
            self.act(d, "release", self.mgr, ok=True)
        self.act(d, "ship", who or self.support, date="2026-12-20", **({"qty": qty} if qty else {}))


class SwitchTests(StockCase):
    def test_it_is_off_until_turned_on(self):
        StockSwitch.objects.all().delete()
        self.as_(self.support)
        home = self.client.get("/api/stock/").data
        self.assertEqual((home["on"], home["can_switch"], home["items"]), (False, False, []))
        for url in ("moves/", "options/", "attention/"):
            self.assertEqual(self.client.get(f"/api/stock/{url}").status_code, 403)
        self.post("receive/", {**self.ROLL, "store": "tehran", "loose": 5}, code=403)
        self.assertNotIn("stock-count", [i["key"] for i in self.client.get("/api/imports/").data])
        self.assertIs(self.client.get("/api/auth/me/").data["modules"]["stock"], False)
        self.post("switch/", {"on": True}, code=403)
        self.as_(self.ceo)
        self.assertIs(self.client.get("/api/auth/me/").data["modules"]["stock"], True)
        self.assertIs(self.client.get("/api/stock/").data["can_switch"], True)
        self.post("switch/", {"on": True})
        self.as_(self.support)
        self.assertIs(self.client.get("/api/auth/me/").data["modules"]["stock"], True)
        self.put(5)

    def test_off_nothing_moves_and_on_again_catches_up(self):
        self.open()
        self.post("switch/", {"on": False}, self.ceo)
        line = self.signed(tehran=100)
        self.assertEqual(self.sums(), (5000, 0))
        rows = self.client.post("/api/stock/check/", {"lines": [line]}, format="json").data
        self.assertEqual((rows["stores"], rows["rows"][line]["tehran"]), ([], 0))
        self.ship(Dispatch.objects.get(line=line, source="tehran"))
        self.assertEqual((self.sums(), StockLoad.objects.exists()), ((5000, 0), False))
        self.post("switch/", {"on": True}, self.ceo)
        self.assertEqual(self.sums(), (4900, 0))
        self.post("switch/", {"on": False})
        self.post("switch/", {"on": True})
        self.assertEqual(self.sums(), (4900, 0))


class LedgerTests(StockCase):
    def test_cartons_and_a_part_carton(self):
        r = self.put(41, per_carton=84, cartons=1, carton_type="هانسول", paper="OS")
        self.assertEqual(r["qty"], 125)
        self.put(10, per_carton=84, carton_type="هانسل", paper="os")  # the same shelf, spelt otherwise
        self.assertEqual(StockLot.objects.count(), 1)
        self.as_(self.support)
        home = self.client.get("/api/stock/").data
        self.assertEqual(home["items"][0]["tehran"]["on_hand"], 135)
        self.assertEqual(home["rights"], {"tehran": True, "factory": False})

    def test_each_store_is_its_keepers(self):
        self.put(10)
        self.post("receive/", {**self.ROLL, "store": "tehran", "loose": 5}, self.factory, 403)
        self.post("receive/", {**self.ROLL, "store": "factory", "loose": 5}, self.support, 403)
        self.as_(self.rep)
        self.assertEqual(self.client.get("/api/stock/").status_code, 403)
        self.as_(self.ceo)
        self.assertEqual(self.client.get("/api/stock/").status_code, 200)
        self.post("receive/", {**self.ROLL, "store": "tehran", "loose": 5}, self.ceo, 403)

    def test_double_click_records_once(self):
        key = "6f1f3a52-0000-4000-8000-000000000001"
        self.put(10, client_key=key)
        self.put(10, client_key=key)
        self.assertEqual(self.sums(), (10, 0))

    def test_bad_input_is_refused(self):
        for bad in ({"loose": 0}, {"loose": -5}, {"loose": "x"}, {"loose": 1, "width_mm": None}, {"loose": 1, "store": "x"},
                    {"loose": 1, "kind": "x"}, {"cartons": 3}, {"loose": 1, "date": "2099-01-01"},
                    {"loose": 1, "client_key": "x"}, {"loose": 1, "width_mm": 70000}):
            self.post("receive/", {**self.ROLL, "store": "tehran", **bad}, self.support, 400)
        self.assertEqual(StockMove.objects.count(), 0)

    def test_count_out_and_transfer_leave_a_trail(self):
        self.open()
        lot = StockLot.objects.get(store="tehran")
        self.post(f"lots/{lot.pk}/count/", {"counted": 4990}, self.support, 400)  # no reason
        self.post(f"lots/{lot.pk}/count/", {"counted": 4990, "reason": "شمارش"}, self.support)
        self.post(f"lots/{lot.pk}/out/", {"qty": 5000, "reason": "نمونه"}, code=400)
        self.post(f"lots/{lot.pk}/out/", {"qty": 90, "reason": "نمونه"})
        self.post(f"lots/{lot.pk}/transfer/", {"qty": 900})
        self.assertEqual((self.sums(), self.sums("factory")), ((4000, 0), (5900, 0)))
        self.assertEqual(sum(StockMove.objects.values_list("qty", flat=True)), 9900)
        moves = self.client.get("/api/stock/moves/?store=tehran").data["moves"]
        self.assertEqual([m["qty"] for m in moves], [-900, -90, -10, 5000])

    def test_a_card_corrected_into_another_becomes_it(self):
        self.put(10, paper="کانارکس 04")
        self.put(5, paper="کنارکس 04")
        good, bad = StockItem.objects.order_by("id")
        self.as_(self.support)
        r = self.client.patch(f"/api/stock/items/{bad.pk}/", {"paper": "کانارکس 04"}, format="json")
        self.assertEqual(r.data["id"], good.pk)
        self.assertEqual((StockItem.objects.count(), self.sums()), (1, (15, 0)))

    def test_store_starts_once_and_never_empty(self):
        self.post("stores/tehran/live/", who=self.support, code=400)
        self.open("tehran")
        self.post("stores/tehran/live/", code=400)


class OrderTests(StockCase):
    def test_nothing_happens_before_the_store_starts(self):
        self.put(5000)
        line = self.signed(tehran=1000)
        self.ship(Dispatch.objects.get(line=line, source="tehran"))
        self.assertEqual(self.sums(), (5000, 0))
        self.as_(self.rep)
        self.assertEqual(self.client.post("/api/stock/check/", {"rows": [{**self.ROLL, "rolls": 5}]}, format="json").data["stores"], [])
        # What had left is not taken off again; what is still here is held.
        waiting = self.signed(tehran=700)
        self.post("stores/tehran/live/", who=self.support)
        self.assertEqual(self.sums(), (5000, 700))
        d = Dispatch.objects.get(line=line, source="tehran")
        self.act(d, "deliver", self.support, date="2026-12-21")
        self.assertEqual(self.sums(), (5000, 700))
        self.assertEqual(StockHold.objects.get().line_id, waiting)

    def test_held_from_supports_answer_until_it_ships(self):
        self.open()
        line = self.new_sheet()["lines"][0]["id"]
        self.decide(self.mgr, line)
        self.assertEqual(self.sums(), (5000, 0))
        self.decide(self.support, line, allocation={"tehran": 1000})
        self.assertEqual(self.sums(), (5000, 1000))
        self.assertIsNone(StockHold.objects.get().dispatch_id)
        self.decide(self.ceo, line)
        self.assertEqual(self.sums(), (5000, 1000))
        d = Dispatch.objects.get(line=line, source="tehran")
        self.assertEqual(StockHold.objects.get().dispatch_id, d.pk)
        # Sent in two parts.
        self.ship(d, qty=400)
        self.assertEqual(self.sums(), (4600, 600))
        self.ship(Dispatch.objects.get(line=line, source="tehran", status="ready"))
        self.assertEqual(self.sums(), (4000, 0))
        self.assertEqual([l.short for l in StockLoad.objects.all()], [0, 0])

    def test_cancel_and_send_back_free_it(self):
        self.open()
        a, b = self.signed(tehran=1000), self.signed(tehran=500)
        self.assertEqual(self.sums()[1], 1500)
        self.as_(self.support)
        self.client.post(f"/api/orders/lines/{a}/cancel/", {"note": "منصرف شد"}, format="json")
        self.assertEqual(self.sums(), (5000, 500))
        admin = orders.User.objects.create_superuser(username="root", password="x")
        self.as_(admin)
        r = self.client.post(f"/api/orders/lines/{b}/back/", {"stage": "support", "note": ""}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(self.sums(), (5000, 0))

    def test_a_load_put_back_comes_back(self):
        self.open()
        d = Dispatch.objects.get(line=self.signed(tehran=1000), source="tehran")
        self.ship(d)
        self.assertEqual(self.sums(), (4000, 0))
        admin = orders.User.objects.create_superuser(username="root", password="x")
        d.refresh_from_db()
        workflow.undo_load(d, admin)
        self.assertEqual(self.sums(), (5000, 1000))
        d.refresh_from_db()
        self.ship(d)
        self.assertEqual(self.sums(), (4000, 0))

    def test_factory_stock_and_production(self):
        self.open()
        line = self.signed()
        self.assertEqual(self.supply(self.factory, line, 1200).status_code, 200)
        self.assertEqual(self.sums("factory"), (5000, 1200))
        job = ProductionJob.objects.get(line=line)
        out = planning.add_output(job, self.factory, 800)
        self.assertEqual(self.sums("factory"), (5800, 2000))
        move = StockMove.objects.get(output=out)
        self.assertEqual((move.kind, move.qty), (K.PRODUCTION, 800))
        planning.edit_output(out, self.factory, qty=700, confirm=True)
        self.assertEqual(self.sums("factory"), (5700, 1900))
        planning.void_output(out, self.factory, "اشتباه")
        self.assertEqual(self.sums("factory"), (5000, 1200))

    def test_a_print_nobody_named_stays_its_orders_own(self):
        self.open("factory")
        rows = [{"product_label": "79 - 240 - چاپی", "print_type": "چاپی", "width_mm": 79, "length_m": 240, "grammage": 55,
                 "rolls": 100, "customer": self.customer.id}]
        for n in range(2):
            line = self.new_sheet(rows=rows)["lines"][0]["id"]
            self.decide(self.mgr, line)
            self.decide(self.support, line, allocation={"tehran": 0})
            self.decide(self.ceo, line)
            planning.add_output(ProductionJob.objects.get(line=line), self.factory, 100)
        self.assertEqual(StockItem.objects.exclude(design="").count(), 2)
        self.assertEqual(self.sums("factory"), (5200, 200))

    def test_stock_short_never_blocks_an_order(self):
        self.open("tehran", qty=300)
        d = Dispatch.objects.get(line=self.signed(tehran=1000), source="tehran")
        self.as_(self.support)
        got = self.client.get("/api/stock/attention/").data
        self.assertEqual([(a["type"], a["short"]) for a in got], [("ready", 700)])
        self.put(200)  # more came in: the load gets it
        self.assertEqual(self.sums(), (500, 500))
        self.ship(d)
        self.assertEqual(self.sums(), (0, 0))
        self.as_(self.support)
        got = self.client.get("/api/stock/attention/").data
        self.assertEqual([(a["type"], a["short"]) for a in got], [("gone", 500)])
        # Something of another make went out for it; the last of it was counted already.
        self.put(450, paper="جیانگ 02", grammage=48)
        other = StockLot.objects.get(item__grammage=48)
        self.post(f"loads/{d.pk}/assign/", {"lots": [{"lot": other.pk, "qty": 600}]}, code=400)
        self.post(f"loads/{d.pk}/assign/", {"lots": [{"lot": other.pk, "qty": 450}]})
        self.post(f"loads/{d.pk}/settle/", {}, code=400)
        self.post(f"loads/{d.pk}/settle/", {"note": "در شمارش آمده"})
        self.assertEqual((self.sums(), self.client.get("/api/stock/attention/").data), ((0, 0), []))

    def test_the_keeper_picks_the_lots(self):
        self.open("tehran")
        self.put(400, paper="OS", grammage=48)
        d = Dispatch.objects.get(line=self.signed(tehran=300), source="tehran")
        self.as_(self.support)
        offered = self.client.get(f"/api/stock/loads/{d.pk}/").data
        self.assertEqual([(o["level"], o["picked"], o["free"]) for o in offered], [("same", 300, 5000), ("similar", 0, 400)])
        self.post(f"loads/{d.pk}/assign/", {"lots": [{"lot": offered[1]["id"], "qty": 300}]})
        self.ship(d)
        self.assertEqual(ledger.lots(pk=offered[1]["id"]).get().on_hand, 100)
        self.assertEqual(ledger.lots(pk=offered[0]["id"]).get().on_hand, 5000)

    def test_demo_rows_touch_nothing(self):
        self.open()
        line = self.new_sheet(demo=True)["lines"][0]["id"]
        self.decide(self.mgr, line)
        self.decide(self.support, line, allocation={"tehran": 100})
        self.decide(self.ceo, line)
        self.assertEqual(self.sums(), (5000, 0))

    def test_a_fault_in_stock_does_not_stop_the_order_and_is_mended(self):
        self.open()
        with mock.patch("apps.stock.sync._hold", side_effect=RuntimeError), self.assertLogs("apps.stock.signals", "ERROR"):
            line = self.signed(tehran=1000)
        self.assertEqual(OrderLine.objects.get(pk=line).stage, Stage.EXECUTION)
        self.assertEqual(self.sums(), (5000, 0))
        call_command("stock_sync", verbosity=0, stdout=StringIO())
        self.assertEqual(self.sums(), (5000, 1000))

    def test_low_stock_is_told(self):
        self.open("tehran", qty=50)
        item = StockItem.objects.get()
        self.as_(self.support)
        self.assertEqual(self.client.patch(f"/api/stock/items/{item.pk}/", {"min_tehran": 100}, format="json").status_code, 200)
        self.assertEqual([a["type"] for a in self.client.get("/api/stock/attention/").data], ["low"])
        self.assertEqual(self.client.patch(f"/api/stock/items/{item.pk}/", {"min_factory": 1}, format="json").status_code, 403)


class CheckTests(StockCase):
    def ask(self, who, **body):
        self.as_(who)
        r = self.client.post("/api/stock/check/", body, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        return r.data

    def test_the_seller_is_told_while_filling_the_form(self):
        self.open()
        self.put(70, grammage=48)
        self.signed(tehran=1000)
        row = {"width_mm": 79, "length_m": 240, "grammage": 55, "paper_type": "حرارتی"}
        got = self.ask(self.rep, rows=[row, {**row, "width_mm": 57}, {}])["rows"]
        self.assertEqual((got[0]["level"], got[0]["tehran"], got[0]["factory"]), ("same", 4000, 5000))
        self.assertEqual([(s["tehran"], s["diff"]) for s in got[0]["similar"]], [(70, ["گرماژ 48 به‌جای 55"])])
        self.assertEqual((got[1]["level"], got[2]["ready"]), ("", False))

    def test_by_row_only_ones_own(self):
        self.open()
        line = self.new_sheet()["lines"][0]["id"]
        self.assertEqual(self.ask(self.support, lines=[line])["rows"][line]["tehran"], 5000)
        self.assertEqual(self.ask(self.other_rep, lines=[line])["rows"], {})

    def test_a_private_sheet_is_not_named_to_others(self):
        self.open()
        line = self.signed(tehran=100)
        self.as_(self.factory)
        item = StockItem.objects.get()
        url = f"/api/stock/items/{item.pk}/"
        self.assertEqual(self.client.get(url).data["holds"][0]["order"]["customer"], "واعظی قم")
        OrderSheet.objects.filter(lines=line).update(channel="mehr")
        ProductionJob.objects.filter(line=line).delete()
        self.assertEqual(self.client.get(url).data["holds"][0]["order"], {"sheet": None, "text": "سفارش", "customer": ""})


class ExcelTests(StockCase):
    def send(self, rows, confirm=False, who=None):
        wb = Workbook()
        ws = wb.active
        ws.title = "داده"
        ws.append([c.name for c in CountImporter.columns])
        for r in rows:
            ws.append(r)
        buf = BytesIO()
        wb.save(buf)
        self.as_(who or self.support)
        body = {"file": SimpleUploadedFile("a.xlsx", buf.getvalue()), **({"confirm": "1"} if confirm else {})}
        return self.client.post(self.URL, body, format="multipart")

    URL = "/api/imports/stock-count/run/"

    def test_the_sample_reads_and_a_second_file_only_corrects(self):
        rows = [list(r) for r in CountImporter.sample]
        r = self.send(rows)
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["counts"], {"new": 2, "changed": 0, "same": 0, "error": 0}, r.data["rows"])
        self.assertEqual(StockMove.objects.count(), 0)
        self.send(rows, confirm=True)
        self.assertEqual(self.sums(), (80 * 140 + 12 * 60 + 25, 0))
        self.assertEqual(set(StockMove.objects.values_list("kind", flat=True)), {K.OPENING})
        rows[0][14] = 79
        r = self.send(rows, confirm=True)
        self.assertEqual((r.data["counts"]["changed"], r.data["counts"]["same"]), (1, 1))
        self.assertEqual(self.sums()[0], 79 * 140 + 745)
        bad = [["کارخانه", *rows[0][1:]], [*rows[0][:3], None, *rows[0][4:]], rows[0], rows[0]]
        r = self.send(bad)
        self.assertEqual([x["status"] for x in r.data["rows"]], ["error", "error", "same", "error"])
