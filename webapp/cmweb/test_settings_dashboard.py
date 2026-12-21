"""The dashboard settings work over a plain-HTTP tunnel, and only there.

Constructed directly, like test_settings_prod.py, so the suite keeps running
under cmweb.settings.test.
"""
import importlib
import os
import sys
import unittest
from unittest import mock

DASHBOARD = "cmweb.settings.dashboard"
PROD = "cmweb.settings.prod"


def _fresh(module, env=None):
    with mock.patch.dict(os.environ, env or {}, clear=False):
        sys.modules.pop(module, None)
        try:
            return importlib.import_module(module)
        finally:
            sys.modules.pop(module, None)


class DashboardSettingsTests(unittest.TestCase):

    def test_plain_http_cookies_and_no_redirect(self):
        s = _fresh(DASHBOARD)
        self.assertFalse(s.SECURE_SSL_REDIRECT)
        self.assertFalse(s.SESSION_COOKIE_SECURE)
        self.assertFalse(s.CSRF_COOKIE_SECURE)
        self.assertEqual(s.SECURE_HSTS_SECONDS, 0)
        self.assertTrue(s.SESSION_COOKIE_HTTPONLY)

    def test_only_the_tunnelled_localhost_origins_are_trusted(self):
        s = _fresh(DASHBOARD)
        self.assertEqual(s.ALLOWED_HOSTS, ["localhost", "127.0.0.1"])
        self.assertIn("http://localhost:5173", s.CORS_ALLOWED_ORIGINS)
        self.assertIn("http://localhost:5173", s.CSRF_TRUSTED_ORIGINS)
        self.assertFalse(s.CORS_ALLOW_ALL_ORIGINS)
        self.assertNotIn("*", s.ALLOWED_HOSTS)
        self.assertTrue(s.CORS_ALLOW_CREDENTIALS)

    def test_production_keeps_its_secure_defaults(self):
        s = _fresh(PROD, {"DJANGO_SECRET_KEY": "k" * 64,
                          "ALLOWED_HOSTS": "studio.example"})
        self.assertTrue(s.SECURE_SSL_REDIRECT)
        self.assertTrue(s.SESSION_COOKIE_SECURE)
        self.assertTrue(s.CSRF_COOKIE_SECURE)
