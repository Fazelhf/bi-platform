"""
سفارش‌ها، برنامه تولید و مطالبات in تحلیل هوشمند and «بپرس».

What must hold:

* **The right subject.** «سفارش» is not «سفارش خرید», «برنامه تولید» is not
  «برنامه فروش», and a question about one customer's debt stays that customer's.
* **Nobody reads past their own pages.** No orders, plan or ledger section — and
  no answer — without the module; a hidden or demo sheet is in neither.
* **One figure for one debt**: what مطالبات shows is what is said here.
"""
from datetime import date, timedelta
from decimal import Decimal

from django.core.cache import cache
from django.test import SimpleTestCase
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.core import jalali
from apps.core.models import DimPeriod, PeriodKind
from apps.dashboards import ask_ops, insights_ops as ops, nlu
from apps.dashboards.ask import answer, examples_for
from apps.dashboards.insights import analyse
from apps.orders import tests_plan, workflow
from apps.orders.models import OrderSheet

D = Decimal


def _fill(item: dict) -> str:
    text = item.get("text") or item.get("answer")
    for key, num in item["values"].items():
        text = text.replace("{" + key + "}", str(num["v"]))
    return text


class KindTests(SimpleTestCase):
    def kind(self, q, **kw):
        return ask_ops.kind_of(nlu.spell(nlu.clean(q))[0], **kw)

    def test_subjects(self):
        for q, kind in {
            "سفارش‌ها کجا گیر کرده‌اند؟": "orders.place", "سفارشای عقب افتاده": "orders.late",
            "سفارس فوری": "orders.urgent", "بارهای آماده ارسال": "orders.ready",
            "چند تا سفارش آذر ثبت شد": "orders.month", "سفارش SO-1405-0012": "orders.number",
            "برنامه تولید فردا": "plan.day", "برنامه این هفته کارخانه": "plan.day",
            "چه سفارش‌هایی در صف برنامه‌ریزی است؟": "plan.queue", "ظرفیت خط‌ها": "plan.load",
            "تحقق برنامه تولید": "plan.met", "کدام برنامه‌های تولید عقب است": "plan.late",
            "مطالبات چقدر است؟": "owed.total", "کی بیشتر از همه بدهکاره": "owed.top",
            "روند مطالبات": "owed.trend", "کدام مشتری‌ها هم بدهکارند هم سفارش باز دارند؟": "both",
            "تولید روزانه این ماه": "prod.days", "شیفت شب چقدر تولید کرد": "prod.shift",
        }.items():
            self.assertEqual(self.kind(q), kind, q)

    def test_other_subjects_are_left_alone(self):
        for q in ("فروش مهر چقدر بود", "سفارش خرید این ماه", "برنامه فروش آذر", "چرا تولید کم شد",
                  "ضایعات هر خط تولید", "تولید برش ۱", "کیا دیگه خرید نکردن؟", "امسال؟", "گزارش بده"):
            self.assertIsNone(self.kind(q), q)

    def test_follow_ups_need_the_conversation(self):
        self.assertIsNone(self.kind("ماه قبلش؟"))
        self.assertEqual(self.kind("ماه قبلش؟", context={"ops": "orders.month"}), "orders.month")
        self.assertEqual(self.kind("فردا چی؟", context={"ops": "plan.day"}), "plan.day")
        self.assertIsNone(self.kind("ماه قبلش؟", context={"ops": "plan.queue"}))

    def test_every_example_is_understood(self):
        for section, questions in ask_ops.EXAMPLES.items():
            for q in questions:
                self.assertEqual((self.kind(q) or "").split(".")[0],
                                 {"receivables": "owed"}.get(section, section), q)


