"""
برنامه تولید — the core: remaining across runs, the surplus limit, the states,
and that no roll is sent twice or lost on its way to پشتیبانی.
"""
import uuid
from datetime import date, timedelta
from io import StringIO
from unittest import skipUnless

from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.models import RestrictedError
from django.test import TransactionTestCase
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.core.models import AuditLog
from apps.orders import planning, tests, workflow
from apps.orders.models import (
    Dispatch, JobOutput, LineEvent, OrderLine, OrderSheet, PlanSetting,
    ProductionJob, Stage,
)
from apps.orders.planning import NeedsConfirm
from apps.production.models import DimMachine

SAT = date(2026, 12, 12)
SUN, MON = SAT + timedelta(1), SAT + timedelta(2)


class PlanTestCase(tests.OrdersTestCase):
    """Borrows the people and the chart of the orders tests."""

    def setUp(self):
        super().setUp()
        self.m1 = DimMachine.objects.create(code="t-1", name_fa="برش یک", sort_order=1)
        self.m2 = DimMachine.objects.create(code="t-2", name_fa="برش دو", sort_order=2)
        self.press = DimMachine.objects.create(code="t-p", name_fa="چاپ", kind="print")

    def job(self, rolls=5000, factory=0, tehran=0):
        """A signed order row, with what stock does not cover in the queue."""
        sheet = OrderSheet.objects.create(channel="team", created_by=self.rep,
                                          number=f"SO-T-{uuid.uuid4().hex[:6]}")
        self.line = OrderLine.objects.create(
            sheet=sheet, product_label="79-35", rolls=rolls, customer_name="واعظی", stage=Stage.EXECUTION,
            qty_factory=factory, qty_tehran=tehran, qty_produce=rolls - factory - tehran)
        workflow.execute(self.line, self.ceo)
        return self.line.jobs.get()

    def run_(self, job, day, machine=None, shift="day", **kw):
        return planning.add_run(job, self.factory, day, machine or self.m1, shift, **kw)

    def make(self, run, qty, **kw):
        return planning.add_output(run.job, self.factory, qty, run=run, **kw)

    def rows(self, job):
        return [(r["start"], r["actual"], r["remaining"]) for r in planning.ledger(job)["runs"]]

    def ready(self):
        return sum(self.line.dispatches.filter(status="ready").values_list("qty", flat=True))

    def status(self, job):
        return ProductionJob.objects.get(pk=job.pk).status

    def send(self, d, day=MON, qty=None):
        """مدیر فروش (here the CEO: the sheet has none) lets it go; its own warehouse ships."""
        workflow.release(d, self.ceo, True)
        return workflow.ship(d, self.keeper(d), day, qty=qty)

    def keeper(self, d):
        return self.support if d.source == "tehran" else self.factory

    def deliver_all(self):
        for d in self.line.dispatches.filter(status="ready"):
            workflow.deliver(self.send(d), self.keeper(d), MON)
        self.line.refresh_from_db()


# The borrowed class's own tests run in tests.py, not again in every class here.
for _name in [n for n in dir(tests.OrdersTestCase) if n.startswith("test_")]:
    setattr(PlanTestCase, _name, None)


