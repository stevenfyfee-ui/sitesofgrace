"""Load the itinerary engine's inputs from the database.

Kept apart from planner/itinerary.py so the engine stays pure. Only live
sites are ever passed on: a curated row that links a page which has since
been unpublished simply leaves that site out.

build_destinations() loads any number of destinations in three queries
(curated days, the days' sites, associated sites), not one per day; the
planner's per-process snapshot (planner/datacache.py) uses it for all of
them at once.
"""
from collections import defaultdict
from decimal import Decimal

from planner.itinerary import DestinationData, PlanDayRef, Pricing, SiteRef
from planner.models import CalculatorDefaults, DestinationCost, DestinationPlanDay, RegionFlightAssumption


def _f(value):
    return None if value is None else float(value)


def site_ref(page, request=None):
    return SiteRef(slug=page.slug, title=page.title, url=page.get_url(request) or "",
                   latitude=_f(page.latitude), longitude=_f(page.longitude), pk=page.pk)


def load_pricing(request=None):
    d = CalculatorDefaults.load(request_or_site=request)
    return Pricing(
        meals_per_day=d.meals_per_day,
        people_per_room=max(1, d.people_per_room),
        multipliers={"budget": d.hotel_tier_budget_multiplier, "mid": d.hotel_tier_midrange_multiplier,
                     "comfort": d.hotel_tier_comfort_multiplier},
        misc_pct=d.misc_buffer_percent,
        hop=Decimal(d.inter_destination_hop_usd),
        region_flights={r.region: r.avg_roundtrip_usd_from_us for r in RegionFlightAssumption.objects.all()},
        currency=d.currency,
    )


def build_destinations(dests, request=None):
    """{slug: DestinationData} for these DestinationCost rows, with their
    curated days (in sort order) and live sites, in three queries in all."""
    dests = list(dests)
    ids = [d.pk for d in dests]
    refs = {}

    def ref(page):
        if page.pk not in refs:
            refs[page.pk] = site_ref(page, request)
        return refs[page.pk]

    days_by_dest = defaultdict(list)
    for day in DestinationPlanDay.objects.filter(destination_id__in=ids).order_by("sort_order", "pk"):
        days_by_dest[day.destination_id].append(day)

    day_sites = defaultdict(list)
    through = DestinationPlanDay.sites.through
    links = (through.objects.filter(destinationplanday__destination_id__in=ids, sacredsitepage__live=True)
             .select_related("sacredsitepage").order_by("id"))
    for link in links:
        day_sites[link.destinationplanday_id].append(ref(link.sacredsitepage))

    dest_sites = defaultdict(list)
    assoc = DestinationCost.associated_sites.through
    links = (assoc.objects.filter(destinationcost_id__in=ids, sacredsitepage__live=True)
             .select_related("sacredsitepage").order_by("sacredsitepage__title", "sacredsitepage__pk"))
    for link in links:
        dest_sites[link.destinationcost_id].append(ref(link.sacredsitepage))

    out = {}
    for dest in dests:
        curated = [PlanDayRef(title=day.title, sites=list(day_sites[day.pk]), extra_places=day.extra_places or "")
                   for day in days_by_dest[dest.pk]]
        out[dest.slug] = DestinationData(
            slug=dest.slug, city=dest.city, region=dest.region, country=dest.country,
            latitude=_f(dest.latitude), longitude=_f(dest.longitude),
            airport_iata=dest.nearest_airport_iata or "", airport_name=dest.nearest_airport_name or "",
            gateway_iata=dest.gateway_airport_iata or "", gateway_name=dest.gateway_airport_name or "",
            hotel=dest.hotel_night_usd, meal=dest.meal_usd, transport=dest.local_transport_day_usd,
            curated=curated, sites=list(dest_sites[dest.pk]),
        )
    return out


def destination_data(dest, request=None):
    """One DestinationCost as engine input (its plan_days and live sites)."""
    return build_destinations([dest], request)[dest.slug]


def load_destinations(slugs, request=None):
    """{slug: DestinationData} for the slugs that exist."""
    return build_destinations(DestinationCost.objects.filter(slug__in=list(slugs)), request)
