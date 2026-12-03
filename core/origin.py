"""Running behind our own Cloudflare zone (docs/ops/cloudflare-cutover.md).

DigitalOcean's guide for an external CDN in front of App Platform has the
CDN reach the app at its default ingress hostname
(sitesofgrace-vs8f9.ondigitalocean.app), and the custom domain removed from
App Platform. So requests can arrive with that hostname as Host, while
every URL the app builds must say https://sitesofgrace.com. Two
middlewares, both off by default:

OriginLockMiddleware (settings.ORIGIN_LOCK = "on")
    Every request must carry settings.ORIGIN_LOCK_HEADER with the shared
    secret (settings.ORIGIN_LOCK_SECRET; two, comma-separated, while
    rotating), which a Cloudflare Transform Rule
    adds. Anything else, such as a bot going straight to the
    ondigitalocean.app address to get around Cloudflare's rules, gets a
    plain 403. The health check path is exempt. production.py refuses to
    start with the lock on and no usable secret, so a misconfigured deploy
    fails its health check and the previous one keeps serving.

CanonicalHostMiddleware (settings.CANONICAL_HOST set)
    A request whose Host is one of settings.ORIGIN_HOSTS has its Host
    replaced by CANONICAL_HOST before anything reads it. Everything built
    from the request then names the canonical host: build_absolute_uri
    (allauth's confirmation and password-reset links, blog share links),
    get_host() (the ?next= safety checks, CSRF's Origin check), and Wagtail's
    Site.find_for_request. The original value stays in
    request.META["SOG_ORIGINAL_HOST"]. Any other Host is left alone
    for ALLOWED_HOSTS to accept or reject as before.

Both run first (after HealthCheckMiddleware in production) and never call
get_host() themselves.
"""
import logging
import secrets

from django.conf import settings
from django.http import HttpResponse

logger = logging.getLogger(__name__)

# Not an HTTP_* key, so no client header can pose as it.
ORIGINAL_HOST_META = "SOG_ORIGINAL_HOST"


def _meta_key(header_name):
    return "HTTP_" + header_name.upper().replace("-", "_")


def origin_lock_on():
    return str(getattr(settings, "ORIGIN_LOCK", "off")).strip().lower() == "on"


def lock_secrets():
    """ORIGIN_LOCK_SECRET may hold two secrets, comma-separated, so it can be
    rotated without a gap: add the new one, switch Cloudflare's rule, then
    remove the old one."""
    return [s.strip() for s in getattr(settings, "ORIGIN_LOCK_SECRET", "").split(",") if s.strip()]


class OriginLockMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not origin_lock_on() or request.META.get("PATH_INFO") == settings.HEALTH_CHECK_PATH:
            return self.get_response(request)
        # Removed from the request once read, so the secret can never reach
        # an error report or a log of request.META.
        supplied = request.META.pop(_meta_key(settings.ORIGIN_LOCK_HEADER), "").encode()
        if supplied and any(secrets.compare_digest(supplied, s.encode()) for s in lock_secrets()):
            return self.get_response(request)
        response = HttpResponse("Forbidden\n", status=403, content_type="text/plain")
        response["Cache-Control"] = "no-store"
        return response


class CanonicalHostMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        canonical = getattr(settings, "CANONICAL_HOST", "")
        if canonical:
            host = request.META.get("HTTP_HOST", "")
            if host.split(":")[0].lower() in getattr(settings, "ORIGIN_HOSTS", ()):
                request.META[ORIGINAL_HOST_META] = host
                request.META["HTTP_HOST"] = canonical
        return self.get_response(request)
