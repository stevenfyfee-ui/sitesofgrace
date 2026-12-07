"""The /plan/ load guard (core/planner_guard.py) end to end, with Trip
Planner v2 both off and on: per-IP rate limit on the shared cache,
/health/ exempt, canonical redirects for junk params, and noindex on plan
URLs that carry a query string."""
from contextlib import nullcontext as _nullcontext

from django.core.cache import caches
from django.core.cache.backends.db import DatabaseCache
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext

from .base import PlannerTestCase

CF_EDGE = "172.71.150.8"
PLAN = "/plan/?t=rome-vatican-city.4,assisi.3&d=2027-05-10&p=2&l=mid&pace=3"
BOTH = ("off", "on")


class GuardTestCase(PlannerTestCase):
    def setUp(self):
        super().setUp()
        self.seed_costs()
        self.make_destination("rome-vatican-city")
        self.make_destination("assisi")
        self.make_plan_page()

    def get(self, path, ip="198.51.100.7", **extra):
        # As App Platform delivers it (production logs, 2026-12-02): the load
        # balancer in REMOTE_ADDR, the client in do-connecting-ip, and
        # X-Forwarded-For "<client>,<DO's Cloudflare edge>".
        extra.setdefault("HTTP_DO_CONNECTING_IP", ip)
        extra.setdefault("HTTP_X_FORWARDED_FOR", f"{ip},{CF_EDGE}")
        return self.client.get(path, REMOTE_ADDR="100.127.0.5", **extra)


@override_settings(PLANNER_RATE_LIMIT=3)
class RateLimitTests(GuardTestCase):
    def test_the_counter_lives_in_the_shared_database_cache(self):
        self.assertIsInstance(caches["ratelimit"], DatabaseCache)

    def test_429_after_the_limit_from_one_ip(self):
        for mode in BOTH:
            with self.subTest(planner_v2=mode), override_settings(SOG_PLANNER_V2=mode):
                caches["ratelimit"].clear()
                for _ in range(3):
                    self.assertEqual(self.get(PLAN).status_code, 200)
                response = self.get(PLAN)
                self.assertEqual(response.status_code, 429)
                self.assertEqual(response["Retry-After"], "60")
                self.assertEqual(response["Content-Type"], "text/plain; charset=utf-8")

    def test_429_without_rendering_or_touching_planner_tables(self):
        for _ in range(3):
            self.get(PLAN)
        with self.assertTemplateNotUsed("base.html"):
            response = self.get(PLAN)
        self.assertEqual(response.status_code, 429)
        # Only the rate-limit cache table is read and written.
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(self.get(PLAN).status_code, 429)
        sql = [q["sql"] for q in queries.captured_queries
               if not q["sql"].upper().startswith(("SAVEPOINT", "RELEASE SAVEPOINT", "ROLLBACK TO SAVEPOINT"))]
        self.assertTrue(sql)
        for statement in sql:
            self.assertIn("sog_cache", statement)

    def test_keyed_on_the_forwarded_header_not_the_load_balancer(self):
        for _ in range(3):
            self.get(PLAN, ip="198.51.100.7")
        self.assertEqual(self.get(PLAN, ip="198.51.100.7").status_code, 429)
        # Same load balancer REMOTE_ADDR, different client: its own bucket.
        self.assertEqual(self.get(PLAN, ip="203.0.113.20").status_code, 200)

    def test_xff_counted_from_the_right_when_do_connecting_ip_is_absent(self):
        # A client rotating a forged leftmost X-Forwarded-For entry is still
        # one client: only the entry App Platform appended counts.
        # Production's shape is "<client>,<Cloudflare edge>"; a forged entry
        # lands to the left of the client and is never read.
        for fake in ("1.1.1.1", "2.2.2.2", "3.3.3.3"):
            self.client.get(PLAN, REMOTE_ADDR="100.127.0.5", HTTP_X_FORWARDED_FOR=f"{fake}, 198.51.100.9,{CF_EDGE}")
        response = self.client.get(PLAN, REMOTE_ADDR="100.127.0.5",
                                   HTTP_X_FORWARDED_FOR=f"4.4.4.4, 198.51.100.9,{CF_EDGE}")
        self.assertEqual(response.status_code, 429)

    @override_settings(PLANNER_RATE_LIMIT=100, PLANNER_SEARCH_RATE_LIMIT=2)
    def test_searching_has_its_own_lower_limit(self):
        for _ in range(2):
            self.assertEqual(self.get("/plan/?q=assisi").status_code, 200)
        self.assertEqual(self.get("/plan/?q=assisi").status_code, 429)
        self.assertEqual(self.get(PLAN).status_code, 200)

    def test_health_is_exempt(self):
        for _ in range(4):
            self.get(PLAN)
        self.assertEqual(self.get(PLAN).status_code, 429)
        for _ in range(10):
            response = self.get("/health/")
            self.assertEqual(response.status_code, 200)
            self.assertJSONEqual(response.content, {"status": "ok"})

    def test_other_pages_are_not_limited(self):
        for _ in range(4):
            self.get(PLAN)
        self.assertEqual(self.get("/robots.txt").status_code, 200)

    def test_shared_ips_are_not_rate_limited(self):
        # If do-connecting-ip went missing, every visitor would resolve to
        # the load balancer (CGNAT 100.127.x.x) or a private address. One
        # bucket for everyone would lock the whole site out of the planner,
        # so the per-IP limit is skipped (the concurrency cap still applies).
        for shared in ("100.127.0.5", "10.0.0.8", "172.16.4.4", "192.168.1.1", "127.0.0.1"):
            with self.subTest(ip=shared):
                caches["ratelimit"].clear()
                with self.assertLogs("core.planner_guard", "WARNING") if shared == "100.127.0.5" else _nullcontext():
                    for _ in range(6):
                        response = self.client.get(PLAN, REMOTE_ADDR="100.127.0.5",
                                                   HTTP_X_FORWARDED_FOR=shared, HTTP_DO_CONNECTING_IP=shared)
                        self.assertEqual(response.status_code, 200)

    def test_no_forwarding_headers_at_all_is_not_one_shared_bucket(self):
        for _ in range(6):
            self.assertEqual(self.client.get(PLAN, REMOTE_ADDR="100.127.0.5").status_code, 200)

    def test_a_public_ip_is_still_limited_alongside_shared_ones(self):
        for _ in range(6):
            self.get(PLAN, ip="10.0.0.8")
        for _ in range(3):
            self.assertEqual(self.get(PLAN, ip="198.51.100.7").status_code, 200)
        self.assertEqual(self.get(PLAN, ip="198.51.100.7").status_code, 429)


