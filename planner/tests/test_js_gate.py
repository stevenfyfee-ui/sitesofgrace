"""The optional JavaScript gate for parameterized /plan/ URLs
(core/planner_gate.py), with Trip Planner v2 off and on."""
import json
import re
from unittest import mock

from django.test import override_settings

from core import planner_gate

from .base import PlannerTestCase

PLAN = "/plan/?t=rome-vatican-city.4,assisi.3&d=2027-05-10&p=2&l=mid&pace=3"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Firefox/140.0"
BOTH = ("off", "on")
ON = override_settings(PLANNER_JS_GATE="on")
TOKEN_RE = re.compile(r'name="token" value="([^"]+)"')
COOKIE_JS_RE = re.compile(r'document\.cookie = ("[^"]*");')


def js_cookie(html):
    """The cookie a browser would set from the page's script, as
    {name: value, attribute: value}. The string literal is decoded the way
    JavaScript would (escapejs writes "=" and ";" as \\u003D and \\u003B)."""
    match = COOKIE_JS_RE.search(html)
    if not match:
        return None
    parts = [p.strip() for p in json.loads(match.group(1)).split(";")]
    return dict(p.split("=", 1) if "=" in p else (p, True) for p in parts)


class GateTestCase(PlannerTestCase):
    def setUp(self):
        super().setUp()
        self.seed_costs()
        self.make_destination("rome-vatican-city")
        self.make_destination("assisi")
        self.make_plan_page()
        self.client.defaults["HTTP_USER_AGENT"] = UA

    def assertShell(self, response):
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("Opening your trip plan", html)
        self.assertIn('action="/plan/gate/"', html)
        # No reload loop if the browser refuses the cookie: at most two tries
        # per tab, then the same Continue button no-JavaScript visitors get.
        self.assertIn('tries < 2 && document.cookie.indexOf("sog_pg=") !== -1', html)
        self.assertIn('<form id="gate-continue" method="post" action="/plan/gate/" hidden>', html)
        self.assertIn("<noscript><style>#gate-continue[hidden]{display:block}", html)
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(response["X-Robots-Tag"], "noindex, nofollow")
        self.assertNotIn("Build your pilgrimage", html)
        return html

    def assertFullPage(self, response):
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("Opening your trip plan", response.content.decode())
        self.assertTemplateUsed(response, "base.html")

    def pass_gate(self):
        """What a browser's JavaScript does: take the cookie the shell sets."""
        html = self.client.get(PLAN).content.decode()
        self.client.cookies[planner_gate.COOKIE] = js_cookie(html)[planner_gate.COOKIE]


class OffByDefaultTests(GateTestCase):
    def test_off_unless_switched_on(self):
        for mode in BOTH:
            with self.subTest(planner_v2=mode), override_settings(SOG_PLANNER_V2=mode):
                response = self.client.get(PLAN)
                self.assertFullPage(response)
                self.assertNotIn("sog_pg", response.content.decode())
                # No gate endpoint either: it falls through to the page's routes.
                self.assertEqual(self.client.post("/plan/gate/").status_code, 404)


