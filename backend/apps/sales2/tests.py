"""
فروش ۲ tests.

What has to hold:

* **Who may look.** Admins only — a sales manager must get 403, not an empty list.
* **Paper does not move.** Numbers are handed out at issue and only then; an
  issued document refuses edits; its totals match its lines.
* **The checks bite.** A sale below cost cannot be issued without a written
  reason; nor can one past the customer's credit limit.
* **The chain holds.** A proforma converts once; a return cannot give back
  more than was sold; a delivery cannot ship more than was invoiced; a
  bounced cheque re-opens the invoices it paid.
"""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.crm.models import Customer, Product
from apps.sales2.models import (
    AccountingCost, CustomerAccount, PriceListItem, ProductProfile, Receipt, SalesDocument,
)

from io import BytesIO  # noqa: E402

URL = "/api/sales2"


def _user(username, **kw):
    return get_user_model().objects.create_user(username=username, password="pw12345!", **kw)


class Sales2Base(APITestCase):
    def setUp(self):
        from django.core.cache import cache

        cache.clear()  # module settings are cached by user id, which tests reuse
        self.admin = _user("root", role="admin")
        self.client.force_authenticate(self.admin)
        self.customer = Customer.objects.create(
            code="c1", name_fa="شرکت الف", national_id="10100000001",
            first_contact_at=timezone.now(),
        )
        # A non-roll product: priced from a fixed list price, costed by month.
        self.roll = Product.objects.create(code="p1", name_fa="رول ۵۷")
        ProductProfile.objects.create(product=self.roll, min_price_rial=800)
        PriceListItem.objects.create(product=self.roll, jalali_year=1400, jalali_month=1, price_rial=1000)
        AccountingCost.objects.create(product=self.roll, grammage=0, cost_rial=700,
                                      jalali_year=1400, jalali_month=1)

    class _Resp:
        def __init__(self, status_code, data):
            self.status_code, self.data = status_code, data

    def receipt(self, payload, fmt="json"):
        """Record a receipt and have finance confirm it, as the real flow does."""
        r = self.client.post(f"{URL}/receipts/", payload, format=fmt)
        if r.status_code != 201:
            return r
        self.client.post(f"{URL}/finance/receipts/{r.data['id']}/review/", {"confirm": True}, format="json")
        return self._Resp(201, self.client.get(f"{URL}/receipts/{r.data['id']}/").data)

    def make(self, kind="invoice", qty=10, price=1000, discount=0, issue=True, reason=""):
        r = self.client.post(f"{URL}/documents/", {
            "kind": kind, "customer": self.customer.id, "is_official": True,
            "lines": [{"product": self.roll.id, "quantity": qty,
                       "unit_price_rial": price, "discount_pct": discount}],
        }, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        doc = r.data
        if issue:
            r = self.client.post(f"{URL}/documents/{doc['id']}/issue/",
                                 {"override_reason": reason}, format="json")
            self.assertEqual(r.status_code, 200, r.data)
            doc = r.data
        return doc

    def assertUndelivered(self, expected):
        """`undelivered_count` answers for the set what `delivery_state` says one by one."""
        from apps.sales2 import services
        from apps.sales2.models import SalesDocument

        inv = SalesDocument.objects.filter(kind="invoice", status="issued")
        self.assertEqual(sum(services.delivery_state(d) != "full" for d in inv), expected)
        self.assertEqual(services.undelivered_count(inv), expected)


class AccessTests(Sales2Base):
    def test_sales_manager_is_refused(self):
        self.client.force_authenticate(_user("mgr", role="manager", department="sales_team"))
        self.assertEqual(self.client.get(f"{URL}/documents/").status_code, 403)

    def test_ceo_opens_it_like_an_admin_unless_closed(self):
        # The CEO opens the panel, and so فروش ۲, like an administrator —
        # until «دسترسی‌ها» closes it for them.
        from apps.accounts.models import ModuleAccess

        ceo = _user("ceo", role="executive")
        self.client.force_authenticate(ceo)
        self.assertEqual(self.client.get(f"{URL}/summary/").status_code, 200)
        ModuleAccess.objects.create(user=ceo, module="sales2", allowed=False)
        from apps.accounts.modules import forget

        forget(ceo.pk)
        self.client.force_authenticate(type(ceo).objects.get(pk=ceo.pk))
        self.assertEqual(self.client.get(f"{URL}/summary/").status_code, 403)

    def test_manager_without_the_module_is_refused(self):
        self.client.force_authenticate(_user("mgr", role="manager", department="sales_team"))
        self.assertEqual(self.client.get(f"{URL}/summary/").status_code, 403)


class DocumentTests(Sales2Base):
    def test_totals_and_vat(self):
        doc = self.make(qty=10, price=1000, discount=10, issue=False)
        self.assertEqual(Decimal(doc["net_rial"]), 9000)
        self.assertEqual(Decimal(doc["vat_rial"]), 900)
        self.assertEqual(Decimal(doc["total_rial"]), 9900)
        self.assertEqual(doc["number"], "")

    def test_number_only_on_issue_and_sequential(self):
        a = self.make()
        self.make(issue=False)  # an abandoned draft must not burn a number
        b = self.make()
        self.assertTrue(a["number"].startswith("INV-"))
        self.assertEqual(int(b["number"][-4:]), int(a["number"][-4:]) + 1)
        self.assertEqual(a["customer_name"], "شرکت الف")

    def test_issued_document_is_frozen(self):
        doc = self.make()
        r = self.client.patch(f"{URL}/documents/{doc['id']}/", {"note": "x"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.client.delete(f"{URL}/documents/{doc['id']}/").status_code, 400)

    def test_loss_needs_a_reason(self):
        draft = self.make(price=600, issue=False)
        r = self.client.post(f"{URL}/documents/{draft['id']}/issue/", {}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertTrue(r.data["needs_reason"])
        self.assertIn("loss", [c["code"] for c in r.data["checks"]])
        r = self.client.post(f"{URL}/documents/{draft['id']}/issue/",
                             {"override_reason": "حراج آخر سال"}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data["override_reason"], "حراج آخر سال")

    def test_unknown_cost_is_a_warning_not_a_pass(self):
        AccountingCost.objects.filter(product=self.roll).delete()
        draft = self.make(price=10, issue=False)
        r = self.client.post(f"{URL}/documents/{draft['id']}/check/")
        codes = {c["code"]: c["level"] for c in r.data["checks"]}
        self.assertEqual(codes["no_cost"], "block")  # issues only with a written reason

    def test_credit_limit_blocks(self):
        CustomerAccount.objects.create(customer=self.customer, credit_limit_rial=15000)
        self.make()  # 11,000 owed
        draft = self.make(issue=False)
        r = self.client.post(f"{URL}/documents/{draft['id']}/issue/", {}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("credit", [c["code"] for c in r.data["checks"]])

class ChainTests(Sales2Base):
    def test_delivery_caps_at_invoiced(self):
        inv = self.make(qty=10)
        d = self.client.post(f"{URL}/deliveries/", {
            "invoice": inv["id"], "delivery_date": str(date.today()),
        }, format="json").data
        self.assertEqual(Decimal(d["lines"][0]["quantity"]), 10)
        line_id = d["lines"][0]["invoice_line"]
        self.client.patch(f"{URL}/deliveries/{d['id']}/", {
            "lines": [{"invoice_line": line_id, "quantity": 6}]}, format="json")
        self.assertEqual(self.client.post(f"{URL}/deliveries/{d['id']}/issue/").status_code, 200)
        d2 = self.client.post(f"{URL}/deliveries/", {
            "invoice": inv["id"], "delivery_date": str(date.today()),
            "lines": [{"invoice_line": line_id, "quantity": 5}],
        }, format="json").data
        self.assertEqual(self.client.post(f"{URL}/deliveries/{d2['id']}/issue/").status_code, 400)
        detail = self.client.get(f"{URL}/documents/{inv['id']}/").data
        self.assertEqual(detail["delivery_state"], "partial")
        self.assertUndelivered(1)
        # An invoice with goods out cannot simply be cancelled.
        r = self.client.post(f"{URL}/documents/{inv['id']}/cancel/", {"reason": "x"}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_receipt_allocates_and_bounced_cheque_reopens(self):
        inv = self.make(qty=10)  # 11,000
        r = self.receipt({
            "customer": self.customer.id, "received_on": str(date.today()),
            "method": "cheque", "amount_rial": 11000, "cheque_no": "123",
            "cheque_due_date": str(date.today() + timedelta(days=30)),
        })
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(r.data["cheque_status"], "in_hand")
        detail = self.client.get(f"{URL}/documents/{inv['id']}/").data
        self.assertTrue(detail["settlement_state"]["is_settled"])
        bal = self.client.get(f"{URL}/customers/{self.customer.id}/").data["balance"]
        self.assertEqual(Decimal(bal["balance_rial"]), 0)
        self.assertEqual(Decimal(bal["exposure_rial"]), 11000)  # the cheque is still a promise

        self.client.post(f"{URL}/receipts/{r.data['id']}/cheque-status/",
                         {"cheque_status": "bounced"}, format="json")
        detail = self.client.get(f"{URL}/documents/{inv['id']}/").data
        self.assertFalse(detail["settlement_state"]["is_settled"])
        bal = self.client.get(f"{URL}/customers/{self.customer.id}/").data["balance"]
        self.assertEqual(Decimal(bal["balance_rial"]), 11000)

    def test_sales_list_nets_returns(self):
        inv = self.make(qty=10)
        ret = self.client.post(f"{URL}/documents/{inv['id']}/make-return/",
                               {"type": "undelivered"}, format="json").data
        self.client.post(f"{URL}/documents/{ret['id']}/issue/", {}, format="json")
        data = self.client.get(f"{URL}/sales-list/").data
        self.assertEqual(Decimal(data["totals"]["net_rial"]), 0)
        resp = self.client.get(f"{URL}/sales-list/export/")
        self.assertEqual(resp.status_code, 200)


class ReceivablesTests(Sales2Base):
    """مطالبات, and the rule that an unregistered cheque lapses after 48 hours."""

    def cheque(self, amount, registered=False):
        r = self.receipt({
            "customer": self.customer.id, "received_on": str(date.today()),
            "method": "cheque", "amount_rial": amount, "cheque_no": "1",
            "cheque_due_date": str(date.today() + timedelta(days=30)),
            "sayad_registered": registered,
        })
        self.assertEqual(r.status_code, 201, r.data)
        return r.data

    def row(self):
        data = self.client.get(f"{URL}/receivables/").data
        return {k: Decimal(v) for k, v in data["rows"][0].items() if k.endswith("_rial")}

    def test_buckets(self):
        self.make(qty=10)  # 11,000 due
        self.receipt({
            "customer": self.customer.id, "received_on": str(date.today()),
            "method": "cash", "amount_rial": 1000,
        })
        self.cheque(3000, registered=True)
        self.cheque(4000)
        row = self.row()
        self.assertEqual(row["due_rial"], 11000)
        self.assertEqual(row["cash_rial"], 1000)
        self.assertEqual(row["cheque_registered_rial"], 3000)
        self.assertEqual(row["cheque_unregistered_rial"], 4000)
        self.assertEqual(row["unpaid_rial"], 3000)

    def test_unregistered_cheque_lapses_after_48_hours(self):
        inv = self.make(qty=10)
        c = self.cheque(11000)
        self.assertTrue(self.client.get(f"{URL}/documents/{inv['id']}/").data["settlement_state"]["is_settled"])
        Receipt.objects.filter(pk=c["id"]).update(created_at=timezone.now() - timedelta(hours=49))

        row = self.row()
        self.assertEqual(row["cheque_unregistered_rial"], 0)  # gone from مطالبات entirely
        self.assertEqual(row["unpaid_rial"], 11000)
        self.assertFalse(self.client.get(f"{URL}/documents/{inv['id']}/").data["settlement_state"]["is_settled"])
        self.assertTrue(self.client.get(f"{URL}/receipts/{c['id']}/").data["is_lapsed"])

        # Registered late, it is a cheque again and pays the invoice again.
        r = self.client.post(f"{URL}/receipts/{c['id']}/sayad/", {"registered": True}, format="json")
        self.assertEqual(r.status_code, 200)
        row = self.row()
        self.assertEqual(row["cheque_registered_rial"], 11000)
        self.assertEqual(row["unpaid_rial"], 0)

    def test_registered_cheque_never_lapses(self):
        self.make(qty=10)
        c = self.cheque(11000, registered=True)
        Receipt.objects.filter(pk=c["id"]).update(created_at=timezone.now() - timedelta(days=10))
        self.assertEqual(self.row()["unpaid_rial"], 0)


class PricingAndCommissionTests(Sales2Base):
    """The price workbook's formula, and finance's commission sheet."""

    def setUp(self):
        super().setUp()
        from apps.sales2.models import AccountingCost, PriceSheet, PriceSheetRow

        self.r79 = Product.objects.create(code="p79", name_fa="79 - 36 - ساده")
        ProductProfile.objects.create(product=self.r79, width_mm=79, length_m=36)
        sheet = PriceSheet.objects.create(name="رسمی 55", grammage=55, is_official=True, base_fi_rial=209000,
                                          jalali_year=1400, jalali_month=1)
        PriceSheetRow.objects.create(sheet=sheet, width_mm=79, length_m=36, cut_fee_rial=50000, print_fee_rial=30000)
        AccountingCost.objects.create(product=self.r79, grammage=55, cost_rial=616788, jalali_year=1400, jalali_month=1)
        self.today = timezone.localdate()

    def invoice(self, price, qty=100, grammage=55):
        r = self.client.post(f"{URL}/documents/", {
            "kind": "invoice", "customer": self.customer.id, "is_official": True,
            "salesperson": None,
            "lines": [{"product": self.r79.id, "grammage": grammage, "quantity": qty, "unit_price_rial": price}],
        }, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        return r.data

    def test_formula_matches_the_workbook(self):
        # 79 × 36 × 209,000 × 103% ÷ 1000 + 50,000 = 662,227.88
        q = self.client.get(f"{URL}/quote/", {"product": self.r79.id, "grammage": 55, "quantity": 200}).data
        self.assertEqual(Decimal(q["price_rial"]), 662228)
        self.assertEqual(Decimal(q["cost_rial"]), 616788)
        q10 = self.client.get(f"{URL}/quote/", {"product": self.r79.id, "grammage": 55, "quantity": 10}).data
        self.assertEqual(Decimal(q10["price_rial"]), round(Decimal("662227.88") * Decimal("1.06")))

    def test_roll_needs_a_grammage(self):
        d = self.invoice(655000, grammage=None)
        r = self.client.post(f"{URL}/documents/{d['id']}/issue/", {}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("grammage", [c["code"] for c in r.data["checks"]])

    def test_commission_tier_paid_share_and_freeze(self):
        from apps.core import jalali

        d = self.invoice(655000)  # 6.2% over 616,788 → 0.75%
        d = self.client.post(f"{URL}/documents/{d['id']}/issue/", {}, format="json").data
        self.assertEqual(Decimal(d["lines"][0]["unit_cost_rial"]), 616788)
        total = Decimal(d["total_rial"])  # 72,050,000 with VAT
        self.receipt({
            "customer": self.customer.id, "received_on": str(self.today), "method": "cash",
            "amount_rial": str(total / 2),
        })
        jy, jm, _ = jalali.from_gregorian(self.today)
        sheet = self.client.get(f"{URL}/commission/", {"year": jy, "month": jm}).data
        line = sheet["rows"][0]
        self.assertEqual(Decimal(line["rate_pct"]), Decimal("0.75"))
        self.assertEqual(Decimal(line["commission_net_rial"]), Decimal("65500000") * Decimal("0.0075"))
        self.assertEqual(Decimal(line["commission_paid_rial"]), (total / 2 * Decimal("0.0075")).quantize(Decimal(1)))
        self.assertEqual(Decimal(line["commission_pending_rial"]), (total / 2 * Decimal("0.0075")).quantize(Decimal(1)))

        # A hand-set rate needs a reason, and wins over the table.
        r = self.client.post(f"{URL}/commission/override/", {"line": line["line"], "rate_pct": "1.5"}, format="json")
        self.assertEqual(r.status_code, 400)
        r = self.client.post(f"{URL}/commission/override/",
                             {"line": line["line"], "rate_pct": "1.5", "reason": "مشتری استراتژیک"}, format="json")
        self.assertEqual(Decimal(r.data["rows"][0]["rate_pct"]), Decimal("1.5"))

        # Approval freezes the month: later payments no longer move it.
        self.client.post(f"{URL}/commission/approve/", {"year": jy, "month": jm}, format="json")
        before = self.client.get(f"{URL}/commission/", {"year": jy, "month": jm}).data["rows"][0]["commission_paid_rial"]
        self.receipt({
            "customer": self.customer.id, "received_on": str(self.today), "method": "cash",
            "amount_rial": str(total / 2),
        })
        after = self.client.get(f"{URL}/commission/", {"year": jy, "month": jm}).data
        self.assertEqual(after["status"], "approved")
        self.assertEqual(after["rows"][0]["commission_paid_rial"], before)
        r = self.client.post(f"{URL}/commission/override/",
                             {"line": line["line"], "rate_pct": "2", "reason": "x"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.client.get(f"{URL}/commission/export/", {"year": jy, "month": jm}).status_code, 200)

    def test_tier_table_matches_finance(self):
        from apps.sales2.commission import tier_rate
        from apps.sales2.models import CommissionTier

        tiers = list(CommissionTier.objects.all())
        for margin, rate in [("2.2", "0"), ("2.95", "0.5"), ("4.9", "0.5"), ("6.2", "0.75"),
                             ("8.8", "1"), ("9.3", "1.25"), ("13", "1.5"), ("16.5", "2"), ("-3", "0")]:
            self.assertEqual(tier_rate(Decimal(margin), tiers), Decimal(rate), margin)


class MonthlyCostTests(Sales2Base):
    """فی حسابداری by month: a new month never rewrites an old one."""

    def setUp(self):
        super().setUp()
        from apps.sales2.models import AccountingCost

        self.r57 = Product.objects.create(code="p57", name_fa="57 - 16 - ساده")
        ProductProfile.objects.create(product=self.r57, width_mm=57, length_m=16)
        AccountingCost.objects.create(product=self.r57, grammage=48, cost_rial=200000,
                                      jalali_year=1405, jalali_month=5)
        AccountingCost.objects.create(product=self.r57, grammage=48, cost_rial=220000,
                                      jalali_year=1405, jalali_month=7)

    def test_cost_in_force_by_month(self):
        from apps.core import jalali
        from apps.sales2.pricing import accounting_cost

        on = lambda m, d=10: jalali.to_gregorian(1405, m, d)  # noqa: E731
        self.assertIsNone(accounting_cost(self.r57, 48, on(4)))
        self.assertEqual(accounting_cost(self.r57, 48, on(5)), 200000)
        self.assertEqual(accounting_cost(self.r57, 48, on(6)), 200000)  # carried forward
        self.assertEqual(accounting_cost(self.r57, 48, on(8)), 220000)

    def _xlsx(self, rows):
        from io import BytesIO

        from django.core.files.uploadedfile import SimpleUploadedFile
        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active
        ws.append(["نام کالا", "گرماژ", "فی"])
        for r in rows:
            ws.append(r)
        buf = BytesIO()
        wb.save(buf)
        return SimpleUploadedFile("costs.xlsx", buf.getvalue())

    def test_import_preview_then_confirm(self):
        from apps.sales2.models import AccountingCost

        rows = [["57 - 16 - ساده", 48, 230000], ["ناشناخته - 1", None, 5000]]
        r = self.client.post(f"{URL}/accounting-costs/import/",
                             {"file": self._xlsx(rows), "year": 1405, "month": 8}, format="multipart")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["counts"]["changed"], 1)
        self.assertEqual(r.data["rows"][0]["previous_rial"], "220000")
        self.assertEqual(len(r.data["unknown"]), 1)
        self.assertFalse(AccountingCost.objects.filter(jalali_month=8).exists())  # preview writes nothing

        r = self.client.post(f"{URL}/accounting-costs/import/",
                             {"file": self._xlsx(rows), "year": 1405, "month": 8, "confirm": "1"},
                             format="multipart")
        self.assertEqual(r.data["written"], 1)
        self.assertEqual(AccountingCost.objects.get(jalali_month=8).cost_rial, 230000)
        # Earlier months untouched.
        self.assertEqual(AccountingCost.objects.get(jalali_month=7).cost_rial, 220000)


class CycleTests(Sales2Base):
    """docs/sales2-cycle-spec.md §8 — one test per scenario, numbered alike."""

    def issue(self, doc_id, reason=""):
        return self.client.post(f"{URL}/documents/{doc_id}/issue/", {"override_reason": reason}, format="json")

    def convert(self, pf_id):
        return self.client.post(f"{URL}/documents/{pf_id}/convert/")

    def set_qty(self, doc, qty, price=None):
        ln = doc["lines"][0]
        return self.client.patch(f"{URL}/documents/{doc['id']}/", {"lines": [{
            "product": ln["product"], "source_line": ln["source_line"], "quantity": qty,
            "unit_price_rial": price if price is not None else ln["unit_price_rial"],
        }]}, format="json").data

    def pf_line(self, pf_id):
        return self.client.get(f"{URL}/documents/{pf_id}/").data

    def deliver(self, inv, qty):
        d = self.client.post(f"{URL}/deliveries/", {
            "invoice": inv["id"], "delivery_date": str(date.today()),
            "lines": [{"invoice_line": inv["lines"][0]["id"], "quantity": qty}],
        }, format="json").data
        return d, self.client.post(f"{URL}/deliveries/{d['id']}/issue/", {}, format="json")

    def ret(self, inv, qty, kind="goods", reason=""):
        r = self.client.post(f"{URL}/documents/{inv['id']}/make-return/", {"type": kind}, format="json")
        if r.status_code != 200:
            return r
        return self.issue(self.set_qty(r.data, qty)["id"], reason)

    # 1 · partial conversion, then the rest, then nothing left
    def test_01_partial_then_full(self):
        pf = self.make(kind="proforma", qty=1000)
        inv = self.convert(pf["id"]).data
        self.assertEqual(Decimal(inv["lines"][0]["quantity"]), 1000)
        self.assertEqual(self.issue(self.set_qty(inv, 700)["id"]).status_code, 200)
        d = self.pf_line(pf["id"])
        self.assertEqual(d["invoicing_state"], "partial")
        self.assertEqual(Decimal(d["lines"][0]["remaining_qty"]), 300)
        inv2 = self.convert(pf["id"]).data
        self.assertEqual(Decimal(inv2["lines"][0]["quantity"]), 300)
        self.assertEqual(self.issue(inv2["id"]).status_code, 200)
        self.assertEqual(self.pf_line(pf["id"])["invoicing_state"], "full")
        self.assertEqual(self.convert(pf["id"]).status_code, 400)

    # 2 · more than the remainder is refused at issue
    def test_02_over_remainder(self):
        pf = self.make(kind="proforma", qty=1000)
        self.issue(self.set_qty(self.convert(pf["id"]).data, 700)["id"])
        inv2 = self.set_qty(self.convert(pf["id"]).data, 800)
        r = self.issue(inv2["id"])
        self.assertEqual(r.status_code, 400)
        self.assertIn("proforma_qty", [c["code"] for c in r.data["checks"]])

    # 3 · cancelling an invoice gives its quantity back to the proforma
    def test_03_cancel_restores_remainder(self):
        pf = self.make(kind="proforma", qty=1000)
        inv = self.issue(self.set_qty(self.convert(pf["id"]).data, 700)["id"]).data
        self.client.post(f"{URL}/documents/{inv['id']}/cancel/", {"reason": "x"}, format="json")
        d = self.pf_line(pf["id"])
        self.assertEqual(Decimal(d["lines"][0]["remaining_qty"]), 1000)
        self.assertEqual(d["invoicing_state"], "open")

    # 4 · closing the remainder, with a reason
    def test_04_close(self):
        pf = self.make(kind="proforma", qty=1000)
        self.issue(self.set_qty(self.convert(pf["id"]).data, 700)["id"])
        self.assertEqual(self.client.post(f"{URL}/documents/{pf['id']}/close/", {}, format="json").status_code, 400)
        r = self.client.post(f"{URL}/documents/{pf['id']}/close/", {"reason": "مشتری انصراف داد"}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data["invoicing_state"], "closed")
        self.assertEqual(Decimal(r.data["lines"][0]["remaining_qty"]), 0)
        self.assertEqual(self.convert(pf["id"]).status_code, 400)

    # 5 · a proforma with an issued invoice is closed, not cancelled
    def test_05_cancel_invoiced_proforma_refused(self):
        pf = self.make(kind="proforma", qty=1000)
        self.issue(self.set_qty(self.convert(pf["id"]).data, 700)["id"])
        r = self.client.post(f"{URL}/documents/{pf['id']}/cancel/", {"reason": "x"}, format="json")
        self.assertEqual(r.status_code, 400)

    # 6 · the proforma's price holds while it is valid
    def test_06_price_locked_while_valid(self):
        pf = self.make(kind="proforma", qty=10)
        inv = self.set_qty(self.convert(pf["id"]).data, 10, price=1100)
        r = self.issue(inv["id"])
        self.assertEqual(r.status_code, 400)
        self.assertIn("proforma_price", [c["code"] for c in r.data["checks"]])
        self.assertEqual(self.issue(inv["id"], "افزایش قیمت کاغذ").status_code, 200)
        pf2 = self.make(kind="proforma", qty=10)
        self.assertEqual(self.issue(self.convert(pf2["id"]).data["id"]).status_code, 200)

    # 7 · an expired proforma converts at today's price, with a warning
    def test_07_expired_uses_todays_price(self):
        pf = self.make(kind="proforma", qty=10, price=900)
        SalesDocument.objects.filter(pk=pf["id"]).update(valid_until=date.today() - timedelta(days=1))
        inv = self.convert(pf["id"]).data
        self.assertEqual(Decimal(inv["lines"][0]["unit_price_rial"]), 1000)  # the month's list price
        r = self.issue(inv["id"])
        self.assertEqual(r.status_code, 200)
        self.assertIn("proforma_expired", [c["code"] for c in r.data["issue_checks"]])

    # 8 · two drafts on one remainder: the second fails at issue
    def test_08_two_drafts(self):
        pf = self.make(kind="proforma", qty=1000)
        self.issue(self.set_qty(self.convert(pf["id"]).data, 700)["id"])
        a = self.set_qty(self.convert(pf["id"]).data, 200)
        b = self.set_qty(self.convert(pf["id"]).data, 200)
        self.assertEqual(self.issue(a["id"]).status_code, 200)
        self.assertEqual(self.issue(b["id"]).status_code, 400)

    # 9 · goods returns are capped by what was delivered
    def test_09_return_capped_by_delivered(self):
        inv = self.make(qty=1000)
        self.deliver(inv, 800)
        draft = self.client.post(f"{URL}/documents/{inv['id']}/make-return/", {}, format="json").data
        self.assertEqual(Decimal(draft["lines"][0]["quantity"]), 800)  # offered: what was delivered
        self.assertEqual(self.issue(self.set_qty(draft, 801)["id"]).status_code, 400)
        # The refused draft stays and holds its claim; it is corrected, not replaced.
        self.assertEqual(self.issue(self.set_qty(draft, 800)["id"]).status_code, 200)

    # 10 · the undelivered part is written off, closing delivery
    def test_10_reduce_undelivered(self):
        inv = self.make(qty=1000)
        self.deliver(inv, 800)
        draft = self.client.post(f"{URL}/documents/{inv['id']}/make-return/",
                                 {"type": "undelivered"}, format="json").data
        self.assertEqual(self.issue(self.set_qty(draft, 201)["id"]).status_code, 400)
        self.assertEqual(self.issue(self.set_qty(draft, 200)["id"]).status_code, 200)
        self.assertEqual(self.client.get(f"{URL}/documents/{inv['id']}/").data["delivery_state"], "full")
        self.assertUndelivered(0)
        _, r = self.deliver(inv, 1)
        self.assertEqual(r.status_code, 400)

    # 11 · a cancelled delivery gives its quantity back
    def test_11_cancel_delivery_restores(self):
        inv = self.make(qty=1000)
        d1, _ = self.deliver(inv, 400)
        self.deliver(inv, 300)
        self.client.post(f"{URL}/deliveries/{d1['id']}/cancel/", {"reason": "x"}, format="json")
        line = self.client.get(f"{URL}/documents/{inv['id']}/").data["lines"][0]
        self.assertEqual(Decimal(line["deliverable_qty"]), 700)

    # 12 · but not below what was already returned
    def test_12_cancel_delivery_below_returned(self):
        inv = self.make(qty=1000)
        d1, _ = self.deliver(inv, 400)
        self.deliver(inv, 300)
        self.assertEqual(self.ret(inv, 500).status_code, 200)
        r = self.client.post(f"{URL}/deliveries/{d1['id']}/cancel/", {"reason": "x"}, format="json")
        self.assertEqual(r.status_code, 400)

    # 13 · a delivery to a customer on hold needs a reason
    def test_13_delivery_on_hold(self):
        inv = self.make(qty=10)
        CustomerAccount.objects.create(customer=self.customer, on_hold=True)
        d, r = self.deliver(inv, 10)
        self.assertEqual(r.status_code, 400)
        self.assertTrue(r.data["needs_reason"])
        r = self.client.post(f"{URL}/deliveries/{d['id']}/issue/", {"override_reason": "تسویه نقدی در محل"}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data["override_reason"], "تسویه نقدی در محل")

    # 14 · both kinds of return lower the balance
    def test_14_balance_after_both_returns(self):
        inv = self.make(qty=10)  # 11,000 with VAT
        self.deliver(inv, 6)
        self.ret(inv, 2)                    # 2,200
        self.ret(inv, 4, kind="undelivered")  # 4,400
        bal = self.client.get(f"{URL}/customers/{self.customer.id}/").data["balance"]
        self.assertEqual(Decimal(bal["balance_rial"]), 11000 - 2200 - 4400)


class ListAndFinanceTests(Sales2Base):
    """One price source by month, the sales team only, finance confirms receipts."""

    def test_price_list_by_document_month(self):
        from apps.core import jalali
        from apps.sales2.pricing import quote

        PriceListItem.objects.create(product=self.roll, jalali_year=1405, jalali_month=7, price_rial=1300)
        on_6 = jalali.to_gregorian(1405, 6, 10)
        on_8 = jalali.to_gregorian(1405, 8, 10)
        self.assertEqual(quote(self.roll, None, True, 1, on_6).price_rial, 1000)  # older list still in force
        self.assertEqual(quote(self.roll, None, True, 1, on_8).price_rial, 1300)

    def test_inactive_product_leaves_the_dropdown(self):
        ids = lambda: [r["id"] for r in self.client.get(f"{URL}/products/", {"sellable": 1}).data["rows"]]  # noqa: E731
        self.assertIn(self.roll.id, ids())
        self.client.put(f"{URL}/products/{self.roll.id}/profile/", {"is_sellable": False}, format="json")
        self.assertNotIn(self.roll.id, ids())

    def test_salespeople_are_the_sales_team(self):
        from apps.sales.models import DimEmployee, EmployeeChannel

        rep_ = DimEmployee.objects.create(code="e1", full_name_fa="فروشنده")
        DimEmployee.objects.create(code="e2", full_name_fa="حسابدار")
        EmployeeChannel.objects.create(employee=rep_, channel="team", is_active=True)
        names = [p["name"] for p in self.client.get(f"{URL}/options/").data["salespeople"]]
        self.assertEqual(names, ["فروشنده"])

    def test_receipt_counts_only_once_confirmed(self):
        inv = self.make(qty=10)  # 11,000
        r = self.client.post(f"{URL}/receipts/", {
            "customer": self.customer.id, "received_on": str(date.today()),
            "method": "transfer", "amount_rial": 11000,
        }, format="json").data
        self.assertEqual(r["finance_status"], "pending")
        doc = lambda: self.client.get(f"{URL}/documents/{inv['id']}/").data  # noqa: E731
        self.assertFalse(doc()["settlement_state"]["is_settled"])
        row = self.client.get(f"{URL}/receivables/").data["rows"][0]
        self.assertEqual(Decimal(row["pending_finance_rial"]), 11000)
        self.assertEqual(Decimal(row["unpaid_rial"]), 0)

        # A sales manager cannot confirm; finance can.
        fin = _user("fin", role="manager", department="finance")
        sales = _user("sm", role="manager", department="sales_team")
        self.client.force_authenticate(sales)
        self.assertEqual(self.client.post(f"{URL}/finance/receipts/{r['id']}/review/",
                                          {"confirm": True}, format="json").status_code, 403)
        self.client.force_authenticate(fin)
        self.assertEqual(len(self.client.get(f"{URL}/finance/receipts/").data), 1)
        self.client.post(f"{URL}/finance/receipts/{r['id']}/review/", {"confirm": True}, format="json")
        self.client.force_authenticate(self.admin)
        self.assertTrue(doc()["settlement_state"]["is_settled"])

    def test_rejected_receipt_releases_invoices(self):
        inv = self.make(qty=10)
        r = self.client.post(f"{URL}/receipts/", {
            "customer": self.customer.id, "received_on": str(date.today()),
            "method": "transfer", "amount_rial": 11000,
        }, format="json").data
        url = f"{URL}/finance/receipts/{r['id']}/review/"
        self.assertEqual(self.client.post(url, {"confirm": False}, format="json").status_code, 400)  # needs a reason
        self.client.post(url, {"confirm": False, "note": "واریزی در حساب نیست"}, format="json")
        got = self.client.get(f"{URL}/receipts/{r['id']}/").data
        self.assertEqual(got["finance_status"], "rejected")
        self.assertEqual(got["allocations"], [])

    def test_owner_mismatch_warns(self):
        from apps.sales.models import DimEmployee

        a = DimEmployee.objects.create(code="a", full_name_fa="الف")
        b = DimEmployee.objects.create(code="b", full_name_fa="ب")
        self.customer.owner = a
        self.customer.save()
        d = self.client.post(f"{URL}/documents/", {
            "kind": "invoice", "customer": self.customer.id, "salesperson": b.id,
            "lines": [{"product": self.roll.id, "quantity": 1, "unit_price_rial": 1000}],
        }, format="json").data
        codes = [c["code"] for c in self.client.post(f"{URL}/documents/{d['id']}/check/").data["checks"]]
        self.assertIn("owner_mismatch", codes)

    def test_price_list_export_import_round_trip(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        from apps.sales2.models import PriceSheet, PriceSheetRow

        sh = PriceSheet.objects.create(name="رسمی 55", grammage=55, is_official=True, base_fi_rial=209000,
                                       jalali_year=1405, jalali_month=4)
        PriceSheetRow.objects.create(sheet=sh, width_mm=79, length_m=36, cut_fee_rial=50000)
        xlsx = self.client.get(f"{URL}/price-sheets/export/", {"year": 1405, "month": 4})
        self.assertEqual(xlsx.status_code, 200)
        r = self.client.post(f"{URL}/price-sheets/import/", {
            "file": SimpleUploadedFile("list.xlsx", xlsx.content), "year": 1405, "month": 7,
        }, format="multipart")
        self.assertEqual(r.status_code, 200, r.data)
        month7 = PriceSheet.objects.get(jalali_month=7)
        self.assertEqual(month7.base_fi_rial, 209000)
        self.assertEqual(month7.rows.get().cut_fee_rial, 50000)
        self.assertEqual(PriceSheet.objects.get(jalali_month=4).base_fi_rial, 209000)  # April untouched

    def test_copy_month(self):
        from apps.sales2.models import PriceSheet

        PriceSheet.objects.create(name="رسمی 55", grammage=55, is_official=True, base_fi_rial=200000,
                                  jalali_year=1405, jalali_month=4)
        r = self.client.get(f"{URL}/price-sheets/month/", {"year": 1405, "month": 7}).data
        self.assertFalse(r["sheets"][0]["is_own_month"])
        r = self.client.post(f"{URL}/price-sheets/month/", {"year": 1405, "month": 7}, format="json").data
        self.assertTrue(r["sheets"][0]["is_own_month"])
        self.assertEqual(PriceSheet.objects.count(), 2)


class CutoverTests(Sales2Base):
    """آرپا → فروش ۲: opening balance before the day, documents from it, repeatable."""

    def test_cutover(self):
        from apps.crm.models import SalesInvoice, SalesInvoiceItem
        from apps.sales2 import cutover

        old = SalesInvoice.objects.create(code="a1", number="1", customer=self.customer,
                                          issued_at=date(2026, 1, 5), amount_rial=1000,
                                          total_rial=1000, unsettled_rial=400)
        new = SalesInvoice.objects.create(code="a2", number="2", customer=self.customer,
                                          issued_at=date(2026, 4, 5), amount_rial=2000, vat_rial=200,
                                          total_rial=2200, settled_rial=1200, unsettled_rial=1000)
        SalesInvoiceItem.objects.create(invoice=new, product=self.roll, product_name="رول ۵۷",
                                        quantity=2, unit_price_rial=1000, amount_rial=2000)
        SalesInvoice.objects.create(code="a3", number="3", party_name="ناشناس",
                                    issued_at=date(2026, 4, 6), amount_rial=500, total_rial=500)
        rep = cutover.run(date(2026, 3, 21))
        self.assertEqual((rep.invoices, rep.receipts, len(rep.unmatched)), (1, 1, 1))
        bal = self.client.get(f"{URL}/customers/{self.customer.id}/").data["balance"]
        self.assertEqual(Decimal(bal["balance_rial"]), 400 + 2200 - 1200)
        doc = SalesDocument.objects.get(external_ref="arpa:a2")
        self.assertEqual(self.client.get(f"{URL}/documents/{doc.id}/").data["delivery_state"], "full")
        self.assertEqual(cutover.run(date(2026, 3, 21)).skipped_existing, 1)  # repeatable
        cutover.undo()
        self.assertFalse(SalesDocument.objects.exists())
        self.assertIsNotNone(old)


class SyncTests(Sales2Base):
    """فروش ۲ follows CRM: everything from the first invoice, after every آرپا import."""

    def test_sync_brings_all_and_follows_settlement(self):
        from apps.crm.arpa_import import Importer, arpa_imported
        from apps.crm.models import SalesInvoice
        from apps.sales2 import cutover

        # An earlier dated cut-over left an opening balance for this period.
        CustomerAccount.objects.update_or_create(
            customer=self.customer,
            defaults={"opening_balance_rial": 999, "opening_as_of": date(2026, 3, 21)})
        inv = SalesInvoice.objects.create(code="s1", number="1", customer=self.customer,
                                          issued_at=date(2026, 1, 5), amount_rial=1000,
                                          total_rial=1000, unsettled_rial=1000)
        rep = cutover.sync()
        self.assertEqual(rep.invoices, 1)
        acc = CustomerAccount.objects.get(customer=self.customer)
        self.assertEqual(acc.opening_balance_rial, 0)  # not counted twice

        # Paid in آرپا since; the next import's signal carries it over.
        SalesInvoice.objects.filter(pk=inv.pk).update(settled_rial=1000, unsettled_rial=0)
        SalesInvoice.objects.create(code="s2", number="2", customer=self.customer,
                                    issued_at=date(2026, 2, 5), amount_rial=500, total_rial=500)
        replies = [r for _, r in arpa_imported.send_robust(sender=Importer)]
        self.assertEqual(replies[0]["sales2"]["invoices"], 1)
        bal = self.client.get(f"{URL}/customers/{self.customer.id}/").data["balance"]
        self.assertEqual(Decimal(bal["balance_rial"]), 500)


    def test_cancelled_in_arpa_and_returns_leave_receivables(self):
        """
        «پشتیبانی امید»: a برگه cancelled in آرپا (reissued under a new number)
        and a return آرپا links to no invoice must not stay owed.
        """
        from apps.crm.models import SalesInvoice
        from apps.sales2 import cutover, services

        mk = SalesInvoice.objects.create
        mk(code="arpa-inv-sale-10-1", number="10", customer=self.customer, issued_at=date(2026, 1, 5),
           amount_rial=1000, total_rial=1000, unsettled_rial=1000, due_date=date(2026, 1, 6))
        mk(code="arpa-inv-sale-11-1", number="11", customer=self.customer, issued_at=date(2026, 1, 9),
           amount_rial=700, total_rial=700, unsettled_rial=700, due_date=date(2026, 1, 10))
        mk(code="arpa-inv-return-1-1", number="1", kind=SalesInvoice.Kind.RETURN, customer=self.customer,
           issued_at=date(2026, 1, 8), amount_rial=-700, total_rial=-700, unsettled_rial=-700)
        self.assertEqual(cutover.sync().returns_linked, 1)
        # 10 is cancelled in آرپا and reissued as 12.
        SalesInvoice.objects.filter(code="arpa-inv-sale-10-1").delete()
        mk(code="arpa-inv-sale-12-1", number="12", customer=self.customer, issued_at=date(2026, 2, 5),
           amount_rial=1000, total_rial=1000, unsettled_rial=1000, due_date=date(2026, 2, 6))
        rep = cutover.sync()
        self.assertEqual([c[0] for c in rep.cancelled], ["ARPA-1404-10"])
        bal = self.client.get(f"{URL}/customers/{self.customer.id}/").data["balance"]
        self.assertEqual(Decimal(bal["balance_rial"]), 1000)
        open_ = {d.number: a for d, a in services.open_invoices(self.customer)}
        self.assertEqual(open_, {"ARPA-1404-12": 1000})   # 11 netted by its return
        # آرپا has it again (a mistaken delete): it comes back.
        mk(code="arpa-inv-sale-10-1", number="10", customer=self.customer, issued_at=date(2026, 1, 5),
           amount_rial=1000, total_rial=1000, unsettled_rial=1000)
        cutover.sync()
        self.assertEqual(SalesDocument.objects.get(external_ref="arpa:arpa-inv-sale-10-1").status, "issued")


    def test_sync_follows_arpa_edits_and_revives_a_cancelled_settlement(self):
        from apps.crm.models import SalesInvoice
        from apps.sales2 import cutover

        inv = SalesInvoice.objects.create(code="e1", number="1", customer=self.customer,
                                          issued_at=date(2026, 1, 5), amount_rial=1000, total_rial=1000,
                                          settled_rial=600, unsettled_rial=400)
        cutover.sync()
        Receipt.objects.filter(external_ref="arpa:e1").update(status=Receipt.Status.CANCELLED)
        SalesInvoice.objects.filter(pk=inv.pk).update(amount_rial=800, total_rial=800, unsettled_rial=200)
        rep = cutover.sync()
        self.assertEqual(rep.refreshed, 1)
        doc = SalesDocument.objects.get(external_ref="arpa:e1")
        self.assertEqual(doc.total_rial, 800)
        bal = self.client.get(f"{URL}/customers/{self.customer.id}/").data["balance"]
        self.assertEqual(Decimal(bal["balance_rial"]), 200)


class GradeAndDecisionTests(Sales2Base):
    """کتاب فروش: گرید مشتری، کارت تصمیم پیش از صدور و شاخص‌ها."""

    def test_grade_is_suggested_then_approved_by_management(self):
        self.make(qty=10, price=1000)
        rows = self.client.get(f"{URL}/grades/").data["rows"]
        row = next(r for r in rows if r["customer"] == self.customer.id)
        self.assertEqual(row["grade"], "")
        self.assertIn(row["suggested"], ("A", "B", "C"))
        self.assertEqual(set(row["parts"]), {"profit", "collection", "volume", "strategic", "service", "growth"})
        r = self.client.post(f"{URL}/grades/{self.customer.id}/", {"grade": "SP", "strategic_score": 90}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        acc = CustomerAccount.objects.get(customer=self.customer)
        self.assertEqual((acc.grade, acc.strategic_score), ("SP", 90))
        self.assertEqual(self.client.post(f"{URL}/grades/{self.customer.id}/", {"grade": "Z"}, format="json").status_code, 400)

    def _check(self, **kw):
        doc = self.make(issue=False, **kw)
        return {c["code"]: c["level"] for c in self.client.post(f"{URL}/documents/{doc['id']}/check/").data["checks"]}

    def test_ungraded_customer_is_a_warning(self):
        self.assertEqual(self._check().get("grade"), "warn")

    def test_margin_below_floor_needs_a_reason(self):
        # cost 700: price 720 is ~2.8٪ margin, under the 5٪ default floor.
        self.assertEqual(self._check(price=720).get("margin_floor"), "block")
        self.assertNotIn("margin_floor", self._check(price=1000))

    def test_order_far_above_the_customers_pattern_needs_a_reason(self):
        for _ in range(3):
            self.make(qty=10)
        self.assertEqual(self._check(qty=50).get("big_order"), "block")
        self.assertNotIn("big_order", self._check(qty=12))

    def test_credit_sale_to_grade_c_needs_a_reason(self):
        CustomerAccount.objects.create(customer=self.customer, grade="C")
        doc = self.make(issue=False)
        self.client.patch(f"{URL}/documents/{doc['id']}/", {"settlement": "credit"}, format="json")
        checks = {c["code"]: c["level"] for c in self.client.post(f"{URL}/documents/{doc['id']}/check/").data["checks"]}
        self.assertEqual(checks.get("grade_credit"), "block")

    def test_kpis(self):
        self.make(qty=10, price=1000)
        d = self.client.get(f"{URL}/kpis/").data
        cur = d["current"]
        self.assertEqual(cur["active_customers"], 1)
        self.assertEqual(cur["new_customers"], 1)
        self.assertEqual(cur["margin_pct"], 30.0)
        self.assertIn("deals_without_next_action", d)


class PriceVersionTests(Sales2Base):
    """
    With inflation a month carries several price lists: «لیست ۱ از ۱ شهریور،
    لیست ۲ از ۶ شهریور». A document is priced — and costed, so commission —
    from the version in force on its own date.
    """

    def setUp(self):
        super().setUp()
        from apps.core import jalali
        from apps.sales2.models import PriceSheet, PriceSheetRow

        self.j = jalali
        self.r79 = Product.objects.create(code="p79", name_fa="79 - 36 - ساده")
        ProductProfile.objects.create(product=self.r79, width_mm=79, length_m=36)
        for day, base, cost in ((1, 200000, 600000), (6, 220000, 650000), (20, 240000, 700000)):
            sh = PriceSheet.objects.create(name="رسمی 55", grammage=55, is_official=True, base_fi_rial=base,
                                           jalali_year=1405, jalali_month=6, jalali_day=day)
            PriceSheetRow.objects.create(sheet=sh, width_mm=79, length_m=36, cut_fee_rial=0)
            AccountingCost.objects.create(product=self.r79, grammage=55, cost_rial=cost,
                                          jalali_year=1405, jalali_month=6, jalali_day=day)

    def quote(self, day):
        on = self.j.to_gregorian(1405, 6, day)
        return self.client.get(f"{URL}/quote/", {"product": self.r79.id, "grammage": 55,
                                                 "quantity": 200, "date": on.isoformat()}).data

    def test_each_day_reads_the_list_in_force(self):
        size = 79 * 36 * 103 / 100 / 1000
        self.assertEqual(Decimal(self.quote(5)["price_rial"]), round(Decimal(size * 200000)))
        self.assertEqual(Decimal(self.quote(5)["cost_rial"]), 600000)
        self.assertEqual(Decimal(self.quote(6)["price_rial"]), round(Decimal(size * 220000)))
        self.assertEqual(Decimal(self.quote(19)["cost_rial"]), 650000)
        self.assertEqual(Decimal(self.quote(31)["cost_rial"]), 700000)
        self.assertIn("1405/06/06", self.quote(10)["source"])

    def test_invoice_line_keeps_the_cost_of_its_date(self):
        def line_cost(day):
            r = self.client.post(f"{URL}/documents/", {
                "kind": "invoice", "customer": self.customer.id, "is_official": True,
                "doc_date": self.j.to_gregorian(1405, 6, day).isoformat(),
                "lines": [{"product": self.r79.id, "grammage": 55, "quantity": 10, "unit_price_rial": 900000}],
            }, format="json")
            self.assertEqual(r.status_code, 200, r.data)
            return Decimal(r.data["lines"][0]["unit_cost_rial"])
        self.assertEqual(line_cost(3), 600000)
        self.assertEqual(line_cost(8), 650000)

    def test_month_view_lists_versions_and_starts_a_new_one(self):
        d = self.client.get(f"{URL}/price-sheets/month/", {"year": 1405, "month": 6}).data
        self.assertEqual([v["day"] for v in d["versions"]], [1, 6, 20])
        self.assertEqual(d["day"], 20)
        d = self.client.get(f"{URL}/price-sheets/month/", {"year": 1405, "month": 6, "day": 6}).data
        self.assertEqual(Decimal(d["sheets"][0]["base_fi_rial"]), 220000)
        self.assertTrue(d["sheets"][0]["is_own_month"])
        r = self.client.post(f"{URL}/price-sheets/month/", {"year": 1405, "month": 6, "day": 25}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual([v["day"] for v in r.data["versions"]], [1, 6, 20, 25])
        self.assertEqual(Decimal(r.data["sheets"][0]["base_fi_rial"]), 240000)  # copied from list of the 20th
        self.assertEqual(self.client.post(f"{URL}/price-sheets/month/", {"year": 1405, "month": 6, "day": 25},
                                          format="json").status_code, 400)
        r = self.client.delete(f"{URL}/price-sheets/month/?year=1405&month=6&day=25")
        self.assertEqual([v["day"] for v in r.data["versions"]], [1, 6, 20])


# ---------------------------------------------------------------------------
# مطالبات طبق دفتر آرپا
# ---------------------------------------------------------------------------
def _ledger_xlsx(rows, opening=(0, "--"), tamper=None):
    """
    A «دفتر حساب» as آرپا exports it: header, «موجودی قبل از دوره», then
    rows of (doc, date, debit, credit, description) with آرپا's running
    مانده and بد/بس — and the =SUM row at the bottom, which must be skipped.
    """
    from io import BytesIO

    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["تيک", "شماره سند", "شماره ثابت سند", "تاريخ سند", "مبلغ بدهکار", "مبلغ بستانکار",
               "مانده", "وضعيت", "شرح رديف سند", "نام لاتين شخص"])
    ws.append([None, 0, 0, None, 0, 0, opening[0], opening[1], "موجودي قبل از دوره ...", None])
    bal = opening[0] * (-1 if opening[1] == "بس" else 1)
    for i, (doc, day, debit, credit, desc) in enumerate(rows):
        bal += debit - credit
        shown = bal + (tamper[1] if tamper and tamper[0] == i else 0)
        ws.append(["False", doc, 1000 + doc, day, debit, credit, abs(shown),
                   "بد" if shown > 0 else ("بس" if shown < 0 else "--"), desc, None])
    ws.append([None, "=SUM(B2:B9)", None, None, "=SUM(E2:E9)", "=SUM(F2:F9)"])
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    buf.name = "دفتر.xlsx"
    return buf


#: Shaped like a real account: a receipt before its invoice, one دریافت
#: split over two فاکتورها under one سند, one naming nothing.
LEDGER = [
    (10, "1405/02/06", 0, 300, "دريافت نقدي بابت تسويه فاکتور فروش13 (کاغذ)"),
    (11, "1405/02/12", 1000, 0, "بابت فاکتور فروش 13 آقاي الف"),
    (12, "1405/05/07", 2000, 0, "بابت فاکتور فروش 168 آقاي الف"),
    (13, "1405/05/20", 0, 700, "دريافت 1 فقره چک بابت تسويه فاکتور فروش13 (کاغذ) مبلغ 1.000 ريال"),
    (13, "1405/05/20", 0, 300, "دريافت 1 فقره چک بابت تسويه فاکتور فروش168 (کاغذ) مبلغ 1.000 ريال"),
    (14, "1405/06/22", 4000, 0, "بابت فاکتور فروش 398 آقاي الف"),
    (15, "1405/07/01", 0, 500, "دريافت نقدي علي الحساب"),
]


class LedgerTests(Sales2Base):
    def _import(self, rows=LEDGER, book="main", customer=None, **kw):
        return self.client.post(f"{URL}/ledger/import/", {
            "file": _ledger_xlsx(rows, **kw), "book": book, "customer": (customer or self.customer).pk,
        }, format="multipart")

    def test_settles_each_receipt_against_the_invoice_it_names(self):
        from apps.sales2 import ledger
        from apps.sales2.models import LedgerAccount

        r = self._import()
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.data["reconciled"])
        a = ledger.analyse(LedgerAccount.objects.get())
        items = {i.number: i for i in a.items}
        # 13 is paid by the receipt *before* it and the cheque after it.
        self.assertEqual(items["13"].remaining, 0)
        self.assertEqual([p.doc_no for p in items["13"].payments], ["10", "13"])
        # 168: 300 named, then the 500 on account goes to the oldest open item.
        self.assertEqual(items["168"].remaining, 2000 - 300 - 500)
        self.assertEqual(items["168"].payments[-1].how, "fifo")
        self.assertEqual(items["398"].remaining, 4000)
        self.assertEqual(a.balance, 1000 + 2000 + 4000 - 300 - 700 - 300 - 500)
        self.assertEqual(a.balance, a.file_balance)
        self.assertEqual(a.prepayment, 0)

    def test_aging_puts_each_open_invoice_in_its_own_month(self):
        r = self.client.get(f"{URL}/ledger/receivables/", {"book": "main", "as_of": "2026-10-13"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data["rows"], [])
        self._import()
        r = self.client.get(f"{URL}/ledger/receivables/", {"book": "main", "as_of": "2026-10-13"})
        row = r.data["rows"][0]
        self.assertEqual(row["buckets"]["1405-05"], "1200")   # what is left of 168 (مرداد)
        self.assertEqual(row["buckets"]["1405-06"], "4000")   # 398 (شهریور)
        self.assertEqual(row["balance"], "5200")
        self.assertEqual(row["oldest_open"], "2026-07-29")    # 1405/05/07
        self.assertTrue(row["reconciled"])

    def test_as_of_cuts_the_ledger_and_keeps_an_early_receipt_as_prepayment(self):
        from apps.core import jalali
        from apps.sales2 import ledger
        from apps.sales2.models import LedgerAccount

        self._import()
        a = ledger.analyse(LedgerAccount.objects.get(), jalali.to_gregorian(1405, 2, 10))
        # Paid for فاکتور 13 before it was booked: پیش دریافت, not a debt paid.
        self.assertEqual(a.balance, -300)
        self.assertEqual(a.prepayment, 300)
        self.assertEqual(a.open_items, [])

    def test_a_ledger_that_disagrees_with_arpa_is_flagged(self):
        r = self._import(tamper=(3, 50))
        self.assertFalse(r.data["reconciled"])
        self.assertTrue(any(i["level"] == "error" for i in r.data["issues"]))

    def test_opening_balance_is_paid_by_receipts_for_older_invoices(self):
        from apps.sales2 import ledger
        from apps.sales2.models import LedgerAccount

        rows = [(20, "1405/01/15", 0, 400, "دريافت نقدي بابت تسويه فاکتور فروش 9001")]
        self._import(rows, opening=(1000, "بد"))
        a = ledger.analyse(LedgerAccount.objects.get())
        self.assertEqual(a.items[0].kind, "opening")
        self.assertEqual(a.items[0].remaining, 600)
        self.assertEqual(a.items[0].payments[0].how, "opening")
        self.assertTrue(a.reconciled)

    def test_books_are_separate_and_all_adds_them(self):
        self._import()
        self._import([(1, "1405/07/02", 900, 0, "بابت فاکتور فروش 5 آقای الف")], book="second")
        main = self.client.get(f"{URL}/ledger/receivables/", {"book": "main"}).data
        second = self.client.get(f"{URL}/ledger/receivables/", {"book": "second"}).data
        both = self.client.get(f"{URL}/ledger/receivables/", {"book": "all"}).data
        self.assertEqual(main["totals"]["balance"], "5200")
        self.assertEqual(second["totals"]["balance"], "900")
        self.assertEqual(len(both["rows"]), 1)
        self.assertEqual(both["rows"][0]["by_book"], {"main": "5200", "second": "900"})
        self.assertEqual(both["rows"][0]["balance"], "6100")

    def test_reimport_replaces_the_ledger(self):
        from apps.sales2.models import LedgerEntry

        self._import()
        self._import(LEDGER[:2])
        self.assertEqual(LedgerEntry.objects.count(), 2)

    def test_export_has_the_workbook_layout_and_detail_sheets(self):
        from io import BytesIO

        from openpyxl import load_workbook

        self._import()
        r = self.client.get(f"{URL}/ledger/receivables/export/", {"book": "all", "as_of": "2026-10-13"})
        self.assertEqual(r.status_code, 200)
        wb = load_workbook(BytesIO(r.content))
        self.assertEqual(wb.sheetnames[:2], ["رسمی (دفتر اصلی)", "غیر رسمی (رول مارکت)"])
        self.assertIn("ریز فاکتورها", wb.sheetnames)
        ws = wb["رسمی (دفتر اصلی)"]
        headers = [c.value for c in ws[2]]
        for h in ("کد تفصیل", "نام طرف حساب", "ماه های قبل", "مرداد", "شهریور", "مهر",
                  "پیش دریافت", "مانده بدهکاران", "توضیحات", "بازاریاب"):
            self.assertIn(h, headers)
        self.assertEqual(ws.cell(row=3, column=headers.index("شهریور") + 1).value, 4000)
        r = self.client.get(f"{URL}/ledger/customers/{self.customer.pk}/export/")
        self.assertEqual(load_workbook(BytesIO(r.content)).sheetnames[0], "خلاصه")

    def test_collections_workbook_brings_notes_and_hand_figures(self):
        from io import BytesIO

        from openpyxl import Workbook

        from apps.crm.models import CustomerExternalRef, ExternalSource

        CustomerExternalRef.objects.create(customer=self.customer, source=ExternalSource.ARPA, external_id="400827")
        wb = Workbook()
        ws = wb.active
        ws.title = "14050718"
        ws.append(["گزارش وصولی منتهی به تاریخ 1405/07/18"])
        ws.append(["ردیف", "کد تفصیل", "نام طرف حساب", "تاریخ ", "مرداد ", "مانده بدهکاران", "جمع",
                   "توضیحات", "بازاریاب"])
        ws.append([1, 400827, "الف", "1405/05/07", 4474, 4474, 4474, "چک ضمانت", "مهسا قنبری "])
        ws.append([2, 999, "ناشناس", None, 10, 10, 10, None, None])
        buf = BytesIO()
        wb.save(buf)
        buf.seek(0)
        buf.name = "وصولی.xlsx"
        r = self.client.post(f"{URL}/ledger/collections-import/", {"file": buf, "book": "main"}, format="multipart")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.data["matched"], 1)
        self.assertEqual([u["name"] for u in r.data["unmatched"]], ["ناشناس"])
        self._import()
        row = self.client.get(f"{URL}/ledger/receivables/", {"book": "main"}).data["rows"][0]
        self.assertEqual((row["note"], row["marketer"], row["code"]), ("چک ضمانت", "مهسا قنبری", "400827"))
        self.assertEqual(row["manual_balance"], "4474")

    def test_non_admin_cannot_see_the_ledger(self):
        from django.core.cache import cache

        cache.clear()  # module access is cached per user id, and test databases reuse ids
        self.client.force_authenticate(_user("mgr2", role="manager", department="sales_team"))
        self.assertEqual(self.client.get(f"{URL}/ledger/receivables/").status_code, 403)


def _book_xlsx(rows, tamper_row=None):
    """آرپا's «بدهکاران تجاری» export: every party, a running «مانده» over the whole حساب."""
    from io import BytesIO

    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["شماره سند", "تاريخ سند", "مبلغ بدهکار", "مبلغ بستانکار", "مانده", "شرح رديف سند",
               "کد شخص", "نام شخص", "کد حساب", "نام حساب"])
    ws.append([None] * 10)
    bal = 0
    for i, (doc, day, debit, credit, desc, code, name, acc) in enumerate(rows):
        bal += debit - credit
        shown = abs(bal) + (7 if i == tamper_row else 0)
        ws.append([doc, day, debit, credit, shown, desc, code, name, acc, "بدهکاران تجاري"])
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    buf.name = "پیشگامان.xlsx"
    return buf


OPEN = "بابت افتتاحيه حسابهاي دائم در ابتداي سال مالي"
BOOK = [
    (21, "1405/01/01", 1000, 0, OPEN, "400827", "آقاي الف", "12/008/002"),
    (21, "1405/01/01", 500, 0, OPEN, "400827", "آقاي الف", "12/008/001"),
    (21, "1405/01/01", 90000, 0, OPEN, "400625", "شرکت اپکس - APEX", "12/008/001"),
    (30, "1405/02/01", 0, 400, "دريافت نقدي بابت تسويه فاکتور فروش9001 (کاغذ)", "400827", "آقاي الف", "12/008/002"),
    (31, "1405/05/07", 2000, 0, "بابت فاکتور فروش 168 آقاي الف", "400827", "آقاي الف", "12/008/002"),
    (32, "1405/05/20", 0, 300, "دريافت 1 فقره چک بابت تسويه فاکتور فروش168 (کاغذ)", "400827", "آقاي الف", "12/008/002"),
    (33, "1405/06/02", 700, 0, "بابت فاکتور فروش 170 بانک ب", "112439", "بانک ب", "12/008/002"),
]


class LedgerBookBase(Sales2Base):
    def _import(self, rows=BOOK, book="main", **kw):
        return self.client.post(f"{URL}/ledger/book-import/", {"file": _book_xlsx(rows, **kw), "book": book},
                                format="multipart")

    def _report(self, **params):
        return self.client.get(f"{URL}/ledger/receivables/", {"book": "main", "as_of": "2026-10-13", **params}).data

    def setUp(self):
        super().setUp()
        from apps.crm.models import CustomerExternalRef, ExternalSource

        CustomerExternalRef.objects.create(customer=self.customer, source=ExternalSource.ARPA, external_id="400827")


class LedgerBookTests(LedgerBookBase):
    """The whole book at once: آرپا's «بدهکاران تجاری» export of every party."""

    def test_preview_reads_and_writes_nothing(self):
        from apps.sales2.models import LedgerAccount

        r = self.client.post(f"{URL}/ledger/book-import/", {"file": _book_xlsx(BOOK), "book": "main", "preview": "1"},
                             format="multipart")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual((r.data["parsed"]["rows"], r.data["parsed"]["parties"]), (7, 4))
        self.assertTrue(r.data["parsed"]["reconciled"])
        self.assertEqual(LedgerAccount.objects.count(), 0)

    def test_splits_parties_and_settles_each_receipt(self):
        from apps.sales2 import ledger
        from apps.sales2.models import LedgerAccount

        r = self._import()
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual((r.data["accounts"], r.data["linked"]), (4, 2))
        acc = LedgerAccount.objects.get(party_code="400827", account_code="12/008/002")
        self.assertEqual(acc.customer, self.customer)
        a = ledger.analyse(acc)
        self.assertEqual(a.items[0].kind, "opening")
        self.assertEqual(a.items[0].remaining, 600)          # 400 named an older فاکتور
        self.assertEqual({i.number: i.remaining for i in a.items if i.number}, {"168": 1700})
        self.assertTrue(a.reconciled)
        self.assertEqual(LedgerAccount.objects.get(party_code="112439").customer, None)

    def test_the_main_book_is_one_report_and_a_party_in_two_accounts_one_row(self):
        self._import()
        rows = {r["code"]: r for r in self._report()["rows"]}
        self.assertEqual(rows["400827"]["balance"], str(600 + 1700 + 500))
        self.assertEqual(sorted(rows["400827"]["account_codes"]), ["12/008/001", "12/008/002"])
        # Both openings («افتتاحیه», booked 1405/01/01) are from before the year.
        self.assertEqual(rows["400827"]["buckets"]["before"], str(600 + 500))
        self.assertEqual(rows["400827"]["buckets"]["1405-05"], "1700")
        self.assertEqual(rows["400625"]["name"], "شرکت اپکس - APEX")

    def test_a_file_whose_running_balance_disagrees_is_flagged(self):
        r = self._import(tamper_row=4)
        self.assertFalse(r.data["parsed"]["reconciled"])
        self.assertEqual(r.data["parsed"]["first_bad_row"], 6)   # after the header and the blank row

    def test_ignored_parties_leave_the_report_but_are_counted(self):
        self._import()
        apex = next(r for r in self._report()["rows"] if r["code"] == "400625")
        r = self.client.post(f"{URL}/ledger/accounts/ignore/", {"ids": apex["accounts"], "note": "اپکس"}, format="json")
        self.assertEqual(r.data["changed"], 1)
        data = self._report()
        self.assertNotIn("400625", [x["code"] for x in data["rows"]])
        self.assertEqual(data["ignored"], {"count": 1, "balance": "90000"})
        self.assertEqual([x["code"] for x in self._report(ignored="1")["rows"]], ["400625"])
        # A fresh export keeps the flag.
        self._import()
        self.assertEqual(self._report()["ignored"]["count"], 1)

    def test_what_is_set_aside_is_the_amount_and_movement_after_it_comes_back(self):
        self._import()
        apex = next(r for r in self._report()["rows"] if r["code"] == "400625")
        self.client.post(f"{URL}/ledger/accounts/ignore/", {"ids": apex["accounts"], "note": "اپکس"}, format="json")
        # آرپا books a new invoice and a payment for the party: 90000 + 5000 - 1000.
        more = BOOK + [
            (40, "1405/07/01", 5000, 0, "بابت فاکتور فروش 300 اپکس", "400625", "شرکت اپکس - APEX", "12/008/001"),
            (41, "1405/07/05", 0, 1000, "دريافت نقدي", "400625", "شرکت اپکس - APEX", "12/008/001"),
        ]
        self._import(more)
        data = self._report()
        back = next(r for r in data["rows"] if r["code"] == "400625")
        self.assertEqual((back["balance"], back["set_aside"], back["prior_balance"]), ("4000", "90000", "94000"))
        self.assertEqual(back["ignored_note"], "اپکس")
        # The old debt is what was set aside: the new amount ages from مهر.
        self.assertEqual(back["buckets"]["before"], "0")
        self.assertEqual(sum(int(v) for v in back["buckets"].values()), 4000)
        self.assertEqual(data["ignored"], {"count": 1, "balance": "90000"})
        aside = self._report(ignored="1")["rows"][0]
        self.assertEqual((aside["balance"], sum(int(v) for v in aside["buckets"].values())), ("90000", 90000))
        # Set aside again: now the whole 94000, and it leaves the list.
        self.client.post(f"{URL}/ledger/accounts/ignore/", {"ids": back["accounts"]}, format="json")
        data = self._report()
        self.assertNotIn("400625", [x["code"] for x in data["rows"]])
        self.assertEqual(data["ignored"]["balance"], "94000")
        # Brought back: the whole balance, no note.
        self.client.post(f"{URL}/ledger/accounts/ignore/", {"ids": back["accounts"], "ignored": False}, format="json")
        back = next(r for r in self._report()["rows"] if r["code"] == "400625")
        self.assertEqual((back["balance"], back["set_aside"], back["ignored_note"]), ("94000", None, ""))

    def test_the_reason_can_be_changed_and_undone(self):
        from apps.sales2.models import LedgerAccount

        self._import()
        acc = LedgerAccount.objects.get(party_code="400625")
        self.client.post(f"{URL}/ledger/accounts/ignore/", {"ids": [acc.pk], "note": "اپکس"}, format="json")
        r = self.client.patch(f"{URL}/ledger/accounts/{acc.pk}/", {"ignored_note": "شرکت گروه"}, format="json")
        self.assertEqual(r.data["ignored_note"], "شرکت گروه")
        change = self.client.get(f"{URL}/ledger/changes/").data["changes"][0]
        self.assertIn("شرکت گروه", change["summary"])
        self.client.post(f"{URL}/ledger/changes/{change['id']}/undo/")
        acc.refresh_from_db()
        self.assertEqual((acc.ignored, acc.ignored_note, acc.ignored_amount), (True, "اپکس", 90000))

    def test_reimport_empties_a_party_the_file_no_longer_has(self):
        self._import()
        self._import(BOOK[:6])
        row = next(r for r in self._report(open="") ["rows"] if r["code"] == "112439")
        self.assertEqual(row["balance"], "0")

    def test_finance_workbook_fills_each_book_from_its_own_sheet(self):
        from io import BytesIO

        from openpyxl import Workbook

        self._import()
        self._import([(1, "1405/07/02", 900, 0, "بابت فاکتور فروش 5 آقاي الف", "400827", "آقاي الف",
                       "12/008/001")], book="second")
        wb = Workbook()
        old = wb.active
        old.title = "14050910 رسمی"
        old.append(["گزارش"])
        old.append(["ردیف", "کد تفصیل", "نام طرف حساب", "مانده بدهکاران"])
        old.append([1, "400827", "الف", 1])
        ws = wb.create_sheet("14050917 رسمی")
        ws.append(["گزارش وصولی منتهی به تاریخ 1405/09/17"])
        ws.append(["ردیف", "کد تفصیل", "نام طرف حساب", "آذر", "مانده بدهکاران", "جمع", "توضیحات", "بازاریاب"])
        ws.append([1, "400827", "الف", 2000, 2000, 2000, "چک ضمانت", "مهسا"])
        ws2 = wb.create_sheet("14050917 غیر رسمی ")
        ws2.append(["گزارش وصولی منتهی به تاریخ 1405/09/17"])
        ws2.append(["ردیف", "کد تفصیل", "نام طرف حساب", "آذر", "جمع", "توضیحات"])
        ws2.append([1, "400827", "الف", 900, 900, None])
        ws2.append([2, "999", "ناشناس", 5, 5, None])
        buf = BytesIO()
        wb.save(buf)
        buf.seek(0)
        buf.name = "وصولی.xlsx"
        r = self.client.post(f"{URL}/ledger/collections-import/", {"file": buf, "book": "main"}, format="multipart")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual([(x["book"], x["matched"]) for x in r.data["sheets"]], [("main", 1), ("second", 1)])
        self.assertEqual([u["name"] for u in r.data["unmatched"]], ["ناشناس"])
        main = {x["code"]: x for x in self._report()["rows"]}
        self.assertEqual((main["400827"]["manual_balance"], main["400827"]["note"]), ("2000", "چک ضمانت"))
        self.assertIsNone(main["112439"]["manual_balance"])       # not in finance's sheet
        second = self._report(book="second")["rows"][0]
        self.assertEqual(second["manual_balance"], "900")

    def test_finance_rows_read_before_the_party_was_in_the_book_land_after_its_import(self):
        """Finance's workbook first, آرپا's book after: «قنبری» is not «نیست» in the report."""
        from io import BytesIO

        from openpyxl import Workbook

        self._import()
        self._import([(1, "1405/07/02", 900, 0, "بابت فاکتور فروش 5 آقاي الف", "400827", "آقاي الف",
                       "12/008/001")], book="second")
        wb = Workbook()
        ws = wb.active
        ws.title = "14050917 غیر رسمی"
        ws.append(["گزارش وصولی منتهی به تاریخ 1405/09/17"])
        ws.append(["ردیف", "کد تفصیل", "نام طرف حساب", "ماه های گذشته", "جمع", "توضیحات"])
        ws.append([1, "400827", "الف", 900, 900, None])
        ws.append([2, "102381", "قنبري پايتخت رول", 2000, 2000, "ضایعاتی"])
        buf = BytesIO()
        wb.save(buf)
        buf.seek(0)
        buf.name = "وصولی.xlsx"
        r = self.client.post(f"{URL}/ledger/collections-import/", {"file": buf, "book": "main"}, format="multipart")
        self.assertEqual([u["code"] for u in r.data["unmatched"]], ["102381"])
        # The newer رول مارکت book has him: his figure is placed now.
        r = self._import([(1, "1405/07/02", 900, 0, "بابت فاکتور فروش 5 آقاي الف", "400827", "آقاي الف", "12/008/001"),
                          (2, "1405/06/31", 2000, 0, "بابت انتقال اول دوره", "102381", "قنبری پایتخت رول",
                           "12/008/001")], book="second")
        self.assertEqual(r.data["finance_matched"], 1)
        rows = {x["code"]: x for x in self._report(book="second")["rows"]}
        self.assertEqual((rows["102381"]["manual_balance"], rows["102381"]["note"]), ("2000", "ضایعاتی"))
        self.assertEqual(rows["400827"]["manual_balance"], "900")


class LedgerAccessAndUndoTests(LedgerBookBase):
    """Only finance and the admin change مطالبات; every key change can be undone for 72 hours."""

    def _grant(self, username, **kw):
        from apps.accounts.models import ModuleAccess

        u = _user(username, **kw)
        ModuleAccess.objects.create(user=u, module="sales2", allowed=True)
        return u

    def test_others_who_open_sales2_only_read(self):
        self._import()
        ids = [a for r in self._report()["rows"] for a in r["accounts"]][:1]
        self.client.force_authenticate(self._grant("sales", role="manager", department="sales_team"))
        data = self._report()
        self.assertFalse(data["can_manage"])
        self.assertEqual(self.client.post(f"{URL}/ledger/accounts/ignore/", {"ids": ids}, format="json").status_code, 403)
        self.assertEqual(self._import().status_code, 403)
        self.assertEqual(self.client.delete(f"{URL}/ledger/accounts/{ids[0]}/").status_code, 403)
        # Nor bring one back, nor rewrite why it was set aside.
        self.assertEqual(self.client.post(f"{URL}/ledger/accounts/ignore/", {"ids": ids, "ignored": False},
                                          format="json").status_code, 403)
        self.assertEqual(self.client.patch(f"{URL}/ledger/accounts/{ids[0]}/", {"ignored_note": "x"},
                                           format="json").status_code, 403)
        self.assertEqual(self.client.post(f"{URL}/ledger/changes/1/undo/").status_code, 403)

    def test_finance_staff_may_change_it(self):
        self.client.force_authenticate(self._grant("fin", role="operator", department="finance"))
        self.assertEqual(self._import().status_code, 200)
        self.assertTrue(self._report()["can_manage"])

    def _changes(self):
        return self.client.get(f"{URL}/ledger/changes/").data["changes"]

    def _undo(self, change_id):
        return self.client.post(f"{URL}/ledger/changes/{change_id}/undo/")

    def test_ignore_is_undone(self):
        self._import()
        apex = next(r for r in self._report()["rows"] if r["code"] == "400625")
        self.client.post(f"{URL}/ledger/accounts/ignore/", {"ids": apex["accounts"]}, format="json")
        change = self._changes()[0]
        self.assertEqual((change["kind"], change["undoable"]), ("ignore", True))
        self.assertEqual(self._undo(change["id"]).status_code, 200)
        self.assertIn("400625", [r["code"] for r in self._report()["rows"]])
        self.assertEqual(self._undo(change["id"]).status_code, 400)        # once only

    def test_a_reimport_is_undone_and_an_earlier_one_waits_for_the_later(self):
        from apps.sales2.models import LedgerAccount, LedgerEntry

        self._import()
        apex = LedgerAccount.objects.get(party_code="400625")
        apex.note = "یادداشت"
        apex.save()
        count = LedgerEntry.objects.count()
        self._import(BOOK[:4])
        first, second = sorted((c for c in self._changes() if c["kind"] == "book_import"), key=lambda c: c["id"])
        self.assertEqual(self._undo(first["id"]).status_code, 400)          # the later one is still in force
        self.assertEqual(self._undo(second["id"]).status_code, 200)
        self.assertEqual(LedgerEntry.objects.count(), count)
        self.assertEqual(LedgerAccount.objects.get(pk=apex.pk).note, "یادداشت")
        self.assertEqual(self._undo(first["id"]).status_code, 200)
        self.assertEqual(LedgerAccount.objects.count(), 0)

    def test_a_deleted_account_comes_back_with_its_rows(self):
        from apps.sales2.models import LedgerAccount

        self._import()
        acc = LedgerAccount.objects.get(party_code="400827", account_code="12/008/002")
        rows = acc.entries.count()
        self.client.delete(f"{URL}/ledger/accounts/{acc.pk}/")
        self.assertEqual(self._undo(self._changes()[0]["id"]).status_code, 200)
        self.assertEqual(LedgerAccount.objects.get(pk=acc.pk).entries.count(), rows)

    def test_after_72_hours_nothing_is_undone(self):
        from datetime import timedelta

        from django.utils import timezone

        from apps.sales2.models import LedgerChange

        self._import()
        LedgerChange.objects.update(created_at=timezone.now() - timedelta(hours=73))
        change = self._changes()[0]
        self.assertFalse(change["undoable"])
        self.assertEqual(self._undo(change["id"]).status_code, 400)


class CommissionWorkbookFillTests(Sales2Base):
    """«تکمیل اکسل پورسانت»: the list of the pre-invoice date, 200 cartons − 3%."""

    def setUp(self):
        super().setUp()
        from apps.sales2.models import PriceSheet, PriceSheetRow

        def sheet(official, day_key, base):
            jm, jd = day_key
            s = PriceSheet.objects.create(name=f"{'رسمی' if official else 'غیر رسمی'} 48", grammage=48,
                                          is_official=official, base_fi_rial=base,
                                          jalali_year=1405, jalali_month=jm, jalali_day=jd)
            PriceSheetRow.objects.create(sheet=s, width_mm=79, length_m=36, cut_fee_rial=30000)
            return s

        sheet(False, (6, 12), 225000)   # 79×36×225000×103%÷1000 + 30000 = 689,097
        sheet(False, (7, 14), 352000)   # … = 1,061,120.64 → 1,061,121
        sheet(True, (7, 14), 324000)    # … = 979,099.68 → 979,100

    def workbook(self, rows):
        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active
        ws.title = "مهدیس"
        ws["A1"] = "اطلاعات فاکتور"
        hdr = ["تاریخ پیش فاکتور", "نوع لیست قیمت", "تاريخ برگه", "شماره برگه", "نام طرف حساب", "نام کالا",
               "تعداد", "في", "مبلغ خالص", "ماليات", "مبلغ + ارزش افزوده ", "مبلغ پرداختی ", "نحوه فروش",
               "نوع کالا", None, "قیمت کاغذ", "نوع کاغذ", "گرماژ", "قیمت نهایی کاغذ", "اجرت", "فی"]
        for i, h in enumerate(hdr, 1):
            ws.cell(2, i, h)
        for n, (pre, product, tax, g) in enumerate(rows, start=3):
            ws.cell(n, 1, pre)
            ws.cell(n, 6, product)
            ws.cell(n, 7, 100)
            ws.cell(n, 10, tax)
            ws.cell(n, 18, g)
            ws.cell(n, 21, f"=S{n}+T{n}")
        buf = BytesIO()
        wb.save(buf)
        buf.seek(0)
        buf.name = "آبان.xlsx"
        return buf

    def fill(self, rows):
        import base64

        from openpyxl import load_workbook

        r = self.client.post(f"{URL}/commission/fill-workbook/", {"file": self.workbook(rows)}, format="multipart")
        self.assertEqual(r.status_code, 200, r.data)
        ws = load_workbook(BytesIO(base64.b64decode(r.data["file_b64"]))).active
        return r.data, ws

    def test_list_of_the_pre_invoice_date_less_three_percent(self):
        data, ws = self.fill([
            ("1405/06/18", "79 - 36 - ساده", 0, 48),     # → 12 شهریور
            ("1405/07/13", "79 - 36 - ساده", 0, 48),     # the day before 14 مهر: still 12 شهریور
            ("1405/07/14", "79 - 36 - ساده", 0, 48),     # → 14 مهر
            ("1405/07/20", "79 - 36 - ساده", 5000, 48),  # ماليات → رسمی 14 مهر
        ])
        self.assertEqual([ws.cell(r, 19).value for r in (3, 4, 5, 6)],
                         [round(689097 * 0.97), round(689097 * 0.97),
                          round(1061121 * 0.97), round(979100 * 0.97)])
        self.assertEqual(data["summary"], {"filled": 4, "warn": 0, "empty": 0})
        self.assertIn("1405/06/12", data["rows"][1]["list"])
        # The workbook's own formulas come back untouched.
        self.assertEqual(ws["U3"].value, "=S3+T3")

    def test_nothing_is_guessed(self):
        data, ws = self.fill([
            (None, "79 - 36 - ساده", 0, 48),                         # no pre-invoice date
            ("1405/07/20", "79 - 36 - ساده", 0, None),               # no grammage
            ("1405/07/20", "ليبل 57*40 - حرارتي - ساده", 0, 48),     # a label
            ("1405/07/20", "79 - 34 - ساده", 0, 48),                 # size not in the list
            ("1405/05/01", "79 - 36 - ساده", 0, 48),                 # before any list
        ])
        self.assertEqual(data["summary"], {"filled": 0, "warn": 0, "empty": 5})
        self.assertTrue(all(ws.cell(r, 19).value is None for r in range(3, 8)))
        self.assertIn("79×34", data["rows"][3]["note"])

    def test_after_the_newest_list_is_flagged(self):
        data, ws = self.fill([("1405/08/09", "79 - 36 - ساده", 0, 48)])
        self.assertEqual(data["summary"]["warn"], 1)
        self.assertEqual(ws["S3"].value, round(1061121 * 0.97))


class ReceivablesWipeTests(Sales2Base):
    """پاک‌سازی مطالبات: only آرپا-sourced data goes; reload brings it back."""

    def test_wipe_and_reload(self):
        from apps.crm.models import SalesInvoice, SalesInvoiceItem
        from apps.sales2.models import CustomerAccount

        inv = SalesInvoice.objects.create(code="w1", number="1", customer=self.customer,
                                          issued_at=date(2026, 4, 5), amount_rial=2000,
                                          total_rial=2000, settled_rial=500, unsettled_rial=1500)
        SalesInvoiceItem.objects.create(invoice=inv, product=self.roll, product_name="رول ۵۷",
                                        quantity=2, unit_price_rial=1000, amount_rial=2000)
        self.assertEqual(self.client.post(f"{URL}/receivables/wipe/", {"reload": True}, format="json").status_code, 200)
        self.assertTrue(SalesDocument.objects.filter(external_ref="arpa:w1").exists())
        own = self.make(kind="proforma", issue=False)
        CustomerAccount.objects.update_or_create(customer=self.customer, defaults={"opening_balance_rial": 900})

        url = f"{URL}/receivables/wipe/"
        self.assertEqual(self.client.post(url, {"parts": ["arpa"], "confirm": "نه"}, format="json").status_code, 400)
        r = self.client.post(url, {"parts": ["arpa", "openings"], "confirm": "پاک شود"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertFalse(SalesDocument.objects.filter(external_ref__startswith="arpa:").exists())
        self.assertFalse(Receipt.objects.exists())
        self.assertTrue(SalesDocument.objects.filter(pk=own["id"]).exists())  # proforma stays
        self.assertEqual(CustomerAccount.objects.get(customer=self.customer).opening_balance_rial, 0)

        self.client.post(url, {"reload": True}, format="json")
        self.assertEqual(Receipt.objects.get().amount_rial, 500)

    def test_admins_only(self):
        self.client.force_authenticate(_user("s", role="manager", department="sales_team"))
        self.assertEqual(self.client.get(f"{URL}/receivables/wipe/").status_code, 403)


class AnalyticsTests(Sales2Base):
    """داشبورد کانال‌ها: an invoice without a channel is فروش همکار."""

    def setUp(self):
        super().setUp()
        from apps.sales.models import DimEmployee

        self.rep = DimEmployee.objects.create(code="r1", full_name_fa="کارشناس یک")
        a = self.make(qty=10, price=1000)   # no channel → همکار
        b = self.make(qty=5, price=1000)
        SalesDocument.objects.filter(pk=a["id"]).update(channel="", salesperson=self.rep)
        SalesDocument.objects.filter(pk=b["id"]).update(channel="b2b")

    def get(self, **params):
        r = self.client.get(f"{URL}/analytics/", params)
        self.assertEqual(r.status_code, 200, r.data)
        return r.data

    def test_blank_channel_counts_as_team(self):
        self.assertEqual(self.get(channel="team")["kpis"]["gross_rial"], 10000)
        # B2B is counted «مبلغ برگه» — VAT included — as فروش ۱ enters it.
        self.assertEqual(self.get(channel="b2b")["kpis"]["gross_rial"], 5500)
        everything = self.get()
        self.assertEqual(everything["kpis"]["gross_rial"], 15500)
        split = {c["key"]: c["net_rial"] for c in everything["channels"]}
        self.assertEqual(split, {"team": 10000, "b2b": 5500, "organizational": 0})

    def test_rep_narrows_everything_and_lists_invoices(self):
        d = self.get(rep=self.rep.id)
        self.assertEqual(d["kpis"]["invoices"], 1)
        self.assertEqual(len(d["recent_invoices"]), 1)
        self.assertEqual([r["name"] for r in d["reps"]], ["کارشناس یک"])

    def test_no_cost_means_no_margin_rather_than_a_full_one(self):
        from apps.sales2.models import SalesDocumentLine

        SalesDocumentLine.objects.update(unit_cost_rial=0)
        self.assertIsNone(self.get()["kpis"]["margin_pct"])

    def test_bad_params_fall_back(self):
        d = self.get(channel="nope", **{"from": "x", "to": "1405-13"})
        self.assertEqual(d["channel"], "all")
        self.assertTrue(d["months"])


class AnalyticsInvoiceListTests(AnalyticsTests):
    def test_list_filters_by_channel_and_day(self):
        from django.utils import timezone

        r = self.client.get(f"{URL}/analytics/invoices/", {"channel": "team"})
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["count"], 1)
        self.assertEqual(r.data["rows"][0]["channel"], "team")
        today = timezone.localdate().isoformat()
        self.assertEqual(self.client.get(f"{URL}/analytics/invoices/", {"day": today}).data["count"], 2)
        self.assertEqual(self.client.get(f"{URL}/analytics/invoices/", {"product": "nothing"}).data["count"], 0)


class AnalyticsDetailTests(AnalyticsTests):
    def test_every_section_answers(self):
        for m in ("new_customers", "customers", "target", "collection", "receivables",
                  "products", "calls", "invoices", "nonsense"):
            r = self.client.get(f"{URL}/analytics/detail/", {"metric": m, "rep": self.rep.id})
            self.assertEqual(r.status_code, 200, (m, r.data))
            self.assertTrue(r.data["tables"], m)

    def test_new_customers_of_one_rep(self):
        r = self.client.get(f"{URL}/analytics/detail/", {"metric": "new_customers", "rep": self.rep.id})
        self.assertEqual([x["customer"] for x in r.data["tables"][0]["rows"]], ["شرکت الف"])


class LedgerAdjustmentTests(LedgerBookBase):
    """Finance's own correction to a party's balance, beside آرپا's rows, with its reason."""

    def _acc(self):
        from apps.sales2.models import LedgerAccount

        return LedgerAccount.objects.get(party_code="400827", account_code="12/008/002")

    def _add(self, acc, amount, reason="تخفیف توافقی", day="2026-10-01"):
        return self.client.post(f"{URL}/ledger/accounts/{acc.pk}/adjustments/",
                                {"amount": amount, "reason": reason, "date": day}, format="json")

    def test_a_correction_moves_the_balance_and_keeps_arpa_control(self):
        self._import()
        acc = self._acc()
        r = self._add(acc, -700)
        self.assertEqual(r.status_code, 201, r.content)
        row = {x["code"]: x for x in self._report()["rows"]}["400827"]
        self.assertEqual(row["balance"], str(600 + 1700 + 500 - 700))
        self.assertEqual(row["adjustment"], "-700")
        self.assertEqual(row["adjustments"][0]["reason"], "تخفیف توافقی")
        self.assertTrue(row["reconciled"])                       # آرپا's own figure still agrees
        self.assertEqual(row["file_balance"], str(600 + 1700 + 500))
        # Taking off pays the oldest first: the opening, then 100 of فاکتور 168.
        d = self.client.get(f"{URL}/ledger/accounts/{acc.pk}/", {"as_of": "2026-10-13"}).data
        self.assertEqual((d["arpa_balance"], d["adjustment"], d["balance"]), ("2300", "-700", "1600"))
        self.assertEqual({i["label"]: i["remaining"] for i in d["items"]}, {"مانده قبل از دوره": "0", "168": "1600"})

    def test_adding_is_owed_from_its_date_and_needs_a_reason(self):
        self._import()
        acc = self._acc()
        self.assertEqual(self._add(acc, 500, reason=" ").status_code, 400)
        self.assertEqual(self._add(acc, 0).status_code, 400)
        self.assertEqual(self._add(acc, 500).status_code, 201)
        row = {x["code"]: x for x in self._report()["rows"]}["400827"]
        self.assertEqual(row["buckets"]["1405-07"], "500")       # 2026-10-01 is مهر 1405

    def test_change_remove_and_undo(self):
        from apps.sales2.models import LedgerAdjustment, LedgerChange

        self._import()
        acc = self._acc()
        pk = self._add(acc, -700).data["id"]
        r = self.client.patch(f"{URL}/ledger/adjustments/{pk}/", {"amount": -300, "reason": "اصلاح شد"}, format="json")
        self.assertEqual((r.status_code, r.data["amount"], r.data["reason"]), (200, "-300", "اصلاح شد"))
        self.assertEqual(self.client.delete(f"{URL}/ledger/adjustments/{pk}/").status_code, 204)
        self.assertFalse(LedgerAdjustment.objects.exists())
        changes = list(LedgerChange.objects.filter(kind="adjust").order_by("-pk"))
        self.assertEqual(self.client.post(f"{URL}/ledger/changes/{changes[0].pk}/undo/").status_code, 200)
        self.assertEqual(LedgerAdjustment.objects.get(pk=pk).amount_rial, -300)   # back
        self.client.post(f"{URL}/ledger/changes/{changes[1].pk}/undo/")
        self.assertEqual(LedgerAdjustment.objects.get(pk=pk).amount_rial, -700)   # its edit undone
        self.client.post(f"{URL}/ledger/changes/{changes[2].pk}/undo/")
        self.assertFalse(LedgerAdjustment.objects.exists())                       # never added

    def test_it_survives_a_new_book_and_an_undone_one(self):
        from apps.sales2.models import LedgerAdjustment, LedgerChange

        self._import()
        self._add(self._acc(), -700)
        self._import()
        self.assertEqual(LedgerAdjustment.objects.get().account, self._acc())
        later = LedgerChange.objects.filter(kind="book_import").order_by("-pk").first()
        self.assertEqual(self.client.post(f"{URL}/ledger/changes/{later.pk}/undo/").status_code, 200)
        self.assertEqual(LedgerAdjustment.objects.get().account, self._acc())

    def test_only_finance_and_the_admin_correct(self):
        from apps.accounts.models import ModuleAccess

        self._import()
        acc = self._acc()
        u = _user("sales-adj", role="manager", department="sales_team")
        ModuleAccess.objects.create(user=u, module="sales2", allowed=True)
        self.client.force_authenticate(u)
        self.assertEqual(self._add(acc, -700).status_code, 403)
        fin = _user("fin-adj", role="operator", department="finance")
        ModuleAccess.objects.create(user=fin, module="sales2", allowed=True)
        self.client.force_authenticate(fin)
        self.assertEqual(self._add(acc, -700).status_code, 201)


class ExportTests(AnalyticsTests):
    """خروجی اکسل هر صفحه: opens, and holds what the page holds."""

    def book(self, what, **params):
        from openpyxl import load_workbook

        r = self.client.get(f"{URL}/export/{what}/", params)
        self.assertEqual(r.status_code, 200, what)
        return load_workbook(BytesIO(r.content))

    def test_every_export_opens(self):
        from apps.sales2.views_export import EXPORTS

        for what in EXPORTS:
            params = {"id": self.customer.id} if what == "customer" else {"channel": "all"}
            self.assertIn("فیلترها", self.book(what, **params).sheetnames)
        for metric in ("new_customers", "customers", "target", "collection", "receivables", "products", "calls"):
            self.book("detail", metric=metric, channel="all")

    def test_documents_follow_the_filters(self):
        doc = SalesDocument.objects.filter(kind="invoice", status="issued").first()
        ws = self.book("documents", kind="invoice", search=doc.number).worksheets[0]
        self.assertEqual([c.value for c in ws["B"]][3:], [doc.number])
        net = [c.value for c in ws[3]].index("خالص (ریال)") + 1
        self.assertEqual(ws.cell(4, net).value, float(doc.net_rial))
        self.assertEqual(self.book("documents", kind="return").worksheets[0].max_row, 3)

    def test_only_those_who_may_see_the_page(self):
        self.client.force_authenticate(_user("rep1", role="operator"))
        self.assertEqual(self.client.get(f"{URL}/export/documents/").status_code, 403)
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.get(f"{URL}/export/nothing/").status_code, 404)