class RemainingTests(PlanTestCase):
    def test_carries_over_days(self):
        job = self.job()
        a, b, c = (self.run_(job, d) for d in (SAT, SUN, MON))
        self.make(a, 2000), self.make(b, 2000), self.make(c, 1000)
        self.assertEqual(self.rows(job), [(5000, 2000, 3000), (3000, 2000, 1000), (1000, 1000, 0)])

    def test_day_then_night(self):
        job = self.job()
        night, day = self.run_(job, SAT, shift="night"), self.run_(job, SAT)
        self.make(night, 1000), self.make(day, 2000)
        self.assertEqual(self.rows(job), [(5000, 2000, 3000), (3000, 1000, 2000)])

    def test_two_lines_in_one_shift_share_the_remaining(self):
        job = self.job()
        a, b, after = self.run_(job, SAT, self.m1), self.run_(job, SAT, self.m2), self.run_(job, SUN)
        self.make(a, 2000), self.make(b, 500)
        expected = [(5000, 2000, 2500), (5000, 500, 2500), (2500, 0, 2500)]
        self.assertEqual(self.rows(job), expected)
        # Reordering the lines reorders the rows, never a figure.
        DimMachine.objects.filter(pk=self.m1.pk).update(sort_order=9)
        self.assertEqual(sorted(self.rows(job)), sorted(expected))
        self.assertEqual({r["run"].pk: r["actual"] for r in planning.ledger(job)["runs"]},
                         {a.pk: 2000, b.pk: 500, after.pk: 0})

    def test_late_entry_corrects_later_runs(self):
        job = self.job()
        a, b = self.run_(job, SAT), self.run_(job, SUN)
        self.make(b, 1000)
        self.assertEqual(self.rows(job), [(5000, 0, 5000), (5000, 1000, 4000)])
        self.make(a, 2000)
        self.assertEqual(self.rows(job), [(5000, 2000, 3000), (3000, 1000, 2000)])

    def test_entry_outside_any_run_counts_once(self):
        job = self.job()
        self.run_(job, SUN)
        planning.record_produced(self.line, self.factory, 700, SAT)
        led = planning.ledger(job)
        self.assertEqual((led["produced"], led["outside_runs"], led["remaining"]), (700, 700, 4300))
        self.assertEqual(self.rows(job), [(4300, 0, 4300)])

    def test_entry_on_the_row_joins_the_only_run_of_that_day(self):
        job = self.job()
        run = self.run_(job, SAT, shift="night")
        planning.record_produced(self.line, self.factory, 700, SAT)
        out = JobOutput.objects.get()
        self.assertEqual((out.run, out.shift), (run, "night"))
        self.run_(job, SAT)  # now the day is ambiguous
        planning.record_produced(self.line, self.factory, 10, SAT)
        self.assertIsNone(JobOutput.objects.latest("id").run)

    def test_recording_creates_no_run_and_never_finishes(self):
        job = self.job(100)
        self.make(self.run_(job, SAT), 100)
        self.assertEqual((job.runs.count(), self.status(job)), (1, "running"))
        self.assertEqual(ProductionJob.objects.count(), 1)

    def test_bad_quantities(self):
        run = self.run_(self.job(), SAT)
        for q in (0, -5, None):
            with self.assertRaises(ValidationError):
                self.make(run, q)

    def test_same_click_twice_records_once(self):
        run, key = self.run_(self.job(), SAT), uuid.uuid4()
        self.assertEqual(self.make(run, 500, client_key=key), self.make(run, 500, client_key=key))
        self.assertEqual((run.job.produced, self.ready()), (500, 500))
        with self.assertRaises(ValidationError):
            self.make(run, 600, client_key=key)


class SurplusTests(PlanTestCase):
    def test_limit_is_the_jobs_not_each_runs(self):
        job = self.job(1000)
        runs = [self.run_(job, SAT + timedelta(i)) for i in range(4)]
        self.make(runs[0], 1000)
        with self.assertRaises(NeedsConfirm):
            self.make(runs[1], 30)
        self.make(runs[1], 30, confirm=True)
        self.make(runs[2], 20, confirm=True)  # 1050: the whole 5%
        with self.assertRaises(ValidationError):
            self.make(runs[3], 1, confirm=True)
        led = planning.ledger(job)
        self.assertEqual((led["produced"], led["remaining"], led["over"]), (1050, 0, 50))

    def test_surplus_is_not_sent(self):
        job = self.job(1000, factory=200)
        self.make(self.run_(job, SAT), 820, confirm=True)
        self.assertEqual([d.qty for d in self.line.dispatches.filter(from_production=True)], [800])

    def test_block_and_warn(self):
        rule = PlanSetting.load()
        rule.over_policy = "block"
        rule.save()
        run = self.run_(self.job(100), SAT)
        with self.assertRaises(ValidationError):
            self.make(run, 101, confirm=True)
        rule.over_policy = "warn"
        rule.save()
        with self.assertRaises(NeedsConfirm):
            self.make(run, 300)
        self.make(run, 300, confirm=True)


