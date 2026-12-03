"""One site-wide "content version": a random token in the shared database
cache that changes whenever editors change something a cached render could
show. Per-process caches (planner/datacache.py, the /plan/ chrome cache in
core/templatetags/chrome_cache.py) put it in their keys, so an edit in the
Wagtail admin reaches every gunicorn worker and instance on its next request.

Bumped (core/apps.py connects these) on:
- page save, publish, unpublish, move, slug change, delete;
- saving or deleting a Wagtail Site, a menu (wagtailmenus), or any Wagtail
  settings model (site settings, legal notices, planner settings and costs);
- saving or deleting any planner model, and changes to its many-to-many
  links (a destination's sites, a curated day's sites).

A bump has two halves:
- at once, in this process: a local generation counter goes up and this
  process's planner snapshots are dropped (no queries);
- when the transaction commits: one write of a new shared token, so other
  processes see it. Coalesced to one write per transaction, so a bulk
  import doesn't write once per row, and skipped if the transaction rolls
  back.

current() is "<shared token>.<local generation>": one indexed SELECT,
memoized on the request. If the shared cache can't be read, the shared half
is "none" and callers fall back to their own maximum age, so an outage only
makes content a little staler.
"""
import logging
import threading
import uuid

from django.conf import settings
from django.core.cache import caches
from django.db import DEFAULT_DB_ALIAS, connections, transaction

logger = logging.getLogger(__name__)

KEY = "content-version"
REQUEST_ATTR = "_sog_content_version"

_lock = threading.Lock()
_generation = 0


def _cache():
    return caches[getattr(settings, "SHARED_CACHE_ALIAS", "shared")]


def _shared_token():
    try:
        cache = _cache()
        token = cache.get(KEY)
        if token is None:
            cache.add(KEY, uuid.uuid4().hex, timeout=None)
            token = cache.get(KEY)
        return token or "none"
    except Exception:  # noqa: BLE001 - see the module docstring
        logger.warning("Content version unavailable; cached renders fall back to their max age.", exc_info=True)
        return "none"


def current(request=None):
    if request is not None and hasattr(request, REQUEST_ATTR):
        return getattr(request, REQUEST_ATTR)
    version = f"{_shared_token()}.{_generation}"
    if request is not None:
        setattr(request, REQUEST_ATTR, version)
    return version


def _write_shared_token():
    try:
        _cache().set(KEY, uuid.uuid4().hex, timeout=None)
    except Exception:  # noqa: BLE001
        logger.warning("Could not bump the content version.", exc_info=True)


def _pending(conn):
    # Django keeps on_commit callbacks as (savepoint ids, func, robust).
    try:
        return any(entry[1] is _write_shared_token for entry in conn.run_on_commit)
    except (AttributeError, IndexError, TypeError):
        return False


def bump(**kwargs):
    """Signal receiver: see the module docstring."""
    global _generation
    with _lock:
        _generation += 1
    from planner import datacache

    datacache.clear_local()
    conn = connections[DEFAULT_DB_ALIAS]
    if not (conn.in_atomic_block and _pending(conn)):
        transaction.on_commit(_write_shared_token)


def bump_on_model_change(sender, instance=None, **kwargs):
    """post_save/post_delete receiver for any model: bumps only for models
    that feed cached renders (see the module docstring)."""
    if isinstance(instance, _watched_models()):
        bump()


_WATCHED = None


def _watched_models():
    global _WATCHED
    if _WATCHED is None:
        from django.apps import apps
        from wagtail.contrib.settings.models import BaseGenericSetting, BaseSiteSetting
        from wagtail.models import Page, Site

        watched = [Page, Site, BaseGenericSetting, BaseSiteSetting]
        # include_auto_created: the M2M link tables (a curated day's sites, a
        # destination's associated sites) are saved row by row by importers.
        watched += list(apps.get_app_config("planner").get_models(include_auto_created=True))
        if apps.is_installed("wagtailmenus"):
            watched += list(apps.get_app_config("wagtailmenus").get_models(include_auto_created=True))
        _WATCHED = tuple(watched)
    return _WATCHED


def connect():
    from django.db.models.signals import m2m_changed, post_delete, post_save
    from wagtail.signals import page_published, page_slug_changed, page_unpublished, post_page_move

    for signal in (page_published, page_unpublished, page_slug_changed, post_page_move):
        signal.connect(bump, dispatch_uid=f"sog-content-version-{id(signal)}")
    # Page saves are included, not just publishes: importers and tests create
    # live pages with save() alone. A draft edit bumps too; that only costs
    # one rebuild of the cached data.
    post_save.connect(bump_on_model_change, dispatch_uid="sog-content-version-save")
    post_delete.connect(bump_on_model_change, dispatch_uid="sog-content-version-delete")
    m2m_changed.connect(_bump_on_m2m, dispatch_uid="sog-content-version-m2m")


def _bump_on_m2m(sender, instance=None, action="", **kwargs):
    if action in ("post_add", "post_remove", "post_clear"):
        bump_on_model_change(sender, instance=instance, **kwargs)