class OpsCase(tests_plan.PlanTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        y, m, _ = jalali.from_gregorian(timezone.localdate())
        self.period = DimPeriod.objects.create(
            jalali_year=y, jalali_month=m, kind=PeriodKind.MONTH, start_date=jalali.to_gregorian(y, m, 1),
            end_date=jalali.to_gregorian(y, m, jalali.month_days(y, m)))
        self.today = timezone.localdate()

    def sent(self, rolls=5000, **kw):
        job = self.job(rolls, **kw)
        OrderSheet.objects.filter(pk=self.line.sheet_id).update(submitted_at=timezone.now())
        return job

    def section(self, key, user=None):
        return next((s for s in analyse(user or self.ceo, self.period.id)["sections"] if s["key"] == key), None)

    def ask(self, q, user=None, **kw):
        out = answer(user or self.ceo, q, self.period.id, **kw)
        self.assertNotIn("{", _fill(out))
        return out


for _name in [n for n in dir(OpsCase) if n.startswith("test_")]:
    setattr(OpsCase, _name, None)


class OrdersTests(OpsCase):
    def test_place_moves_with_the_row(self):
        job = self.sent()
        row = lambda: ops.open_rows(ops.order_lines(self.ceo))[0]  # noqa: E731
        self.assertEqual(row()["place"], "unplanned")
        run = self.run_(job, self.today)
        self.assertEqual(row()["place"], "making")
        self.make(run, 5000)
        self.assertEqual(row()["place"], "release")
        d = self.line.dispatches.get()
        workflow.release(d, self.ceo, True)
        self.assertEqual(row()["place"], "ship")
        workflow.ship(d, self.keeper(d), self.today)
        self.assertEqual(row()["place"], "transit")

    def test_late_is_named_in_the_section_and_the_answer(self):
        self.sent()
        self.line.due_date = self.today - timedelta(days=4)
        self.line.save()
        texts = [_fill(f) for f in self.section("orders")["findings"]]
        self.assertTrue(any("از موعدش گذشته" in t and "واعظی" in t for t in texts), texts)
        r = self.ask("سفارش‌های عقب‌افتاده")
        self.assertEqual(r["table"]["rows"][0][-1]["v"], 4)

    def test_a_customer_or_rep_narrows_it(self):
        self.sent()
        r = self.ask("سفارش واعظی کی آماده میشه")
        self.assertIn("واعظی", r["understood"])
        self.assertEqual(len(r["table"]["rows"]), 1)

    def test_demo_and_hidden_sheets_are_left_out(self):
        self.sent()
        OrderSheet.objects.filter(pk=self.line.sheet_id).update(is_demo=True)
        self.assertIsNone(self.section("orders"))
        self.assertIn("ثبت نشده", self.ask("سفارش‌ها کجا گیر کرده‌اند؟")["answer"])
        from apps.orders.models import PRIVATE_CHANNEL

        OrderSheet.objects.filter(pk=self.line.sheet_id).update(is_demo=False, channel=PRIVATE_CHANNEL)
        self.assertIsNone(self.section("orders", self.mgr))
        self.assertEqual(list(ops.order_lines(self.mgr)), [])


class PlanTests(OpsCase):
    def ask(self, q, user=None, **kw):
        """As the factory's head: برنامه تولید is a module, not everyone's."""
        return super().ask(q, user or self.factory, **kw)

    def test_queue_then_the_day(self):
        job = self.sent()
        self.assertEqual(self.ask("چه سفارش‌هایی در صف برنامه‌ریزی است؟")["values"]["n"]["v"], 1)
        self.run_(job, self.today + timedelta(1), target_qty=3000)
        self.assertNotIn("table", self.ask("چه سفارش‌هایی در صف برنامه‌ریزی است؟"))
        r = self.ask("برنامه تولید فردا")
        self.assertEqual([c if isinstance(c, str) else c["v"] for c in r["table"]["rows"][0]],
                         ["برش یک", "روز", "79-35", "واعظی", 3000, "ثبت نشده"])
        self.assertNotIn("table", self.ask("امروز چی؟", context=r["context"]))

    def test_past_run_with_nothing_recorded(self):
        job = self.sent()
        run = self.run_(job, self.today - timedelta(2), target_qty=1000)
        self.assertEqual(self.ask("کدام نوبت‌ها ثبت تولید ندارند؟")["values"]["n"]["v"], 1)
        self.make(run, 800)
        self.assertNotIn("table", self.ask("کدام نوبت‌ها ثبت تولید ندارند؟"))
        self.assertEqual(ops.adherence(ops.plan_jobs(self.ceo), run.date, run.date), (1000, 800, 1))

    def test_remaining_and_load(self):
        job = self.sent()
        self.make(self.run_(job, self.today), 2000)
        self.assertEqual(self.ask("چقدر از برنامه تولید مانده؟")["values"]["r"]["v"], 3000)
        load = {n: b for n, b, _ in ops.load_ahead(ops.plan_jobs(self.ceo), self.today)}
        self.assertEqual((load["برش یک"], load["برش دو"]), (1, 0))
        self.assertEqual(ops.waiting_jobs(ops.plan_jobs(self.ceo)), [])


class ReceivablesTests(OpsCase):
    def setUp(self):
        super().setUp()
        from apps.sales2.models import LedgerAccount, LedgerEntry

        def party(code, name, rows, **kw):
            acc = LedgerAccount.objects.create(party_code=code, party_name=name, account_code="12/008/001",
                                               imported_at=timezone.now(), **kw)
            total = D(0)
            for i, (days, kind, amount) in enumerate(rows, 1):
                debit = kind == "invoice"
                total += amount if debit else -amount
                LedgerEntry.objects.create(
                    account=acc, row_no=i, date=self.today - timedelta(days=days), kind=kind,
                    debit_rial=amount if debit else 0, credit_rial=0 if debit else amount,
                    file_balance_rial=total, invoice_no=str(i) if debit else "")
            return acc

        party("1", "بدهکار قدیمی", [(200, "invoice", D(9000))], marketer="سارا کریمی", customer=self.customer)
        party("2", "بدهکار تازه", [(5, "invoice", D(1000))], marketer="علی رضایی")
        party("3", "پیش پرداخت", [(5, "receipt", D(400))])
        cache.clear()

    def test_the_same_figure_as_the_page(self):
        from apps.sales2 import owed

        snap = owed.snapshot(self.today)
        self.assertEqual((snap["total"], snap["old"]), (D(10000), D(9000)))
        s = self.section("receivables")
        self.assertEqual([x["value"]["v"] for x in s["stats"]], [10000, 9000, 2, 400])
        r = self.ask("مطالبات چقدر است؟")
        self.assertEqual((r["values"]["t"]["v"], r["values"]["o"]["v"]), (10000, 9000))

    def test_who_owes_who_is_silent_and_by_marketer(self):
        self.assertEqual(self.ask("بدهکارترین مشتری‌ها")["table"]["rows"][0][1]["v"], 9000)
        r = self.ask("کدام بدهکارها مدتی است پرداخت نکرده‌اند؟")
        self.assertEqual((r["values"]["q"]["v"], len(r["table"]["rows"])), (1, 1))
        r = self.ask("مطالبات سارا")
        self.assertEqual(r["values"]["t"]["v"], 9000)
        self.assertEqual({row[0] for row in self.ask("مطالبات به تفکیک بازاریاب")["table"]["rows"]},
                         {"سارا کریمی", "علی رضایی"})

    def test_a_debtor_with_an_open_order(self):
        self.sent()
        self.line.customer = self.customer
        self.line.save()
        self.assertEqual(self.ask(ask_ops.BOTH)["values"]["o"]["v"], 9000)
        texts = [_fill(f) for f in self.section("cross")["findings"]]
        self.assertTrue(any("سفارش باز" in t for t in texts), texts)

    def test_who_may_ask(self):
        """Neither the section, nor an example, nor an answer without the page."""
        self.sent()
        op = User.objects.create_user(username="buyer", password="x", role=Role.MANAGER, department="commercial")
        self.assertEqual({"orders", "plan", "receivables"} & {s["key"] for s in analyse(op, self.period.id)["sections"]},
                         set())
        for q in ("سفارش‌ها کجا گیر کرده‌اند؟", "برنامه تولید فردا", "مطالبات چقدر است؟", ask_ops.BOTH):
            r = answer(op, q, self.period.id)
            self.assertFalse(r["ok"], q)
            self.assertEqual(r["values"], {})
            self.assertNotIn(q, examples_for(op))
        keys = {s["key"] for s in analyse(self.factory, self.period.id)["sections"]}
        self.assertIn("plan", keys)


class DailyTests(OpsCase):
    def test_days_and_shifts(self):
        from apps.production.models import FactProduction
        from apps.sales.models import ApprovalStatus

        start = date(2024, 7, 22)
        month = DimPeriod.objects.create(jalali_year=1403, jalali_month=5, kind=PeriodKind.MONTH,
                                         start_date=start, end_date=date(2024, 8, 21))
        for i, rolls in enumerate((1000, 1000, 1000, 1000, 1000, 3000)):
            d = DimPeriod.objects.create(jalali_year=1403, jalali_month=5, seq=i + 1, kind=PeriodKind.DAY,
                                         start_date=start + timedelta(i), end_date=start + timedelta(i))
            for shift, n in (("day", rolls), ("night", rolls // 2)):
                FactProduction.objects.create(period=d, machine=self.m1, shift=shift, actual_pos=n,
                                              status=ApprovalStatus.APPROVED)
        r = answer(self.ceo, "تولید روزانه این ماه", month.id)
        self.assertEqual((r["values"]["n"]["v"], r["values"]["a"]["v"], r["values"]["b"]["v"]), (6, 2000, 4500))
        r = answer(self.ceo, "مقایسه شیفت روز و شب", month.id)
        self.assertAlmostEqual(r["values"]["a"]["v"] / r["values"]["b"]["v"], 2, places=4)
