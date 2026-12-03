"""Unit tests for the load guard's parts: client IP, the concurrency cap,
fail-open rate limiting, a count shared across workers, the canonical
query, and the access log's query redaction. End-to-end tests with a real
PlanPage are in planner/tests/test_guard.py."""
import threading
from unittest import mock

from django.core.cache import caches
from django.http import HttpResponse, QueryDict
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

from core import ratelimit
from core.access_log import path_for_log, query_for_log
from core.client_ip import client_ip
from core.planner_guard import PlannerGuardMiddleware, canonical_plan_query, encode_query, is_shared_ip


def ok(request):
    return HttpResponse("ok")


class SharedIpTests(SimpleTestCase):
    def test_private_loopback_cgnat_and_missing_are_shared(self):
        for ip in ("10.1.2.3", "172.16.0.1", "172.31.255.255", "192.168.0.10", "100.64.0.1",
                   "100.127.4.5", "127.0.0.1", "::1", "fd00::1", "::ffff:10.0.0.1", "", "garbage"):
            self.assertTrue(is_shared_ip(ip), ip)

    def test_public_addresses_are_not(self):
        for ip in ("198.51.100.7", "203.0.113.9", "8.8.8.8", "172.32.0.1", "100.128.0.1", "2001:db8::1"):
            self.assertFalse(is_shared_ip(ip), ip)

    @override_settings(PLANNER_RATE_LIMIT=0)
    def test_skipped_with_a_warning_at_most_once_a_minute_per_worker(self):
        factory = RequestFactory()
        guard = PlannerGuardMiddleware(ok)
        with mock.patch("core.planner_guard.time.monotonic", side_effect=[1000.0, 1030.0, 1061.0]), \
                mock.patch("core.planner_guard.logger.warning") as warn, \
                mock.patch("core.planner_guard.ratelimit.hit") as hit:
            for _ in range(3):
                response = guard(factory.get("/plan/", REMOTE_ADDR="100.127.0.5"))
                self.assertEqual(response.status_code, 200)
        hit.assert_not_called()
        self.assertEqual(warn.call_count, 2)  # at t=1000 and t=1061, not t=1030


class ClientIpTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def request(self, **meta):
        request = self.factory.get("/")
        request.META.update({"REMOTE_ADDR": "100.127.0.5", **meta})
        return request

    def test_do_connecting_ip_first(self):
        request = self.request(HTTP_DO_CONNECTING_IP="198.51.100.7",
                               HTTP_X_FORWARDED_FOR="9.9.9.9, 203.0.113.1, 172.71.150.8")
        self.assertEqual(client_ip(request), "198.51.100.7")

    def test_then_xff_counted_from_the_right(self):
        # Production's exact shape (2026-12-02 logs): "<client>,<DO's Cloudflare
        # edge>". With the default of 2 trusted hops the client is picked,
        # never the edge.
        self.assertEqual(client_ip(self.request(HTTP_X_FORWARDED_FOR="164.163.190.56,172.71.150.8")),
                         "164.163.190.56")

    def test_a_forged_leftmost_xff_entry_is_ignored(self):
        request = self.request(HTTP_X_FORWARDED_FOR="9.9.9.9, 164.163.190.56,172.71.150.8")
        self.assertEqual(client_ip(request), "164.163.190.56")

    def test_fewer_hops_than_trusted_falls_back_to_remote_addr(self):
        # Only the edge's own entry: no client hop to trust.
        self.assertEqual(client_ip(self.request(HTTP_X_FORWARDED_FOR="172.71.150.8")), "100.127.0.5")

    @override_settings(TRUSTED_PROXY_COUNT=1)
    def test_count_is_configurable(self):
        self.assertEqual(client_ip(self.request(HTTP_X_FORWARDED_FOR="164.163.190.56,172.71.150.8")),
                         "172.71.150.8")

    def test_then_remote_addr(self):
        self.assertEqual(client_ip(self.request()), "100.127.0.5")

    def test_garbage_header_is_skipped(self):
        request = self.request(HTTP_DO_CONNECTING_IP="not-an-ip", HTTP_X_FORWARDED_FOR="203.0.113.1, 172.71.150.8")
        self.assertEqual(client_ip(request), "203.0.113.1")

    def test_ipv6(self):
        self.assertEqual(client_ip(self.request(HTTP_DO_CONNECTING_IP=" 2001:db8::1 ")), "2001:db8::1")

    @override_settings(CLIENT_IP_HEADER="")
    def test_header_can_be_switched_off(self):
        request = self.request(HTTP_DO_CONNECTING_IP="198.51.100.7", HTTP_X_FORWARDED_FOR="203.0.113.1, 172.71.150.8")
        self.assertEqual(client_ip(request), "203.0.113.1")


class ConcurrencyCapTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    @override_settings(PLANNER_MAX_CONCURRENT=1, PLANNER_BUSY_RETRY_AFTER=7)
    def test_503_with_retry_after_when_the_workers_planner_slots_are_full(self):
        inside, release = threading.Event(), threading.Event()

        def slow(request):
            inside.set()
            release.wait(5)
            return HttpResponse("ok")

        guard = PlannerGuardMiddleware(slow)
        worker = threading.Thread(target=guard, args=(self.factory.get("/plan/build/"),))
        worker.start()
        try:
            self.assertTrue(inside.wait(5))
            busy = guard(self.factory.get("/plan/build/"))
        finally:
            release.set()
            worker.join(5)
        self.assertEqual(busy.status_code, 503)
        self.assertEqual(busy["Retry-After"], "7")
        # The slot is freed once the slow request finishes.
        guard.get_response = ok
        self.assertEqual(guard(self.factory.get("/plan/build/")).status_code, 200)

    @override_settings(PLANNER_MAX_CONCURRENT=1)
    def test_other_paths_are_never_capped(self):
        # While a planner request holds the worker's only slot, a static file
        # and the map's pins still go through; a second planner request doesn't.
        seen = {}

        def handler(request):
            if request.path == "/plan/build/" and not seen:
                seen["static"] = guard(self.factory.get("/static/css/site.css"))
                seen["pins"] = guard(self.factory.get("/sacred-sites.json"))
                seen["planner"] = guard(self.factory.get("/plan/build/"))
            return ok(request)

        guard = PlannerGuardMiddleware(handler)
        self.assertEqual(guard(self.factory.get("/plan/build/")).status_code, 200)
        self.assertEqual(seen["static"].status_code, 200)
        self.assertEqual(seen["pins"].status_code, 200)
        self.assertEqual(seen["planner"].status_code, 503)


class SharedCountTests(TestCase):
    @override_settings(PLANNER_RATE_LIMIT=2)
    def test_two_workers_share_one_count(self):
        # Two middleware instances stand in for two gunicorn workers: the
        # count lives in the database cache, not in either process.
        factory = RequestFactory()
        worker_a, worker_b = PlannerGuardMiddleware(ok), PlannerGuardMiddleware(ok)

        def req():
            return factory.get("/plan/", HTTP_DO_CONNECTING_IP="198.51.100.7")

        self.assertEqual(worker_a(req()).status_code, 200)
        self.assertEqual(worker_b(req()).status_code, 200)
        self.assertEqual(worker_a(req()).status_code, 429)
        self.assertEqual(worker_b(req()).status_code, 429)

    def test_fails_open_when_the_cache_is_down(self):
        broken = mock.Mock(add=mock.Mock(side_effect=RuntimeError("no table")))
        with mock.patch.object(ratelimit, "_cache", return_value=broken), self.assertLogs("core.ratelimit", "WARNING"):
            self.assertFalse(ratelimit.hit("x", "hash", 0, 60))

    def test_soft_incr_tolerates_expiry(self):
        cache = caches["ratelimit"]
        with mock.patch.object(type(cache), "incr", side_effect=ValueError):
            self.assertFalse(ratelimit.hit("expiry", "hash", 5, 60))
            self.assertFalse(ratelimit.hit("expiry", "hash", 5, 60))


class CanonicalQueryTests(SimpleTestCase):
    def canon(self, query):
        changed, pairs = canonical_plan_query(QueryDict(query))
        return changed, encode_query(pairs)

    def test_canonical_queries_pass_untouched(self):
        for query in ("t=rome-vatican-city.4,assisi.3&d=2027-05-10&p=2&l=mid&pace=3",
                      "p=2&l=mid&pace=3", "site=basilica-of-st-francis", "q=Our%20Lady", "trip=12&saved=1",
                      "t=assisi.3&p=2&l=mid&pace=3&add=lourdes"):
            self.assertEqual(self.canon(query)[0], False, query)

    def test_applying_it_twice_changes_nothing(self):
        for query in ("t=ASSISI.3,assisi.4,bad slug.2&utm_source=x&p=0012&l=MID&q=%20%20hi%20%20&d=20270510",
                      "q=" + "x" * 300, "t=a.1,b.1,c.1,d.1,e.1,f.1,g.1,h.1,i.1,j.1,k.1,l.1,m.1,n.1",
                      "site=Basílica&add=Assisi&trip=007"):
            changed, once = self.canon(query)
            self.assertTrue(changed, query)
            self.assertEqual(self.canon(once), (False, once), query)

    def test_normalizes(self):
        self.assertEqual(self.canon("l=MID&p=002&add=Assisi")[1], "l=mid&p=2&add=assisi")


class AccessLogQueryTests(SimpleTestCase):
    def test_full_query_under_plan(self):
        self.assertEqual(query_for_log("/plan/", "t=assisi.3&p=2"), "?t=assisi.3&p=2")
        self.assertEqual(query_for_log("/plan/build/", "t=assisi.3"), "?t=assisi.3")

    def test_trip_and_saved_redacted(self):
        self.assertEqual(query_for_log("/plan/", "t=assisi.3&trip=42&saved=1"),
                         "?t=assisi.3&trip=REDACTED&saved=REDACTED")

    def test_only_the_length_elsewhere(self):
        query = "session_id=cs_live_abc123"
        self.assertEqual(query_for_log("/support/", query), f"?[{len(query)} chars]")
        self.assertEqual(query_for_log("/search/", "q=lourdes"), "?[9 chars]")

    def test_stripe_session_ids_redacted_under_plan_too(self):
        self.assertEqual(query_for_log("/plan/", "q=cs_test_a1B2c3"), "?q=REDACTED")

    def test_shared_trip_tokens_are_redacted(self):
        self.assertEqual(path_for_log("/plan/t/Zx8f3kQ_abc-123/"), "/plan/t/REDACTED/")
        self.assertEqual(path_for_log("/plan/t/Zx8f3kQ"), "/plan/t/REDACTED")
        for path in ("/plan/", "/plan/trips/12/share/", "/plants/t/x/", "/"):
            self.assertEqual(path_for_log(path), path)

    def test_no_query(self):
        self.assertEqual(query_for_log("/plan/", ""), "")

    def test_long_queries_capped(self):
        logged = query_for_log("/plan/", "q=" + "x" * 2000)
        self.assertLess(len(logged), 600)
        self.assertTrue(logged.endswith("[2002 chars]"))
