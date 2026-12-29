"""WSGI-level gate for the Trip Planner's infinite URL space.

Incident 2026-12-02, again 2026-12-22 to 12-28: a scraper on residential
proxies (a new IP for almost every request, faked browser user agents)
walks /plan/?t=...&add=... links at several requests a second. Every URL is
new, so caches miss and per-IP limits never fire. PlannerGuardMiddleware
answers most of them with a 429 or 503, but it runs inside Django, after
the database-backed rate-limit lookup, so even a refusal costs 30-160 ms of
CPU. At ~10 requests a second that alone pins the single vCPU.

This wrapper runs before Django is entered at all: no middleware, no
settings lookups per request, no database. For the guarded URLs it needs a
short-lived signed cookie that only a browser running JavaScript gets:

- GET/HEAD /plan/ with a query string, and GET /plan/build/ and
  /plan/search/ (the planner's JSON, fetched by its own JS). Site search
  (/search/) is deliberately NOT gated: it isn't under attack, it has its
  own rate limit, and it must keep working without JavaScript. Add it to
  GATED_WITH_QUERY if that ever changes.
- No valid cookie: a ~1 KB page, built once per day and kept in memory,
  whose script sets the cookie and reloads the same URL. A real visitor
  sees one instant reload, once every day or two. A scraper that does not
  run JavaScript never reaches Django.
- Everything else (plain /plan/, shared trips /plan/t/<token>/, saved-trip
  routes, every other page, static files, /health/) passes straight
  through untouched.

The cookie is HMAC(SECRET_KEY, UTC date); today's and yesterday's values
are accepted, so it rotates daily and can't be hard-coded into a bot for
long. It is not a secret from a visitor and doesn't need to be.

Turn it off with PLAN_GATE=off on the web component (no code change). It is
off by default under DEBUG; set PLAN_GATE=on to try it locally.
Once a minute per worker it logs how many requests it turned away.
"""
import hashlib
import hmac
import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from http.cookies import SimpleCookie

logger = logging.getLogger(__name__)

COOKIE_NAME = "sog_pv"
COOKIE_MAX_AGE = 2 * 24 * 60 * 60

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="robots" content="noindex, nofollow">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>One moment | Sites of Grace</title>
<style>body{{font-family:Georgia,serif;background:#FDF9F2;color:#032553;display:flex;
flex-direction:column;min-height:90vh;align-items:center;justify-content:center;text-align:center;padding:20px}}
a{{color:#032553}}</style></head>
<body><p id="m">One moment&hellip;</p>
<noscript><style>#m{{display:none}}</style><p>The trip planner needs JavaScript turned on.
<a href="/plan/">Open the trip planner</a></p></noscript>
<script>(function(){{
var c="{name}={value}; Path=/; Max-Age={max_age}; SameSite=Lax; Secure";
document.cookie=c;
if(document.cookie.indexOf("{name}={value}")===-1){{
document.getElementById("m").innerHTML='Please allow cookies for this site to use the trip planner. <a href="/plan/">Back to the planner</a>';
return;}}
location.replace(location.href);
}})();</script>
</body></html>
"""


def _day(offset=0):
    return (datetime.now(timezone.utc) - timedelta(days=offset)).strftime("%Y%m%d")


class PlanGate:
    GATED_WITH_QUERY = ("/plan/",)
    PLAN_JSON = ("/plan/build/", "/plan/search/")

    def __init__(self, app, secret, enabled=True):
        self.app = app
        self.secret = secret.encode() if isinstance(secret, str) else secret
        self.enabled = enabled
        self._pages = {}  # day -> (token, html bytes)
        self._lock = threading.Lock()
        self._turned_away = 0
        self._window_start = time.monotonic()

    # -- tokens -----------------------------------------------------------
    def token(self, day):
        return hmac.new(self.secret, b"sog-plan-gate:" + day.encode(), hashlib.sha256).hexdigest()[:24]

    def _page(self, day):
        cached = self._pages.get(day)
        if cached is None:
            tok = self.token(day)
            body = PAGE.format(name=COOKIE_NAME, value=tok, max_age=COOKIE_MAX_AGE).encode()
            cached = (tok, body)
            with self._lock:
                self._pages = {day: cached}  # keep only today's
        return cached

    def _has_valid_cookie(self, environ):
        raw = environ.get("HTTP_COOKIE", "")
        if COOKIE_NAME not in raw:
            return False
        try:
            jar = SimpleCookie()
            jar.load(raw)
        except Exception:
            return False
        morsel = jar.get(COOKIE_NAME)
        if morsel is None:
            return False
        value = morsel.value
        return any(hmac.compare_digest(value, self.token(_day(o))) for o in (0, 1))

    # -- routing ----------------------------------------------------------
    def _guarded(self, environ):
        method = environ.get("REQUEST_METHOD", "GET")
        if method not in ("GET", "HEAD"):
            return False
        path = environ.get("PATH_INFO", "")
        query = environ.get("QUERY_STRING", "")
        if path in self.GATED_WITH_QUERY:
            return bool(query)
        return path in self.PLAN_JSON

    def _count(self):
        now = time.monotonic()
        with self._lock:
            self._turned_away += 1
            if now - self._window_start >= 60:
                logger.warning("plan-gate: %d requests without the browser cookie turned away in the last %.0fs",
                               self._turned_away, now - self._window_start)
                self._turned_away = 0
                self._window_start = now

    def __call__(self, environ, start_response):
        if not self.enabled or not self._guarded(environ) or self._has_valid_cookie(environ):
            return self.app(environ, start_response)
        self._count()
        path = environ.get("PATH_INFO", "")
        if path in self.PLAN_JSON:
            body = b'{"error": "reload the page"}\n'
            start_response("403 Forbidden", [
                ("Content-Type", "application/json"),
                ("Content-Length", str(len(body))),
                ("Cache-Control", "no-store"),
                ("X-Robots-Tag", "noindex, nofollow"),
            ])
            return [b""] if environ.get("REQUEST_METHOD") == "HEAD" else [body]
        _tok, body = self._page(_day())
        start_response("200 OK", [
            ("Content-Type", "text/html; charset=utf-8"),
            ("Content-Length", str(len(body))),
            ("Cache-Control", "no-store"),
            ("X-Robots-Tag", "noindex, nofollow"),
        ])
        return [b""] if environ.get("REQUEST_METHOD") == "HEAD" else [body]


def wrap(application):
    """Wrap Django's WSGI app; call after get_wsgi_application()."""
    from django.conf import settings

    # Default: on in production, off under DEBUG (local runserver). PLAN_GATE
    # set to anything wins either way, so it can be tested locally.
    default = "off" if settings.DEBUG else "on"
    enabled = os.environ.get("PLAN_GATE", default).strip().lower() not in ("off", "0", "false", "no")
    return PlanGate(application, settings.SECRET_KEY, enabled=enabled)
