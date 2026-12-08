"""The site version: «2.<commits since 2.00>», from the git history of the live folder."""
import subprocess
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase
from rest_framework.test import APITestCase

from apps.core import version


class VersionTests(SimpleTestCase):
    def setUp(self):
        version.app_version.cache_clear()
        self.addCleanup(version.app_version.cache_clear)

    def run_git(self, subject):
        return mock.patch.object(
            subprocess, "run",
            return_value=subprocess.CompletedProcess([], 0, stdout=subject, stderr=""),
        )

    def test_each_commit_adds_one_hundredth(self):
        with self.run_git("0\n"):
            self.assertEqual(version.app_version(), "2.00")
        version.app_version.cache_clear()
        with self.run_git("7\n"):
            self.assertEqual(version.app_version(), "2.07")
        version.app_version.cache_clear()
        with self.run_git("123\n"):
            self.assertEqual(version.app_version(), "2.123")

    def test_no_git_history_falls_back(self):
        with mock.patch.object(subprocess, "run", side_effect=OSError):
            self.assertEqual(version.app_version(), "2.00")

    def test_an_explicit_value_wins(self):
        with mock.patch.dict("os.environ", {"APP_VERSION": "1.99"}):
            self.assertEqual(version.app_version(), "1.99")


class VersionInSettingsTests(APITestCase):
    def test_site_settings_carry_the_version(self):
        user = get_user_model().objects.create_user("v_user", password="x")
        self.client.force_authenticate(user)
        with mock.patch("apps.core.views.app_version", return_value="1.42"):
            res = self.client.get("/api/executive/site-settings/")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["version"], "1.42")
