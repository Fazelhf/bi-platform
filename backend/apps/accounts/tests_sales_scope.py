"""
محدوده‌ی بخش فروش — «فقط خودش»، «کانال فروش خودش»، «کل بخش فروش».

What has to hold: the setting changes what is *read* — in فروش, فروش ۲ and
سفارش‌ها, and in the menu that leads there — and never what may be written.
"""
from datetime import date

from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.accounts import modules
from apps.accounts.models import ModuleAccess, RoleSalesScope, User
from apps.crm.models import Customer, Product
from apps.orders.models import OrderSheet
from apps.orders.views import visible_sheets
from apps.sales.models import DimEmployee
from apps.sales.views import channel_readable, own_employee
from apps.sales2.models import Delivery, Receipt, ReceiptAllocation, SalesDocument, SalesDocumentLine


class ScopeBase(APITestCase):
    def setUp(self):
        cache.clear()
        self.ceo = User.objects.create_user("ceo", password="x", role="executive")
        self.mgr = User.objects.create_user("mgr", password="x", role="manager", department="sales_team")
        self.rep = User.objects.create_user("rep", password="x", role="operator", department="sales_team")
        self.peer = User.objects.create_user("peer", password="x", role="operator", department="sales_team")
        self.b2b = User.objects.create_user("b2b", password="x", role="manager", department="sales_b2b")
        self.fin = User.objects.create_user("fin", password="x", role="operator", department="finance")
        self.emp = {u: DimEmployee.objects.create(user=u, full_name_fa=u.username, code=u.username)
                    for u in (self.rep, self.peer, self.b2b)}

    def fresh(self, user):
        return User.objects.get(pk=user.pk)

    def as_(self, user):
        self.client.force_authenticate(self.fresh(user))

    def put(self, user, status=200, **values):
        self.as_(self.ceo)
        r = self.client.put(f"/api/auth/modules/{user.pk}/", values, format="json")
        self.assertEqual(r.status_code, status, r.content)
        return r.json()

    def put_role(self, role, department, status=200, **values):
        self.as_(self.ceo)
        r = self.client.put("/api/auth/modules/role/",
                            {"role": role, "department": department, **values}, format="json")
        self.assertEqual(r.status_code, status, r.content)
        return r.json()

    def me(self, user):
        self.as_(user)
        return self.client.get("/api/auth/me/").json()


class SettingTests(ScopeBase):
    def test_defaults(self):
        got = {u.username: modules.sales_scope(u) for u in (self.ceo, self.mgr, self.rep, self.fin)}
        self.assertEqual(got, {"ceo": "all", "mgr": "channel", "rep": "own", "fin": ""})

    def test_person_wins_over_role_and_empty_goes_back(self):
        self.put_role("operator", "sales_team", sales_scope="channel")
        self.assertEqual(modules.sales_scope(self.fresh(self.rep)), "channel")
        self.assertEqual(self.put(self.rep, sales_scope="own")["sales_scope"], "own")
        self.assertEqual(modules.sales_scope(self.fresh(self.rep)), "own")
        self.assertEqual(modules.sales_scope(self.fresh(self.peer)), "channel")
        self.put(self.rep, sales_scope="")
        self.assertEqual(modules.sales_scope(self.fresh(self.rep)), "channel")
        self.put_role("operator", "sales_team", sales_scope="")
        self.assertFalse(RoleSalesScope.objects.exists())
        self.assertEqual(modules.sales_scope(self.fresh(self.rep)), "own")

    def test_a_scope_set_outside_sales_is_kept(self):
        # Finance has no built-in scope, so «فقط خودش» is a real setting there.
        self.assertEqual(self.put(self.fin, sales_scope="own")["sales_scope"], "own")

    def test_a_refused_request_saves_nothing(self):
        self.put(self.rep, status=400, sales_scope="all", nonsense=True)
        self.assertEqual(self.fresh(self.rep).sales_scope, "")
        self.put(self.rep, status=400, sales_scope="everything")
        self.put(self.rep, status=400, sales_scope=["all"])
        self.put_role("operator", "sales_team", status=400, sales_scope="all", settings={"nonsense": True})
        self.assertFalse(RoleSalesScope.objects.exists())

    def test_all_puts_the_other_channels_in_the_menu(self):
        self.assertEqual(self.me(self.rep)["modules_granted"], [])
        self.put(self.rep, sales_scope="all")
        me = self.me(self.rep)
        self.assertEqual(sorted(me["modules_granted"]), ["sales_b2b", "sales_org"])
        self.assertTrue(channel_readable(self.fresh(self.rep), "b2b"))
        # A module closed by name stays closed.
        self.put(self.rep, sales_b2b=False)
        self.assertEqual(self.me(self.rep)["modules_granted"], ["sales_org"])
        self.assertEqual(self.me(self.ceo)["modules_granted"], [])


