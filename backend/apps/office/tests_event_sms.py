"""«همراه با پیامک» on a single calendar event."""
from datetime import datetime, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.office import calendar_rules
from apps.office.models_calendar import EventSms
from apps.office.views_calendar import personal_calendar

NOW = timezone.make_aware(datetime(2026, 11, 1, 10))
URL = "/api/office/calendar/events/"


def _user(name, phone=""):
    u = get_user_model().objects.create_user(username=name, password="x")
    u.phone = phone
    u.save()
    return u


class EventSmsTests(APITestCase):
    def setUp(self):
        self.owner = _user("e-owner", "09120000001")
        self.guest = _user("e-guest", "09120000002")
        self.client.force_authenticate(self.owner)

    def _create(self, **extra):
        r = self.client.post(URL, {
            "calendar": personal_calendar(self.owner).pk, "title": "بازدید", "priority": "normal",
            "start": "2026-11-02T10:00:00+03:30", "end": "2026-11-02T11:00:00+03:30",
            "attendees": [self.guest.pk], **extra}, format="json")
        self.assertEqual(r.status_code, 201, r.data)
        EventSms.objects.update(created_at=NOW)
        return r.data

    def _run(self, at):
        with mock.patch.object(calendar_rules, "_send_sms", return_value=True) as sms:
            calendar_rules.run(at)
        return [(c.args[0].username, c.args[1]) for c in sms.call_args_list]

    def test_without_the_tick_nothing_goes_by_sms(self):
        self.assertFalse(self._create()["sms"])
        self.assertEqual(self._run(NOW), [])
        self.assertEqual(self._run(NOW + timedelta(hours=23, minutes=31)), [])

    def test_with_it_the_invitation_and_the_reminder_do_once_each(self):
        self.assertTrue(self._create(sms=True)["sms"])
        sent = self._run(NOW)
        self.assertEqual([u for u, _ in sent], ["e-guest"])
        self.assertIn("دعوت", sent[0][1])
        self.assertEqual(self._run(NOW), [])
        due = NOW + timedelta(hours=23, minutes=31)  # The normal priority's 30 minutes before.
        self.assertEqual({u for u, _ in self._run(due)}, {"e-owner", "e-guest"})
        self.assertEqual(self._run(due), [])

    def test_a_new_time_and_a_cancellation_are_told_too(self):
        ev = self._create(sms=True)
        self._run(NOW)
        self.client.patch(f"{URL}{ev['id']}/", {"start": "2026-11-02T12:00:00+03:30", "end": "2026-11-02T13:00:00+03:30"}, format="json")
        self.client.post(f"{URL}{ev['id']}/cancel/", {"reason": "سفر"}, format="json")
        EventSms.objects.update(created_at=NOW)
        texts = [t for _, t in self._run(NOW)]
        self.assertEqual(len(texts), 2)
        self.assertIn("تغییر کرد", texts[0])
        self.assertIn("لغو شد", texts[1])

    def test_it_waits_for_the_sms_hours_and_is_dropped_once_the_event_is_over(self):
        self._create(sms=True)
        EventSms.objects.update(created_at=NOW + timedelta(hours=13))
        self.assertEqual(self._run(NOW + timedelta(hours=13)), [])  # 23:00
        self.assertEqual(EventSms.objects.count(), 1)
        self.assertEqual(len(self._run(NOW + timedelta(hours=22))), 1)  # 08:00
        self._create(sms=True)
        EventSms.objects.update(created_at=NOW + timedelta(hours=26))
        self.assertEqual(self._run(NOW + timedelta(hours=26)), [])
        self.assertEqual(EventSms.objects.count(), 0)

    def test_the_people_list_says_who_has_a_phone_not_the_number(self):
        r = self.client.get("/api/office/people/")
        row = next(p for p in r.data["people"] if p["id"] == self.guest.pk)
        self.assertTrue(row["has_phone"])
        self.assertNotIn("phone", row)
