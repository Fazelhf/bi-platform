from django.core.cache import cache
from rest_framework.test import APITestCase

from apps.accounts.models import User


class ModuleAccessTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.ceo = User.objects.create_user("ceo", password="x", role="executive")
        self.rep = User.objects.create_user("rep", password="x", role="manager", department="sales_team")
        self.buyer = User.objects.create_user("buyer", password="x", role="manager", department="commercial")

    def me(self, user):
        # A fresh instance, as each real request loads one.
        self.client.force_authenticate(User.objects.get(pk=user.pk))
        return self.client.get("/api/auth/me/").json()

    def set(self, user, **values):
        self.client.force_authenticate(self.ceo)
        r = self.client.put(f"/api/auth/modules/{user.pk}/", values, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()

    def test_defaults_follow_the_old_rules(self):
        me = self.me(self.rep)
        self.assertTrue(me["modules"]["sales_team"])
        self.assertTrue(me["modules"]["crm"])
        self.assertFalse(me["modules"]["hr"])
        self.assertFalse(me["modules"]["admin"])
        self.assertEqual(me["modules_granted"], [])

    def test_ceo_opens_the_admin_panel_with_every_code(self):
        me = self.me(self.ceo)
        self.assertTrue(me["is_admin_panel_user"])
        self.assertTrue(me["can_manage_modules"])
        from apps.adminpanel.permissions import has_permission

        self.assertTrue(has_permission(self.ceo, "users.delete"))

    def test_granting_opens_the_section_api_for_reading(self):
        self.set(self.rep, hr=True)
        self.assertIn("hr", self.me(self.rep)["modules_granted"])
        from apps.hr.permissions import is_hr_manager

        self.assertTrue(is_hr_manager(User.objects.get(pk=self.rep.pk)))

    def test_closing_blocks_the_api_even_for_the_owning_department(self):
        self.client.force_authenticate(self.buyer)
        self.assertEqual(self.client.get("/api/commercial/materials/").status_code, 200)
        self.set(self.buyer, commercial=False)
        self.client.force_authenticate(self.buyer)
        self.assertFalse(self.me(self.buyer)["modules"]["commercial"])
        self.client.force_authenticate(None)
        # The middleware reads the bearer token, as a real client sends it.
        from rest_framework_simplejwt.tokens import AccessToken

        token = str(AccessToken.for_user(self.buyer))
        r = self.client.get("/api/commercial/materials/", HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(r.status_code, 403)
        # The other half stays open.
        r = self.client.get("/api/commercial/foreign/dashboard/", HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertNotEqual(r.status_code, 403)

    def test_setting_equal_to_the_rule_is_dropped(self):
        row = self.set(self.rep, crm=True)
        self.assertEqual(row["overrides"], {})
        row = self.set(self.rep, crm=False)
        self.assertEqual(row["overrides"], {"crm": False})
        row = self.set(self.rep, crm=None)
        self.assertEqual(row["overrides"], {})

    def test_duty_modules_can_only_be_closed(self):
        row = self.set(self.rep, targets=True)
        self.assertEqual(row["overrides"], {})
        self.assertFalse(self.me(self.rep)["modules"]["targets"])

    def test_only_the_ceo_or_admin_sets_switches_and_never_their_own(self):
        self.client.force_authenticate(self.rep)
        self.assertEqual(self.client.get("/api/auth/modules/").status_code, 403)
        self.client.force_authenticate(self.ceo)
        r = self.client.put(f"/api/auth/modules/{self.ceo.pk}/", {"admin": False}, format="json")
        self.assertEqual(r.status_code, 403)
        board = self.client.get("/api/auth/modules/").json()
        self.assertNotIn(self.ceo.pk, [u["id"] for u in board["users"]])

    def test_confidential_modules_open_one_at_a_time(self):
        from rest_framework_simplejwt.tokens import AccessToken

        fin = User.objects.create_user("fin", password="x", role="manager", department="finance")
        me = self.me(fin)
        self.assertFalse(me["modules"]["commission"])
        self.assertFalse(me["modules"]["sales2"])
        self.set(fin, commission=True)
        token = str(AccessToken.for_user(fin))
        auth = {"HTTP_AUTHORIZATION": f"Bearer {token}"}
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get("/api/sales2/commission/", **auth).status_code, 200)
        # فروش ۲ itself stays closed.
        self.assertEqual(self.client.get("/api/sales2/receipts/", **auth).status_code, 403)
        board = self.client.get("/api/auth/modules/", HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.ceo)}").json()
        groups = {m["key"]: m["group"] for m in board["modules"]}
        self.assertEqual(groups["commission"], groups["sales2"])