@ON
class GateOnTests(GateTestCase):
    def test_parameterized_url_without_cookie_gets_the_shell_without_db_work(self):
        for mode in BOTH:
            with self.subTest(planner_v2=mode), override_settings(SOG_PLANNER_V2=mode):
                self.client.cookies.clear()
                with self.assertNumQueries(0):
                    response = self.client.get(PLAN)
                self.assertShell(response)

    def test_javascript_sets_the_cookie_and_the_plan_renders(self):
        for mode in BOTH:
            with self.subTest(planner_v2=mode), override_settings(SOG_PLANNER_V2=mode):
                self.client.cookies.clear()
                self.pass_gate()
                self.assertFullPage(self.client.get(PLAN))

    def test_plain_plan_is_never_gated_and_sets_the_cookie(self):
        for mode in BOTH:
            with self.subTest(planner_v2=mode), override_settings(SOG_PLANNER_V2=mode):
                self.client.cookies.clear()
                response = self.client.get("/plan/")
                self.assertFullPage(response)
                cookie = js_cookie(response.content.decode())
                self.assertEqual((cookie["Path"], cookie["SameSite"], cookie["Max-Age"]), ("/plan/", "Lax", "86400"))
                # That cookie gets the visitor past the gate.
                self.client.cookies[planner_gate.COOKIE] = cookie[planner_gate.COOKIE]
                self.assertFullPage(self.client.get(PLAN))

    def test_cookie_is_bound_to_the_user_agent(self):
        self.pass_gate()
        self.assertFullPage(self.client.get(PLAN))
        # The same cookie from a different browser (or a bot rotating user agents).
        self.assertShell(self.client.get(PLAN, HTTP_USER_AGENT="Mozilla/5.0 (Macintosh) Chrome/131.0"))

    def test_forged_and_expired_cookies_are_refused(self):
        self.client.cookies[planner_gate.COOKIE] = "abc:def:ghi"
        self.assertShell(self.client.get(PLAN))
        self.pass_gate()
        with override_settings(PLANNER_GATE_COOKIE_SECONDS=60), \
                mock.patch("django.core.signing.time.time", return_value=4_000_000_000):
            self.assertShell(self.client.get(PLAN))

    @override_settings(SOG_PLANNER_V2="on")
    def test_json_routes_need_the_cookie(self):
        response = self.client.get("/plan/build/?t=assisi.3")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["error"], "gate")
        self.assertEqual(self.client.get("/plan/search/?q=as").status_code, 403)
        self.pass_gate()
        self.assertEqual(self.client.get("/plan/build/?t=assisi.3").status_code, 200)
        self.assertEqual(self.client.get("/plan/search/?q=as").status_code, 200)

    def test_health_and_other_pages_are_untouched(self):
        self.assertEqual(self.client.get("/health/").status_code, 200)
        self.assertEqual(self.client.get("/robots.txt").status_code, 200)

    def test_junk_params_still_redirect_before_the_gate(self):
        response = self.client.get(PLAN + "&utm_source=x")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], PLAN)


@ON
class NoJavaScriptContinueTests(GateTestCase):
    def continue_(self, **overrides):
        token = TOKEN_RE.search(self.client.get(PLAN).content.decode()).group(1)
        data = {"token": token, "next": PLAN, **overrides}
        return self.client.post("/plan/gate/", data)

    def test_continue_sets_the_cookie_and_returns_to_the_plan(self):
        for mode in BOTH:
            with self.subTest(planner_v2=mode), override_settings(SOG_PLANNER_V2=mode):
                self.client.cookies.clear()
                response = self.continue_()
                self.assertEqual(response.status_code, 303)
                self.assertEqual(response["Location"], PLAN)
                cookie = response.cookies[planner_gate.COOKIE]
                self.assertEqual(cookie["path"], "/plan/")
                self.assertEqual(cookie["samesite"], "Lax")
                self.assertFullPage(self.client.get(PLAN))

    def test_continue_never_redirects_off_the_planner(self):
        for bad in ("https://evil.example/", "//evil.example/plan/", "/admin/", "/planx/", "javascript:alert(1)"):
            with self.subTest(next=bad):
                self.client.cookies.clear()
                response = self.continue_(next=bad)
                self.assertEqual(response.status_code, 400)
                self.assertNotIn(planner_gate.COOKIE, response.cookies)

    def test_continue_needs_a_valid_fresh_token(self):
        self.assertEqual(self.continue_(token="forged:token:value").status_code, 400)
        token = TOKEN_RE.search(self.client.get(PLAN).content.decode()).group(1)
        with override_settings(PLANNER_GATE_FORM_SECONDS=60), \
                mock.patch("django.core.signing.time.time", return_value=4_000_000_000):
            response = self.client.post("/plan/gate/", {"token": token, "next": PLAN})
        self.assertEqual(response.status_code, 400)

    def test_get_is_not_allowed(self):
        self.assertEqual(self.client.get("/plan/gate/").status_code, 405)
