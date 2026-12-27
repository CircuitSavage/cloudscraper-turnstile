"""Error mapping tests. No network: Peak's replies are canned.

The reply bodies are copies of what api.peak.fo sent on 2026-12-21 and
2026-12-24. Run: ``python -m unittest discover -s tests -v``.
"""

import unittest
from unittest import mock

import requests

from cloudscraper_turnstile import PeakClient, PeakError, PeakProxyError, create_scraper
from cloudscraper_turnstile import peak as peak_module
from cloudscraper_turnstile.peak import _proxy_host

from test_scraper import (
    INTERSTITIAL_HTML,
    SITEKEY,
    TARGET_URL,
    TURNSTILE_HTML,
    FakeResponse,
    scripted_transport,
)

PROXY_REPLY = {
    "success": False,
    "error": "Proxy connection failed - verify proxy format (http://user:pass@ip:port) and availability",
    "error_code": "proxy_error",
    "task_id": "57ae8ca3-cfb1-406d-b8c7-b651c2aa22b8",
}
TIMEOUT_REPLY = {
    "success": False,
    "error": "Request timed out - try again or use a faster proxy",
    "error_code": "timeout",
    "task_id": "03ecced5-fc7d-484b-ba9f-1cab2a2dd682",
}
UNKNOWN_REPLY = {
    "success": False,
    "error": "Solve failed - please try again",
    "error_code": "unknown",
    "task_id": "c1a6e6a6-a8c0-4db3-b3a3-054693ddb2cb",
}
MISSING_FIELDS_REPLY = {
    "success": False,
    "error": "Missing required fields: sitekey, url, proxy",
    "error_code": "missing_fields",
}
PROXY = "http://scott:tiger@203.0.113.7:8080"


class FakePeakResponse:
    def __init__(self, body, status=200):
        self._body = body
        self.status_code = status
        self.text = repr(body)

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


def replying(body, status=200):
    return mock.patch.object(
        peak_module.requests, "post", return_value=FakePeakResponse(body, status)
    )


