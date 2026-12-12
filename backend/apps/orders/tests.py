"""
سفارش و تولید: the signature chain read from the chart, the support
manager's split, and the road from the CEO's signature to the customer.
"""
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.crm.models import Customer, Product
from apps.hr.models import OrgUnit, Position
from apps.orders import roles
from apps.orders.models import Dispatch, LineEvent, OrderLine, OrderSheet, ProductionJob, Stage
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

        # Support must account for every roll.
        r = self.decide(self.support, line_id,
                        allocation={"factory": 1000, "tehran": 0, "produce": 1000})
        self.assertEqual(r.status_code, 400)
        r = self.decide(self.support, line_id,
                        allocation={"factory": 1200, "tehran": 0, "produce": 1800})
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(OrderLine.objects.get(pk=line_id).stage, Stage.CEO)

        self.assertEqual(self.decide(self.ceo, line_id).status_code, 200)
        line = OrderLine.objects.get(pk=line_id)
        self.assertEqual(line.stage, Stage.EXECUTION)
        job = line.jobs.get()
        self.assertEqual(job.qty, 1800)
        stock = line.dispatches.get()
        self.assertEqual((stock.qty, stock.source), (1200, "factory"))

        # The factory plans, makes and closes the job.
        self.as_(self.rep)
        self.assertEqual(self.client.post(f"/api/orders/jobs/{job.id}/start/").status_code, 403)
        self.as_(self.factory)
        r = self.client.post(f"/api/orders/jobs/{job.id}/schedule/",
                             {"machine": self.machine.id, "planned_date": "2026-12-12"}, format="json")
        self.assertEqual(r.data["status"], "scheduled")
        self.client.post(f"/api/orders/jobs/{job.id}/output/", {"qty": 1000}, format="json")
        self.client.post(f"/api/orders/jobs/{job.id}/output/", {"qty": 800}, format="json")
        r = self.client.post(f"/api/orders/jobs/{job.id}/finish/", format="json")
        self.assertEqual(r.data["status"], "done")
        made = line.dispatches.get(from_production=True)
        self.assertEqual(made.qty, 1800)

        # Support ships — the stock part in two loads — and it is delivered.
        self.as_(self.support)
        r = self.client.post(f"/api/orders/dispatches/{stock.id}/ship/",
                             {"qty": 700, "carrier": "بارنامه ۱۲"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        rest = line.dispatches.get(status=Dispatch.Status.READY, from_production=False)
        self.assertEqual(rest.qty, 500)
        for d in (stock, rest, made):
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
        r = self.client.patch(f"/api/orders/sheets/{sheet['id']}/",
                              {"lines": [{"id": line_id, "cartons": 40}], "submit": True}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        line = OrderLine.objects.get(pk=line_id)
        self.assertEqual((line.stage, line.rolls), (Stage.SALES, 2400))

    def test_reviewer_edit_is_logged(self):
        line_id = self.new_sheet()["lines"][0]["id"]
        self.decide(self.mgr, line_id, edits={"cartons": 45})
        line = OrderLine.objects.get(pk=line_id)
        self.assertEqual(line.rolls, 2700)
        ev = line.events.get(action=LineEvent.Action.EDITED)
        self.assertEqual(ev.changes["rolls"], [3000, 2700])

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
        self.decide(self.support, line_id, allocation={"factory": 0, "tehran": 0, "produce": 3000})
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

    def test_summary_and_inbox_load(self):
        self.new_sheet()
        self.as_(self.ceo)
        self.assertEqual(self.client.get("/api/orders/summary/").status_code, 200)
        self.as_(self.mgr)
        self.assertEqual(self.client.get("/api/orders/inbox/").data["review_count"], 1)

    def test_plan_page_is_factory_and_support_only(self):
        self.as_(self.rep)
        self.assertEqual(self.client.get("/api/orders/jobs/").status_code, 403)
        self.as_(self.ceo)
        self.assertEqual(self.client.get("/api/orders/jobs/").status_code, 403)
        for u in (self.factory, self.support):
            self.as_(u)
            self.assertEqual(self.client.get("/api/orders/jobs/").status_code, 200)

    def test_support_announces_the_dispatch_date(self):
        line_id = self.new_sheet(by=self.mgr)["lines"][0]["id"]
        self.decide(self.support, line_id, allocation={"factory": 3000, "tehran": 0, "produce": 0})
        self.decide(self.ceo, line_id)
        d = Dispatch.objects.get(line_id=line_id)
        self.as_(self.rep)
        self.assertEqual(self.client.post(f"/api/orders/dispatches/{d.id}/plan/",
                                          {"date": "2026-12-14"}, format="json").status_code, 403)
        self.as_(self.support)
        r = self.client.post(f"/api/orders/dispatches/{d.id}/plan/", {"date": "2026-12-14"}, format="json")
        self.assertEqual(r.data["planned_on"], "2026-12-14")
        self.as_(self.mgr)
        line = self.client.get("/api/orders/lines/").data[0]
        self.assertEqual(line["track_label"], "زمان ارسال اعلام شد")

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