class StateTests(PlanTestCase):
    def test_colours(self):
        job = self.job()
        self.assertEqual(self.status(job), "queued")
        run = self.run_(job, date(2020, 1, 1))  # a past day starts nothing
        self.assertEqual(self.status(job), "scheduled")
        planning.delete_run(run, self.factory)
        self.assertEqual(self.status(job), "queued")
        self.run_(job, SAT), self.run_(job, MON)
        planning.start(job, self.factory)
        self.assertEqual(self.status(job), "running")

    def test_finish_short_needs_yes_and_reason(self):
        job = self.job()
        with self.assertRaises(ValidationError):
            planning.finish(job, self.factory)  # nothing made
        self.make(self.run_(job, SAT), 4000)
        with self.assertRaises(NeedsConfirm):
            planning.finish(job, self.factory, "کاغذ تمام شد")
        with self.assertRaises(ValidationError):
            planning.finish(job, self.factory, " ", confirm=True)
        job = planning.finish(job, self.factory, "کاغذ تمام شد", confirm=True)
        self.assertEqual((job.status, job.finish_reason, job.finished_by), ("done", "کاغذ تمام شد", self.factory))
        with self.assertRaises(ValidationError):
            self.make(job.runs.get(), 10)

    def test_reopen(self):
        job = self.job()
        self.make(self.run_(job, SAT), 4000)
        planning.finish(job, self.factory, "x", confirm=True)
        with self.assertRaises(ValidationError):
            planning.reopen(job, self.factory, "")
        planning.reopen(job, self.factory, "اشتباه شد")
        self.make(job.runs.get(), 1000)
        planning.finish(job, self.factory)
        self.assertEqual(self.ready(), 5000)

    def test_no_reopen_once_the_shortage_is_settled(self):
        job = self.job()
        self.make(self.run_(job, SAT), 4000)
        planning.finish(job, self.factory, "x", confirm=True)
        planning.resolve_shortage(self.line, self.support, "stock", 600, "tehran")
        with self.assertRaises(ValidationError):
            planning.reopen(job, self.factory, "y")

    def test_run_moves_with_what_was_made_on_it(self):
        job = self.job()
        run = self.run_(job, SAT)
        out = self.make(run, 100)
        run = planning.update_run(run, self.factory, date=SUN, shift="night")
        out.refresh_from_db()
        self.assertEqual((run.date, out.date, out.shift), (SUN, SUN, "night"))
        with self.assertRaises(ValidationError):
            planning.delete_run(run, self.factory)
        planning.void_output(out, self.factory, "اشتباه")
        planning.delete_run(run, self.factory)
        out.refresh_from_db()
        self.assertIsNone(out.run)
        # A finished job can still be dated right, a cancelled one not.
        run = self.run_(job, SAT)
        self.make(run, 5000)
        planning.finish(job, self.factory)
        self.assertEqual(planning.update_run(run, self.factory, date=MON).date, MON)
        with self.assertRaises(PermissionDenied):
            planning.update_run(run, self.rep, date=SAT)

    def test_an_entry_is_put_right_in_place(self):
        job = self.job()
        first, second = self.run_(job, SAT), self.run_(job, SUN)
        out = self.make(first, 1000)
        edit = lambda **kw: planning.edit_output(out, self.factory, **kw)
        self.assertEqual(edit(run=second).date, SUN)
        self.assertEqual(self.rows(job), [(5000, 0, 5000), (5000, 1000, 4000)])
        edit(qty=1500)
        self.assertEqual((job.produced, self.ready()), (1500, 1500))
        edit(qty=400)
        self.assertEqual((job.produced, self.ready()), (400, 400))
        self.assertEqual(edit(run=None, date=MON).date, MON)
        with self.assertRaises(NeedsConfirm):
            edit(qty=5100)
        with self.assertRaises(ValidationError):
            edit(qty=0)
        with self.assertRaises(PermissionDenied):
            planning.edit_output(out, self.support, qty=1)
        self.send(self.line.dispatches.get(status="ready"), MON)
        with self.assertRaises(ValidationError):
            edit(qty=100)
        self.assertEqual((job.produced, self.ready()), (400, 0))

    def test_a_sent_loads_day_is_put_right_by_its_warehouse(self):
        self.make(self.run_(self.job(), SAT), 300)
        d = self.send(self.line.dispatches.get(), SAT)
        self.as_(self.factory)
        url = f"/api/orders/dispatches/{d.pk}/edit/"
        r = self.client.post(url, {"shipped_on": str(SUN), "carrier": "رضایی"}, format="json")
        self.assertEqual((r.status_code, r.data["shipped_on"], r.data["carrier"]), (200, str(SUN), "رضایی"))
        workflow.deliver(d, self.factory, MON)
        self.assertEqual(self.client.post(url, {"delivered_on": str(SAT)}, format="json").status_code, 400)
        self.as_(self.rep)
        self.assertEqual(self.client.post(url, {"shipped_on": str(SAT)}, format="json").status_code, 403)

    def test_output_outlives_its_run_but_not_its_order(self):
        run = self.run_(self.job(), SAT)
        self.make(run, 100)
        with self.assertRaises(RestrictedError):
            run.delete()
        self.line.sheet.delete()
        self.assertEqual(JobOutput.objects.count(), 0)

    def test_stale_edit_is_refused(self):
        run = self.run_(self.job(), SAT)
        seen = run.updated_at
        planning.update_run(run, self.factory, seen_at=seen, note="الف")
        with self.assertRaises(NeedsConfirm) as e:
            planning.update_run(run, self.factory, seen_at=seen, note="ب")
        self.assertEqual(e.exception.detail["code"], "stale")

    def test_slot_rules(self):
        job = self.job()
        self.run_(job, SAT)
        DimMachine.objects.filter(pk=self.m2.pk).update(is_active=False)
        self.m2.refresh_from_db()
        for day, bad in ((SAT, {}), (None, {}), (SUN, {"machine": self.press}), (SUN, {"machine": self.m2}),
                         (SUN, {"shift": "evening"}), (SUN, {"target_qty": 0})):
            with self.assertRaises(ValidationError):
                self.run_(job, day, **bad)

    def test_one_open_job_per_row_and_process(self):
        self.job()
        with self.assertRaises(IntegrityError), transaction.atomic():
            ProductionJob.objects.create(line=self.line, qty=5)
        ProductionJob.objects.create(line=self.line, qty=5, process="print")
        self.assertEqual(self.line.jobs.count(), 2)

    def test_job_without_order(self):
        with self.assertRaises(ValidationError):
            planning.create_without_order(self.factory, "79-36", 100, "")
        job = planning.create_without_order(self.factory, "79-36", 100, "برای انبار", plan_no="10832")
        self.make(self.run_(job, SAT), 100)
        planning.finish(job, self.factory)
        self.assertEqual((self.status(job), Dispatch.objects.count()), ("done", 0))
        self.as_(self.factory)
        self.assertIsNone(self.client.get(f"/api/orders/plan/jobs/{job.pk}/").data["line"])

    def test_only_the_factory_and_support_for_shortage(self):
        job = self.job()
        run = self.run_(job, SAT)
        out = self.make(run, 10)
        for call in (lambda: planning.start(job, self.rep),
                     lambda: planning.add_output(job, self.support, 5, run=run),
                     lambda: planning.void_output(out, self.support, "x"),
                     lambda: planning.finish(job, self.rep, "x", confirm=True),
                     lambda: planning.resolve_shortage(self.line, self.factory, "waive", note="x")):
            with self.assertRaises(PermissionDenied):
                call()

    def test_everything_is_in_the_audit_log(self):
        job = self.job()
        self.make(self.run_(job, SAT), 5000)
        planning.finish(job, self.factory)
        logs = AuditLog.objects.filter(model_label="orders.ProductionJob", object_id=str(job.pk)).order_by("id")
        self.assertEqual([x.changes.get("event") for x in logs], [None, "scheduled", "output", "produced"])
        self.assertEqual(logs.last().changes["status"], {"before": "running", "after": "done"})
        self.assertTrue(self.line.events.filter(action=LineEvent.Action.PRODUCED).exists())


