"""
A small fixed-window rate limiter, shared by any view that needs one: the
planner guard (core/planner_guard.py), Support checkout, the contact form,
and the newsletter and store waitlist sign-ups.

Callers pass an ip_hash (pilgrims.views._ip_hash), never a raw IP, so no
address is ever written to the cache.

Counts live in settings.RATELIMIT_CACHE_ALIAS ("ratelimit": a
DatabaseCache table on the main Postgres), so every gunicorn worker and
instance shares one count. The default cache stays per-process LocMemCache
on purpose: Wagtail reads its site-root-paths there on every page.url, and
a database round trip for each of those would cost more than it saves.

The limit is soft. DatabaseCache.incr is a read then a write, not atomic,
so two requests landing together can both count as the same hit. That's
fine for shedding a scraper; nothing here needs an exact count.

If the cache can't be reached (no table yet, database trouble), the hit is
let through and logged: a broken limiter must never take the site down.
"""
import logging

from django.conf import settings
from django.core.cache import caches

logger = logging.getLogger(__name__)


def _cache():
    return caches[getattr(settings, "RATELIMIT_CACHE_ALIAS", "default")]


def hit(key_prefix, ip_hash, limit, window_seconds):
    """Record one hit; return True if this hit is OVER the limit.

    cache.add only succeeds for the first hit in a window (it never
    overwrites), so the window starts at the first hit and is not extended
    by later ones.
    """
    key = f"ratelimit:{key_prefix}:{ip_hash}"
    try:
        cache = _cache()
        if cache.add(key, 1, timeout=window_seconds):
            return 1 > limit
        try:
            count = cache.incr(key)
        except ValueError:
            # The key expired between add() and incr(): this hit opens a new window.
            cache.add(key, 1, timeout=window_seconds)
            count = 1
    except Exception:  # noqa: BLE001 - fail open, see the module docstring
        logger.warning("Rate limit cache unavailable; letting the request through.", exc_info=True)
        return False
    return count > limit
