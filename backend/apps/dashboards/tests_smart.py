"""
The smarter تحلیل هوشمند: reading everyday Persian, the invoice-based sales
reading, بازرگانی, production in its new units, and the report's actions.

What must hold:

* **Spoken Persian and typos are read, and said.** «فروس همگار» answers about
  فروش همکار and the answer says it read «فروس» as «فروش»; a database name is
  never «corrected» into a keyword.
* **Conversation is not a figure.** سلام، گزارش بده، چیکار کنیم get the
  month's summary or its actions, not «متوجه نشدم».
* **Customers come from the invoices.** Who stopped buying, how much the month
  leans on one buyer, and what is overdue are computed from issued invoices.
* **Waste is kg over the weight equivalent**, downtime is hours.
"""
from datetime import date, timedelta
from decimal import Decimal

from django.test import SimpleTestCase
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.accounts.models import Role, User
from apps.core import jalali
from apps.core.models import DimPeriod, PeriodKind
from apps.dashboards import nlu
from apps.dashboards.ask import answer
from apps.dashboards.insights import analyse

D = Decimal


def _fill(item: dict) -> str:
    text = item.get("text") or item.get("answer")
    for key, num in item["values"].items():
        text = text.replace("{" + key + "}", str(num["v"]))
    return text


class ReadingTests(SimpleTestCase):
    """The understanding layer on its own — no database."""

    def read(self, q, names=frozenset()):
        return nlu.read(q, names)

    def test_spoken_forms(self):
        self.assertEqual(self.read("فروشمون تو شهریور چقد بود؟").text, "فروش تو شهریور چقدر بود ؟")
        self.assertIn("کدام استان", self.read("کدوم استانا بیشتر فروختن").text)
        self.assertIn("تهران", self.read("تهرون").text)
        self.assertEqual(self.read("بدهی مشتریا").text, "مطالبات")
        self.assertIn("ماه قبل", self.read("فروووش ماه پیش").text)
        self.assertIn("ماه بعد", self.read("ماه بعدش").text)

    def test_typos_are_corrected_and_reported(self):
        r = self.read("فروس همگار")
        self.assertEqual(r.text, "فروش همکار")
        self.assertEqual(r.fixes, [("فروس", "فروش"), ("همگار", "همکار")])

    def test_names_and_ordinary_words_are_left_alone(self):
        # «سوری» is one letter from «سود» territory, but it is someone's name here.
        self.assertEqual(self.read("فروش سوری", {"سوری"}).text, "فروش سوری")
        self.assertEqual(self.read("فروشنده").fixes, [])
        self.assertEqual(self.read("ماه").fixes, [])

    def test_intents(self):
        self.assertEqual(self.read("سلام").intent, "greeting")
        self.assertEqual(self.read("hi").intent, "greeting")
        self.assertEqual(self.read("سلام اوضاع چطوره").intent, "summary")
        self.assertEqual(self.read("گزارش بده").intent, "summary")
        self.assertEqual(self.read("چیکار کنیم؟").intent, "actions")
        self.assertEqual(self.read("ممنون").intent, "thanks")
        self.assertEqual(self.read("چه کارایی بلدی").intent, "help")
        # A measure in it makes it a question about the figure.
        self.assertIsNone(self.read("سلام فروش مهر").intent)
        self.assertIsNone(self.read("گزارش فروش").intent)

    def test_english(self):
        self.assertEqual(self.read("sales by province last month").text, "فروش به تفکیک استان ماه قبل")


def _month(jy, jm):
    start = jalali.to_gregorian(jy, jm, 1)
    return DimPeriod.objects.create(jalali_year=jy, jalali_month=jm, kind=PeriodKind.MONTH,
                                    start_date=start,
                                    end_date=jalali.to_gregorian(jy, jm, jalali.month_days(jy, jm)))


