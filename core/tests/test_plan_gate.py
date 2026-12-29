"""core/plan_gate.py: which requests reach Django, and what the rest get."""
import time

from django.test import SimpleTestCase

from core.plan_gate import COOKIE_NAME, PlanGate, _day


class PlanGateTests(SimpleTestCase):
    def setUp(self):
        self.calls = []

        def app(environ, start_response):
            self.calls.append(environ["PATH_INFO"])
            start_response("200 OK", [("Content-Type", "text/plain")])
            return [b"django"]

        self.gate = PlanGate(app, "test-secret")

    def request(self, path, query="", method="GET", cookie=None, gate=None):
        environ = {"PATH_INFO": path, "QUERY_STRING": query, "REQUEST_METHOD": method}
        if cookie is not None:
            environ["HTTP_COOKIE"] = cookie
        status = {}

        def start_response(s, headers):
            status["s"], status["h"] = s, dict(headers)

        self.calls.clear()
        body = b"".join((gate or self.gate)(environ, start_response))
        return status["s"], status["h"], body, bool(self.calls)

    def test_passes_through(self):
        for path, query in [
            ("/plan/", ""), ("/plan/t/abc123/", ""), ("/plan/trips/", ""),
            ("/search/", "query=lourdes"), ("/health/", ""), ("/sites/lourdes/", "x=1"),
        ]:
            with self.subTest(path=path, query=query):
                self.assertTrue(self.request(path, query)[3])

    def test_post_passes_through(self):
        self.assertTrue(self.request("/plan/", "t=lourdes.2", method="POST")[3])

    def test_plan_query_without_cookie_gets_interstitial(self):
        status, headers, body, reached = self.request("/plan/", "t=lourdes.2")
        self.assertFalse(reached)
        self.assertTrue(status.startswith("200"))
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(headers["X-Robots-Tag"], "noindex, nofollow")
        self.assertIn(self.gate.token(_day()).encode(), body)
        self.assertLess(len(body), 1500)

    def test_head_has_no_body(self):
        status, _h, body, reached = self.request("/plan/", "t=lourdes.2", method="HEAD")
        self.assertFalse(reached)
        self.assertEqual(body, b"")

    def test_valid_cookie_today_and_yesterday(self):
        for offset in (0, 1):
            cookie = f"a=b; {COOKIE_NAME}={self.gate.token(_day(offset))}; c=d"
            with self.subTest(offset=offset):
                self.assertTrue(self.request("/plan/", "t=lourdes.2", cookie=cookie)[3])

    def test_stale_junk_or_malformed_cookie_is_gated(self):
        for cookie in (f"{COOKIE_NAME}={self.gate.token(_day(3))}", f"{COOKIE_NAME}=junk", 'bad"cookie;;=='):
            with self.subTest(cookie=cookie):
                self.assertFalse(self.request("/plan/", "t=lourdes.2", cookie=cookie)[3])

    def test_planner_json_without_cookie_is_403_json(self):
        status, headers, body, reached = self.request("/plan/build/")
        self.assertFalse(reached)
        self.assertTrue(status.startswith("403"))
        self.assertEqual(headers["Content-Type"], "application/json")
        cookie = f"{COOKIE_NAME}={self.gate.token(_day())}"
        self.assertTrue(self.request("/plan/search/", "q=rome", cookie=cookie)[3])

    def test_disabled_passes_everything(self):
        off = PlanGate(lambda e, s: (self.calls.append(1), s("200 OK", []), [b""])[2], "x", enabled=False)
        self.assertTrue(self.request("/plan/", "t=lourdes.2", gate=off)[3])

    def test_refusal_is_cheap(self):
        n = 5000
        start = time.perf_counter()
        for i in range(n):
            self.request("/plan/", f"t=lourdes.{i}")
        per_request_ms = (time.perf_counter() - start) / n * 1000
        self.assertLess(per_request_ms, 1.0)
