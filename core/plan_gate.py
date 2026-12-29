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

The cookie is HMAC(SECRET_KEY, UTC date, client network); today's and
yesterday's values are accepted, so it rotates daily. The client network is
the visitor's IPv4 /24 or IPv6 /48 (from the same header core.client_ip
trusts), so one cookie can't be harvested once and shared across a bot's
proxy pool, which is what happened on 2026-12-28 after the first version
shipped. A real visitor whose network changes sees one more instant reload.
It is not a secret from a visitor and doesn't need to be.

/plan (no trailing slash) with a query string is gated too: Django's 301 to
/plan/ was costing 0.3-3.5 s under load.

Turn it off with PLAN_GATE=off on the web component (no code change). It is
off by default under DEBUG; set PLAN_GATE=on to try it locally.
Once a minute per worker it logs how many requests it turned away.
"""
import hashlib
import hmac
import ipaddress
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


def _network(ip):
    """The /24 (IPv4) or /48 (IPv6) holding ip, as text; "" if ip isn't one."""
    try:
        addr = ipaddress.ip_address((ip or "").strip())
    except ValueError:
        return ""
    if getattr(addr, "ipv4_mapped", None):
        addr = addr.ipv4_mapped
    prefix = 24 if addr.version == 4 else 48
    return str(ipaddress.ip_network(f"{addr}/{prefix}", strict=False))


def _day(offset=0):
    return (datetime.now(timezone.utc) - timedelta(days=offset)).strftime("%Y%m%d")


class PlanGate:
    GATED_WITH_QUERY = ("/plan/", "/plan")
    PLAN_JSON = ("/plan/build/", "/plan/search/")

    def __init__(self, app, secret, enabled=True, ip_header="HTTP_DO_CONNECTING_IP", trusted_proxy_count=2):
        self.app = app
        self.secret = secret.encode() if isinstance(secret, str) else secret
        self.enabled = enabled
        self.ip_header = ip_header
        self.trusted_proxy_count = trusted_proxy_count
        self._lock = threading.Lock()
        self._turned_away = 0
        self._window_start = time.monotonic()

    # -- tokens -----------------------------------------------------------
    def token(self, day, network=""):
        msg = b"sog-plan-gate:" + day.encode() + b":" + network.encode()
        return hmac.new(self.secret, msg, hashlib.sha256).hexdigest()[:24]

    def _network_for(self, environ):
        """Same order as core.client_ip, read from the WSGI environ."""
        if self.ip_header:
            net = _network(environ.get(self.ip_header))
            if net:
                return net
        if self.trusted_proxy_count > 0:
            hops = [h.strip() for h in environ.get("HTTP_X_FORWARDED_FOR", "").split(",") if h.strip()]
            if len(hops) >= self.trusted_proxy_count:
                net = _network(hops[-self.trusted_proxy_count])
                if net:
                    return net
        return _network(environ.get("REMOTE_ADDR"))

    def _page(self, token):
        return PAGE.format(name=COOKIE_NAME, value=token, max_age=COOKIE_MAX_AGE).encode()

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
        network = self._network_for(environ)
        return any(hmac.compare_digest(value, self.token(_day(o), network)) for o in (0, 1))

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
        body = self._page(self.token(_day(), self._network_for(environ)))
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
    return PlanGate(
        application, settings.SECRET_KEY, enabled=enabled,
        ip_header=getattr(settings, "CLIENT_IP_HEADER", "HTTP_DO_CONNECTING_IP"),
        trusted_proxy_count=getattr(settings, "TRUSTED_PROXY_COUNT", 2),
    )