class RollsToSupportTests(PlanTestCase):
    def test_each_entry_is_handed_over_once(self):
        job = self.job(5000, factory=1000)
        a, b = self.run_(job, SAT), self.run_(job, SUN)
        self.make(a, 1500)
        self.assertEqual(self.ready(), 2500)
        self.send(self.line.dispatches.get(from_production=True), SAT, qty=500)
        self.make(b, 2500)
        planning.finish(job, self.factory)
        made = self.line.dispatches.filter(from_production=True).exclude(status="cancelled")
        self.assertEqual(sum(x.qty for x in made), 4000)
        for d in self.line.dispatches.filter(status="shipped"):
            workflow.deliver(d, self.factory, SUN)
        self.deliver_all()
        self.assertEqual(self.line.stage, Stage.DONE)
        self.assertEqual(self.line.progress(),
                         {"to_produce": 4000, "produced": 4000, "shipped": 5000, "delivered": 5000})

    def test_an_approved_load_never_grows(self):
        run = self.run_(self.job(), SAT)
        self.make(run, 1000)
        workflow.release(self.line.dispatches.get(), self.ceo, True)
        self.make(run, 500)
        self.assertEqual(sorted(self.line.dispatches.values_list("qty", "release")), [(500, "waiting"), (1000, "ok")])

    def test_delivering_all_so_far_does_not_close_an_open_job(self):
        self.make(self.run_(self.job(), SAT), 2000)
        self.deliver_all()
        self.assertEqual(self.line.stage, Stage.EXECUTION)

    def test_cancelled_job_keeps_what_it_made(self):
        job = self.job()
        self.make(self.run_(job, SAT), 2000)
        planning.cancel_job(job, self.factory, "خرابی")
        self.assertEqual((self.ready(), workflow.shortage(self.line)), (2000, 3000))
        self.deliver_all()
        self.assertEqual(self.line.stage, Stage.EXECUTION)

    def test_void_before_shipping(self):
        job = self.job()
        run = self.run_(job, SAT)
        self.make(run, 1000)
        wrong = self.make(run, 2000)
        with self.assertRaises(ValidationError):
            planning.void_output(wrong, self.factory, "")
        planning.void_output(wrong, self.factory, "عدد اشتباه")
        self.assertEqual((job.produced, self.ready()), (1000, 1000))
        with self.assertRaises(ValidationError):
            planning.void_output(wrong, self.factory, "دوباره")
        self.make(run, 200)
        self.assertEqual((job.produced, self.ready()), (1200, 1200))

    def test_void_after_shipping_is_refused_whole(self):
        job = self.job()
        out = self.make(self.run_(job, SAT), 1000)
        self.send(self.line.dispatches.get(), SAT, qty=300)
        with self.assertRaises(ValidationError):
            planning.void_output(out, self.factory, "x")
        out.refresh_from_db()
        self.assertIsNone(out.voided_at)
        self.assertEqual((job.produced, self.ready()), (1000, 700))

    def test_voiding_surplus_takes_nothing_from_the_order(self):
        run = self.run_(self.job(1000), SAT)
        self.make(run, 1000)
        extra = self.make(run, 50, confirm=True)
        planning.void_output(extra, self.factory, "x")
        self.assertEqual(self.ready(), 1000)

    def test_cancelled_order_stops_everything(self):
        job = self.job()
        run = self.run_(job, SAT)
        out = self.make(run, 1000)
        workflow.cancel(self.line, self.ceo, "انصراف")
        self.assertEqual((self.ready(), self.status(job)), (0, "cancelled"))
        with self.assertRaises(ValidationError):
            self.make(run, 5)
        with self.assertRaises(ValidationError):
            planning.void_output(out, self.factory, "x")

    def test_metres_never_mix_with_rolls(self):
        job = self.job(1000)
        press_job = ProductionJob.objects.create(line=self.line, qty=50000, process="print")
        self.make(planning.add_run(press_job, self.factory, SAT, self.press), 20000)
        self.assertEqual(self.ready(), 0)
        self.assertEqual(self.line.progress()["produced"], 0)
        self.make(self.run_(job, SUN), 1000)
        planning.finish(job, self.factory)
        self.deliver_all()
        self.assertEqual(self.line.stage, Stage.DONE)