class SalesTests(ScopeBase):
    def test_reading_wider_never_writes_wider(self):
        for scope in ("channel", "all"):
            self.put(self.rep, sales_scope=scope)
            rep = self.fresh(self.rep)
            self.assertIsNone(own_employee(rep), scope)
            self.assertEqual(own_employee(rep, write=True), self.emp[self.rep], scope)

    def test_rep_with_the_whole_channel_still_cannot_change_the_team(self):
        self.put(self.rep, sales_scope="channel")
        self.as_(self.rep)
        r = self.client.post("/api/sales/roster/", {"employee": self.emp[self.peer].pk, "channel": "team"}, format="json")
        self.assertEqual(r.status_code, 403, r.content)

    def test_manager_narrowed_to_own(self):
        self.put(self.b2b, sales_scope="own")
        self.assertEqual(own_employee(self.fresh(self.b2b)), self.emp[self.b2b])


class OrdersTests(ScopeBase):
    def setUp(self):
        super().setUp()
        mk = OrderSheet.objects.create
        self.mine = mk(channel="team", created_by=self.rep, sales_manager=self.mgr, number="SO-1")
        self.peers = mk(channel="team", created_by=self.peer, sales_manager=self.mgr, number="SO-2")
        self.other = mk(channel="b2b", created_by=self.b2b, sales_manager=self.b2b, number="SO-3")
        self.draft = mk(channel="team", created_by=self.peer)
        self.private = mk(channel="mehr", created_by=self.ceo, number="NM-1")

    def seen(self, user):
        return set(visible_sheets(self.fresh(user)).values_list("number", flat=True))

    def test_each_scope(self):
        self.assertEqual(self.seen(self.rep), {"SO-1"})
        self.assertEqual(self.seen(self.mgr), {"SO-1", "SO-2"})
        self.put(self.rep, sales_scope="channel")
        self.assertEqual(self.seen(self.rep), {"SO-1", "SO-2"})
        # Never a colleague's draft or «نمابر مهر», even with everything open.
        self.put(self.rep, sales_scope="all")
        self.assertEqual(self.seen(self.rep), {"SO-1", "SO-2", "SO-3"})

    def test_own_still_opens_what_waits_for_ones_signature(self):
        self.put(self.mgr, sales_scope="own")
        self.assertEqual(self.seen(self.mgr), {"SO-1", "SO-2"})

    def test_no_channel_of_ones_own_is_not_every_channel(self):
        self.assertEqual(self.seen(self.fin), set())
        self.put(self.fin, sales_scope="channel")
        self.assertEqual(self.seen(self.fin), set())


