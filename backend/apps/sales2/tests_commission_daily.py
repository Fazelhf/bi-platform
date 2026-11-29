"""اکسل پورسانت → گزارش روزانه‌ی فروش: per salesperson and «تاريخ برگه»."""
from datetime import date
from decimal import Decimal
from io import BytesIO

from django.contrib.auth import get_user_model
from openpyxl import Workbook
from rest_framework.test import APITestCase

from apps.core import periods
from apps.core.models import DimPeriod
from apps.crm.models import SalesInvoice
from apps.sales.models import DimEmployee, EmployeeChannel, FactSalesMonthly

HEAD = ["تاریخ پیش فاکتور", "نوع لیست قیمت", "تاريخ برگه", "شماره برگه", "نام طرف حساب", "نام کالا",
        "تعداد", "في", "مبلغ خالص", "ماليات"]


def workbook(sheets: dict) -> BytesIO:
    wb = Workbook()
    wb.remove(wb.active)
    for title, rows in sheets.items():
        ws = wb.create_sheet(title)
        ws.append(["اطلاعات فاکتور"])
        ws.append(HEAD)
        for day, number, buyer, net in rows:
            ws.append(["1405/07/20", None, day, number, buyer, "79 - 36 - ساده", 10, 1, net, 0])
        ws.append([None] * 8 + [None, None])  # the workbook's empty formula rows
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    buf.name = "آبان.xlsx"
    return buf


class CommissionDailyImportTests(APITestCase):
    def setUp(self):
        self.month = DimPeriod.objects.create(jalali_year=1405, jalali_month=8)
        periods.backfill_dates(self.month)
        periods.set_grain(self.month, "sales_team", "day")
        self.day1, self.day2 = periods.units_of(self.month, "sales_team")[:2]
        self.mahdis = DimEmployee.objects.create(code="e-m", full_name_fa="مهدیس مومنی")
        self.saba = DimEmployee.objects.create(code="e-s", full_name_fa="صبا موسوی")
        for e in (self.mahdis, self.saba):
            EmployeeChannel.objects.create(employee=e, channel="team")
        # An old customer: bought in مهر.
        SalesInvoice.objects.create(code="inv-old", number="1", party_name="عباس جوانمردي فرد",
                                    issued_at=date(2026, 10, 1))
        self.manager = get_user_model().objects.create_user(
            "cd_mgr", password="Pass-12345!", role="manager", department="sales_team")
        self.client.force_authenticate(self.manager)

    def run_import(self, sheets, confirm=False):
        data = {"file": workbook(sheets), "action": "draft"}
        if confirm:
            data["confirm"] = "1"
        return self.client.post("/api/imports/commission-daily/run/", data, format="multipart")

    def test_sums_net_counts_invoices_and_tells_new_from_old(self):
        sheets = {
            "مهدیس": [
                ("1405/08/01", 505, "عباس جوانمردی فرد", 1_000_000),   # old (ي/ی folded)
                ("1405/08/01", 505, "عباس جوانمردی فرد", 500_000),     # same invoice, second line
                ("1405/08/01", 506, "اورامان سنندج", 200_000),          # new
                ("1405/08/02", 507, "اورامان سنندج", 300_000),          # bought yesterday: old now
            ],
            "صبا": [("1405/08/02", 600, "اشکان زندی", 700_000)],
        }
        r = self.run_import(sheets)
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["counts"], {"new": 3, "changed": 0, "same": 0, "error": 0})
        self.assertEqual(r.data["columns"][:2], ["تاریخ", "کارشناس"])
        self.assertFalse(FactSalesMonthly.objects.exists())  # preview writes nothing

        self.run_import(sheets, confirm=True)
        d1 = FactSalesMonthly.objects.get(period=self.day1, employee=self.mahdis)
        self.assertEqual((d1.revenue_rial, d1.invoice_count, d1.active_customers, d1.new_customers),
                         (Decimal(1_700_000), 2, 2, 1))
        d2 = FactSalesMonthly.objects.get(period=self.day2, employee=self.mahdis)
        self.assertEqual((d2.revenue_rial, d2.invoice_count, d2.active_customers, d2.new_customers),
                         (Decimal(300_000), 1, 1, 0))
        s2 = FactSalesMonthly.objects.get(period=self.day2, employee=self.saba)
        self.assertEqual(s2.new_customers, 1)

        # Uploading the same file again replaces, never doubles.
        r = self.run_import(sheets, confirm=True)
        self.assertEqual(r.data["counts"]["same"], 3)
        self.assertEqual(FactSalesMonthly.objects.get(period=self.day1, employee=self.mahdis).revenue_rial,
                         Decimal(1_700_000))

    def test_a_look_alike_name_counts_as_old_and_is_listed(self):
        r = self.run_import({"مهدیس": [("1405/08/01", 1, "عباس جوانمردی فرد.", 100)]})
        row = r.data["rows"][0]
        self.assertEqual(row["values"]["تعداد مشتری جدید"], 0)
        self.assertIn("شبیه مشتری قدیمی", row["message"])

    def test_a_sheet_not_named_after_a_salesperson_is_refused(self):
        r = self.run_import({"کسی دیگر": [("1405/08/01", 1, "x", 100)]})
        self.assertEqual(r.data["counts"]["error"], 1)
        self.assertIn("کارشناس", r.data["rows"][0]["message"])
