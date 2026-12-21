"""The production settings module refuses to boot misconfigured.

These construct the settings object directly rather than activating it, so
the suite keeps running under cmweb.settings.test while still proving what
a real deployment would get.
"""
import importlib
import os
import sys
import unittest
from unittest import mock

from django.core.exceptions import ImproperlyConfigured

MODULE = "cmweb.settings.prod"
GOOD_KEY = "k" * 64
BASE_ENV = {"DJANGO_SECRET_KEY": GOOD_KEY, "ALLOWED_HOSTS": "studio.example"}


def _settings(**env):
    """Import the module fresh, so each case sees its own environment."""
    merged = dict(BASE_ENV, **env)
    present = {k: v for k, v in merged.items() if v is not None}
    with mock.patch.dict(os.environ, present, clear=False):
        for key, value in merged.items():
            if value is None:
                os.environ.pop(key, None)
        sys.modules.pop(MODULE, None)
        try:
            return importlib.import_module(MODULE)
        finally:
            sys.modules.pop(MODULE, None)


class ProdSettingsTests(unittest.TestCase):

    def test_https_only_cookies_and_redirect_are_the_default(self):
        s = _settings()
        self.assertFalse(s.DEBUG)
        self.assertTrue(s.SECURE_SSL_REDIRECT)
        self.assertTrue(s.SESSION_COOKIE_SECURE)
        self.assertTrue(s.CSRF_COOKIE_SECURE)
        self.assertTrue(s.SESSION_COOKIE_HTTPONLY)
        self.assertEqual(s.SECURE_HSTS_SECONDS, 31536000)
        self.assertEqual(s.ALLOWED_HOSTS, ["studio.example"])

    def test_a_deployment_can_opt_out_explicitly(self):
        s = _settings(DJANGO_SECURE_SSL_REDIRECT="0",
                      DJANGO_SESSION_COOKIE_SECURE="false",
                      DJANGO_HSTS_SECONDS="0")
        self.assertFalse(s.SECURE_SSL_REDIRECT)
        self.assertFalse(s.SESSION_COOKIE_SECURE)
        self.assertEqual(s.SECURE_HSTS_SECONDS, 0)

    def test_an_empty_allowed_hosts_refuses_to_boot(self):
        with self.assertRaises(ImproperlyConfigured) as caught:
            _settings(ALLOWED_HOSTS=None, DJANGO_ALLOWED_HOSTS=None)
        self.assertIn("ALLOWED_HOSTS", str(caught.exception))

    def test_either_allowed_hosts_variable_is_accepted(self):
        s = _settings(ALLOWED_HOSTS=None, DJANGO_ALLOWED_HOSTS="a.example,b.example")
        self.assertEqual(s.ALLOWED_HOSTS, ["a.example", "b.example"])

    def test_the_development_secret_key_refuses_to_boot(self):
        with self.assertRaises(ImproperlyConfigured) as caught:
            _settings(DJANGO_SECRET_KEY="django-insecure-abc")
        self.assertIn("insecure development key", str(caught.exception))

    def test_cross_origin_browsers_are_named_never_all(self):
        s = _settings(DJANGO_CORS_ALLOWED_ORIGINS="https://studio.example")
        self.assertFalse(s.CORS_ALLOW_ALL_ORIGINS)
        self.assertEqual(s.CORS_ALLOWED_ORIGINS, ["https://studio.example"])
        self.assertEqual(s.CSRF_TRUSTED_ORIGINS, ["https://studio.example"])

    def test_the_forwarded_scheme_is_trusted_only_when_asked(self):
        # Django's own default is None; the module must not set it blindly.
        self.assertIsNone(getattr(_settings(), "SECURE_PROXY_SSL_HEADER", None))
        s = _settings(DJANGO_BEHIND_TLS_PROXY="1")
        self.assertEqual(s.SECURE_PROXY_SSL_HEADER,
                         ("HTTP_X_FORWARDED_PROTO", "https"))
