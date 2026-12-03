"""How much database work one /plan/ render costs, with Trip Planner v2 on
and off, and that the caches behind that never serve stale content.

Incident 2026-12-02: a distributed scraper sent nearly every request from a
different IP and a different plan URL, so per-IP limits never fired and a
render cache would almost never hit. What helps is making each new URL
cheap: the planner's reference data comes from a per-process snapshot
(planner/datacache.py) and, for signed-out visitors, the menus and footer
from the chrome cache (core/templatetags/chrome_cache.py).

PLANNER_QUERY_PROBE=1 prints each render's queries by table.
"""
import os
import re
from collections import Counter
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext

from planner.models import DestinationCost

from .base import PlannerTestCase

PROBE = os.environ.get("PLANNER_QUERY_PROBE") == "1"
PLAN = "/plan/?t=rome-vatican-city.4,assisi.3,lourdes.2&d=2027-05-10&p=2&l=mid&pace=3"
TABLE_RE = re.compile(r'FROM "([a-z0-9_]+)"')
# A never-seen plan URL, once caches are warm. 13 at the time of writing
# (Wagtail's page routing and view restrictions, the content version, the
# booking-link setting, site settings and legal notices); was 51-60.
STEADY_STATE_BUDGET = 15


class QueryCountTestCase(PlannerTestCase):
    def setUp(self):
        super().setUp()
        self.seed_costs()
        n = 0
        self.dests = {}
        for slug in ("rome-vatican-city", "assisi", "lourdes"):
            dest = self.dests[slug] = self.make_destination(slug)
            for day in range(1, 5):
                sites = []
                for _ in range(3):
                    n += 1
                    sites.append(self.make_site(f"site-{n}", title=f"Site {n}"))
                self.add_day(dest, day, f"Day {day}", sites=sites)
            for _ in range(4):
                n += 1
                dest.associated_sites.add(self.make_site(f"assoc-{n}", title=f"Assoc {n}"))
        self.make_plan_page()

    def render(self, path=PLAN):
        with CaptureQueriesContext(connection) as ctx:
            response = self.client.get(path)
        self.assertEqual(response.status_code, 200, path)
        sql = [q["sql"] for q in ctx.captured_queries
               if not q["sql"].upper().startswith(("SAVEPOINT", "RELEASE", "ROLLBACK TO"))]
        if PROBE:
            print(f"\n{path} -> {len(sql)} queries")
            for table, count in Counter(t for s in sql for t in TABLE_RE.findall(s)[:1]).most_common():
                print(f"  {count:3d} {table}")
        return response, sql

    def warm(self):
        # The first renders create settings rows (which bumps the content
        # version once) and fill the caches.
        for _ in range(3):
            self.render()

    def assertCheap(self, path):
        self.warm()
        _, sql = self.render(path)
        self.assertLessEqual(len(sql), STEADY_STATE_BUDGET, "\n".join(s[:120] for s in sql))
        touched = {t for s in sql for t in TABLE_RE.findall(s)}
        for table in ("planner_destinationcost", "planner_destinationplanday", "planner_destinationplanday_sites",
                      "planner_destinationcost_associated_sites", "planner_regionflightassumption",
                      "wagtailmenus_mainmenu", "wagtailmenus_flatmenu"):
            self.assertNotIn(table, touched)


class QueryBudgetTests(QueryCountTestCase):
    @override_settings(SOG_PLANNER_V2="on")
    def test_v2_new_plan_url_is_cheap(self):
        self.assertCheap(PLAN.replace("lourdes.2", "lourdes.5"))

    @override_settings(SOG_PLANNER_V2="on")
    def test_v2_adding_a_stop_and_a_site_link_are_cheap(self):
        self.assertCheap("/plan/?t=assisi.3&add=lourdes")
        self.assertCheap("/plan/?site=site-1")

    @override_settings(SOG_PLANNER_V2="off")
    def test_flag_off_is_cheap(self):
        self.assertCheap("/plan/?site=site-1")

    @override_settings(SOG_PLANNER_V2="on")
    def test_signed_in_visitors_still_get_live_menus(self):
        self.client.force_login(get_user_model().objects.create_user("johndoe", "john@example.com", "pw"))
        self.warm()
        _, sql = self.render(PLAN.replace("lourdes.2", "lourdes.5"))
        self.assertIn("wagtailmenus_mainmenu", {t for s in sql for t in TABLE_RE.findall(s)})


class FreshnessTests(QueryCountTestCase):
    """The caches must never outlive an edit."""

    @override_settings(SOG_PLANNER_V2="on")
    def test_a_cost_edit_shows_on_the_next_render(self):
        self.warm()
        before = self.client.get(PLAN).content.decode()
        DestinationCost.objects.filter(pk=self.dests["lourdes"].pk).update(hotel_night_usd=Decimal("999"))
        # update() sends no signal: the snapshot's max age is the backstop...
        with override_settings(PLANNER_DATA_MAX_AGE_SECONDS=0):
            self.assertNotEqual(self.client.get(PLAN).content.decode(), before)
        # ...while a save() from the admin is seen at once.
        dest = DestinationCost.objects.get(pk=self.dests["lourdes"].pk)
        dest.hotel_night_usd = Decimal("10")
        dest.save()
        after_save = self.client.get(PLAN).content.decode()
        self.assertNotEqual(after_save, before)

    @override_settings(SOG_PLANNER_V2="on")
    def test_unpublishing_a_site_drops_it_from_the_plan(self):
        self.warm()
        self.assertIn("Site 1<", self.client.get(PLAN).content.decode())
        site = self.dests["rome-vatican-city"].plan_days.order_by("sort_order").first().sites.order_by("pk").first()
        site.unpublish()
        self.assertNotIn(">Site 1<", self.client.get(PLAN).content.decode())

    @override_settings(SOG_PLANNER_V2="on")
    def test_a_new_destination_is_plannable_at_once(self):
        self.warm()
        self.make_destination("fatima", city="Fatima", region="Southern Europe")
        response = self.client.get("/plan/?t=fatima.2")
        self.assertContains(response, "Fatima")

    @override_settings(SOG_PLANNER_V2="on")
    def test_a_menu_edit_shows_on_the_next_render(self):
        from wagtail.models import Site
        from wagtailmenus.models import MainMenu, MainMenuItem

        self.warm()
        menu = MainMenu.get_for_site(Site.objects.get(is_default_site=True))
        MainMenuItem.objects.create(menu=menu, link_url="/brand-new/", link_text="Brand new link")
        self.assertContains(self.client.get(PLAN), "Brand new link")