class Sales2Tests(ScopeBase):
    def setUp(self):
        super().setUp()
        today = timezone.localdate()
        self.customer = Customer.objects.create(code="c1", name_fa="الف", first_contact_at=timezone.now(),
                                                channel="team", owner=self.emp[self.peer])

        def doc(n, who, channel, amount):
            return SalesDocument.objects.create(
                kind="invoice", status="issued", number=n, customer=self.customer, customer_name="الف",
                salesperson=self.emp[who], channel=channel, doc_date=today, net_rial=amount, total_rial=amount)

        self.docs = [doc("I1", self.rep, "team", 1), doc("I2", self.peer, "team", 10),
                     doc("I3", self.peer, "", 100), doc("I4", self.b2b, "b2b", 1000)]
        product = Product.objects.create(code="p1", name_fa="رول", dataset="real")
        for d in self.docs:
            SalesDocumentLine.objects.create(document=d, product=product, quantity=1, net_rial=d.net_rial, total_rial=d.net_rial)
            r = Receipt.objects.create(customer=self.customer, number=f"R{d.number}", received_on=today,
                                       amount_rial=d.total_rial, method="transfer")
            ReceiptAllocation.objects.create(receipt=r, invoice=d, amount_rial=d.total_rial)
            Delivery.objects.create(invoice=d, number=f"D{d.number}", delivery_date=today)
        for u in (self.rep, self.mgr, self.b2b, self.fin):
            ModuleAccess.objects.create(user=u, module="sales2", allowed=True)

    def numbers(self, user, what):
        self.as_(user)
        r = self.client.get(f"/api/sales2/{what}/")
        self.assertEqual(r.status_code, 200, r.content)
        return {x["number"][-2:] for x in r.json()["results"]}

    def test_papers_follow_the_scope(self):
        want = {self.rep: {"I1"}, self.b2b: {"I4"},
                # A paper with no channel is فروش همکار's.
                self.mgr: {"I1", "I2", "I3"},
                # Finance was let into the module and has no scope: all of it.
                self.fin: {"I1", "I2", "I3", "I4"}}
        for user, expected in want.items():
            for what in ("documents", "receipts", "deliveries"):
                self.assertEqual(self.numbers(user, what), expected, (user.username, what))

    def test_figures_follow_the_scope(self):
        for user, total in ((self.rep, 1), (self.mgr, 111), (self.b2b, 1000), (self.fin, 1111)):
            self.as_(user)
            name = user.username
            get = lambda what: self.client.get(f"/api/sales2/{what}").json()  # noqa: E731
            got = [get("summary/")["month_invoiced_rial"], get("sales-list/")["totals"]["net_rial"],
                   get("kpis/")["current"]["net_rial"], get("analytics/?channel=all")["kpis"]["net_rial"]]
            self.assertEqual([float(x) for x in got], [total] * 4, name)

    def test_an_account_tied_to_nobody_sees_nothing(self):
        loose = User.objects.create_user("loose", password="x", role="operator", department="sales_team")
        ModuleAccess.objects.create(user=loose, module="sales2", allowed=True)
        self.assertEqual(self.numbers(loose, "documents"), set())
        self.put(self.fin, sales_scope="channel")
        self.assertEqual(self.numbers(self.fin, "documents"), set())

    def test_a_rep_writes_in_their_own_name(self):
        # The customer belongs to a colleague; the draft is still the writer's,
        # and the answer is the document, not an error.
        self.as_(self.rep)
        r = self.client.post("/api/sales2/documents/", {
            "kind": "proforma", "customer": self.customer.pk, "salesperson": self.emp[self.peer].pk, "lines": [],
        }, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(SalesDocument.objects.get(pk=r.json()["id"]).salesperson, self.emp[self.rep])

    def test_a_manager_writes_in_their_own_channel(self):
        self.as_(self.mgr)
        body = {"kind": "proforma", "customer": self.customer.pk, "lines": []}
        r = self.client.post("/api/sales2/documents/", body, format="json")
        self.assertEqual(SalesDocument.objects.get(pk=r.json()["id"]).channel, "team")
        r = self.client.post("/api/sales2/documents/", {**body, "channel": "b2b"}, format="json")
        self.assertEqual(r.status_code, 403)
