"""
The sales Excel: the whole channel for its manager and the CEO, a کارشناس's
own figures for a کارشناس, nothing for another department.
"""
from decimal import Decimal
from io import BytesIO

from django.contrib.auth import get_user_model
from openpyxl import load_workbook
from rest_framework.test import APITestCase

from apps.core.models import DimPeriod, PeriodKind
from apps.sales.models import (
    ApprovalStatus,
    DimEmployee,
    DimTeam,
    FactSalesMonthly,
    SalesChannel,
    SalesTarget,
)


class SalesExportTests(APITestCase):
    def setUp(self):
        User = get_user_model()
        self.month = DimPeriod.objects.create(jalali_year=1405, jalali_month=7)
        weeks = [
            DimPeriod.objects.create(jalali_year=1405, jalali_month=7, kind=PeriodKind.WEEK,
                                     parent=self.month, seq=i)
            for i in (1, 2)
        ]
        team = DimTeam.objects.create(code="exp-t", name_fa="تیم شمال")
        self.op_user = User.objects.create_user(
            "exp_op", password="x", role="operator", department="sales_team")
        self.me = DimEmployee.objects.create(code="exp-1", full_name_fa="کارشناس یکم", team=team,
                                             user=self.op_user)
        self.other = DimEmployee.objects.create(code="exp-2", full_name_fa="همکار دوم", team=team)
        for week, mine, theirs in zip(weeks, (100, 300), (500, 700)):
            for emp, revenue in ((self.me, mine), (self.other, theirs)):
                FactSalesMonthly.objects.create(
                    period=week, employee=emp, channel=SalesChannel.TEAM,
                    revenue_rial=Decimal(revenue), profit_rial=Decimal(revenue) / 10,
                    invoice_count=2, calls=4, proforma_issued_rial=Decimal(revenue) * 2,
                    status=ApprovalStatus.APPROVED,
                )
        # Waiting rows are listed in «جزئیات» but never counted.
        FactSalesMonthly.objects.filter(period=weeks[1], employee=self.other).update(
            status=ApprovalStatus.SUBMITTED)
        SalesTarget.objects.create(period=self.month, channel=SalesChannel.TEAM,
                                   employee=self.me, target_rial=800)

        self.manager = User.objects.create_user(
            "exp_mgr", password="x", role="manager", department="sales_team")
        self.b2b_mgr = User.objects.create_user(
            "exp_b2b", password="x", role="manager", department="sales_b2b")
        self.ceo = User.objects.create_user("exp_ceo", password="x", role="executive")

    def download(self, user, channel="team"):
        self.client.force_authenticate(user)
        return self.client.get(f"/api/executive/export/?period={self.month.id}&section={channel}")

    def workbook(self, user, channel="team"):
        res = self.download(user, channel)
        self.assertEqual(res.status_code, 200, getattr(res, "data", None))
        return load_workbook(BytesIO(res.content))

    def names(self, wb):
        ws = wb["فروشندگان"]
        return {c.value for c in ws["A"] if c.value in {"کارشناس یکم", "همکار دوم"}}

    def test_the_manager_gets_the_whole_channel_with_charts(self):
        wb = self.workbook(self.manager)
        for name in ("خلاصه", "فروشندگان", "قیف فروش", "روند", "تیم‌ها", "استان‌ها", "شاخص‌ها",
                     "جزئیات", "راهنما"):
            self.assertIn(name, wb.sheetnames)
        self.assertEqual(self.names(wb), {"کارشناس یکم", "همکار دوم"})
        # Approved only: 100+300 for me, 500 for the colleague (700 is waiting).
        summary = wb["خلاصه"]
        values = [c.value for row in summary.iter_rows() for c in row]
        self.assertIn(900.0, values)
        self.assertTrue(summary._charts)
        # The waiting row is still in the details, marked as such.
        details = [c.value for row in wb["جزئیات"].iter_rows() for c in row]
        self.assertIn("منتظر تأیید", details)

    def test_an_expert_gets_their_own_figures_only(self):
        wb = self.workbook(self.op_user)
        self.assertEqual(self.names(wb), {"کارشناس یکم"})
        for name in ("تیم‌ها", "استان‌ها", "شاخص‌ها"):
            self.assertNotIn(name, wb.sheetnames)
        details = {c.value for c in wb["جزئیات"]["B"]}
        self.assertNotIn("همکار دوم", details)
        values = [c.value for row in wb["خلاصه"].iter_rows() for c in row]
        self.assertIn(400.0, values)   # 100 + 300
        self.assertIn(50.0, values)    # 400 of an 800 plan

    def test_another_department_is_refused(self):
        self.assertEqual(self.download(self.b2b_mgr).status_code, 403)

    def test_the_ceo_gets_every_channel(self):
        for channel in ("team", "organizational", "b2b"):
            self.workbook(self.ceo, channel)
