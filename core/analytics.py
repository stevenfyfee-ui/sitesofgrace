"""Google Analytics 4: when it may load, decided on the server.

The {% ga_snippet %} tag (core/templatetags/seo_tags.py) renders the config
object and the self-hosted loader (static/js/sog-analytics.js) only when
ga_allowed() is true. The loader then checks navigator.globalPrivacyControl
itself and loads gtag.js only after first paint.

GA4 loads only when ALL of these hold (docs/seo/README.md, standing rule 10):
  * GA_MEASUREMENT_ID is set to a "G-..." id
  * production host (settings.GA_PRODUCTION_HOSTS), not DEBUG, not a Wagtail preview
  * the visitor is not staff or a superuser
  * the path is not Future Saints (children: never), accounts, admin, the
    Pilgrim Portal, passport/journey, a shared or saved trip, or a Support
    checkout return
  * the request has no Sec-GPC: 1 header (and, in the browser, no GPC signal)
future_saints/base.html never includes the tag at all; the path rule is a
second guard.
"""
import re

from django.conf import settings

ID_RE = re.compile(r"^G-[A-Z0-9]{4,20}$")

EXCLUDED_PREFIXES = (
    "/future-saints/",   # children's section: no analytics, ever
    "/accounts/",
    "/admin/",
    "/django-admin/",
    "/pilgrims/",        # private Pilgrim Portal pages
    "/passport/",
    "/journey/",
    "/plan/t/",          # shared trip links carry a private token
    "/plan/trips/",      # a signed-in pilgrim's saved trips
)


def measurement_id():
    value = (getattr(settings, "GA_MEASUREMENT_ID", "") or "").strip().upper()
    return value if ID_RE.match(value) else ""


def ga_allowed(request):
    if request is None or not measurement_id() or settings.DEBUG:
        return False
    if getattr(request, "is_preview", False):
        return False
    host = request.get_host().split(":", 1)[0].lower()
    if host not in getattr(settings, "GA_PRODUCTION_HOSTS", ()):
        return False
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated and (user.is_staff or user.is_superuser):
        return False
    path = request.path
    if path.startswith(EXCLUDED_PREFIXES):
        return False
    if path.startswith("/support/") and ("thanks" in request.GET or "session_id" in request.GET):
        return False
    if request.headers.get("Sec-GPC", "").strip() == "1":
        return False
    return True


def ga_config():
    """The only data handed to the loader (via json_script)."""
    return {"id": measurement_id()}
