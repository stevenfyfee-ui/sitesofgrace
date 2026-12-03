"""Cheap protection for the expensive public views: the Trip Planner page
(/plan/) and site search (/search/).

Incident 2026-12-02: a scraper with faked browser user agents walked the
planner's link graph at 3-4 requests a second. Every plan page links to
more plan URLs (nights +/-, reorder, remove, add), so the crawl never ran
out of new URLs, and every one cost a full uncached render. With 4 gunicorn
threads on one vCPU, nothing else (static files, the map's pins) got a turn.

This middleware runs before sessions, auth and every view, and never
renders a template. For each request, cheapest step first:

1. /health/ and anything outside the guarded paths pass straight through.
2. GET /plan/ with a query string that isn't canonical (unknown or
   tracking params, invalid values, empty values, repeats) gets a 302 to
   the same URL with those dropped (relative Location). Parsed with plain
   Python: no database.
3. Rate limit per client IP (core.client_ip, hashed) on a cache shared by
   every worker: settings.PLANNER_RATE_LIMIT a minute on /plan/, a lower
   PLANNER_SEARCH_RATE_LIMIT when the request searches (?q=), and
   SITE_SEARCH_RATE_LIMIT on /search/. Over the limit: plain-text 429.
   Skipped (with a warning, once a minute per worker) when the client IP
   is private, loopback or CGNAT: see SHARED_NETWORKS.
4. At most settings.PLANNER_MAX_CONCURRENT planner requests (/plan/ and its
   JSON routes) run at once in this worker process; the next one gets a
   fast 503 with Retry-After instead of queueing for a thread.
Optional, settings.PLANNER_JS_GATE="on" (off by default): before step 3,
a parameterized /plan/ URL without the gate cookie gets a JavaScript shell
instead of a render, and /plan/build/ and /plan/search/ get a 403
(core/planner_gate.py).

5. A /plan/ response for a URL with a query string carries
   X-Robots-Tag: noindex, nofollow, and request.sog_robots_noindex is set
   so base.html adds the matching <meta name="robots">. Plain /plan/ stays
   indexable.
"""
import hashlib
import ipaddress
import logging
import re
import threading
import time
from datetime import date
from urllib.parse import quote

from django.conf import settings
from django.http import HttpResponse, HttpResponseRedirect

from core import planner_gate, ratelimit
from core.client_ip import client_ip

logger = logging.getLogger(__name__)

NOINDEX = "noindex, nofollow"

# Addresses that can stand for many visitors at once: the load balancer
# (100.127.x.x is inside CGNAT 100.64/10), private networks, loopback. If
# the client IP resolves to one of these (do-connecting-ip missing, say),
# a per-IP limit would put every visitor in one bucket and lock them all
# out, so it isn't applied; the concurrency cap still protects the worker.
SHARED_NETWORKS = tuple(ipaddress.ip_network(n) for n in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "127.0.0.0/8",
    "::1/128", "fc00::/7", "fe80::/10",
))
SHARED_IP_WARN_SECONDS = 60