class InvoiceReadingTests(APITestCase):
    """Customers and debts, read from issued invoices."""

    def setUp(self):
        from apps.crm.models import Customer, Product
        from apps.sales2.models import SalesDocument, SalesDocumentLine

        self.ceo = User.objects.create_user(username="ceo", password="x", role=Role.EXECUTIVE)
        self.months = [_month(1403, m) for m in (2, 3, 4, 5)]
        now = timezone.now()
        self.big = Customer.objects.create(code="b", name_fa="مشتری بزرگ", first_contact_at=now)
        self.small = Customer.objects.create(code="s", name_fa="مشتری کوچک", first_contact_at=now)
        self.gone = Customer.objects.create(code="g", name_fa="مشتری رفته", first_contact_at=now)
        product = Product.objects.create(code="p79", name_fa="79 - 36 - ساده")

        def invoice(customer, m, net, due_days=None):
            day = jalali.to_gregorian(1403, m, 5)
            doc = SalesDocument.objects.create(
                kind=SalesDocument.Kind.INVOICE, status=SalesDocument.Status.ISSUED,
                customer=customer, channel="team", doc_date=day, net_rial=net, total_rial=net,
                due_date=day + timedelta(days=due_days) if due_days is not None else None)
            SalesDocumentLine.objects.create(document=doc, product=product, product_name=product.name_fa,
                                             unit="رول", quantity=D(100), net_rial=net, total_rial=net)

        # «رفته» bought in months 2-4 and not in 5; «بزرگ» carries month 5.
        for m in (2, 3, 4):
            invoice(self.gone, m, D(500))
            invoice(self.big, m, D(1000))
        invoice(self.big, 5, D(9000), due_days=1)
        invoice(self.small, 5, D(1000))
        self.m5 = self.months[-1]

    def test_section_names_lapsed_customer_and_dependence(self):
        data = analyse(self.ceo, self.m5.id)
        inv = next(s for s in data["sections"] if s["key"] == "invoices")
        texts = [_fill(f) for f in inv["findings"]]
        self.assertTrue(any("«مشتری رفته»" in t and "فاکتوری نداشتند" in t for t in texts), texts)
        self.assertTrue(any("وابسته" in t and "«مشتری بزرگ»" in t for t in texts), texts)
        # Receivables are held out of the analysis for now…
        self.assertFalse(any("سررسید" in f["text"] for f in inv["findings"]), texts)
        self.assertTrue(data["actions"], "the report lists what to do")
        # …and come back, named and with a next step, when switched on.
        from unittest import mock
        with mock.patch("apps.dashboards.insights.SHOW_RECEIVABLES", True):
            data = analyse(self.ceo, self.m5.id)
        inv = next(s for s in data["sections"] if s["key"] == "invoices")
        overdue = next(f for f in inv["findings"] if "سررسید" in f["text"])
        self.assertIn("مشتری بزرگ", _fill(overdue))
        self.assertTrue(overdue.get("action"))

    def test_ask_who_stopped_buying(self):
        r = answer(self.ceo, "کیا دیگه خرید نکردن؟", self.m5.id)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["table"]["rows"][0][0], "مشتری رفته")

    def test_ask_biggest_customers_and_overdue(self):
        r = answer(self.ceo, "بزرگترین مشتریامون کیان", self.m5.id)
        self.assertEqual(r["table"]["rows"][0][0], "مشتری بزرگ")
        r = answer(self.ceo, "بدهی معوق مشتریا", self.m5.id)
        self.assertEqual(r["table"]["rows"][0][0], "مشتری بزرگ")


class FakeSaleTests(InvoiceReadingTests):
    """فروش سوری copied into فروش ۲ is not a sale until it is ruled real."""

    def setUp(self):
        super().setUp()
        from apps.crm.models import Review, SalesInvoice
        from apps.sales2.models import SalesDocument

        day = jalali.to_gregorian(1403, 5, 10)
        self.crm_invoice = SalesInvoice.objects.create(
            code="arpa-fake-1", number="777", issued_at=day, amount_rial=D(50000),
            total_rial=D(50000), review=Review.SUSPECT)
        # What `cutover.sync` makes of it: an ordinary-looking issued invoice.
        SalesDocument.objects.create(
            kind=SalesDocument.Kind.INVOICE, status=SalesDocument.Status.ISSUED,
            external_ref="arpa:arpa-fake-1", customer=self.small, channel="team",
            doc_date=day, net_rial=D(50000), total_rial=D(50000))

    def _month_net(self):
        from apps.dashboards.insights_invoices import Month

        return Month(1403, 5, None).net

    def test_suspect_and_fake_are_left_out(self):
        from apps.crm.models import Review

        # Month 5 without the copy: 9000 + 1000.
        self.assertEqual(self._month_net(), D(10000))
        self.crm_invoice.review = Review.FAKE
        self.crm_invoice.save()
        self.assertEqual(self._month_net(), D(10000))

    def test_ruled_real_counts_at_once(self):
        from apps.crm.models import Review

        self.crm_invoice.review = Review.REAL
        self.crm_invoice.save()
        self.assertEqual(self._month_net(), D(60000))

    def test_biggest_customer_ignores_the_fake_sale(self):
        # 50000 of fake sale would have made «مشتری کوچک» the biggest.
        r = answer(self.ceo, "بزرگترین مشتریامون کیان", self.m5.id)
        self.assertEqual(r["table"]["rows"][0][0], "مشتری بزرگ")

    def test_sister_company_is_not_a_sale(self):
        """«فی ما بین»: whether the invoice or the customer says so."""
        from apps.crm.models import Customer, Review
        from apps.sales2.models import SalesDocument

        self.crm_invoice.review = Review.REAL       # the فروش سوری one now counts
        self.crm_invoice.is_intercompany = True     # …but it went to a sister company
        self.crm_invoice.save()
        self.assertEqual(self._month_net(), D(10000))

        sister = Customer.objects.create(code="sis", name_fa="شرکت خواهر - فی ما بین",
                                         first_contact_at=timezone.now(), is_intercompany=True)
        SalesDocument.objects.create(
            kind=SalesDocument.Kind.INVOICE, status=SalesDocument.Status.ISSUED,
            customer=sister, channel="team", doc_date=jalali.to_gregorian(1403, 5, 12),
            net_rial=D(70000), total_rial=D(70000))
        self.assertEqual(self._month_net(), D(10000))


