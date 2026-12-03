"""/sacred-sites.json, the interactive map's pins: the public list is served
from cache, stays fresh across publishes, and a signed-in pilgrim's journey
statuses are merged in per request without leaking to anyone else.

Incident 2026-12-02: the map page loaded but its pins timed out behind
scraper traffic. Pins now cost no site queries once cached.
"""
import json
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext
from wagtail.models import Site

from catalog.tests import SacredSitePageTestCase
from pilgrims.models import SiteVisit

PINS = "/sacred-sites.json"


class MapPinsTests(SacredSitePageTestCase):
    def setUp(self):
        Site.clear_site_root_paths_cache()
        self.addCleanup(Site.clear_site_root_paths_cache)
        super().setUp()
        cache.clear()
        self.addCleanup(cache.clear)
        self.lourdes = self.make_site("lourdes-grotto", title="Grotto of Massabielle",
                                      latitude=Decimal("43.097500"), longitude=Decimal("-0.058300"))
        self.fatima = self.make_site("fatima-chapel", title="Chapel of the Apparitions",
                                     latitude=Decimal("39.631600"), longitude=Decimal("-8.672700"))
        self.make_site("no-coords", title="No Coordinates Yet")

    def pins(self, response=None):
        response = response or self.client.get(PINS)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/json")
        return {p["slug"]: p for p in json.loads(response.content)["sites"]}

    def test_shape_is_unchanged(self):
        pin = self.pins()["lourdes-grotto"]
        self.assertEqual(set(pin), {"id", "slug", "title", "category", "locality", "country", "latitude",
                                    "longitude", "url", "summary_short", "journey_status"})
        self.assertEqual(pin["latitude"], 43.0975)
        self.assertIsNone(pin["journey_status"])
        self.assertNotIn("no-coords", self.pins())

    def test_served_from_cache(self):
        first = self.client.get(PINS).content
        with CaptureQueriesContext(connection) as ctx:
            second = self.client.get(PINS).content
        self.assertEqual(first, second)
        tables = " ".join(q["sql"] for q in ctx.captured_queries)
        self.assertNotIn("catalog_sacredsitepage", tables)
        # Only the content version read (plus Site lookup) remains.
        self.assertLessEqual(len([q for q in ctx.captured_queries
                                  if not q["sql"].upper().startswith(("SAVEPOINT", "RELEASE"))]), 3)

    def test_a_newly_published_site_appears_at_once(self):
        self.pins()
        self.make_site("knock-shrine", title="Knock Shrine",
                       latitude=Decimal("53.792000"), longitude=Decimal("-8.919000"))
        self.assertIn("knock-shrine", self.pins())

    def test_an_unpublished_site_disappears_at_once(self):
        self.pins()
        self.fatima.unpublish()
        self.assertNotIn("fatima-chapel", self.pins())

    def test_journey_status_is_per_pilgrim(self):
        john = get_user_model().objects.create_user("johndoe", "john@example.com", "pw")
        jane = get_user_model().objects.create_user("janedoe", "jane@example.com", "pw")
        SiteVisit.objects.create(owner=john, site=self.lourdes, status=SiteVisit.STATUS_VISITED)
        SiteVisit.objects.create(owner=jane, site=self.fatima, status=SiteVisit.STATUS_WANT_TO_GO)

        self.pins()  # warm the shared cache signed out
        self.client.force_login(john)
        johns = self.pins()
        self.assertEqual(johns["lourdes-grotto"]["journey_status"], "visited")
        self.assertIsNone(johns["fatima-chapel"]["journey_status"])

        self.client.force_login(jane)
        janes = self.pins()
        self.assertIsNone(janes["lourdes-grotto"]["journey_status"])
        self.assertEqual(janes["fatima-chapel"]["journey_status"], "want_to_go")

        # Nothing personal leaks into the shared copy signed-out visitors get.
        self.client.logout()
        for pin in self.pins().values():
            self.assertIsNone(pin["journey_status"])