def is_shared_ip(ip):
    """True for an empty or unparseable address, or one in SHARED_NETWORKS."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return True
    if getattr(addr, "ipv4_mapped", None):
        addr = addr.ipv4_mapped
    return any(addr in net for net in SHARED_NETWORKS if net.version == addr.version)

# Destination slugs (planner/urlstate.py SLUG_RE) and Wagtail page slugs,
# which may be Unicode.
DEST_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
PAGE_SLUG_RE = re.compile(r"^[-\w]+$")
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SLUG_MAX, Q_MAX, TRIP_ID_MAX = 255, 100, 12
STOPS_CAP = 12  # PlannerSettings.max_stops can't exceed 12; parse_state trims to the real max.


def _int_in(value, lo, hi):
    if not value.isdigit():
        return None
    n = int(value)
    return str(n) if lo <= n <= hi else None


def _stops(value):
    from planner.models import NIGHTS_MAX, NIGHTS_MIN

    out, seen = [], set()
    for chunk in value.split(","):
        slug, _, nights = chunk.strip().lower().rpartition(".")
        n = _int_in(nights.strip(), NIGHTS_MIN, NIGHTS_MAX)
        if not slug or n is None or len(slug) > SLUG_MAX or not DEST_SLUG_RE.match(slug) or slug in seen:
            continue
        seen.add(slug)
        out.append(f"{slug}.{n}")
    return ",".join(out[:STOPS_CAP]) or None


def _date(value):
    if not ISO_DATE_RE.match(value):
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return None


def _party(value):
    from planner.models import PARTY_MAX, PARTY_MIN

    return _int_in(value, PARTY_MIN, PARTY_MAX)


def _tier(value):
    from planner.itinerary import TIERS

    value = value.lower()
    return value if value in TIERS else None


def _pace(value):
    from planner.itinerary import PACES

    n = _int_in(value, min(PACES), max(PACES))
    return n if n is not None and int(n) in PACES else None


def _dest_slug(value):
    value = value.lower()
    return value if len(value) <= SLUG_MAX and DEST_SLUG_RE.match(value) else None


def _page_slug(value):
    return value if len(value) <= SLUG_MAX and PAGE_SLUG_RE.match(value) else None


def _search(value):
    return value[:Q_MAX].strip() or None


def _trip(value):
    return value if value.isdigit() and len(value) <= TRIP_ID_MAX else None


def _saved(value):
    return value if value == "1" else None


# Every query parameter /plan/ understands (planner/urlstate.py, planner/api.py
# build_plan, planner/page.py page_context), each with its validator. Anything
# else is dropped by the canonical redirect.
PLAN_PARAMS = {
    "t": _stops, "d": _date, "p": _party, "l": _tier, "pace": _pace,
    "site": _page_slug, "add": _dest_slug, "q": _search, "trip": _trip, "saved": _saved,
}


def canonical_plan_query(querydict):
    """(changed, [(key, value)]) for a /plan/ query: known keys only, first
    occurrence of each, valid values only, the caller's order kept. Pure
    Python; never touches the database. Applying it twice changes nothing."""
    out, seen, changed = [], set(), False
    for key, values in querydict.lists():
        clean = PLAN_PARAMS.get(key)
        if clean is None or key in seen:
            changed = True
            continue
        if len(values) > 1:
            changed = True
        raw = values[0]
        value = clean(raw.strip()) if raw.strip() else None
        if value is None:
            changed = True
            continue
        seen.add(key)
        if value != raw:
            changed = True
        out.append((key, value))
    return changed, out


def encode_query(pairs):
    # Commas and dots stay literal so ?t=rome-vatican-city.4,assisi.3 reads as
    # it does in the planner's own links.
    return "&".join(f"{quote(k, safe='')}={quote(v, safe=',.-')}" for k, v in pairs)


class PlannerGuardMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        self.plan_path = getattr(settings, "PLANNER_PATH", "/plan/")
        self.search_path = getattr(settings, "SITE_SEARCH_PATH", "/search/")
        self.gate_path = self.plan_path + "gate/"
        self.gated_json_paths = (self.plan_path + "build/", self.plan_path + "search/")
        self.slots = threading.BoundedSemaphore(max(1, int(getattr(settings, "PLANNER_MAX_CONCURRENT", 2))))
        self._last_shared_ip_warning = float("-inf")
        self._warn_lock = threading.Lock()

    def __call__(self, request):
        path = request.path_info
        if path == settings.HEALTH_CHECK_PATH:
            return self.get_response(request)
        if path == self.search_path:
            return self._limited(request, "site-search", settings.SITE_SEARCH_RATE_LIMIT) or self.get_response(request)
        if not path.startswith(self.plan_path):
            return self.get_response(request)

        gate_on = planner_gate.enabled()
        if path == self.gate_path and gate_on:
            return planner_gate.handle_continue(request, self.plan_path)
        if gate_on and path in self.gated_json_paths and not planner_gate.passed(request):
            return planner_gate.json_refusal()

        is_page = path == self.plan_path
        if is_page:
            if request.method in ("GET", "HEAD") and request.META.get("QUERY_STRING"):
                changed, pairs = canonical_plan_query(request.GET)
                if changed:
                    # Relative Location (path + query only): never built from
                    # the Host header.
                    # TODO(plan-bot-load): switch to HttpResponsePermanentRedirect
                    # (301) once this has been stable in production for a while;
                    # 302 during the hotfix so a mistake isn't cached by browsers.
                    query = encode_query(pairs)
                    return HttpResponseRedirect(self.plan_path + ("?" + query if query else ""))
                # Before the rate limit: the shell costs no database work.
                if gate_on and not planner_gate.passed(request):
                    return planner_gate.shell(request, self.plan_path)
            if gate_on and request.method in ("GET", "HEAD"):
                # base.html sets (or refreshes) the gate cookie on every planner
                # page, so the page's own /plan/build/ calls always carry it.
                request.sog_gate_cookie = planner_gate.cookie_string(request, self.plan_path)
            request.sog_robots_noindex = bool(request.META.get("QUERY_STRING"))
            # base.html's menus and footer links may come from cache on this
            # page (signed-out visitors only): core/templatetags/chrome_cache.py.
            request.sog_cache_chrome = request.method in ("GET", "HEAD")
            limited = self._limited(request, "plan-page", settings.PLANNER_RATE_LIMIT)
            if not limited and request.GET.get("q"):
                limited = self._limited(request, "plan-search", settings.PLANNER_SEARCH_RATE_LIMIT)
            if limited:
                return self._noindex(request, limited)

        if not self.slots.acquire(blocking=False):
            return self._noindex(request, self._plain(
                503, "The trip planner is busy. Please try again in a few seconds.",
                settings.PLANNER_BUSY_RETRY_AFTER))
        try:
            response = self.get_response(request)
        finally:
            self.slots.release()
        return self._noindex(request, response)

    def _limited(self, request, prefix, limit):
        ip = client_ip(request)
        if is_shared_ip(ip):
            self._warn_shared_ip(ip, request)
            return None
        ip_hash = hashlib.sha256(f"{ip}{settings.SECRET_KEY}".encode()).hexdigest()
        window = settings.PLANNER_RATE_WINDOW_SECONDS
        if ratelimit.hit(prefix, ip_hash, limit, window):
            return self._plain(429, "Too many requests. Please wait a minute and try again.", window)
        return None

    def _warn_shared_ip(self, ip, request):
        """At most once a minute per worker, so a misconfigured header can't flood the log."""
        now = time.monotonic()
        with self._warn_lock:
            if now - self._last_shared_ip_warning < SHARED_IP_WARN_SECONDS:
                return
            self._last_shared_ip_warning = now
        logger.warning(
            "Per-IP rate limit skipped: client IP %r is private/loopback/CGNAT (or missing). "
            "Is %s reaching the app? Only the concurrency cap applies. X-Forwarded-For=%r",
            ip, getattr(settings, "CLIENT_IP_HEADER", "") or "(no client IP header set)",
            request.META.get("HTTP_X_FORWARDED_FOR", ""),
        )

    @staticmethod
    def _plain(status, text, retry_after):
        response = HttpResponse(text + "\n", status=status, content_type="text/plain; charset=utf-8")
        response["Retry-After"] = str(retry_after)
        response["Cache-Control"] = "no-store"
        return response

    @staticmethod
    def _noindex(request, response):
        if getattr(request, "sog_robots_noindex", False):
            response["X-Robots-Tag"] = NOINDEX
        return response
