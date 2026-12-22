"""
سفارش و تولید: the signature chain read from the chart, the support
manager's split, and the road from the CEO's signature to the customer.
"""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.crm.models import Customer, Product
from apps.hr.models import OrgUnit, Position
from apps.orders import planning, roles
from apps.orders.models import Dispatch, LineEvent, OrderLine, OrderSheet, ProductionJob, ProductionRun, Stage
from apps.production.models import DimMachine
from apps.sales.models import DimEmployee

User = get_user_model()


class OrdersTestCase(APITestCase):
    def setUp(self):
        Position.objects.all().delete()
        OrgUnit.objects.all().delete()

        def user(name, role, dept="", title=""):
            return User.objects.create_user(username=name, password="pw12345!", role=role,
                                            department=dept, display_name_fa=name, job_title_fa=title)

        self.ceo = user("ceo", "executive", title="مدیرعامل")
        self.support = user("kouh", "manager", "production", "مدیر پشتیبانی")
        self.factory = user("seifi", "manager", "production", "مدیر کارخانه")
        self.mgr = user("shahan", "manager", "sales_team", "مدیر فروش همکار")
        self.rep = user("parsa", "operator", "sales_team", "کارشناس فروش")
        self.other_rep = user("saba", "operator", "sales_org", "کارشناس بانکی")

        top = OrgUnit.objects.create(name_fa="مدیریت عامل", kind=OrgUnit.Kind.EXECUTIVE)
        sales = OrgUnit.objects.create(name_fa="فروش", kind=OrgUnit.Kind.DEPARTMENT, parent=top)
        team = OrgUnit.objects.create(name_fa="فروش همکار", parent=sales, sales_channel="team")
        support = OrgUnit.objects.create(name_fa="پشتیبانی", kind=OrgUnit.Kind.DEPARTMENT, parent=top)
        factory = OrgUnit.objects.create(name_fa="کارخانه", kind=OrgUnit.Kind.DEPARTMENT, parent=top)

        def seat(unit, u, head=False):
            emp = DimEmployee.objects.create(code=f"e-{u.username}", full_name_fa=str(u), user=u)
            Position.objects.create(unit=unit, title_fa="x", holder=emp, is_head=head)

        seat(top, self.ceo, True)
        seat(team, self.mgr, True)
        seat(team, self.rep)
        seat(support, self.support, True)
        seat(factory, self.factory, True)

        self.customer = Customer.objects.create(code="c-1", name_fa="واعظی قم", dataset="real",
                                                first_contact_at=timezone.now())
        self.product = Product.objects.create(code="p-79-240", name_fa="240 - 79 - ساده", dataset="real")
        self.machine = DimMachine.objects.create(code="cut-x", name_fa="برش x")

    # -- helpers --------------------------------------------------------------
    def as_(self, u):
        self.client.force_authenticate(u)

    def new_sheet(self, by=None, submit=True, rows=None, demo=False):
        self.as_(by or self.rep)
        rows = rows or [{"product": self.product.id, "width_mm": 79, "length_m": 240,
                         "grammage": 55, "per_carton": 60, "cartons": 50,
                         "customer": self.customer.id, "settlement": "چک ۶۰ روزه"}]
        r = self.client.post("/api/orders/sheets/", {"channel": "team", "lines": rows,
                                                     "submit": submit, "is_demo": demo}, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        return r.data

    def decide(self, who, line_id, action="approve", **extra):
        self.as_(who)
        return self.client.post("/api/orders/decide/",
                                {"items": [{"line": line_id, "action": action, **extra}]},
                                format="json")

    def supply(self, who, line_id, stock=0, date=None):
        self.as_(who)
        return self.client.post(f"/api/orders/lines/{line_id}/supply/", {"stock": stock, "date": date}, format="json")

    def signed(self, tehran=0):
        """A row with every signature on it."""
        line_id = self.new_sheet()["lines"][0]["id"]
        self.decide(self.mgr, line_id)
        self.decide(self.support, line_id, allocation={"tehran": tehran})
        self.assertEqual(self.decide(self.ceo, line_id).status_code, 200)
        return line_id

    def todo(self, who):
        self.as_(who)
        return [l["todo"] for s in self.client.get("/api/orders/inbox/").data["sheets"] for l in s["lines"]]

    # -- tests ----------------------------------------------------------------
    def test_roles_come_from_the_chart(self):
        self.assertEqual(roles.sales_manager_for(self.rep), self.mgr)
        self.assertEqual(roles.sales_manager_for(self.mgr), self.mgr)
        self.assertEqual(roles.support_users(), [self.support])
        self.assertEqual(roles.factory_users(), [self.factory])
        self.assertEqual(roles.ceo_users(), [self.ceo])
        self.assertEqual(roles.channels_for(self.rep)[0], "team")

    def test_rolls_are_cartons_times_per_carton_and_number_is_issued(self):
        sheet = self.new_sheet()
        line = sheet["lines"][0]
        self.assertEqual(line["rolls"], 3000)
        self.assertTrue(sheet["number"].startswith("SO-"))
        self.assertEqual(line["stage"], Stage.SALES)
        self.assertEqual(line["customer_name"], "واعظی قم")

    def test_full_road_to_the_customer(self):
        line_id = self.new_sheet()["lines"][0]["id"]

        # Only the rep's own manager can sign the first step.
        self.assertEqual(self.decide(self.support, line_id).status_code, 403)
        self.assertEqual(self.decide(self.mgr, line_id).status_code, 200)

        # Support answers for انبار تهران, and only that: it cannot be skipped.
        self.assertEqual(self.decide(self.support, line_id).status_code, 400)
        self.assertEqual(self.decide(self.support, line_id, allocation={"tehran": 3001}).status_code, 400)
        r = self.decide(self.support, line_id, allocation={"tehran": 0})
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(OrderLine.objects.get(pk=line_id).stage, Stage.CEO)

        self.assertEqual(self.decide(self.ceo, line_id).status_code, 200)
        line = OrderLine.objects.get(pk=line_id)
        self.assertEqual(line.stage, Stage.EXECUTION)
        job = line.jobs.get()
        self.assertEqual(job.qty, 3000)

        # The factory: 1200 in stock. When the rest is made, only the plan says.
        self.assertEqual(self.supply(self.support, line_id, 1200, "2026-12-20").status_code, 403)
        for stock, when in ((1200, "2026-12-20"), (0, "2026-12-20"), (0, None)):
            r = self.supply(self.factory, line_id, stock, when)
            self.assertEqual(r.status_code, 400)
            self.assertIn("برنامه تولید", str(r.data))
        r = self.supply(self.factory, line_id, 1200)
        self.assertEqual(r.status_code, 200, r.data)
        job.refresh_from_db()
        self.assertEqual((job.qty, job.status, job.planned_date), (1800, "queued", None))
        self.assertEqual(self.todo(self.factory), [["supply"]])  # still to be planned
        stock = line.dispatches.get()
        self.assertEqual((stock.qty, stock.source, stock.release), (1200, "factory", "waiting"))

        # The factory plans, makes and closes the job.
        self.as_(self.rep)
        self.assertEqual(self.client.post(f"/api/orders/plan/jobs/{job.id}/start/").status_code, 403)
        self.as_(self.factory)
        r = self.client.post(f"/api/orders/plan/jobs/{job.id}/runs/",
                             {"machine": self.machine.id, "date": "2026-12-12"}, format="json")
        self.assertEqual(r.data["status"], "scheduled")
        self.client.post(f"/api/orders/plan/jobs/{job.id}/output/", {"qty": 1000}, format="json")
        self.client.post(f"/api/orders/plan/jobs/{job.id}/output/", {"qty": 800}, format="json")
        r = self.client.post(f"/api/orders/plan/jobs/{job.id}/finish/", format="json")
        self.assertEqual(r.data["status"], "done")
        made = list(line.dispatches.filter(from_production=True))
        self.assertEqual(sorted(d.qty for d in made), [800, 1000])

        # Nothing leaves before مدیر فروش says so; then the factory ships its
        # own — the stock part in two loads — and it is delivered.
        self.as_(self.factory)
        self.assertEqual(self.client.post(f"/api/orders/dispatches/{stock.id}/ship/").status_code, 400)
        self.as_(self.rep)
        self.assertEqual(self.client.post(f"/api/orders/dispatches/{stock.id}/release/").status_code, 403)
        self.as_(self.mgr)
        r = self.client.post("/api/orders/decide/", {"releases": [
            {"dispatch": d.id, "ok": True} for d in (stock, *made)]}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.as_(self.support)
        self.assertEqual(self.client.post(f"/api/orders/dispatches/{stock.id}/ship/").status_code, 403)
        self.as_(self.factory)
        r = self.client.post(f"/api/orders/dispatches/{stock.id}/ship/",
                             {"qty": 700, "carrier": "بارنامه ۱۲"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        rest = line.dispatches.get(status=Dispatch.Status.READY, from_production=False)
        self.assertEqual(rest.qty, 500)
        for d in (stock, rest, *made):
            if Dispatch.objects.get(pk=d.pk).status == Dispatch.Status.READY:
                self.client.post(f"/api/orders/dispatches/{d.id}/ship/", format="json")
            self.client.post(f"/api/orders/dispatches/{d.id}/deliver/", format="json")
        line.refresh_from_db()
        self.assertEqual(line.stage, Stage.DONE)
        p = line.progress()
        self.assertEqual((p["produced"], p["delivered"]), (1800, 3000))

        # Every signature is on the row.
        signed = list(line.events.filter(action=LineEvent.Action.APPROVED).values_list("as_role", flat=True))
        self.assertEqual(signed, ["مدیر فروش", "مدیر پشتیبانی", "مدیرعامل"])

    def test_manager_submitting_signs_his_own_step(self):
        line = self.new_sheet(by=self.mgr)["lines"][0]
        self.assertEqual(line["stage"], Stage.SUPPORT)

    def test_revision_goes_back_and_resubmits(self):
        sheet = self.new_sheet()
        line_id = sheet["lines"][0]["id"]
        self.assertEqual(self.decide(self.mgr, line_id, "revision").status_code, 400)  # needs a reason
        self.assertEqual(self.decide(self.mgr, line_id, "revision", note="تعداد کارتن").status_code, 200)
        self.as_(self.rep)
        inbox = self.client.get("/api/orders/inbox/").data
        self.assertEqual(inbox["review_count"], 1)
        # The badge asks for the number alone; it is the same number.
        self.assertEqual(self.client.get("/api/orders/inbox/?count=1").data, {"review_count": 1})
        self.assertEqual(self.client.post("/api/auth/pulse/", {"badges": True}, format="json").data["orders"], 1)
        r = self.client.patch(f"/api/orders/sheets/{sheet['id']}/",
                              {"lines": [{"id": line_id, "cartons": 40}], "submit": True}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        line = OrderLine.objects.get(pk=line_id)
        self.assertEqual((line.stage, line.rolls), (Stage.SALES, 2400))

    def test_reviewers_sign_but_do_not_edit(self):
        line_id = self.new_sheet()["lines"][0]["id"]
        self.decide(self.mgr, line_id, edits={"cartons": 45})
        line = OrderLine.objects.get(pk=line_id)
        self.assertEqual((line.cartons, line.rolls, line.stage), (50, 3000, Stage.SUPPORT))

    def test_outsiders_see_nothing(self):
        sheet = self.new_sheet()
        self.as_(self.other_rep)
        self.assertEqual(self.client.get(f"/api/orders/sheets/{sheet['id']}/").status_code, 404)
        self.assertEqual(self.client.get("/api/orders/sheets/").data, [])
        self.as_(self.support)
        self.assertEqual(len(self.client.get("/api/orders/sheets/").data), 1)

    def test_draft_is_private_and_deletable(self):
        sheet = self.new_sheet(submit=False)
        self.assertEqual(sheet["number"], "")
        self.as_(self.ceo)
        self.assertEqual(self.client.get(f"/api/orders/sheets/{sheet['id']}/").status_code, 404)
        self.as_(self.rep)
        self.assertEqual(self.client.delete(f"/api/orders/sheets/{sheet['id']}/").status_code, 204)
        self.assertFalse(OrderSheet.objects.filter(pk=sheet["id"]).exists())

    def test_cancel_after_approval_closes_open_work(self):
        line_id = self.new_sheet(by=self.mgr)["lines"][0]["id"]
        self.decide(self.support, line_id, allocation={"tehran": 0})
        self.decide(self.ceo, line_id)
        self.as_(self.mgr)
        self.assertEqual(self.client.post(f"/api/orders/lines/{line_id}/cancel/",
                                          {"note": "x"}, format="json").status_code, 403)
        self.as_(self.ceo)
        r = self.client.post(f"/api/orders/lines/{line_id}/cancel/", {"note": "مشتری انصراف داد"},
                             format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(ProductionJob.objects.get(line_id=line_id).status, "cancelled")

    def test_product_search_reads_size(self):
        self.as_(self.rep)
        hits = self.client.get("/api/orders/products/", {"q": "رول ۷۹"}).data
        self.assertEqual(hits[0]["width_mm"], 79)
        self.assertEqual(hits[0]["length_m"], 240)

    def test_prefill_comes_from_the_same_product_only(self):
        a = Product.objects.create(code="bk-1", name_fa="79 - 230 - بنکیت - ساده", dataset="real")
        Product.objects.create(code="wk-1", name_fa="79 - 230 - وینکور - ساده", dataset="real")
        self.new_sheet(rows=[{"product": a.id, "width_mm": 79, "length_m": 230, "grammage": 55, "per_carton": 24,
                              "cartons": 2, "customer": self.customer.id}])
        self.as_(self.rep)
        last = {h["label"]: h["last"] for h in self.client.get("/api/orders/products/", {"q": "79 230"}).data}
        self.assertEqual((last[a.name_fa]["grammage"], last[a.name_fa]["per_carton"]), (55, 24))
        self.assertIsNone(last["79 - 230 - وینکور - ساده"])

    def test_summary_and_inbox_load(self):
        self.new_sheet()
        self.as_(self.ceo)
        self.assertEqual(self.client.get("/api/orders/summary/").status_code, 200)
        self.as_(self.mgr)
        self.assertEqual(self.client.get("/api/orders/inbox/").data["review_count"], 1)

    def test_plan_page_is_factory_and_support_only(self):
        self.as_(self.rep)
        self.assertEqual(self.client.get("/api/orders/plan/jobs/").status_code, 403)
        self.as_(self.ceo)
        self.assertEqual(self.client.get("/api/orders/plan/jobs/").status_code, 403)
        for u in (self.factory, self.support):
            self.as_(u)
            self.assertEqual(self.client.get("/api/orders/plan/jobs/").status_code, 200)

    def test_support_announces_the_dispatch_date(self):
        line_id = self.new_sheet(by=self.mgr)["lines"][0]["id"]
        self.decide(self.support, line_id, allocation={"tehran": 3000})
        self.decide(self.ceo, line_id)
        d = Dispatch.objects.get(line_id=line_id)
        self.as_(self.rep)
        self.assertEqual(self.client.post(f"/api/orders/dispatches/{d.id}/plan/",
                                          {"date": "2026-12-14"}, format="json").status_code, 403)
        self.as_(self.mgr)
        self.client.post(f"/api/orders/dispatches/{d.id}/release/", {"ok": True}, format="json")
        self.as_(self.support)
        r = self.client.post(f"/api/orders/dispatches/{d.id}/plan/", {"date": "2026-12-14"}, format="json")
        self.assertEqual(r.data["planned_on"], "2026-12-14")
        self.as_(self.mgr)
        line = self.client.get("/api/orders/lines/").data[0]
        self.assertEqual(line["track_label"], "ارسال در 1405/09/23")

    def test_demo_sheet_numbers_apart_and_bothers_nobody(self):
        from apps.core.models import Notification

        before = Notification.objects.count()
        demo = self.new_sheet(demo=True)
        self.assertTrue(demo["number"].startswith("DEMO-SO-"))
        self.assertTrue(demo["is_demo"])
        self.assertEqual(Notification.objects.count(), before)
        # Not in the manager's کارتابل, nor in the default list or the figures.
        self.as_(self.mgr)
        self.assertEqual(self.client.get("/api/orders/inbox/").data["review_count"], 0)
        self.assertEqual(self.client.get("/api/orders/lines/").data, [])
        self.assertEqual(len(self.client.get("/api/orders/lines/?demo=1").data), 1)
        stages = {x["stage"]: x["count"] for x in self.client.get("/api/orders/summary/").data["stages"]}
        self.assertEqual(stages["sales"], 0)
        # The manager can still sign it from the demo list.
        line_id = demo["lines"][0]["id"]
        self.assertEqual(self.decide(self.mgr, line_id).status_code, 200)
        # A real sheet keeps the real series.
        real = self.new_sheet()
        self.assertRegex(real["number"], r"^SO-\d{4}-0001$")

    def test_admin_deletes_a_sent_test_sheet_and_numbering_closes_up(self):
        first = self.new_sheet()
        second = self.new_sheet()
        self.assertTrue(second["number"].endswith("-0002"))
        self.as_(self.rep)
        self.assertEqual(self.client.delete(f"/api/orders/sheets/{second['id']}/").status_code, 403)
        admin = User.objects.create_superuser("root", password="x")
        self.as_(admin)
        self.assertEqual(self.client.delete(f"/api/orders/sheets/{second['id']}/").status_code, 204)
        third = self.new_sheet()
        self.assertTrue(third["number"].endswith("-0002"), third["number"])
        self.assertTrue(first["number"].endswith("-0001"))

    def test_only_admin_deletes_a_sent_demo_sheet(self):
        demo = self.new_sheet(demo=True)
        self.as_(self.rep)
        self.assertEqual(self.client.delete(f"/api/orders/sheets/{demo['id']}/").status_code, 403)
        self.as_(User.objects.create_superuser("root", password="x"))
        self.assertEqual(self.client.delete(f"/api/orders/sheets/{demo['id']}/").status_code, 204)
        again = self.new_sheet(demo=True)
        self.assertTrue(again["number"].endswith("-0001"), again["number"])

    def test_each_step_lands_with_the_person_whose_turn_it_is(self):
        line_id = self.signed(tehran=1000)
        line = OrderLine.objects.get(pk=line_id)
        self.assertEqual((line.qty_tehran, line.qty_produce), (1000, 2000))
        # Tehran's part is ready at once: the manager is asked; the factory
        # is asked about the rest; پشتیبانی has nothing to do yet.
        self.assertEqual(self.todo(self.mgr), [["release"]])
        self.assertEqual(self.todo(self.factory), [["supply"]])
        self.assertEqual(self.todo(self.support), [])
        d = line.dispatches.get()
        self.as_(self.mgr)
        self.client.post(f"/api/orders/dispatches/{d.id}/release/", {"ok": False, "note": "تسویه نشده"}, format="json")
        self.assertEqual(self.todo(self.mgr), [])
        self.assertEqual(self.todo(self.support), [])
        self.as_(self.rep)  # the salesperson sees why
        self.assertEqual(self.client.get("/api/orders/lines/").data[0]["dispatches"][0]["hold_note"], "تسویه نشده")
        self.as_(self.mgr)
        self.client.post(f"/api/orders/dispatches/{d.id}/release/", {"ok": True}, format="json")
        self.assertEqual(self.todo(self.support), [["ship"]])
        self.assertEqual(self.todo(self.factory), [["supply"]])

    def plan(self, line_id, day):
        self.as_(self.factory)
        job = ProductionJob.objects.get(line=line_id, status__in=ProductionJob.OPEN)
        r = self.client.post(f"/api/orders/plan/jobs/{job.id}/runs/", {"machine": self.machine.id, "date": day}, format="json")
        self.assertIn(r.data.get("status"), ("scheduled", "running"), r.data)

    def test_a_demo_row_is_answered_and_recorded_on_the_order(self):
        """It is not on برنامه تولید, so it must not be sent there."""
        line_id = self.new_sheet(demo=True)["lines"][0]["id"]
        self.decide(self.mgr, line_id)
        self.decide(self.support, line_id, allocation={"tehran": 0})
        self.decide(self.ceo, line_id)
        self.assertEqual(self.supply(self.factory, line_id, 0).status_code, 400)
        r = self.supply(self.factory, line_id, 0, "2027-01-05")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["lines"][0]["todo"], ["make"])
        r = self.client.post(f"/api/orders/lines/{line_id}/produced/", {"qty": 3000}, format="json")
        self.assertEqual(r.status_code, 200, r.data)

    def test_sales_hears_the_day_once_it_is_on_the_plan(self):
        from apps.core.models import Notification

        line_id = self.signed()
        for day in ("2026-12-20", "2026-12-21"):
            self.plan(line_id, day)
        self.assertEqual(Notification.objects.filter(recipient=self.rep, message__contains="در برنامه تولید").count(), 1)

    def made(self, line_id, qty):
        """The factory records it where it is recorded: on برنامه تولید."""
        self.as_(self.factory)
        job = ProductionJob.objects.get(line=line_id, status__in=ProductionJob.OPEN)
        return self.client.post(f"/api/orders/plan/jobs/{job.id}/output/", {"qty": qty}, format="json")

    def test_rolls_are_recorded_on_the_plan_never_on_the_order(self):
        line_id = self.signed()
        self.assertEqual(self.row(line_id)["track_label"], "منتظر برنامه‌ریزی کارخانه")
        # «شروع» alone is no plan either; a نوبت is.
        job = ProductionJob.objects.get(line=line_id)
        self.as_(self.factory)
        self.client.post(f"/api/orders/plan/jobs/{job.id}/start/")
        self.assertEqual(self.todo(self.factory), [["supply"]])
        self.plan(line_id, "2026-12-20")
        self.assertEqual(self.todo(self.factory), [])  # what is left to do is on برنامه تولید
        r = self.client.post(f"/api/orders/lines/{line_id}/produced/", {"qty": 1000}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("برنامه تولید", str(r.data))
        for qty in (1000, 2000):
            r = self.made(line_id, qty)
            self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(self.todo(self.factory), [])
        self.assertEqual(self.todo(self.mgr), [["release"]])
        self.assertEqual(Dispatch.objects.filter(line_id=line_id, release="waiting").count(), 2)

    def test_factory_has_it_all_in_stock(self):
        line_id = self.signed()
        self.assertEqual(self.supply(self.factory, line_id, 3000).status_code, 200)
        line = OrderLine.objects.get(pk=line_id)
        self.assertEqual((line.qty_factory, line.qty_produce, line.progress()["to_produce"]), (3000, 0, 0))
        d = line.dispatches.get()
        self.as_(self.mgr)
        self.client.post(f"/api/orders/dispatches/{d.id}/release/", {"ok": True}, format="json")
        self.as_(self.factory)
        self.client.post(f"/api/orders/dispatches/{d.id}/ship/", format="json")
        self.as_(self.rep)
        self.client.post(f"/api/orders/dispatches/{d.id}/deliver/", format="json")
        line.refresh_from_db()
        self.assertEqual(line.stage, Stage.DONE)

    def test_label_form(self):
        Product.objects.create(code="l-1", name_fa="لیبل 57*40 - حرارتی - تک ردیف - 750 - ساده", dataset="real")
        Product.objects.create(code="r-1", name_fa="ریبون - 300*110 - وکس", dataset="real")
        self.as_(self.rep)
        hit = self.client.get("/api/orders/products/?form=label&q=57").data[0]
        self.assertEqual((hit["item"], hit["width_mm"], hit["height_mm"], hit["label_rows"], hit["labels_per_roll"],
                          hit["paper_type"]), ("label", 57, 40, 1, 750, "حرارتی"))
        rib = self.client.get("/api/orders/products/?form=label&q=ریبون").data[0]
        self.assertEqual((rib["item"], rib["width_mm"], rib["length_m"]), ("ribbon", 110, 300))
        self.assertFalse([h for h in self.client.get("/api/orders/products/").data if "لیبل" in h["label"]])
        r = self.client.post("/api/orders/sheets/", {"form": "label", "channel": "team", "submit": True, "lines": [
            {"item": "label", "width_mm": 57, "height_mm": 40, "label_rows": 1, "labels_per_roll": 750,
             "paper_type": "حرارتی", "per_carton": 60, "cartons": 4, "customer": self.customer.id},
            {"item": "roll", "product_label": "x", "rolls": 5, "customer": self.customer.id},
        ]}, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        a, b = r.data["lines"]
        self.assertEqual((a["rolls"], a["spec"]), (240, "لیبل 57×40 · 1 ردیفه · 750 تایی · حرارتی"))
        self.assertEqual((r.data["form"], b["item"]), ("label", "label"))  # a roll cannot sit on a label form

    def label_line(self, by=None, **extra):
        """A label row signed up to the CEO, with none in انبار تهران."""
        self.as_(by or self.rep)
        r = self.client.post("/api/orders/sheets/", {"form": "label", "channel": "team", "submit": True, "lines": [
            {"item": "label", "width_mm": 57, "height_mm": 40, "per_carton": 60, "cartons": 4,
             "customer": self.customer.id, **extra}]}, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        line_id = r.data["lines"][0]["id"]
        self.assertEqual(self.decide(self.mgr, line_id).status_code, 200)
        self.assertEqual(self.decide(self.support, line_id, allocation={"tehran": 40}).status_code, 200)
        self.assertEqual(self.decide(self.ceo, line_id).status_code, 200)
        return line_id

    def test_labels_and_ribbons_are_bought_by_support_not_made(self):
        from apps.core.models import Notification

        for item in ("label", "ribbon"):
            line_id = self.label_line(item=item)
            self.assertFalse(Notification.objects.filter(recipient=self.factory).exists())
            self.assertEqual(self.todo(self.factory), [])
            self.assertEqual(self.client.get("/api/orders/plan/jobs/").data, [])  # not on برنامه تولید
            self.assertEqual(self.supply(self.factory, line_id, 0, "2026-12-20").status_code, 403)
            job = ProductionJob.objects.get(line=line_id)
            self.assertEqual((job.qty, job.number[:3]), (200, "PO-"))
            self.client.force_authenticate(self.factory)
            self.assertEqual(self.client.post(f"/api/orders/plan/jobs/{job.id}/start/").status_code, 404)

            self.assertEqual(self.todo(self.support), [["supply"]])
            r = self.supply(self.support, line_id, 0, "2026-12-20")
            self.assertEqual(r.status_code, 200, r.data)
            self.assertEqual(r.data["lines"][0]["track_label"], "40 رول آماده؛ منتظر تأیید مدیر فروش · 200 رول دیگر مانده")
            r = self.client.post(f"/api/orders/lines/{line_id}/produced/", {"qty": 200}, format="json")
            self.assertEqual(r.status_code, 200, r.data)
            line = r.data["lines"][0]
            self.assertIn("رسید", [e["action_label"] for e in line["events"]])
            self.assertNotIn("کارخانه", [e["as_role"] for e in line["events"]])
            # All of it leaves from انبار تهران, by پشتیبانی.
            self.assertEqual([(d["source"], d["qty"]) for d in line["dispatches"]], [("tehran", 200), ("tehran", 40)])
            for d in line["dispatches"]:
                self.as_(self.mgr)
                self.client.post(f"/api/orders/dispatches/{d['id']}/release/", {"ok": True}, format="json")
                self.as_(self.support)
                for act in ("ship", "deliver"):
                    r = self.client.post(f"/api/orders/dispatches/{d['id']}/{act}/", {}, format="json")
                    self.assertEqual(r.status_code, 200, r.data)
            self.assertEqual(OrderLine.objects.get(pk=line_id).stage, Stage.DONE)

    def test_labels_already_in_hand_go_out_from_tehran(self):
        line_id = self.label_line()
        self.assertEqual(self.supply(self.support, line_id, 200).status_code, 200)
        line = OrderLine.objects.get(pk=line_id)
        self.assertEqual((line.qty_tehran, line.qty_factory, line.qty_produce), (240, 0, 0))

    def test_support_manager_files_an_order(self):
        self.as_(self.support)
        self.assertTrue(self.client.get("/api/orders/me/").data["can_create"])
        sheet = self.new_sheet(by=self.support)
        self.assertEqual(sheet["sales_manager"]["id"], self.mgr.id)
        self.assertEqual(sheet["lines"][0]["stage"], Stage.SALES)

    def test_support_section(self):
        from apps.accounts.modules import has

        boss = User.objects.create_user(username="sup2", password="pw12345!", role="manager", department="support")
        clerk = User.objects.create_user(username="sup3", password="pw12345!", role="operator", department="support")
        self.assertEqual(roles.support_users(), [self.support, boss])
        for u in (boss, clerk):
            self.assertFalse(roles.is_factory(u))
            self.assertTrue(has(u, "orders") and has(u, "production_plan") and has(u, "production"))
            self.assertFalse(has(u, "production_entry"))
        line_id = self.new_sheet()["lines"][0]["id"]
        self.decide(self.mgr, line_id)
        self.assertEqual(self.decide(clerk, line_id, allocation={"tehran": 0}).status_code, 403)
        self.as_(clerk)
        self.assertEqual(len(self.client.get("/api/orders/lines/").data), 1)  # reads every order
        self.assertFalse(self.client.get("/api/orders/me/").data["can_create"])
        self.assertEqual(self.decide(boss, line_id, allocation={"tehran": 0}).status_code, 200)

    def test_seller_may_enter_for_another_channel(self):
        b2b = User.objects.create_user(username="b2bmgr", password="pw12345!", role="manager", department="sales_b2b")
        self.as_(self.rep)
        self.assertEqual([c["value"] for c in self.client.get("/api/orders/me/").data["channels"]],
                         ["team", "b2b", "organizational"])
        row = {"product": self.product.id, "rolls": 10, "customer": self.customer.id}
        r = self.client.post("/api/orders/sheets/", {"channel": "b2b", "submit": True, "lines": [row]}, format="json")
        self.assertEqual((r.data["channel"], r.data["sales_manager"]["id"]), ("b2b", b2b.id))

    def test_signature_is_the_system_admins_to_set(self):
        sheet = self.new_sheet()
        line_id = sheet["lines"][0]["id"]
        self.decide(self.mgr, line_id)
        url, img = f"/api/auth/signature/{self.mgr.id}/", "data:image/png;base64,AAAA"
        for who in (self.mgr, self.ceo):
            self.as_(who)
            self.assertEqual(self.client.put(url, {"image": img}, format="json").status_code, 403)
            self.client.patch("/api/auth/me/", {"signature_image": img}, format="json")
            self.assertNotIn("signature_image", self.client.get("/api/auth/me/").data)
        admin = User.objects.create_superuser(username="root", password="pw12345!")
        self.as_(admin)
        printed = lambda: self.client.get(f"/api/orders/sheets/{sheet['id']}/").data["signatures"]
        self.assertEqual(printed(), {})
        self.client.put(url, {"image": img}, format="json")
        self.assertEqual(printed(), {str(self.mgr.id): img})
        self.client.put(url, {"active": False}, format="json")
        self.assertEqual(printed(), {})

    def test_the_product_name_shows_whole(self):
        def line(**kw):
            row = {"width_mm": 79, "length_m": 240, "print_type": "چاپی", "rolls": 10, "customer": self.customer.id}
            return self.new_sheet(rows=[row | kw])["lines"][0]

        l = line(product_label="79 - 240 - 03 - وينکور - چاپي")
        self.assertEqual((l["title"], l["spec"]), ("79 - 240 - 03 - وينکور - چاپي",) * 2)
        # The name says another size than the row: the name stays as it is, the size is said beside it.
        l = line(product_label="79 - 230 - بنکیت")
        self.assertEqual((l["title"], l["other_size"]), ("79 - 230 - بنکیت", "79×240"))
        self.assertEqual(line(product_label="")["title"], "رول 79×240")

    def test_report_counts_returns_and_exports_everything(self):
        from io import BytesIO

        from openpyxl import load_workbook

        back = self.new_sheet()["lines"][0]["id"]
        self.decide(self.mgr, back, "revision", note="=تعداد غلط است")
        self.new_sheet(by=self.mgr)
        self.as_(self.ceo)
        r = self.client.get("/api/orders/report/").data
        rep = next(x for x in r["reps"] if x["rep"] == "parsa")
        self.assertEqual((r["rows"], rep["rows"], rep["back"], rep["returns"], rep["open"]), (2, 1, 1, 1, 1))
        self.assertEqual([e["note"] for e in r["back"]], ["=تعداد غلط است"])
        self.assertEqual(self.client.get("/api/orders/report/?stage=back").data["rows"], 1)
        self.assertEqual(self.client.get("/api/orders/report/?to=2020-01-01").data["rows"], 0)
        self.assertEqual(self.client.get("/api/orders/report/?from=bad").status_code, 400)
        wb = load_workbook(BytesIO(self.client.get("/api/orders/report/excel/").content))
        self.assertEqual(wb.sheetnames, ["کارشناسان", "وضعیت", "کانال", "ردیف‌ها", "برگشتی و ردشده", "اتفاقات"])
        self.assertEqual(wb["برگشتی و ردشده"].cell(row=5, column=10).value, "'=تعداد غلط است")
        self.assertEqual(wb["ردیف‌ها"].max_row, 6)
        # A کارشناس gets a report of their own orders only.
        self.as_(self.rep)
        self.assertEqual(self.client.get("/api/orders/report/").data["rows"], 1)

    # -- فروش نمابر مهر --------------------------------------------------------
    def private_sheet(self, by, label=False):
        self.as_(by)
        row = {"item": "label", "width_mm": 57, "height_mm": 40} if label else {"product": self.product.id, "width_mm": 79, "length_m": 240}
        r = self.client.post("/api/orders/sheets/", {"channel": "mehr", "form": "label" if label else "roll", "submit": True, "lines": [
            {**row, "per_carton": 60, "cartons": 50, "customer": self.customer.id}]}, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        return r.data

    def test_private_channel_is_open_to_two_people_only(self):
        from apps.core.models import Notification

        admin = User.objects.create_superuser(username="root", password="pw12345!")
        reader = User.objects.create_user(username="viewer", password="pw12345!", role="viewer")
        # The CEO's access level without being مدیرعامل.
        deputy = User.objects.create_user(username="deputy", password="pw12345!", role="executive")
        others = [self.mgr, self.rep, self.other_rep, self.factory, reader, deputy]
        for u in others:
            self.as_(u)
            me = self.client.get("/api/orders/me/")
            if me.status_code == 200:
                self.assertNotIn("mehr", [c["value"] for c in me.data["channels"]])
            self.assertIn(self.client.post("/api/orders/sheets/", {"channel": "mehr", "lines": []}, format="json")
                          .status_code, (400, 403))

        sheet = self.private_sheet(self.support, label=True)
        sid, lid = sheet["id"], sheet["lines"][0]["id"]
        self.assertTrue(sheet["number"].startswith("NM-"))
        self.assertEqual((sheet["sales_manager"], sheet["lines"][0]["stage"]), (None, Stage.SUPPORT))
        self.decide(self.support, lid, allocation={"tehran": 1000})
        self.decide(self.ceo, lid)
        job = ProductionJob.objects.get(line=lid)
        load = Dispatch.objects.get(line=lid)

        for u in others:
            self.as_(u)
            for url in ("sheets/", "lines/", "plan/jobs/", "dispatches/"):
                r = self.client.get(f"/api/orders/{url}")
                self.assertFalse(r.status_code == 200 and r.data, (str(u), url))
            for url, key in (("inbox/", "total"), ("report/", "rows"), ("summary/", "ready_rolls")):
                r = self.client.get(f"/api/orders/{url}")
                self.assertFalse(r.status_code == 200 and r.data[key], (str(u), url))
            self.assertIn(self.client.get(f"/api/orders/sheets/{sid}/").status_code, (403, 404))
            for url, body in ((f"sheets/{sid}/submit/", {}), (f"lines/{lid}/cancel/", {"note": "x"}),
                              (f"lines/{lid}/supply/", {"stock": 1}), (f"lines/{lid}/produced/", {"qty": 1}),
                              (f"plan/jobs/{job.id}/start/", {}), ("plan/jobs/", {"process": "print", "line": lid, "qty": 1}), (f"lines/{lid}/shortage/", {"action": "waive", "qty": 1}), (f"dispatches/{load.id}/ship/", {}),
                              ("decide/", {"items": [{"line": lid, "action": "approve"}]}),
                              ("decide/", {"releases": [{"dispatch": load.id}]})):
                r = self.client.post(f"/api/orders/{url}", body, format="json")
                self.assertIn(r.status_code, (403, 404), (str(u), url))
            self.assertFalse(Notification.objects.filter(recipient=u, target_label="orders.OrderSheet").exists())

        # The two see it, everywhere; so does مدیر سامانه, who is never notified.
        self.assertFalse(Notification.objects.filter(recipient=admin).exists())
        for u in (self.support, self.ceo, admin):
            self.as_(u)
            self.assertEqual(self.client.get("/api/orders/report/?channel=mehr").data["rows"], 1)
            self.assertEqual(self.client.get(f"/api/orders/sheets/{sid}/").status_code, 200)
        # Nobody else's numbering moves.
        self.assertTrue(self.new_sheet()["number"].endswith("-0001"))

    def test_private_channel_needs_no_sales_manager(self):
        from apps.core.models import Notification

        User.objects.create_user(username="deputy", password="pw12345!", role="executive")
        self.as_(self.ceo)
        me = self.client.get("/api/orders/me/").data
        self.assertEqual(([c["value"] for c in me["channels"]], me["channel"]), (["mehr"], "mehr"))
        lid = self.private_sheet(self.ceo)["lines"][0]["id"]
        # The CEO filed it, so پشتیبانی's answer is the last signature.
        self.assertEqual(self.decide(self.support, lid, allocation={"tehran": 1000}).status_code, 200)
        line = OrderLine.objects.get(pk=lid)
        self.assertEqual(line.stage, Stage.EXECUTION)
        self.assertEqual([e.as_role for e in line.events.filter(action="approved")], ["مدیر پشتیبانی", "مدیرعامل"])
        # What Tehran lacks the factory makes, and so sees this one sheet;
        # nobody is asked to release a load.
        self.assertEqual(self.supply(self.support, lid, 0, "2026-12-25").status_code, 403)
        self.plan(lid, "2026-12-25")
        self.assertEqual(self.made(lid, 2000).status_code, 200)
        job = ProductionJob.objects.get(line=lid)
        self.assertEqual(self.client.post(f"/api/orders/plan/jobs/{job.id}/finish/", {}, format="json").status_code, 200)
        loads = list(Dispatch.objects.filter(line=lid))
        self.assertEqual({(d.source, d.release) for d in loads}, {("tehran", "ok"), ("factory", "ok")})
        for d in loads:
            self.as_(self.support if d.source == "tehran" else self.factory)
            for act in ("ship", "deliver"):
                r = self.client.post(f"/api/orders/dispatches/{d.id}/{act}/", {}, format="json")
                self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(OrderLine.objects.get(pk=lid).stage, Stage.DONE)
        self.assertEqual(set(Notification.objects.filter(target_label="orders.OrderSheet")
                             .values_list("recipient__username", flat=True)), {"ceo", "kouh", "seifi"})

    def test_system_admin_can_do_everything_but_is_never_named(self):
        from apps.core.models import Notification

        # The account also has the CEO access level, as the real one does.
        admin = User.objects.create_superuser(username="root", password="pw12345!", role="executive",
                                              display_name_fa="ادمین سیستم")
        line_id = self.new_sheet()["lines"][0]["id"]
        for who, extra in ((self.mgr, {}), (self.support, {"allocation": {"tehran": 3000}}), (self.ceo, {})):
            self.as_(admin)
            sheet = self.client.get(f"/api/orders/sheets/{OrderLine.objects.get(pk=line_id).sheet_id}/").data
            self.assertEqual(sheet["lines"][0]["waiting_for"], [str(who)])
            self.assertEqual(self.decide(admin, line_id, **extra).status_code, 200)
        load = Dispatch.objects.get(line=line_id)
        self.assertEqual(self.client.post(f"/api/orders/dispatches/{load.id}/release/", {"ok": True}, format="json").status_code, 200)
        sheet = self.client.get(f"/api/orders/sheets/{OrderLine.objects.get(pk=line_id).sheet_id}/").data
        signed = [e for e in sheet["lines"][0]["events"] if e["action"] in ("approved", "released")]
        self.assertEqual([e["as_role"] for e in signed], ["مدیر فروش", "مدیر پشتیبانی", "مدیرعامل", "مدیر فروش"])
        self.assertEqual({(e["actor"], e["actor_id"]) for e in signed}, {("", None)})
        self.assertNotIn("ادمین", str(self.client.get("/api/orders/report/").data["events"]))
        self.assertFalse(Notification.objects.filter(recipient=admin).exists())

    def test_everyone_sees_by_when_the_factory_says_it_is_ready(self):
        line_id = self.signed()
        sid = OrderLine.objects.get(pk=line_id).sheet_id

        def seen(who):
            self.as_(who)
            return self.client.get(f"/api/orders/sheets/{sid}/").data["lines"][0]["ready_by"]

        everyone = (self.rep, self.mgr, self.support, self.ceo, self.factory)
        self.assertEqual([seen(u) for u in everyone], [None] * 5)
        self.assertEqual(self.supply(self.factory, line_id, 1000).status_code, 200)
        self.assertEqual(self.row(line_id)["track_label"], "1000 رول آماده؛ منتظر تأیید مدیر فروش · 2000 رول دیگر بدون برنامه")
        self.plan(line_id, "2026-12-25")
        self.assertEqual([seen(u) for u in everyone], ["2026-12-25"] * 5)
        # It stays in sight while some is being made; nothing left, nothing to wait for.
        self.made(line_id, 500)
        self.assertEqual(seen(self.rep), "2026-12-25")
        ProductionJob.objects.filter(line=line_id).update(status="done")
        self.assertIsNone(seen(self.rep))

    # -- part by part ---------------------------------------------------------
    def row(self, line_id, who=None):
        self.as_(who or self.rep)
        return next(l for l in self.client.get("/api/orders/lines/").data if l["id"] == line_id)

    def test_a_job_in_two_parts_says_how_many_by_when(self):
        today, day = timezone.localdate(), timedelta(days=1)
        iso = lambda n: (today + day * n).isoformat()  # noqa: E731
        line_id = self.signed()
        self.supply(self.factory, line_id, 200)
        # A day promised before the plan was the only place for it.
        ProductionJob.objects.filter(line=line_id).update(status="scheduled", planned_date=today + day * 4)
        self.assertEqual(self.todo(self.factory), [["supply"]])
        job = ProductionJob.objects.get(line=line_id)
        self.assertEqual([(p["qty"], p["date"], p["planned"]) for p in self.row(line_id)["parts"]], [(2800, iso(4), False)])
        # 2000 on the first day; nobody said the other 800 come with them.
        first = ProductionRun.objects.create(job=job, date=today + day, machine=self.machine, target_qty=2000)
        row = self.row(line_id)
        self.assertEqual([(p["qty"], p["date"], p["planned"]) for p in row["parts"]],
                         [(2000, iso(1), True), (800, iso(4), False)])
        second = ProductionRun.objects.create(job=job, date=today + day * 5, machine=self.machine, shift="night", target_qty=800)
        row = self.row(line_id)
        self.assertEqual([(p["qty"], p["date"], p["night"]) for p in row["parts"]],
                         [(2000, iso(1), False), (800, iso(5), True)])
        self.assertIn("2800 رول دیگر مانده", row["track_label"])  # beside the 200 in stock
        # The first part is made: it is ready, and 800 are still said to be missing.
        planning.add_output(job, self.factory, 2000, run=first)
        row = self.row(line_id)
        self.assertEqual([(p["qty"], p["date"]) for p in row["parts"]], [(800, iso(5))])
        self.assertIn("800 رول دیگر مانده", row["track_label"])
        self.assertIn("800 رول دیگر مانده", [e["note"] for e in row["events"] if e["action"] == "ready"][-1])
        planning.add_output(job, self.factory, 800, run=second)
        row = self.row(line_id)
        self.assertEqual((row["parts"], row["track_label"]), ([], "آماده؛ منتظر تأیید مدیر فروش"))

    def test_the_day_itself_is_not_late(self):
        today, day = timezone.localdate(), timedelta(days=1)
        for when, shift, late in ((today, "day", False), (today - day, "day", True),
                                  (today - day, "night", False), (today - day * 2, "night", True)):
            line_id = self.signed()
            job = ProductionJob.objects.get(line=line_id)
            ProductionRun.objects.create(job=job, date=when, machine=self.machine, shift=shift, target_qty=3000)
            ProductionJob.objects.filter(pk=job.pk).update(status="scheduled")
            self.assertEqual([p["late"] for p in self.row(line_id)["parts"]], [late], (when, shift))

    def test_support_orders_then_receives(self):
        """«سفارش گذاشتم» is not «تأمین شد»."""
        line_id = self.label_line()
        # No day needed: the supplier may not have given one yet.
        self.assertEqual(self.supply(self.support, line_id, 0).status_code, 200)
        row = self.row(line_id)
        self.assertEqual((row["parts"][0]["qty"], row["parts"][0]["date"]), (200, None))
        self.assertIn("سفارش داده شد", [e["note"] for e in row["events"] if e["action"] == "supplied"][0])
        self.assertEqual(self.todo(self.support), [["make"]])
        self.assertEqual(self.supply(self.support, line_id, 0, "2027-01-05").status_code, 200)
        self.assertEqual(self.row(line_id)["parts"][0]["date"], "2027-01-05")
        self.as_(self.support)
        r = self.client.post(f"/api/orders/lines/{line_id}/produced/", {"qty": 200}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(self.row(line_id)["track_label"], "تأمین شد، آماده؛ منتظر تأیید مدیر فروش")