class RowAnswerTests(PlanTestCase):
    """What the factory says on the order row, beside the plan."""

    def test_the_row_cannot_go_around_the_plan(self):
        job = self.job()
        for stock, when in ((1000, MON), (0, MON), (0, None)):
            with self.assertRaises(ValidationError):
                planning.supply(self.line, self.factory, stock, when)
        planning.supply(self.line, self.factory, 1000)
        job.refresh_from_db()
        self.assertEqual((job.qty, job.status, job.planned_date, job.runs.count()), (4000, "queued", None, 0))
        self.as_(self.factory)
        self.assertEqual([x["id"] for x in self.client.get("/api/orders/plan/queue/").data["new"]], [job.id])
        planning.delete_run(self.run_(job, SAT), self.factory)
        self.assertEqual(self.status(job), "queued")
        self.assertEqual(self.ready(), 1000)

    def test_all_in_stock_leaves_nothing_to_make(self):
        job = self.job()
        planning.supply(self.line, self.factory, 5000)
        self.assertEqual((self.status(job), self.ready(), workflow.shortage(self.line)), ("cancelled", 5000, 0))

    def test_the_last_roll_closes_a_row_that_is_not_on_the_plan(self):
        job = self.job(100)
        planning.record_produced(self.line, self.factory, 100, SAT)
        self.assertEqual(self.status(job), "done")
        job = self.job(100)
        self.run_(job, SAT)
        planning.record_produced(self.line, self.factory, 100, SAT)
        self.assertEqual(self.status(job), "running")

    def test_bought_and_demo_rows_stay_off_the_plan(self):
        own = planning.create_without_order(self.factory, "79-36", 100, "انبار")
        roll = self.job()
        bought, demo = self.job(), self.job()
        OrderLine.objects.filter(pk=bought.line_id).update(item="label")
        OrderSheet.objects.filter(pk=demo.line.sheet_id).update(is_demo=True)
        self.as_(self.factory)
        url = "/api/orders/plan/"
        self.assertEqual({x["id"] for x in self.client.get(url + "jobs/").data}, {own.id, roll.id})
        self.assertEqual({x["id"] for x in self.client.get(url + "queue/").data["new"]}, {own.id, roll.id})
        for j in (bought, demo):
            self.assertEqual(self.client.post(f"{url}jobs/{j.id}/start/").status_code, 404)
        bought.refresh_from_db()
        with self.assertRaises(PermissionDenied):
            planning.start(bought, self.factory)
        with self.assertRaises(ValidationError):
            self.run_(bought, SAT)

    def test_shortage_waits_for_support(self):
        job = self.job()
        self.make(self.run_(job, SAT), 4000)
        planning.finish(job, self.factory, "x", confirm=True)
        self.assertEqual(self.todo(self.support), [["shortage"]])
        self.assertEqual(self.todo(self.factory), [])