class ClientErrorTests(unittest.TestCase):
    def setUp(self):
        self.client = PeakClient("pk_test_key")

    def test_proxy_error_with_a_proxy_names_the_host_and_hides_the_login(self):
        with replying(PROXY_REPLY):
            with self.assertRaises(PeakProxyError) as ctx:
                self.client.solve_turnstile(SITEKEY, TARGET_URL, proxy=PROXY)
        exc = ctx.exception
        self.assertTrue(exc.proxy_sent)
        self.assertEqual(exc.error_code, "proxy_error")
        self.assertEqual(exc.status_code, 200)
        self.assertEqual(exc.task_id, PROXY_REPLY["task_id"])
        text = str(exc)
        self.assertTrue(text.startswith(PROXY_REPLY["error"]))
        self.assertIn("(203.0.113.7:8080)", text)
        self.assertNotIn("scott", text)
        self.assertNotIn("tiger", text)

    def test_proxy_error_without_a_proxy_points_at_peak(self):
        with replying(PROXY_REPLY):
            with self.assertRaises(PeakProxyError) as ctx:
                self.client.solve_turnstile(SITEKEY, TARGET_URL)
        self.assertFalse(ctx.exception.proxy_sent)
        self.assertIn("sent no proxy", str(ctx.exception))
        self.assertIn(peak_module.STATUS_URL, str(ctx.exception))
        self.assertNotIn("curl", str(ctx.exception))

    def test_proxy_set_on_the_client_counts_as_sent(self):
        client = PeakClient("pk_test_key", proxy=PROXY)
        with replying(PROXY_REPLY):
            with self.assertRaises(PeakProxyError) as ctx:
                client.solve_turnstile(SITEKEY, TARGET_URL)
        self.assertTrue(ctx.exception.proxy_sent)

    def test_5s_proxy_error(self):
        with replying(PROXY_REPLY):
            with self.assertRaises(PeakProxyError) as ctx:
                self.client.solve_cloudflare5s(TARGET_URL, proxy=PROXY)
        self.assertTrue(ctx.exception.proxy_sent)
        self.assertIn("203.0.113.7:8080", str(ctx.exception))

    def test_proxy_error_is_still_a_peak_error(self):
        self.assertTrue(issubclass(PeakProxyError, PeakError))

    def test_other_replies_keep_their_text_and_gain_fields(self):
        cases = [(TIMEOUT_REPLY, 200), (UNKNOWN_REPLY, 200), (MISSING_FIELDS_REPLY, 400)]
        for reply, status in cases:
            with self.subTest(code=reply["error_code"]):
                with replying(reply, status):
                    with self.assertRaises(PeakError) as ctx:
                        self.client.solve_turnstile(SITEKEY, TARGET_URL, proxy=PROXY)
                exc = ctx.exception
                self.assertIs(type(exc), PeakError)
                self.assertEqual(str(exc), reply["error"])
                self.assertEqual(exc.error_code, reply["error_code"])
                self.assertEqual(exc.status_code, status)
                self.assertEqual(exc.task_id, reply.get("task_id"))

    def test_reply_without_a_code(self):
        with replying({"success": False, "error": "insufficient balance"}):
            with self.assertRaises(PeakError) as ctx:
                self.client.solve_turnstile(SITEKEY, TARGET_URL)
        self.assertEqual(str(ctx.exception), "insufficient balance")
        self.assertIsNone(ctx.exception.error_code)
        self.assertIsNone(ctx.exception.task_id)

    def test_non_json_reply_carries_the_status(self):
        with replying(ValueError("no json"), 502):
            with self.assertRaises(PeakError) as ctx:
                self.client.solve_turnstile(SITEKEY, TARGET_URL)
        self.assertEqual(ctx.exception.status_code, 502)

    def test_reply_that_is_no_object(self):
        with replying(["x"]):
            with self.assertRaises(PeakError):
                self.client.solve_turnstile(SITEKEY, TARGET_URL)

    def test_status_does_not_leak_from_an_earlier_call(self):
        with replying(MISSING_FIELDS_REPLY, 400):
            with self.assertRaises(PeakError):
                self.client.solve_turnstile(SITEKEY, TARGET_URL)
        # A patched _post (what the other test file does) sets no status.
        with mock.patch.object(PeakClient, "_post", return_value=PROXY_REPLY):
            with self.assertRaises(PeakProxyError) as ctx:
                self.client.solve_turnstile(SITEKEY, TARGET_URL)
        self.assertIsNone(ctx.exception.status_code)

    def test_errors_raised_before_any_request_have_empty_fields(self):
        with self.assertRaises(PeakError) as ctx:
            self.client.solve_cloudflare5s(TARGET_URL)
        self.assertIsNone(ctx.exception.error_code)
        self.assertIsNone(ctx.exception.status_code)

    def test_proxy_host(self):
        self.assertEqual(_proxy_host("http://u:p@proxy.example:3128"), "proxy.example:3128")
        self.assertEqual(_proxy_host("u:p@10.0.0.1:1080"), "10.0.0.1:1080")
        self.assertEqual(_proxy_host("http://proxy.example"), "proxy.example")
        self.assertIsNone(_proxy_host("1.2.3.4:8080:u:p"))
        self.assertIsNone(_proxy_host(""))


class ScraperErrorTests(unittest.TestCase):
    def test_get_raises_proxy_error_for_the_session_proxy(self):
        scraper = create_scraper(api_key="pk_test_key")
        scraper.proxies = {"https": PROXY}
        transport = scripted_transport(FakeResponse(TARGET_URL, 403, TURNSTILE_HTML))
        with mock.patch.object(requests.Session, "request", transport):
            with replying(PROXY_REPLY):
                with self.assertRaises(PeakProxyError) as ctx:
                    scraper.get(TARGET_URL)
        self.assertTrue(ctx.exception.proxy_sent)
        self.assertIn("203.0.113.7:8080", str(ctx.exception))

    def test_get_on_the_5s_page(self):
        scraper = create_scraper(api_key="pk_test_key", proxy=PROXY)
        transport = scripted_transport(FakeResponse(TARGET_URL, 403, INTERSTITIAL_HTML))
        with mock.patch.object(requests.Session, "request", transport):
            with replying(PROXY_REPLY):
                with self.assertRaises(PeakProxyError):
                    scraper.get(TARGET_URL)

    def test_get_with_no_proxy(self):
        scraper = create_scraper(api_key="pk_test_key")
        transport = scripted_transport(FakeResponse(TARGET_URL, 403, TURNSTILE_HTML))
        with mock.patch.object(requests.Session, "request", transport):
            with replying(PROXY_REPLY):
                with self.assertRaises(PeakProxyError) as ctx:
                    scraper.get(TARGET_URL)
        self.assertFalse(ctx.exception.proxy_sent)


if __name__ == "__main__":
    unittest.main()