class CanonicalRedirectTests(GuardTestCase):
    def assertRedirectsTo(self, path, target):
        response = self.get(path)
        self.assertEqual(response.status_code, 302, path)
        self.assertEqual(response["Location"], target)
        # The target is canonical: no redirect loop.
        self.assertNotEqual(self.get(target).status_code, 302, target)

    def test_unknown_and_tracking_params_are_dropped(self):
        for mode in BOTH:
            with self.subTest(planner_v2=mode), override_settings(SOG_PLANNER_V2=mode):
                self.assertRedirectsTo(PLAN + "&utm_source=newsletter&fbclid=abc", PLAN)
                self.assertRedirectsTo("/plan/?zzz=1", "/plan/")

    def test_invalid_values_are_dropped(self):
        self.assertRedirectsTo("/plan/?t=assisi.3&p=99&l=palace&pace=9&d=2027-13-40",
                               "/plan/?t=assisi.3")
        self.assertRedirectsTo("/plan/?t=assisi.3,assisi.4,Not%20A%20Slug.2,rome-vatican-city.0",
                               "/plan/?t=assisi.3")
        self.assertRedirectsTo("/plan/?site=../../etc&trip=abc&saved=yes", "/plan/")

    def test_repeats_and_empty_values_are_dropped(self):
        self.assertRedirectsTo("/plan/?t=assisi.3&t=rome-vatican-city.2&q=", "/plan/?t=assisi.3")

    def test_the_redirect_never_touches_the_database(self):
        with self.assertNumQueries(0):
            response = self.get("/plan/?t=assisi.3&utm_campaign=x")
        self.assertEqual(response.status_code, 302)

    def test_canonical_and_known_links_render(self):
        for mode in BOTH:
            with self.subTest(planner_v2=mode), override_settings(SOG_PLANNER_V2=mode):
                for path in (PLAN, "/plan/", "/plan/?site=basilica-of-st-francis",
                             PLAN + "&add=assisi", "/plan/?q=Our%20Lady&p=2&l=mid&pace=3"):
                    self.assertEqual(self.get(path).status_code, 200, path)


class NoindexTests(GuardTestCase):
    def test_plan_urls_with_a_query_are_noindexed(self):
        for mode in BOTH:
            with self.subTest(planner_v2=mode), override_settings(SOG_PLANNER_V2=mode):
                response = self.get(PLAN)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response["X-Robots-Tag"], "noindex, nofollow")
                self.assertContains(response, '<meta name="robots" content="noindex, nofollow">')

    def test_plain_plan_stays_indexable(self):
        for mode in BOTH:
            with self.subTest(planner_v2=mode), override_settings(SOG_PLANNER_V2=mode, SITE_NOINDEX=False):
                response = self.get("/plan/")
                self.assertEqual(response.status_code, 200)
                self.assertNotIn("X-Robots-Tag", response)
                # Indexable: the SEO head's default robots line, never noindex.
                self.assertContains(response, '<meta name="robots" content="index, follow, max-image-preview:large">')
                self.assertNotContains(response, 'noindex')

    @override_settings(SOG_PLANNER_V2="on")
    def test_state_changing_links_are_nofollow(self):
        html = self.get(PLAN).content.decode()
        for action in ("dec", "inc", "up", "down", "remove"):
            for tag in [m for m in html.split("<a ") if f'data-action="{action}"' in m]:
                self.assertIn('rel="nofollow"', tag, action)