class ShortageTests(PlanTestCase):
    def short(self):
        job = self.job()
        self.make(self.run_(job, SAT), 4000)
        planning.finish(job, self.factory, "کاغذ نبود", confirm=True)
        self.assertEqual(workflow.shortage(self.line), 1000)

    def test_short_order_is_not_called_delivered(self):
        self.short()
        self.deliver_all()
        self.assertEqual(self.line.stage, Stage.EXECUTION)
        self.as_(self.ceo)
        self.assertIn("کسری", self.client.get("/api/orders/lines/").data[0]["track_label"])

    def test_produce_again(self):
        self.short()
        planning.resolve_shortage(self.line, self.support, "produce")
        again = self.line.jobs.get(status="queued")
        self.assertEqual((again.qty, workflow.shortage(self.line)), (1000, 0))
        self.make(self.run_(again, MON), 1000)
        planning.finish(again, self.factory)
        self.deliver_all()
        self.assertEqual(self.line.stage, Stage.DONE)
        self.assertEqual(self.line.progress()["to_produce"], 5000)

    def test_part_stock_part_waived(self):
        self.short()
        self.deliver_all()
        planning.resolve_shortage(self.line, self.support, "stock", 600, "tehran")
        with self.assertRaises(ValidationError):
            planning.resolve_shortage(self.line, self.support, "waive", 400)
        with self.assertRaises(ValidationError):
            planning.resolve_shortage(self.line, self.support, "waive", 401, note="x")
        planning.resolve_shortage(self.line, self.support, "waive", 400, note="مشتری قبول کرد")
        self.deliver_all()
        self.assertEqual((self.line.stage, self.line.qty_waived), (Stage.DONE, 400))

    def test_waiving_the_last_rolls_closes_a_delivered_order(self):
        self.short()
        self.deliver_all()
        planning.resolve_shortage(self.line, self.support, "waive", note="قبول")
        self.line.refresh_from_db()
        self.assertEqual(self.line.stage, Stage.DONE)