class ConversationTests(APITestCase):
    def setUp(self):
        self.ceo = User.objects.create_user(username="ceo", password="x", role=Role.EXECUTIVE)
        _month(1403, 5)

    def test_greeting_and_help_are_answered(self):
        self.assertTrue(answer(self.ceo, "سلام")["ok"])
        self.assertIn("بپرسید", answer(self.ceo, "چه کارایی بلدی")["answer"])

    def test_not_understood_still_offers_the_nearest(self):
        r = answer(self.ceo, "یه چیز بی‌ربط")
        self.assertFalse(r["ok"])
        self.assertTrue(r["suggestions"])


class ProductionUnitsTests(APITestCase):
    """Waste % is kg ÷ معادل وزنی across the lines, not an average of row percentages."""

    def setUp(self):
        from apps.production.models import DimMachine, FactProduction
        from apps.sales.models import ApprovalStatus

        self.ceo = User.objects.create_user(username="ceo", password="x", role=Role.EXECUTIVE)
        self.m = _month(1403, 5)
        a = DimMachine.objects.create(code="c1", name_fa="برش ۱", kind="cutting", sort_order=1)
        b = DimMachine.objects.create(code="c2", name_fa="برش ۲", kind="cutting", sort_order=2)
        # Line a: 1000 journal rolls = 159.5 kg; 15.95 kg waste (10٪).
        # Line b: 10000 journal rolls = 1595 kg; 15.95 kg waste (1٪).
        FactProduction.objects.create(period=self.m, machine=a, actual_journal=1000, output_units=2100,
                                      waste_kg=D("15.95"),
                                      active_shifts=1, downtime_breakdown_hours=4,
                                      status=ApprovalStatus.APPROVED)
        FactProduction.objects.create(period=self.m, machine=b, actual_journal=10000, output_units=21000,
                                      waste_kg=D("15.95"),
                                      active_shifts=1, status=ApprovalStatus.APPROVED)

    def test_waste_is_weighed_and_downtime_in_hours(self):
        prod = next(s for s in analyse(self.ceo, self.m.id)["sections"] if s["key"] == "production")
        waste = next(st for st in prod["stats"] if st["label"] == "ضایعات")["value"]["v"]
        # 31.9 kg over 1754.5 kg = 1.818٪ — not (10 + 1) / 2 = 5.5٪.
        self.assertAlmostEqual(waste, 31.9 / 1754.5 * 100, places=2)
        texts = [_fill(f) for f in prod["findings"]]
        self.assertTrue(any("4.0 ساعت خواب" in t and "«خرابی»" in t for t in texts), texts)
        # 4 idle hours of two 8-hour shifts.
        self.assertTrue(any("25.0" in t for t in texts if "ساعت خواب" in t), texts)

    def test_ask_waste_by_line(self):
        r = answer(self.ceo, "ضایعات هر خط", self.m.id)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["table"]["rows"][0][0], "برش ۱")
        self.assertAlmostEqual(r["table"]["rows"][0][1]["v"], 10.0, places=1)


class ReportTests(InvoiceReadingTests):
    """«گزارش بده» is the whole report: every section, then what to do first."""

    def test_report_goes_section_by_section(self):
        r = answer(self.ceo, "گزارش بده", self.m5.id)
        self.assertTrue(r["ok"], r)
        summary = r["groups"][0]["bullets"]
        inv = next(b for b in summary if b["section"] == "فروش — تحلیل فاکتورهای آرپا")
        self.assertIn("مهم‌ترین نکته", inv["text"])
        self.assertEqual(r["groups"][-1]["title"], "سه اقدام اول")
        self.assertTrue(r["open_report"])

    def test_what_customers_bought(self):
        r = answer(self.ceo, "مشتری‌ها چی خریدن؟", self.m5.id)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["table"]["columns"][0], "گروه مشتری")
