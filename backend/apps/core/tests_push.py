"""Notifications on the device itself (apps.core.push)."""
from unittest import mock

from cryptography.hazmat.primitives.asymmetric import ec
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APITestCase

from apps.core import push
from apps.core.models import Notification, PushSubscription

P256DH = "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
AUTH = "BTBZMqHH6r4Tts7J_aSIgg"
FCM = "https://fcm.googleapis.com/fcm/send/abc"


def _user(name, **kw):
    return get_user_model().objects.create_user(username=name, password="x", **kw)


class _Now:
    """The pool, without the threads."""

    def submit(self, fn, *args):
        fn(*args)


class CryptoTests(SimpleTestCase):
    def test_the_rfc_8291_example(self):
        private = ec.derive_private_key(
            int.from_bytes(push.unb64("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), "big"), ec.SECP256R1())
        got = push.encrypt(b"When I grow up, I want to be a watermelon", P256DH, AUTH,
                           salt=push.unb64("DGv6ra1nlYgDCS1FRnbzlw"), private=private)
        self.assertEqual(push.b64(got), (
            "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6Tlz"
            "AC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN"))

    def test_the_key_is_stable_and_the_token_verifies(self):
        import jwt

        self.assertEqual(push.public_key(), push.public_key())
        self.assertEqual(len(push.unb64(push.public_key())), 65)
        token = push._authorization(FCM).split("t=")[1].split(",")[0]
        key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), push.unb64(push.public_key()))
        claims = jwt.decode(token, key, algorithms=["ES256"], audience="https://fcm.googleapis.com")
        self.assertTrue(claims["sub"].startswith(("https:", "mailto:")))

    def test_only_the_browsers_own_push_services(self):
        for ok in (FCM, "https://updates.push.services.mozilla.com/wpush/v2/x", "https://web.push.apple.com/x",
                   "https://wns2-par02p.notify.windows.com/w/?token=x"):
            self.assertTrue(push.valid_endpoint(ok), ok)
        for bad in ("http://fcm.googleapis.com/x", "https://localhost/x", "https://evilgoogleapis.com/x",
                    "https://fcm.googleapis.com:8443/x", "https://fcm.googleapis.com@evil.com/x",
                    "https://fcm.googleapis.com:x/", ""):
            self.assertFalse(push.valid_endpoint(bad), bad)


class DeliveryTests(TestCase):
    def setUp(self):
        push._down.clear()
        self.ali, self.sara = _user("p-ali"), _user("p-sara")
        self.device = PushSubscription.objects.create(user=self.ali, endpoint=FCM, p256dh=P256DH, auth=AUTH)

    def _notify(self, bulk=True, **kw):
        with mock.patch.object(push, "_executor", return_value=_Now()), \
                mock.patch.object(push, "send", **kw) as send, self.captureOnCommitCallbacks(execute=True):
            row = dict(verb="calendar", message="جلسه", target_label="office.Event", target_id="1")
            if bulk:
                Notification.objects.bulk_create([Notification(recipient=u, **row) for u in (self.ali, self.sara)])
            else:
                Notification.objects.create(recipient=self.ali, **row)
        return send

    def test_every_new_notification_reaches_its_recipients_devices(self):
        for bulk in (True, False):
            send = self._notify(bulk)
            send.assert_called_once()
            endpoint, _, _, payload = send.call_args.args
            self.assertEqual((endpoint, payload["title"], payload["body"]), (FCM, "تقویم", "جلسه"))
            self.assertEqual(Notification.objects.get(pk=payload["id"]).recipient, self.ali)

    def test_reading_one_does_not_send_it_again(self):
        self._notify(bulk=False)
        with mock.patch.object(push, "enqueue") as enqueue:
            Notification.objects.get().save()
        enqueue.assert_not_called()

    def test_a_device_that_is_gone_is_forgotten_a_refusal_is_not(self):
        self._notify(side_effect=push.PushError(403))
        self.assertTrue(PushSubscription.objects.exists())
        self._notify(side_effect=push.PushError(410))
        self.assertFalse(PushSubscription.objects.exists())

    def test_an_unreachable_service_is_tried_twice_then_rested(self):
        self.assertEqual(self._notify(side_effect=push.PushError(0)).call_count, 2)
        self.assertEqual(self._notify().call_count, 0)

    def test_a_deactivated_or_locked_account_gets_nothing(self):
        from apps.adminpanel.models import UserSecurity

        UserSecurity.objects.update_or_create(user=self.ali, defaults={"is_locked": True})
        self.assertEqual(self._notify().call_count, 0)
        UserSecurity.objects.update(is_locked=False)
        self.assertEqual(self._notify().call_count, 1)
        get_user_model().objects.filter(pk=self.ali.pk).update(is_active=False)
        self.assertEqual(self._notify().call_count, 0)


class DeviceTests(APITestCase):
    URL = "/api/executive/push/"

    def setUp(self):
        self.ali, self.sara = _user("d-ali"), _user("d-sara")
        self.body = {"endpoint": FCM, "keys": {"p256dh": P256DH, "auth": AUTH}}

    def test_a_shared_browser_belongs_to_whoever_signed_in_last(self):
        self.assertEqual(self.client.get(self.URL).status_code, 401)
        for u in (self.ali, self.sara):
            self.client.force_authenticate(u)
            self.assertEqual(self.client.post(self.URL, self.body, format="json").status_code, 200)
        self.assertEqual(PushSubscription.objects.get().user, self.sara)
        self.client.force_authenticate(self.ali)  # Not theirs to remove.
        self.client.delete(self.URL, {"endpoint": FCM}, format="json")
        self.assertTrue(PushSubscription.objects.exists())
        self.client.force_authenticate(self.sara)
        self.client.delete(self.URL, {"endpoint": FCM}, format="json")
        self.assertFalse(PushSubscription.objects.exists())

    def test_a_bad_subscription_is_refused(self):
        self.client.force_authenticate(self.ali)
        for bad in ({"endpoint": "https://10.0.0.1/x"}, {"keys": {"p256dh": "AAAA", "auth": AUTH}}, {"keys": "x"}):
            self.assertEqual(self.client.post(self.URL, {**self.body, **bad}, format="json").status_code, 400, bad)

    def test_the_test_button_says_what_happened(self):
        self.client.force_authenticate(self.ali)
        self.client.post(self.URL, self.body, format="json")
        for effect, ok in ((None, True), (push.PushError(0), False), (push.PushError(403), False)):
            with mock.patch.object(push, "send", side_effect=effect):
                r = self.client.post(self.URL + "test/", {"endpoint": FCM}, format="json")
            self.assertEqual(r.data["ok"], ok)

    def test_an_expired_device_is_told_to_subscribe_again(self):
        self.client.force_authenticate(self.ali)
        self.client.post(self.URL, self.body, format="json")
        with mock.patch.object(push, "send", side_effect=push.PushError(410)):
            r = self.client.post(self.URL + "test/", {"endpoint": FCM}, format="json")
        self.assertEqual((r.data["ok"], r.data["expired"]), (False, True))
        self.assertFalse(PushSubscription.objects.exists())