class MigrationTests(TransactionTestCase):
    """0009 on jobs as the old code left them."""

    def tearDown(self):
        ex = MigrationExecutor(connection)
        ex.migrate(ex.loader.graph.leaf_nodes())

    def test_old_jobs_become_runs(self):
        ex = MigrationExecutor(connection)
        ex.migrate([("orders", "0008_production_runs")])
        # Every app's latest state, with orders held at 0008 — and without انبار,
        # which is built on a later one.
        targets = [n for n in ex.loader.graph.leaf_nodes() if n[0] not in ("orders", "stock")] + [("orders", "0008_production_runs")]
        apps = ex.loader.project_state(targets).apps
        Job, Out = apps.get_model("orders", "ProductionJob"), apps.get_model("orders", "JobOutput")
        Line = apps.get_model("orders", "OrderLine")
        user = apps.get_model("accounts", "User").objects.create(username="u-mig")
        sheet = apps.get_model("orders", "OrderSheet").objects.create(channel="team", created_by=user)
        m = apps.get_model("production", "DimMachine").objects.create(code="mig", name_fa="x")

        def job(status, **kw):
            return Job.objects.create(line=Line.objects.create(sheet=sheet, rolls=100), qty=100, status=status, **kw)

        def out(j, day, qty, shift=""):
            return Out.objects.create(job=j, date=day, qty=qty, shift=shift)

        mixed = job("running", machine=m, planned_date=SAT, sequence=3)
        a, b = out(mixed, SAT, 10, "صبح"), out(mixed, SAT, 5)
        night, later = out(mixed, SAT, 7, "شب"), out(mixed, SUN, 9, "عصر")
        nights = job("done", machine=m, planned_date=SAT)
        n = out(nights, SAT, 100, "شب")
        no_machine = job("scheduled", planned_date=SAT)
        stopped = job("cancelled", machine=m, planned_date=SAT)
        out(stopped, SAT, 20)
        queued = job("queued")

        ex = MigrationExecutor(connection)
        ex.migrate([("orders", "0010_job_from_excel")])  # the tests read through today's models

        run = ProductionJob.objects.get(pk=mixed.pk).runs.get()
        self.assertEqual((run.date, run.machine_id, run.shift, run.sequence), (SAT, m.pk, "day", 3))
        tied = dict(JobOutput.objects.filter(job_id=mixed.pk).values_list("pk", "run_id"))
        self.assertEqual(tied, {a.pk: run.pk, b.pk: run.pk, night.pk: None, later.pk: None})
        self.assertEqual(JobOutput.objects.get(pk=night.pk).shift, "شب")  # untouched
        led = planning.ledger(ProductionJob.objects.get(pk=mixed.pk))
        self.assertEqual((led["produced"], led["outside_runs"], led["remaining"]), (31, 16, 69))
        self.assertEqual(JobOutput.objects.get(pk=n.pk).run.shift, "night")
        self.assertEqual({j.pk: j.status for j in ProductionJob.objects.all()},
                         {mixed.pk: "running", nights.pk: "done", no_machine.pk: "scheduled",
                          stopped.pk: "cancelled", queued.pk: "queued"})
        self.assertEqual(ProductionJob.objects.get(pk=no_machine.pk).planned_date, SAT)
        self.assertEqual(Dispatch.objects.count(), 0)  # sends nothing by itself

        text = StringIO()
        call_command("plan_migration_report", stdout=text)
        self.assertIn("به نوبتی وصل نمی‌شوند — در جمع برنامه می‌مانند: 2", text.getvalue())
        self.assertIn("ثبت‌های تولید: 6 · جمع: 151", text.getvalue())


@skipUnless(connection.features.has_select_for_update, "row locks need PostgreSQL")
class LockTests(TransactionTestCase):
    def test_two_entries_at_once_cannot_pass_the_limit(self):
        from threading import Barrier, Thread

        from django.contrib.auth import get_user_model

        boss = get_user_model().objects.create_superuser("boss-lock", password="x")
        job = planning.create_without_order(boss, "79-36", 100, "آزمون")
        gate, results = Barrier(2), []

        def record():
            try:
                gate.wait()
                planning.add_output(job, boss, 80)
                results.append("ok")
            except (ValidationError, NeedsConfirm):
                results.append("refused")
            finally:
                connection.close()

        threads = [Thread(target=record) for _ in range(2)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual((sorted(results), job.produced), (["ok", "refused"], 80))
