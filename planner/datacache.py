"""The planner's reference data, loaded once per process and reused.

Every /plan/ render, /plan/build/ call and planner search reads the same
small set of rows: all destinations with their curated days and sites, the
cost defaults, region flight prices and planner settings. Before this, each
render reloaded them (with one query per curated day) and rebuilt every
site's URL: about half of a render's time. A snapshot holds all of it,
built in a handful of queries.

A snapshot is rebuilt when the content version (core/content_version.py)
changes, which any planner, page, menu or settings edit causes in every
process, or after settings.PLANNER_DATA_MAX_AGE_SECONDS regardless. One
snapshot per Wagtail Site, because site URLs and site settings depend on it.

Snapshots are shared by concurrent requests: treat everything in one as
read-only. (The itinerary engine copies the lists it reorders.)
"""
import threading
import time

from django.conf import settings

from core import content_version

# Reentrant: building a snapshot can save a row (PlannerSettings.load()
# creates its row on first use), whose signal bumps the content version and
# calls clear_local() on this same thread while get() holds the lock. That
# snapshot is still safe to store: its version string predates the bump, so
# the next request rebuilds it.
_lock = threading.RLock()
_snapshots = {}


class Snapshot:
    def __init__(self, request, version):
        from planner.geo import locality_matches
        from planner.models import CalculatorDefaults, DestinationCost, PlannerSettings
        from planner.plan_data import build_destinations, load_pricing

        self.version = version
        self.built_at = time.monotonic()
        self.all_dests = list(DestinationCost.objects.all())  # Meta.ordering: city
        self.by_slug = {d.slug: d for d in self.all_dests}
        self.known_slugs = frozenset(self.by_slug)
        self.data = build_destinations(self.all_dests, request)
        self.pricing = load_pricing(request)
        self.max_stops = PlannerSettings.load(request_or_site=request).max_stops
        self.default_party = CalculatorDefaults.load(request_or_site=request).default_party_size

        # site pk -> the destination it's explicitly linked to; with several,
        # the first by city, as DestinationCost.objects.filter(...).first() gave.
        rank = {d.pk: i for i, d in enumerate(self.all_dests)}
        by_pk = {d.pk: d for d in self.all_dests}
        best = {}
        assoc = DestinationCost.associated_sites.through
        for site_id, dest_id in assoc.objects.values_list("sacredsitepage_id", "destinationcost_id"):
            if site_id not in best or rank[dest_id] < rank[best[site_id]]:
                best[site_id] = dest_id
        self._linked = {site_id: by_pk[dest_id] for site_id, dest_id in best.items()}
        self._locality_matches = locality_matches

    def destinations(self, slugs):
        """{slug: DestinationData} for the slugs that exist (load_destinations)."""
        return {slug: self.data[slug] for slug in slugs if slug in self.data}

    def destination_for_site(self, site):
        """planner.api.destination_for_site without the queries: the explicit
        link first, then the locality equal to a city, then either containing
        the other. None if nothing matches."""
        dest = self._linked.get(site.pk)
        if dest:
            return dest
        locality = (getattr(site, "locality", "") or "").strip()
        if not locality:
            return None
        lowered = locality.casefold()
        for dest in self.all_dests:
            if dest.city.casefold() == lowered:
                return dest
        for dest in self.all_dests:
            if self._locality_matches(locality, dest.city):
                return dest
        return None


def _site_key(request):
    if request is None:
        return None
    from wagtail.models import Site

    site = Site.find_for_request(request)
    return site.pk if site else None


def _fresh(snap, version):
    return (snap is not None and snap.version == version
            and time.monotonic() - snap.built_at < settings.PLANNER_DATA_MAX_AGE_SECONDS)


def get(request=None):
    """This process's snapshot for the request's site, rebuilt if stale."""
    version = content_version.current(request)
    key = _site_key(request)
    snap = _snapshots.get(key)
    if _fresh(snap, version):
        return snap
    with _lock:
        snap = _snapshots.get(key)
        if not _fresh(snap, version):
            snap = Snapshot(request, version)
            _snapshots[key] = snap
    return snap


def clear_local():
    with _lock:
        _snapshots.clear()
