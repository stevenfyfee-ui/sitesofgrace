from django.conf import settings
from django.core.cache import cache
from django.http import Http404, HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_GET
from wagtail.models import Page, Site

from catalog.models import LodgingClickDaily, PilgrimageTrailPage, SacredSitePage, SiteLodging
from core import content_version
from core.v2 import v2_enabled
from pilgrims.models import SiteVisit


@require_GET
def go_lodging(request, pk):
    """/go/lodging/<id>/?from=<page id>: count the "Check availability" click,
    then 302 to the booking link (or the website). v2 only; same privacy as
    /go/tour/: only (lodging, page, date, count) is stored -- no IP, user or
    cookie."""
    if not v2_enabled(request):
        raise Http404
    lodging = get_object_or_404(SiteLodging.objects.select_related("page"), pk=pk)
    if not lodging.page.live or not lodging.outbound_url:
        raise Http404
    page = None
    source = request.GET.get("from", "")
    if source.isdigit():
        page = Page.objects.filter(pk=int(source)).first()
    LodgingClickDaily.record(lodging, page)
    response = HttpResponseRedirect(lodging.outbound_url)
    response["Cache-Control"] = "no-store"
    return response


def _pins_key(request):
    site = Site.find_for_request(request)
    return f"map-pins:{site.pk if site else ''}:{content_version.current(request)}"


def _public_pins(request):
    """The map's pins as everyone sees them (journey_status None).

    Built once per content version (core/content_version.py: any page
    publish or unpublish changes it) and Wagtail Site, then kept in this
    process's cache for settings.MAP_PINS_CACHE_SECONDS, so a busy moment
    on the site (or a scraper) can't make the map's pins time out."""
    key = _pins_key(request) + ":list"
    pins = cache.get(key)
    if pins is None:
        sites = SacredSitePage.objects.live().exclude(latitude=None).exclude(longitude=None)
        pins = [
            {
                "id": site.pk,
                "slug": site.slug,
                "title": site.title,
                "category": site.category,
                "locality": site.locality,
                "country": site.country,
                "latitude": float(site.latitude),
                "longitude": float(site.longitude),
                "url": site.url,
                "summary_short": site.summary_short,
                "journey_status": None,
            }
            for site in sites
        ]
        cache.set(key, pins, settings.MAP_PINS_CACHE_SECONDS)
    return pins


def sites_json(request):
    """The interactive map's pins. Signed out: the cached JSON bytes as they
    are. Signed in: the cached pins plus the pilgrim's journey statuses (one
    query)."""
    if not request.user.is_authenticated:
        key = _pins_key(request) + ":json"
        body = cache.get(key)
        if body is None:
            body = JsonResponse({"sites": _public_pins(request)}).content
            cache.set(key, body, settings.MAP_PINS_CACHE_SECONDS)
        return HttpResponse(body, content_type="application/json")

    statuses = dict(
        SiteVisit.objects.filter(owner=request.user, site__live=True).values_list("site_id", "status")
    )
    return JsonResponse({"sites": [dict(pin, journey_status=statuses.get(pin["id"]))
                                   for pin in _public_pins(request)]})


def trails_json(request):
    """The trail lines for the interactive map.

    Deliberately a second endpoint rather than another key on
    sacred-sites.json: the pins are per-visitor (they carry the signed-in
    pilgrim's journey status) while the lines are the same for everybody, so
    keeping them apart lets this one be cached later without touching the
    other. `?trail=<slug>` narrows it to one route, which is what a trail
    page's own map asks for.
    """
    trails = PilgrimageTrailPage.objects.live().prefetch_related("stops__site")

    slug = request.GET.get("trail")
    if slug:
        trails = trails.filter(slug=slug)

    payloads = [trail.map_payload() for trail in trails]
    # A one-stop trail has no line to draw; sending it anyway would put a
    # lone unnumbered marker on the map with nothing to explain it.
    return JsonResponse({"trails": [p for p in payloads if len(p["stops"]) >= 2]})
