"""The production plan's API: who may do what, and what each screen reads."""
import uuid
from datetime import timedelta

from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.accounts import modules
from apps.accounts.models import ModuleAccess
from apps.core.models import DimPeriod
from apps.orders import planning, tests_plan, workflow
from apps.orders.models import OrderLine, PlanOption, ProductionJob, Stage, next_number
from apps.orders.tests_plan import MON, SAT, SUN
from apps.production.models import DimMachine, FactProduction

URL = "/api/orders/plan/"


class PlanApiTests(tests_plan.PlanTestCase):
    def setUp(self):
        super().setUp()
        self.clerk = type(self.rep).objects.create_user(
            username="clerk", password="x", role="operator", department="production")

    def call(self, who, method, path, code=200, **body):
        self.as_(who)
        r = getattr(self.client, method)(URL + path, body or None, format="json" if method != "get" else None)
        self.assertEqual(r.status_code, code, getattr(r, "data", r))
        return r.data

    def switch(self, user, **keys):
        # The switches are cached by user id, and ids come back in the next test.
        self.addCleanup(modules.forget, user.pk)
        for k, v in keys.items():
            ModuleAccess.objects.update_or_create(user=user, module=k, defaults={"allowed": v})
        modules.forget(user.pk)
        return type(user).objects.get(pk=user.pk)

    # -- who -----------------------------------------------------------------
    def test_default_rights(self):
        for user, expected in ((self.factory, (True, True, True, False)), (self.clerk, (True, True, False, False)),
                               (self.support, (False, False, False, True))):
            r = self.call(user, "get", "options/")["rights"]
            self.assertEqual((r["edit"], r["record"], r["manage"], r["shortage"]), expected, user)
        for user in (self.rep, self.ceo):
            self.call(user, "get", "options/", 403)

    def test_each_switch_opens_its_own_work_only(self):
        job = self.job(100)
        run = self.run_(job, SAT)
        new = dict(machine=self.m1.id, date="2026-12-13", shift="day")
        operator = self.switch(self.clerk, plan_edit=False, plan_record=False)
        self.call(operator, "post", f"jobs/{job.id}/runs/", 403, **new)
        self.call(operator, "post", f"runs/{run.id}/output/", 403, qty=5)
        self.assertEqual(len(self.call(operator, "get", "runs/")["runs"]), 1)

        supervisor = self.switch(self.clerk, plan_record=True)
        self.call(supervisor, "post", f"jobs/{job.id}/runs/", 403, **new)
        out = self.call(supervisor, "post", f"runs/{run.id}/output/", qty=100)["outputs"][0]
        self.call(supervisor, "post", f"jobs/{job.id}/finish/", 403)
        self.call(supervisor, "post", f"outputs/{out['id']}/void/", 403, note="x")

        planner = self.switch(self.clerk, plan_record=False, plan_edit=True)
        self.call(planner, "post", f"jobs/{job.id}/runs/", **new)
        self.call(planner, "post", f"runs/{run.id}/output/", 403, qty=5)
        self.call(planner, "patch", "settings/", 403, over_policy="warn")

        boss = self.switch(self.clerk, plan_manage=True)
        self.assertEqual(self.call(boss, "post", f"jobs/{job.id}/finish/")["status"], "done")

    def test_closed_page_closes_the_api(self):
        user = self.switch(self.clerk, production_plan=False)
        self.as_(user)
        self.assertEqual(self.client.get(URL + "queue/").status_code, 403)

    # -- the round trip --------------------------------------------------------
    def test_queue_to_green(self):
        job = self.job(5000, factory=1000)
        q = self.call(self.factory, "get", "queue/")["new"][0]
        self.assertEqual((q["order_qty"], q["from_factory"], q["qty"], q["order_number"]),
                         (5000, 1000, 4000, self.line.sheet.number))
        d = self.call(self.factory, "post", f"jobs/{job.id}/runs/", machine=self.m1.id, date="2026-12-12",
                      shift="night", target_qty=2500)
        run = d["runs"][0]
        self.assertEqual((d["status"], run["shift"], run["start"], run["target_qty"]), ("scheduled", "night", 4000, 2500))
        self.assertEqual(self.call(self.factory, "get", "queue/")["new"], [])
        key = str(uuid.uuid4())
        for _ in range(2):
            d = self.call(self.factory, "post", f"runs/{run['id']}/output/", qty=2500, client_key=key)
        self.assertEqual((d["produced"], d["remaining"], d["status"]), (2500, 1500, "running"))
        # Begun, something left and no run ahead: back on the planner's list.
        self.assertEqual([x["id"] for x in self.call(self.factory, "get", "queue/")["rest"]], [job.id])
        r = self.call(self.factory, "post", f"jobs/{job.id}/finish/", 409)
        self.assertEqual(r["code"], "confirm")
        self.call(self.factory, "post", f"jobs/{job.id}/finish/", 400, confirm=True)
        d = self.call(self.factory, "post", f"jobs/{job.id}/finish/", confirm=True, note="کاغذ نبود")
        self.assertEqual(d["status"], "done")
        self.assertEqual([h["label"] for h in d["history"]][:2], ["پایان تولید", "ثبت تولید"])
        self.assertEqual(self.call(self.factory, "get", "queue/")["short"][0]["shortage"], 1500)

        self.as_(self.factory)
        url = f"/api/orders/lines/{self.line.id}/shortage/"
        self.assertEqual(self.client.post(url, {"action": "produce"}, format="json").status_code, 403)
        self.as_(self.support)
        r = self.client.post(url, {"action": "produce"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(self.call(self.factory, "get", "queue/")["new"][0]["qty"], 1500)

    def test_grid_filters(self):
        job = self.job()
        self.run_(job, SAT), self.run_(job, SUN, self.m2, "night")
        other = planning.create_without_order(self.factory, "57-12", 300, "انبار", plan_no="10832")
        self.run_(other, SAT)

        def ids(**p):
            self.as_(self.factory)
            return [(r["job"], r["date"]) for r in self.client.get(URL + "runs/", p).data["runs"]]

        a, b, c = (job.id, "2026-12-12"), (job.id, "2026-12-13"), (other.id, "2026-12-12")
        self.assertEqual(ids(), [a, c, b])
        self.assertEqual(ids(**{"from": "2026-12-13"}), [b])
        self.assertEqual(ids(to="2026-12-12"), [a, c])
        self.assertEqual(ids(machines=str(self.m2.id)), [b])
        self.assertEqual(ids(shift="night"), [b])
        self.assertEqual(ids(status="running"), [])
        self.assertEqual(ids(q="10832"), [c])
        self.assertEqual(ids(q=self.line.sheet.number), [a, b])
        self.assertEqual(ids(process="print"), [])

    def test_more_jobs_are_not_more_queries(self):
        def count(url):
            with CaptureQueriesContext(connection) as q:
                self.client.get(URL + url)
            return len(q)

        def add(n):
            for _ in range(n):
                job = self.job(100)
                for d in (SAT, SUN, MON):
                    self.make(self.run_(job, d), 10)

        add(1)
        cache.clear()  # an entry from an earlier test may run out half-way
        self.as_(self.factory)
        urls = ("runs/", "queue/", "jobs/", "dashboard/?from=2026-12-11&to=2026-12-14")
        for u in urls:
            count(u)  # settings and the chart are cached on the first call
        before = [count(u) for u in urls]
        add(4)
        self.as_(self.factory)
        self.assertEqual([count(u) for u in urls], before)

    def test_edit_fields(self):
        job = self.job()
        paper = PlanOption.objects.create(kind="paper", name="جیانگ")
        d = self.call(self.factory, "patch", f"jobs/{job.id}/", plan_no="10832", paper=paper.id, note="فوری")
        self.assertEqual((d["plan_no"], d["paper_name"]), ("10832", "جیانگ"))
        self.assertIn("شماره کارخانه", d["history"][0]["text"])
        self.call(self.factory, "patch", f"jobs/{job.id}/", 400, qty=10)
        self.call(self.factory, "patch", f"jobs/{job.id}/", 400, print_design="x")
        self.call(self.factory, "patch", f"jobs/{job.id}/", 404, carton=paper.id)
        first = self.line
        twin = self.job()
        d = self.call(self.factory, "patch", f"jobs/{twin.id}/", plan_no="10832")
        self.assertEqual(len(d["same_plan_no"]), 1)
        self.assertNotEqual(first.pk, self.line.pk)
        run = self.run_(job, SAT)
        seen = run.updated_at.isoformat()
        self.call(self.factory, "patch", f"runs/{run.id}/", note="الف", seen_at=seen)
        r = self.call(self.factory, "patch", f"runs/{run.id}/", 409, note="ب", seen_at=seen)
        self.assertEqual(r["code"], "stale")
        self.call(self.factory, "delete", f"runs/{run.id}/", 204)
        self.assertEqual(self.status(job), "queued")

    def test_lists_and_settings(self):
        d = self.call(self.factory, "post", "options/", kind="paper", name="نویا")
        o = d["options"][0]
        self.call(self.factory, "post", "options/", 400, kind="paper", name="نویا")
        job = self.job()
        self.call(self.factory, "patch", f"jobs/{job.id}/", paper=o["id"])
        self.call(self.factory, "delete", f"options/{o['id']}/", 400)
        self.call(self.factory, "patch", f"options/{o['id']}/", is_active=False)
        self.call(self.factory, "patch", f"jobs/{job.id}/", note="کاغذ قبلی می‌ماند")
        other = self.job()
        self.call(self.factory, "patch", f"jobs/{other.id}/", 400, paper=o["id"])
        self.call(self.factory, "patch", "settings/", 400, over_tolerance_pct=101)
        self.assertEqual(self.call(self.factory, "patch", "settings/", over_policy="block")["over_policy"], "block")

    def test_bad_requests_are_400(self):
        job = self.job()
        self.call(self.factory, "post", f"jobs/{job.id}/runs/", 400, machine=self.m1.id, date="فردا")
        self.call(self.factory, "post", f"jobs/{job.id}/output/", 400, qty="زیاد")
        self.call(self.factory, "post", f"jobs/{job.id}/output/", 400, qty=5, client_key="x")
        self.call(self.factory, "post", f"jobs/{job.id}/explode/", 400)
        self.as_(self.factory)
        self.assertEqual(self.client.get(URL + "runs/", {"process": "x"}).status_code, 400)

    # -- print ---------------------------------------------------------------
    def test_print_job_of_an_order(self):
        job = self.job(1000)
        OrderLine.objects.filter(pk=self.line.pk).update(print_type="چاپی", print_text="بانک رفاه")
        self.as_(self.factory)
        q = self.client.get(URL + "queue/", {"process": "print"}).data
        self.assertEqual([x["line"] for x in q["orders"]], [self.line.id])
        body = dict(process="print", line=self.line.id, color_count=2)
        self.call(self.factory, "post", "jobs/", 400, **body)
        self.call(self.factory, "post", "jobs/", 400, **{**body, "color_count": 9}, qty=50000)
        d = self.call(self.factory, "post", "jobs/", 201, **body, qty=50000)
        self.assertEqual((d["unit"], d["print_design"], d["color_count"], d["status"]), ("متر", "بانک رفاه", 2, "queued"))
        self.call(self.factory, "post", "jobs/", 400, **body, qty=50000)
        self.call(self.factory, "post", f"jobs/{d['id']}/runs/", 400, machine=self.m1.id, date="2026-12-12")
        r = self.call(self.factory, "post", f"jobs/{d['id']}/runs/", machine=self.press.id, date="2026-12-12")
        r = self.call(self.factory, "post", f"runs/{r['runs'][0]['id']}/output/", qty=20000)
        self.assertEqual((r["remaining"], self.ready()), (30000, 0))
        self.assertEqual(self.status(job), "queued")
        self.assertTrue(self.call(self.factory, "get", f"jobs/{job.id}/")["print_open"])
        self.as_(self.factory)
        line = self.client.get("/api/orders/lines/").data[0]
        self.assertEqual(line["progress"]["to_produce"], 1000)

    def test_plain_is_not_a_print_design(self):
        """«ساده» typed as the print text: nothing to print, so not in چاپ."""
        job = self.job(1000)
        OrderLine.objects.filter(pk=self.line.pk).update(print_type="ساده", print_text="ساده")
        self.as_(self.factory)
        self.assertEqual(self.client.get(URL + "queue/", {"process": "print"}).data["orders"], [])
        self.assertEqual(self.call(self.factory, "get", f"jobs/{job.id}/")["print_text"], "")
        # New rows do not keep it at all.
        line = OrderLine.objects.get(pk=self.line.pk)
        workflow.apply_edits(line, {"print_text": " ساده "})
        self.assertEqual(line.print_text, "")

    def test_factory_rolls_are_renumbered_from_po_to_mo(self):
        from importlib import import_module

        from django.apps import apps

        job = self.job(1000)
        last = int(job.number[-4:])
        renumber = import_module("apps.orders.migrations.0012_factory_rolls_po_to_mo").renumber
        ProductionJob.objects.filter(pk=job.pk).update(number="PO-1405-0002")
        OrderLine.objects.filter(pk=self.line.pk).update(product_label="لیبل 50*25")
        renumber(apps, None)
        job.refresh_from_db()
        self.assertEqual(job.number, "PO-1405-0002")  # bought in: stays
        OrderLine.objects.filter(pk=self.line.pk).update(product_label="79 - 36 - ساده")
        ProductionJob.objects.filter(pk=job.pk).update(number=f"PO-{self.year(job)}-0002")
        renumber(apps, None)
        job.refresh_from_db()
        self.assertEqual(job.number, f"MO-{self.year(job)}-{last + 1:04d}")
        self.assertTrue(next_number("MO").endswith(f"{last + 2:04d}"))  # the series goes on after it

    @staticmethod
    def year(job):
        from apps.core import jalali

        return jalali.from_gregorian(timezone.localdate())[0]

    def test_delete_only_untouched_jobs(self):
        job = self.job()
        self.call(self.factory, "delete", f"jobs/{job.id}/", 400)
        own = self.call(self.factory, "post", "jobs/", 201, title="79-36", qty=100, no_order_reason="انبار")
        self.run_(ProductionJob.objects.get(pk=own["id"]), SAT)
        self.call(self.factory, "delete", f"jobs/{own['id']}/", 204)
        own = self.call(self.factory, "post", "jobs/", 201, title="79-36", qty=100, no_order_reason="انبار")
        self.call(self.factory, "post", f"jobs/{own['id']}/output/", qty=5)
        self.call(self.factory, "delete", f"jobs/{own['id']}/", 400)

    # -- dashboard -------------------------------------------------------------
    def test_dashboard(self):
        a = self.job(1000)
        self.make(self.run_(a, SAT, target_qty=600), 500)
        self.make(self.run_(a, SUN, self.m2), 530, confirm=True)
        b = self.job(1000)
        self.make(self.run_(b, SUN, target_qty=100), 100)
        planning.add_output(b, self.factory, 50, SAT - timedelta(1))
        wrong = planning.add_output(b, self.factory, 400, MON)
        planning.void_output(wrong, self.factory, "x")
        self.job(700)  # waiting, no run
        press = planning.create_without_order(self.factory, "چاپ", 9000, "x", process="print")
        self.make(self.run_(press, SAT, self.press), 4000)
        self.as_(self.factory)
        d = self.client.get(URL + "dashboard/", {"from": "2026-12-11", "to": "2026-12-14"}).data
        k = d["kpi"]
        self.assertEqual((k["jobs"], k["waiting"], k["running"]), (2, 1, 2))
        self.assertEqual((k["planned"], k["produced"], k["remaining"], k["made_in_range"]), (2000, 1180, 850, 1180))
        self.assertEqual(k["fulfilment_pct"], 57.5)  # 1000 + 150: a's surplus is not b's
        self.assertEqual([(t["label"], t["target"], t["on_target"], t["actual"]) for t in d["times"]],
                         [("20 آذر", 0, 0, 50), ("21 آذر", 600, 500, 500), ("22 آذر", 100, 100, 630)])
        self.assertEqual([(m["label"], m["actual"]) for m in d["machines"]],
                         [("برش یک", 600), ("برش دو", 530), ("بدون نوبت", 50)])
        self.assertEqual(d["untargeted"], 1)
        week = self.client.get(URL + "dashboard/", {"from": "2026-12-11", "to": "2026-12-14", "by": "week"}).data
        self.assertEqual([t["actual"] for t in week["times"]], [50, 1130])
        d = self.client.get(URL + "dashboard/", {"from": "2026-12-11", "to": "2026-12-14", "process": "print"}).data
        self.assertEqual((d["unit"], d["kpi"]["planned"], d["kpi"]["made_in_range"]), ("متر", 9000, 4000))

    def test_differences_with_the_daily_form(self):
        self.make(self.run_(self.job(), SAT), 500)
        month = DimPeriod.objects.create(jalali_year=1405, jalali_month=9, kind="month")
        day = DimPeriod.objects.create(jalali_year=1405, jalali_month=9, kind="day", parent=month, seq=1,
                                       start_date=SAT, end_date=SAT)
        fact = FactProduction.objects.create(period=day, machine=self.m1, shift="day", actual_pos=480)
        self.as_(self.factory)
        url = URL + "dashboard/?from=2026-12-11&to=2026-12-14"
        d = self.client.get(url).data["differences"]
        self.assertEqual([(x["machine"], x["form"], x["plan"]) for x in d], [("برش یک", 480, 500)])
        fact.actual_pos = 500
        fact.save()
        self.assertEqual(self.client.get(url).data["differences"], [])

    # -- confidentiality and the lists behind ------------------------------------
    def test_no_product_code_leaves_the_api(self):
        self.product.code = "SECRET-CODE-77"
        self.product.save()
        job = self.job()
        OrderLine.objects.filter(pk=self.line.pk).update(product=self.product)
        self.make(self.run_(job, SAT), 10)
        for who in (self.factory, self.support):
            self.as_(who)
            for url in ("queue/", "runs/", "jobs/", f"jobs/{job.id}/", "dashboard/", "options/"):
                self.assertNotIn("SECRET", self.client.get(URL + url).content.decode())

    def test_only_heads_change_the_lines(self):
        url = f"/api/production/machines/{self.m1.id}/"
        for who, code in ((self.rep, 403), (self.clerk, 403), (self.factory, 200)):
            self.as_(who)
            self.assertEqual(self.client.get(url).status_code, 200)
            self.assertEqual(self.client.patch(url, {"is_active": False}, format="json").status_code, code)
        self.assertFalse(DimMachine.objects.get(pk=self.m1.pk).is_active)

    def test_shortage_by_waiving_closes(self):
        job = self.job(100)
        self.make(self.run_(job, SAT), 90)
        planning.finish(job, self.factory, "x", confirm=True)
        self.deliver_all()
        self.as_(self.support)
        r = self.client.post(f"/api/orders/lines/{self.line.id}/shortage/", {"action": "waive", "note": "قبول"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.line.refresh_from_db()
        self.assertEqual((self.line.stage, workflow.shortage(self.line)), (Stage.DONE, 0))
