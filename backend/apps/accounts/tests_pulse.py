"""The one background request of an open tab counts what each page lists."""
import subprocess
import sys

from django.conf import settings
from django.test import SimpleTestCase
from rest_framework.test import APITestCase

from apps.accounts import modules
from apps.accounts.models import Message, ModuleAccess, User
from apps.core.models import DimPeriod, Notification
from apps.finance.models import CashCategory, CashMovement
from apps.production.models import DimMachine, FactProduction


class PulseTests(APITestCase):
    URL = "/api/auth/pulse/"

    def setUp(self):
        self.ceo = User.objects.create_user("pulse_ceo", password="x", role="executive")
        self.seller = User.objects.create_user("pulse_rep", password="x", role="specialist", department="sales_team")

    def beat(self, user, **body):
        self.client.force_authenticate(user)
        return self.client.post(self.URL, body, format="json")

    def test_needs_sign_in(self):
        self.assertEqual(self.client.post(self.URL).status_code, 401)

    def test_bell_chat_and_presence(self):
        Notification.objects.create(recipient=self.ceo, verb="task", message="a")
        Notification.objects.create(recipient=self.ceo, verb="task", message="b", is_read=True)
        Notification.objects.create(recipient=self.seller, verb="task", message="c")
        Message.objects.create(sender=self.seller, recipient=self.ceo, body="سلام")
        self.assertEqual(self.beat(self.ceo).data, {"notifications": 1, "messages": 1})
        self.ceo.refresh_from_db()
        self.assertIsNotNone(self.ceo.last_seen)

    def test_approvals_match_the_pages(self):
        month = DimPeriod.objects.create(jalali_year=1405, jalali_month=9)
        a, b = (DimMachine.objects.create(code=c, name_fa=c) for c in ("pm1", "pm2"))
        for m in (a, b):  # one day by one person: one item
            FactProduction.objects.create(period=month, machine=m, status="submitted", submitted_by=self.seller)
        cat = CashCategory.objects.create(code="pulse", name_fa="p")
        for _ in range(2):  # one month: one item
            CashMovement.objects.create(period=month, category=cat, direction="in", amount_rial=1, status="submitted")
        self.assertEqual(self.beat(self.ceo, badges=True).data["approvals"], 2)
        self.assertEqual(self.beat(self.seller, badges=True).data["approvals"], 0)
        # A closed module counts nothing, as its API answers 403.
        key = next(m.key for m in modules.MODULES if any("/api/finance/approvals/".startswith(p) for p in m.api)
                   and not any("/api/finance/approvals/".startswith(p) for p in m.api_except))
        ModuleAccess.objects.create(user=self.ceo, module=key, allowed=False)
        modules.forget(self.ceo.pk)
        ceo = User.objects.get(pk=self.ceo.pk)
        self.assertEqual(self.beat(ceo, badges=True).data["approvals"], 1)


class StartupTests(SimpleTestCase):
    def test_urls_are_loaded_before_the_first_request(self):
        code = "import passenger_wsgi, sys; sys.exit(0 if 'config.urls' in sys.modules else 1)"
        self.assertEqual(subprocess.run([sys.executable, "-c", code], cwd=settings.BASE_DIR).returncode, 0)
