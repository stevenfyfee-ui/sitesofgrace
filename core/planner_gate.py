"""An IP-independent gate for parameterized planner URLs: a visitor's
browser must run a line of JavaScript (or press a button) before
/plan/?<anything> renders. OFF unless settings.PLANNER_JS_GATE is "on".

Why: in the 2026-12 incident the scraper came from a new residential-proxy
IP on nearly every request, so per-IP rate limits never fired. It never
ran JavaScript (random Chrome versions on one fixed Mac OS string point to
a plain HTTP client). Cloudflare's Managed Challenge will do this job
better; this is the stopgap until then.

How (core/planner_guard.py calls in here; nothing touches the database):
- The gate cookie (COOKIE) holds a signed, timestamped tag of the
  browser's User-Agent. It's valid for PLANNER_GATE_COOKIE_SECONDS, and
  only with the same User-Agent, so a bot that rotates user agents can't
  reuse one cookie.
- GET /plan/?query without a valid cookie: a small shell page. Its script
  sets the cookie and reloads. Without JavaScript, a "Continue" button
  POSTs to /plan/gate/, which sets the cookie and redirects back (scrapers
  rarely submit forms). The same button shows if the browser refuses the
  cookie: the script reloads at most twice per tab, never in a loop.
- /plan/build/ and /plan/search/ without a valid cookie: 403 JSON
  {"error": "gate"}. Every planner page sets the cookie when it loads, so a
  real visitor's JavaScript always has it; plan-v2.js falls back to a full
  page load on a 403 anyway.
- Plain /plan/ is never gated, so search engines see the planner as
  before. Parameterized URLs are already noindexed and disallowed in
  robots.txt.

This is not proof of a human. A bot that runs JavaScript, or one written
for this site, gets through: it only stops generic HTTP scrapers, cheaply.
"""
import hashlib
import json
from urllib.parse import urlsplit

from django.conf import settings
from django.core import signing
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.utils.html import escape

COOKIE = "sog_pg"
SALT = "sog.planner-gate"
NOINDEX = "noindex, nofollow"


def enabled():
    return str(getattr(settings, "PLANNER_JS_GATE", "off")).strip().lower() == "on"


def _ua_tag(request):
    return hashlib.sha256(request.META.get("HTTP_USER_AGENT", "").encode()).hexdigest()[:16]


def _signer():
    return signing.TimestampSigner(salt=SALT)


def issue(request):
    """A fresh token for this browser."""
    return _signer().sign(_ua_tag(request))


def _valid(request, token, max_age):
    if not token:
        return False
    try:
        return _signer().unsign(token, max_age=max_age) == _ua_tag(request)
    except signing.BadSignature:  # also SignatureExpired
        return False


def passed(request):
    return _valid(request, request.COOKIES.get(COOKIE, ""), settings.PLANNER_GATE_COOKIE_SECONDS)


def cookie_string(request, plan_path):
    """What document.cookie is set to (same attributes as set_cookie below)."""
    parts = [f"{COOKIE}={issue(request)}", f"Max-Age={settings.PLANNER_GATE_COOKIE_SECONDS}",
             f"Path={plan_path}", "SameSite=Lax"]
    if request.is_secure():
        parts.append("Secure")
    return "; ".join(parts)


def _plain_headers(response):
    response["Cache-Control"] = "no-store"
    response["X-Robots-Tag"] = NOINDEX
    return response


SHELL = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>Opening your trip plan - Sites of Grace</title>
<script>
(function () {{
  // Reload only if the cookie stuck, and at most twice per tab, so a browser
  // that blocks cookies sees the Continue button instead of a reload loop.
  var tries = 0;
  try {{ tries = +sessionStorage.getItem("sog_pg_tries") || 0; sessionStorage.setItem("sog_pg_tries", tries + 1); }} catch (e) {{}}
  document.cookie = {cookie};
  if (tries < 2 && document.cookie.indexOf("{name}=") !== -1) {{ location.replace(location.href); return; }}
  document.addEventListener("DOMContentLoaded", function () {{
    document.getElementById("gate-continue").hidden = false;
    document.getElementById("gate-wait").hidden = true;
  }});
}})();
</script>
<noscript><style>#gate-continue[hidden]{{display:block}} #gate-wait{{display:none}}</style></noscript>
<style>body{{font-family:system-ui,sans-serif;max-width:32rem;margin:15vh auto;padding:0 1rem;color:#222;background:#fff}}
button{{font:inherit;padding:.6rem 1.2rem;border-radius:.4rem;border:1px solid #6b5a2e;background:#6b5a2e;color:#fff}}</style>
</head>
<body>
<p id="gate-wait">Opening your trip plan&hellip;</p>
<form id="gate-continue" method="post" action="{action}" hidden>
<input type="hidden" name="token" value="{token}">
<input type="hidden" name="next" value="{next}">
<p>Press Continue to see your trip plan.</p>
<button type="submit">Continue</button>
</form>
</body>
</html>
"""


def shell(request, plan_path):
    """The page a parameterized /plan/ URL gets without the gate cookie."""
    html = SHELL.format(
        cookie=json.dumps(cookie_string(request, plan_path)),
        name=COOKIE,
        action=escape(plan_path + "gate/"),
        token=escape(issue(request)),
        next=escape(request.get_full_path()),
    )
    return _plain_headers(HttpResponse(html, content_type="text/html; charset=utf-8"))


def json_refusal():
    return _plain_headers(JsonResponse({"error": "gate", "message": "Reload the page to continue."}, status=403))


def _safe_next(value, plan_path):
    """Only a path under the planner, never another site."""
    parts = urlsplit(value or "")
    if parts.scheme or parts.netloc or not value.startswith(plan_path) or value.startswith("//"):
        return None
    return value


def handle_continue(request, plan_path):
    """POST /plan/gate/: the no-JavaScript "Continue" button."""
    if request.method != "POST":
        return _plain_headers(HttpResponse("Method not allowed\n", status=405, content_type="text/plain"))
    nxt = _safe_next(request.POST.get("next", ""), plan_path)
    if nxt is None or not _valid(request, request.POST.get("token", ""), settings.PLANNER_GATE_FORM_SECONDS):
        response = HttpResponse(
            f'That link has expired. <a href="{escape(plan_path)}">Open the trip planner</a>.\n',
            status=400, content_type="text/html; charset=utf-8")
        return _plain_headers(response)
    response = HttpResponseRedirect(nxt, status=303)
    response.set_cookie(COOKIE, issue(request), max_age=settings.PLANNER_GATE_COOKIE_SECONDS, path=plan_path,
                        samesite="Lax", secure=request.is_secure(), httponly=False)
    return _plain_headers(response)
