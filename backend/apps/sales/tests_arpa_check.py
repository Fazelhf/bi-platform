"""
A salesperson's آرپا invoices beside what was entered for them.

The check is only worth anything if it is exact about what it counts, so the
tests pin each rule: which amount (مبلغ فروش, VAT excluded), which invoices
(no فروش سوری, no sister company, returns netted), which person (the
invoice's بازاریاب = the sheet's column), and which day.
"""
from decimal import Decimal as D

from django.utils import timezone
from rest_framework.test import APITestCase

from apps.accounts.models import ModuleAccess, Role, User
from apps.core import periods
from apps.core.models import DimPeriod
from apps.crm.models import Customer, Review, SalesInvoice
from apps.sales.models import ApprovalStatus, DimEmployee, FactSalesMonthly
from apps.sales.services.arpa_check import agree, status_of

URL = "/api/sales/arpa-check/"


class ArpaCheckTests(APITestCase):
    def setUp(self):
        from django.core.cache import cache

        cache.clear()  # module settings are cached by user id, which tests reuse
        self.month = DimPeriod.objects.create(jalali_year=1405, jalali_month=9)
        periods.backfill_dates(self.month)
        periods.set_grain(self.month, "sales_team", "day")
        self.days = periods.units_of(self.month, "sales_team")
        self.d1, self.d2, self.d3 = self.days[0], self.days[1], self.days[2]

        self.mahsa = DimEmployee.objects.create(code="mahsa", full_name_fa="مهسا")
        self.saba = DimEmployee.objects.create(code="saba", full_name_fa="صبا")
        now = timezone.now()
        self.kian = Customer.objects.create(code="k", name_fa="آقای کیان", first_contact_at=now)
        self.vaezi = Customer.objects.create(code="v", name_fa="آقای واعظی", first_contact_at=now)
        self.sister = Customer.objects.create(code="s", name_fa="آرال رول آریا - فی ما بین",
                                              first_contact_at=now, is_intercompany=True)

        self.ceo = User.objects.create_user(username="ceo", password="x", role=Role.EXECUTIVE)
        self.grant(self.ceo)  # under test: opened per account in «دسترسی‌ها»
        self.client.force_authenticate(self.ceo)
        self._n = 0

    @staticmethod
    def grant(user, allowed=True):
        from apps.accounts import modules

        ModuleAccess.objects.update_or_create(user=user, module="arpa_check",
                                              defaults={"allowed": allowed})
        modules.forget(user.pk)

    def invoice(self, day, amount, customer=None, owner=None, vat=0, **extra):
        self._n += 1
        return SalesInvoice.objects.create(
            code=f"inv-{self._n}", number=str(500 + self._n), issued_at=day.start_date,
            customer=customer or self.kian, owner=owner or self.mahsa,
            amount_rial=D(amount), vat_rial=D(vat), total_rial=D(amount + vat),
            channel="team", **extra,
        )

    def entered(self, day, revenue, employee=None, status=ApprovalStatus.APPROVED):
        return FactSalesMonthly.objects.create(
            period=day, employee=employee or self.mahsa, channel="team",
            revenue_rial=D(revenue), status=status,
        )

    def get(self, employee=None, period=None, **params):
        r = self.client.get(URL, {"employee": (employee or self.mahsa).id,
                                  "period": (period or self.month).id, "channel": "team", **params})
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()

    def day(self, data, day):
        return next(d for d in data["days"] if d["period_id"] == day.id)

    # -- the rule for «agree» -------------------------------------------------
    def test_agree_allows_rounding_not_a_missing_invoice(self):
        self.assertTrue(agree(D(1_000_000_000), D(1_000_000_000)))
        self.assertTrue(agree(D(1_009_000_000), D(1_000_000_000)))   # 0.9%
        self.assertFalse(agree(D(1_020_000_000), D(1_000_000_000)))  # 2%
        self.assertEqual(status_of(D(0), D(0)), "empty")
        self.assertEqual(status_of(D(5), D(0)), "no_invoice")
        self.assertEqual(status_of(D(0), D(5)), "not_entered")

    # -- customers ------------------------------------------------------------
    def test_customers_are_what_arpa_says_this_person_sold(self):
        self.invoice(self.d1, 3_000)
        self.invoice(self.d2, 2_000)
        self.invoice(self.d2, 7_000, customer=self.vaezi)
        self.invoice(self.d2, 9_999, customer=self.vaezi, owner=self.saba)  # someone else's

        data = self.get()
        self.assertEqual(
            [(c["name"], c["invoices"], D(c["amount"])) for c in data["customers"]],
            [("آقای واعظی", 1, D(7_000)), ("آقای کیان", 2, D(5_000))],
        )
        self.assertEqual(D(data["totals"]["arpa"]), D(12_000))
        self.assertEqual(data["totals"]["customers"], 2)

    def test_amount_is_net_sales_without_vat_and_returns_are_netted(self):
        self.invoice(self.d1, 10_000, vat=1_000)
        self.invoice(self.d2, -4_000, kind=SalesInvoice.Kind.RETURN)
        data = self.get()
        kian = data["customers"][0]
        self.assertEqual((D(kian["amount"]), kian["invoices"], kian["returns"]), (D(6_000), 1, 1))

    def test_fake_sales_and_the_sister_company_are_not_sales(self):
        self.invoice(self.d1, 1_000)
        self.invoice(self.d1, 50_000, review=Review.SUSPECT)
        self.invoice(self.d1, 60_000, review=Review.FAKE)
        self.invoice(self.d1, 70_000, customer=self.sister)
        self.invoice(self.d1, 80_000, customer=self.vaezi, is_intercompany=True)
        data = self.get()
        self.assertEqual(D(data["totals"]["arpa"]), D(1_000))
        self.assertEqual(len(self.day(data, self.d1)["invoices"]), 1)

    def test_an_invoice_not_yet_matched_to_a_customer_shows_its_arpa_party(self):
        inv = self.invoice(self.d1, 4_000)
        inv.customer = None
        inv.party_code, inv.party_name = "122336", "زبرجدی - یزد"
        inv.save()
        self.assertEqual(self.get()["customers"][0]["name"], "زبرجدی - یزد")

    # -- day by day -----------------------------------------------------------
    def test_each_day_is_checked_against_that_days_invoices(self):
        self.entered(self.d1, 5_000)          # matches two invoices
        self.invoice(self.d1, 3_000)
        self.invoice(self.d1, 2_000)
        self.entered(self.d2, 9_000)          # ARPA says 6000
        self.invoice(self.d2, 6_000)
        self.entered(self.d3, 4_000)          # no invoice that day
        self.invoice(self.days[4], 8_000)     # invoiced, never entered

        data = self.get()
        states = {d["period_id"]: (d["status"], D(d["entered"]), D(d["arpa"])) for d in data["days"]}
        self.assertEqual(states[self.d1.id], ("match", D(5_000), D(5_000)))
        self.assertEqual(states[self.d2.id], ("diff", D(9_000), D(6_000)))
        self.assertEqual(states[self.d3.id], ("no_invoice", D(4_000), D(0)))
        self.assertEqual(states[self.days[4].id], ("not_entered", D(0), D(8_000)))
        self.assertEqual(len(data["days"]), 4)  # days with nothing on either side are left out
        self.assertEqual(data["counts"], {"match": 1, "diff": 1, "no_invoice": 1, "not_entered": 1})
        self.assertEqual(D(self.day(data, self.d2)["diff"]), D(3_000))
        self.assertEqual([i["number"] for i in self.day(data, self.d1)["invoices"]], ["501", "502"])

    def test_a_day_entered_with_vat_is_a_difference(self):
        self.invoice(self.d1, 4_750, vat=475)
        self.entered(self.d1, 5_225)  # مبلغ برگه, VAT included
        self.assertEqual(self.day(self.get(), self.d1)["status"], "diff")

    def test_banking_and_b2b_are_checked_with_vat(self):
        # Their sheets are entered as «مبلغ برگه»: comparing against the net
        # figure made every day a false ۱۰٪ difference.
        for channel in ("organizational", "b2b"):
            dept = periods.channel_department(channel)
            periods.set_grain(self.month, dept, "day")
            d1, d2 = periods.units_of(self.month, dept)[:2]
            FactSalesMonthly.objects.all().delete()
            SalesInvoice.objects.all().delete()
            self.invoice(d1, 4_750, vat=475)
            self.invoice(d2, -1_000, vat=-100, kind=SalesInvoice.Kind.RETURN)
            FactSalesMonthly.objects.create(period=d1, employee=self.mahsa, channel=channel,
                                            revenue_rial=D(5_225), status=ApprovalStatus.APPROVED)
            data = self.get(channel=channel)
            self.assertTrue(data["with_vat"], channel)
            self.assertEqual(self.day(data, d1)["status"], "match", channel)
            self.assertEqual(D(data["totals"]["arpa"]), D(5_225 - 1_100), channel)
            self.assertEqual(D(data["customers"][0]["amount"]), D(4_125), channel)
        self.assertFalse(self.get()["with_vat"])  # همکار stays net

    def test_only_this_persons_column_is_compared(self):
        self.entered(self.d1, 5_000)
        self.entered(self.d1, 99_000, employee=self.saba)
        self.invoice(self.d1, 5_000)
        self.assertEqual(self.day(self.get(), self.d1)["status"], "match")

    def test_unapproved_days_are_checked_and_marked(self):
        self.entered(self.d1, 5_000, status=ApprovalStatus.DRAFT)
        self.invoice(self.d1, 5_000)
        d = self.day(self.get(), self.d1)
        self.assertEqual((d["status"], d["approved"]), ("match", False))

    def test_same_buyer_same_amount_same_day_is_pointed_at(self):
        self.invoice(self.d1, 14_000)
        self.invoice(self.d1, 14_000)
        self.invoice(self.d1, 2_000)
        flags = [i["maybe_duplicate"] for i in self.day(self.get(), self.d1)["invoices"]]
        self.assertEqual(flags, [True, True, False])

    def test_a_single_day_reads_just_that_day(self):
        self.invoice(self.d1, 1_000)
        self.invoice(self.d2, 2_000)
        data = self.get(period=self.d2)
        self.assertEqual(D(data["totals"]["arpa"]), D(2_000))
        self.assertEqual([d["period_id"] for d in data["days"]], [self.d2.id])

    # -- who may look -----------------------------------------------------------
    def test_a_rep_sees_only_their_own(self):
        rep = User.objects.create_user(username="rep", password="x", role="operator",
                                       department="sales_team")
        self.mahsa.user = rep
        self.mahsa.save()
        self.grant(rep)
        self.client.force_authenticate(rep)
        own = self.client.get(URL, {"employee": self.mahsa.id, "period": self.month.id, "channel": "team"})
        other = self.client.get(URL, {"employee": self.saba.id, "period": self.month.id, "channel": "team"})
        self.assertEqual((own.status_code, other.status_code), (200, 403))

    def test_another_departments_channel_is_refused(self):
        mgr = User.objects.create_user(username="org", password="x", role="manager",
                                       department="sales_org")
        self.grant(mgr)
        self.client.force_authenticate(mgr)
        r = self.client.get(URL, {"employee": self.mahsa.id, "period": self.month.id, "channel": "team"})
        self.assertEqual(r.status_code, 403)

    def test_a_chart_bar_finds_the_person_by_name(self):
        self.invoice(self.d1, 3_000)
        r = self.client.get(URL, {"employee": "مهسا", "period": self.month.id, "channel": "team"})
        self.assertEqual((r.status_code, r.json()["employee"]["id"]), (200, self.mahsa.id))

    def test_a_shared_name_is_refused_unless_one_is_on_the_channel(self):
        twin = DimEmployee.objects.create(code="mahsa-2", full_name_fa="مهسا")
        params = {"employee": "مهسا", "period": self.month.id, "channel": "team"}
        self.assertEqual(self.client.get(URL, params).status_code, 400)
        self.entered(self.d1, 1_000, employee=twin)
        self.assertEqual(self.client.get(URL, params).json()["employee"]["id"], twin.id)

    # -- a feature under test: off unless opened -------------------------------
    def test_off_by_default_even_for_the_ceo_and_the_channel_manager(self):
        params = {"employee": self.mahsa.id, "period": self.month.id, "channel": "team"}
        ceo2 = User.objects.create_user(username="ceo2", password="x", role=Role.EXECUTIVE)
        mgr = User.objects.create_user(username="tm", password="x", role="manager", department="sales_team")
        for user in (ceo2, mgr):
            self.client.force_authenticate(user)
            self.assertEqual(self.client.get(URL, params).status_code, 403, user.username)
            self.assertFalse(self.client.get("/api/auth/me/").json()["modules"]["arpa_check"])

    def test_the_system_administrator_has_it_and_a_grant_opens_it(self):
        from apps.accounts import modules

        admin = User.objects.create_user(username="adm", password="x", role="admin")
        mgr = User.objects.create_user(username="tm", password="x", role="manager", department="sales_team")
        self.assertTrue(modules.has(admin, "arpa_check"))
        self.assertFalse(modules.has(mgr, "arpa_check"))
        self.grant(mgr)
        mgr = User.objects.get(pk=mgr.pk)
        self.assertTrue(modules.has(mgr, "arpa_check"))
        self.client.force_authenticate(mgr)
        r = self.client.get(URL, {"employee": self.mahsa.id, "period": self.month.id, "channel": "team"})
        self.assertEqual(r.status_code, 200)

    def test_closing_it_again_shuts_it(self):
        self.grant(self.ceo, allowed=False)
        r = self.client.get(URL, {"employee": self.mahsa.id, "period": self.month.id, "channel": "team"})
        self.assertEqual(r.status_code, 403)

    def test_bad_input_is_a_readable_400(self):
        for params in ({"period": self.month.id}, {"employee": 99999, "period": self.month.id},
                       {"employee": self.mahsa.id, "period": "x"}):
            self.assertEqual(self.client.get(URL, params).status_code, 400)
