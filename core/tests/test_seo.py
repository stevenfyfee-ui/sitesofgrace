"""SEO, structured data, crawl control and GA4 gating (docs/seo/README.md).

One page of every type is built under a HomePage site root, rendered through
the test client, and its <head> checked: one title, a description that is
never empty and never over 160 characters, canonical, Open Graph, robots,
and exactly one JSON-LD block that parses, has @context/@type and the keys
each type needs, and contains no "None" or empty strings.
"""
import datetime
import json
import re
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import RequestFactory, TestCase, override_settings
from wagtail.models import Page, Site

from blog.models import BlogIndexPage, BlogPostPage
from catalog.models import PilgrimageTrailPage, SacredSitePage, SaintPage, TrailStop
from core import analytics, discovery, seo
from destinations.models import DestinationHubPage, DestinationIndexPage
from home.models import AboutPage, ContactPage, HomePage, LegalPage, MapPage, StandardPage
from learning.models import LearnPage

LD_RE = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.S)

REQUIRED = {
    "WebSite": ["name", "url", "potentialAction"],
    "Organization": ["name", "url", "email"],
    "TouristAttraction": ["name", "description", "url", "geo", "address"],
    "Person": ["name", "description", "url"],
    "Article": ["headline", "description", "url", "datePublished", "author", "publisher", "mainEntityOfPage"],
    "BlogPosting": ["headline", "description", "url", "datePublished", "dateModified", "author", "mainEntityOfPage"],
    "TouristTrip": ["name", "url", "itinerary"],
    "TouristDestination": ["name", "url"],
    "CollectionPage": ["name", "url"],
    "BreadcrumbList": ["itemListElement"],
    "WebPage": ["name", "url"],
    "ContactPage": ["name", "url"],
    "AboutPage": ["name", "url"],
    "ItemList": ["itemListElement"],
}


def walk_values(value):
    if isinstance(value, dict):
        for v in value.values():
            yield from walk_values(v)
    elif isinstance(value, list):
        for v in value:
            yield from walk_values(v)
    else:
        yield value


class SeoTreeMixin:
    """HomePage at the site root (http://localhost) with one page of each type."""

    @classmethod
    def build_tree(cls):
        root = Page.get_first_root_node()
        Site.objects.all().delete()
        cls.home = root.add_child(instance=HomePage(title="Home", slug="home-seo", hero_intro="Welcome, pilgrim."))
        Site.objects.create(hostname="localhost", port=80, root_page=cls.home, is_default_site=True)
        add = lambda parent, page: parent.add_child(instance=page)  # noqa: E731

        cls.explore = add(cls.home, StandardPage(title="Explore", slug="explore", teaser="Every kind of holy place."))
        cls.marian = add(cls.explore, StandardPage(title="Marian Apparitions", slug="marian-apparitions",
                                                   teaser="Places where Mary is believed to have appeared."))
        cls.learn = add(cls.home, StandardPage(title="Learn", slug="learn", teaser="Learn the faith."))
        cls.saints_dir = add(cls.learn, StandardPage(title="Saints", slug="saints", teaser="Lives of the saints."))
        cls.saint = add(cls.saints_dir, SaintPage(
            title="St. Bernadette", slug="st-bernadette",
            significance="The visionary of Lourdes, a miller's daughter who saw the Virgin Mary in 1858."))
        cls.lourdes = add(cls.marian, SacredSitePage(
            title="Our Lady of Lourdes", slug="lourdes", category="Marian Apparition",
            latitude=Decimal("43.096700"), longitude=Decimal("-0.055800"), locality="Lourdes",
            country="France", country_code="FR", admission="Free", associated_saint=cls.saint,
            summary_short='Mary appeared to St. Bernadette in a grotto, calling for "prayer & penance".'))
        cls.basilica = add(cls.explore, SacredSitePage(
            title="A Basilica", slug="a-basilica", category="Shrine & Basilica",
            latitude=Decimal("41.9"), longitude=Decimal("12.45"), locality="Rome", country="Italy",
            admission="Free on Sundays", summary_short="A great church."))
        cls.trail = add(cls.explore, PilgrimageTrailPage(title="A Trail", slug="a-trail", summary_short="A route."))
        TrailStop.objects.create(trail=cls.trail, sort_order=0, site=cls.lourdes)
        TrailStop.objects.create(trail=cls.trail, sort_order=1, waypoint_name="A town")
        TrailStop.objects.create(trail=cls.trail, sort_order=2, site=cls.basilica)
        cls.learn_article = add(cls.learn, LearnPage(title="What is a Pilgrimage?", slug="what-is",
                                                     lede="A journey made with a spiritual purpose."))
        cls.blog = add(cls.home, BlogIndexPage(title="Blog", intro="Stories of sacred places."))
        cls.post = add(cls.blog, BlogPostPage(title="A Post", date=datetime.date(2026, 11, 1),
                                              author_name="A. Writer", excerpt="Why pilgrims go to Assisi."))
        cls.dest_index = add(cls.home, DestinationIndexPage(title="Destinations", slug="destinations"))
        cls.hub = add(cls.dest_index, DestinationHubPage(title="France", slug="france", intro="Holy France.",
                                                         country_codes=["FR"], include_auto=True))
        cls.map = add(cls.home, MapPage(title="Interactive Map", slug="interactive-map", intro="Every pin."))
        cls.contact = add(cls.home, ContactPage(title="Contact", slug="contact", hero_intro="Write to us."))
        cls.story = add(cls.home, AboutPage(title="Our Story", slug="our-story", hero_intro="Why we began."))
        cls.legal = add(cls.home, LegalPage(title="Privacy Policy", slug="privacy-policy",
                                            effective_date=datetime.date(2026, 11, 5),
                                            body="<p>How we handle information.</p>"))
        cls.empty_std = add(cls.home, StandardPage(title="About", slug="about"))
        for page in Page.objects.descendant_of(cls.home, inclusive=True).live().specific():
            page.save_revision().publish()  # real pages carry first/last_published_at
        cls.draft = add(cls.marian, SacredSitePage(
            title="Draft Site", slug="draft-site", category="Marian Apparition", live=False,
            latitude=Decimal("1"), longitude=Decimal("1"), summary_short="Not yet."))


class SeoTestBase(SeoTreeMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.build_tree()

    def setUp(self):
        self.addCleanup(Site.clear_site_root_paths_cache)

    def head(self, url, **extra):
        response = self.client.get(url, **extra)
        self.assertEqual(response.status_code, 200, url)
        html = response.content.decode()
        return response, html, html.split("</head>", 1)[0]

    def jsonld(self, html):
        blocks = LD_RE.findall(html)
        self.assertLessEqual(len(blocks), 1, "more than one JSON-LD block")
        return json.loads(blocks[0]) if blocks else None


class HeadTagsTests(SeoTestBase):
    PAGES = {
        "home": ("/", ["WebSite", "Organization", "WebPage"]),
        "lourdes": ("/explore/marian-apparitions/lourdes/", ["TouristAttraction", "BreadcrumbList"]),
        "basilica": ("/explore/a-basilica/", ["TouristAttraction", "BreadcrumbList"]),
        "saint": ("/learn/saints/st-bernadette/", ["Person", "BreadcrumbList"]),
        "trail": ("/explore/a-trail/", ["TouristTrip", "BreadcrumbList"]),
        "learn": ("/learn/what-is/", ["Article", "BreadcrumbList"]),
        "post": ("/blog/a-post/", ["BlogPosting", "BreadcrumbList"]),
        "blog": ("/blog/", ["CollectionPage", "BreadcrumbList"]),
        "dest_index": ("/destinations/", ["CollectionPage", "BreadcrumbList"]),
        "hub": ("/destinations/france/", ["TouristDestination", "ItemList", "BreadcrumbList"]),
        "map": ("/interactive-map/", ["CollectionPage", "BreadcrumbList"]),
        "directory": ("/explore/marian-apparitions/", ["CollectionPage", "BreadcrumbList"]),
        "contact": ("/contact/", ["ContactPage", "BreadcrumbList"]),
        "story": ("/our-story/", ["AboutPage", "BreadcrumbList"]),
        "legal": ("/privacy-policy/", ["WebPage", "BreadcrumbList"]),
    }

    def test_every_page_type(self):
        for name, (url, types) in self.PAGES.items():
            with self.subTest(page=name):
                _, html, head = self.head(url)
                self.assertEqual(head.count("<title>"), 1)
                self.assertEqual(head.count('name="robots"'), 1)
                self.assertEqual(head.count('name="description"'), 1)
                desc = re.search(r'<meta name="description" content="(.*?)"', head).group(1)
                self.assertTrue(desc.strip(), "empty description")
                self.assertLessEqual(len(re.sub(r"&[^;]+;", "x", desc)), 160)
                self.assertIn('max-image-preview:large', head)
                self.assertIn(f'<link rel="canonical" href="http://localhost{url}">', head)
                self.assertIn('property="og:title"', head)
                self.assertIn('property="og:url"', head)
                self.assertIn('name="twitter:card"', head)
                doc = self.jsonld(html)
                self.assertEqual(doc["@context"], "https://schema.org")
                found = []
                for node in doc["@graph"]:
                    node_types = node["@type"] if isinstance(node["@type"], list) else [node["@type"]]
                    found += node_types
                    for t in node_types:
                        for key in REQUIRED.get(t, []):
                            self.assertIn(key, node, f"{name}: {t} lacks {key}")
                for t in types:
                    self.assertIn(t, found, name)
                for value in walk_values(doc):
                    self.assertNotIn(value, ("", "None", None), f"{name}: empty or None value in JSON-LD")

    def test_titles(self):
        _, _, head = self.head("/")
        self.assertIn(f"<title>{seo.HOME_TITLE.replace('&', '&amp;')}</title>", head)
        _, _, head = self.head("/explore/marian-apparitions/lourdes/")
        self.assertIn("<title>Our Lady of Lourdes | Sites of Grace</title>", head)

    def test_long_name_drops_suffix_but_never_cuts_the_name(self):
        name = "Cologne Carmel (Shrine of St. Teresa Benedicta of the Cross (Edith Stein))"
        page = SacredSitePage(title=name)
        self.assertEqual(seo.page_title(page), name)
        self.assertEqual(seo.page_title(SacredSitePage(title="A" * 43)), "A" * 43 + " | Sites of Grace")

    def test_description_fallbacks_and_escaping(self):
        _, _, head = self.head("/explore/marian-apparitions/lourdes/")
        self.assertIn("calling for &quot;prayer &amp; penance&quot;.", head)
        _, _, head = self.head("/learn/saints/st-bernadette/")
        self.assertIn("The visionary of Lourdes", head)

    def test_sacred_site_schema_rules(self):
        lourdes = [n for n in self.jsonld(self.head("/explore/marian-apparitions/lourdes/")[1])["@graph"]
                   if "TouristAttraction" in n["@type"]][0]
        self.assertEqual(lourdes["@type"], ["TouristAttraction"])  # no worship_status, not a basilica
        self.assertIs(lourdes["isAccessibleForFree"], True)
        self.assertEqual(lourdes["address"]["addressCountry"], "FR")
        self.assertEqual(lourdes["geo"]["latitude"], 43.0967)
        self.assertEqual(lourdes["about"]["url"], "http://localhost/learn/saints/st-bernadette/")
        basilica = [n for n in self.jsonld(self.head("/explore/a-basilica/")[1])["@graph"]
                    if "TouristAttraction" in n["@type"]][0]
        self.assertEqual(basilica["@type"], ["TouristAttraction", "Church"])
        self.assertNotIn("isAccessibleForFree", basilica)  # "Free on Sundays" is not exactly "Free"

    def test_place_of_worship_only_with_worship_status(self):
        SacredSitePage.objects.filter(pk=self.lourdes.pk).update(worship_status="active")
        node = self.jsonld(self.head("/explore/marian-apparitions/lourdes/")[1])["@graph"][0]
        self.assertEqual(node["@type"], ["TouristAttraction", "PlaceOfWorship"])

    def test_trail_itinerary_is_the_stop_pages_in_order(self):
        trip = self.jsonld(self.head("/explore/a-trail/")[1])["@graph"][0]
        names = [i["name"] for i in trip["itinerary"]["itemListElement"]]
        self.assertEqual(names, ["Our Lady of Lourdes", "A Basilica"])
        self.assertEqual([i["position"] for i in trip["itinerary"]["itemListElement"]], [1, 2])

    def test_breadcrumbs_follow_ancestors(self):
        crumbs = self.jsonld(self.head("/explore/marian-apparitions/lourdes/")[1])["@graph"][-1]
        self.assertEqual([c["name"] for c in crumbs["itemListElement"]],
                         ["Home", "Explore", "Marian Apparitions", "Our Lady of Lourdes"])

    def test_homepage_website_search_action_and_organization(self):
        graph = self.jsonld(self.head("/")[1])["@graph"]
        site = [n for n in graph if n["@type"] == "WebSite"][0]
        self.assertEqual(site["potentialAction"]["target"]["urlTemplate"],
                         "http://localhost/search/?query={search_term_string}")
        org = [n for n in graph if n["@type"] == "Organization"][0]
        self.assertEqual(org["email"], "support@sitesofgrace.com")

    def test_blog_post_has_person_author(self):
        post = self.jsonld(self.head("/blog/a-post/")[1])["@graph"][0]
        self.assertEqual(post["author"], {"@type": "Person", "name": "A. Writer"})
        self.assertEqual(post["datePublished"], "2026-11-01")

    def test_og_type(self):
        self.assertIn('og:type" content="article"', self.head("/blog/a-post/")[2])
        self.assertIn('og:type" content="article"', self.head("/learn/what-is/")[2])
        self.assertIn('og:type" content="website"', self.head("/explore/a-basilica/")[2])

    def test_canonical_drops_query_keeps_pagination(self):
        _, _, head = self.head("/blog/?utm_source=x&page=2")
        self.assertIn('<link rel="canonical" href="http://localhost/blog/?page=2">', head)
        _, _, head = self.head("/explore/a-basilica/?utm_source=x")
        self.assertIn('<link rel="canonical" href="http://localhost/explore/a-basilica/">', head)

    def test_jsonld_cannot_break_out_of_script(self):
        SacredSitePage.objects.filter(pk=self.basilica.pk).update(summary_short="a < b > c & d")
        _, html, _ = self.head("/explore/a-basilica/")
        block = LD_RE.findall(html)[0]
        self.assertNotIn("<", block)
        self.assertIn("a \\u003C b \\u003E c \\u0026 d", block)

    def test_verification_meta_homepage_only(self):
        from core.models import SeoSettings
        seo_settings = SeoSettings.for_site(Site.objects.get(is_default_site=True))
        seo_settings.google_site_verification = "g-code"
        seo_settings.save()
        self.assertIn('name="google-site-verification" content="g-code"', self.head("/")[2])
        self.assertNotIn("google-site-verification", self.head("/contact/")[2])
        with mock.patch.dict("os.environ", {"GOOGLE_SITE_VERIFICATION": "env-wins"}):
            self.assertIn('content="env-wins"', self.head("/")[2])

    def test_og_image_falls_back_to_default_share_image(self):
        self.assertNotIn('property="og:image"', self.head("/explore/a-basilica/")[2])
        with mock.patch.object(seo, "rendition", return_value=("https://cdn.example/x.jpg", 1200, 630, "alt")):
            from core.models import SeoSettings
            from wagtail.images.tests.utils import get_test_image_file
            from wagtail.images import get_image_model
            image = get_image_model().objects.create(title="share", file=get_test_image_file())
            seo_settings = SeoSettings.for_site(Site.objects.get(is_default_site=True))
            seo_settings.default_share_image = image
            seo_settings.save()
            head = self.head("/explore/a-basilica/")[2]
        self.assertIn('property="og:image" content="https://cdn.example/x.jpg"', head)
        self.assertIn('property="og:image:width" content="1200"', head)
        self.assertIn('name="twitter:card" content="summary_large_image"', head)
        # a share image is not the page's own image, so it stays out of JSON-LD
        self.assertNotIn("cdn.example", LD_RE.findall(self.head("/explore/a-basilica/")[1])[0])


class RobotsTests(SeoTestBase):
    def test_noindex_paths(self):
        for url, directive in (("/search/?query=x", "noindex, follow"),
                               ("/accounts/login/", "noindex, nofollow")):
            with self.subTest(url=url):
                _, html, head = self.head(url)
                self.assertIn(f'<meta name="robots" content="{directive}">', head)
                self.assertNotIn('rel="canonical"', head)
                self.assertFalse(LD_RE.findall(html))

    def test_empty_gallery_is_noindex(self):
        _, html, head = self.head("/explore/marian-apparitions/lourdes/gallery/")
        self.assertIn('<meta name="robots" content="noindex, follow">', head)
        self.assertFalse(LD_RE.findall(html))

    def test_robots_txt(self):
        body = self.client.get("/robots.txt").content.decode()
        self.assertIn("Disallow: /admin/", body)
        self.assertNotIn("Disallow: /accounts/", body)
        self.assertIn("no crawler is blocked", body)
        for line in ("Allow: /plan/$", "Disallow: /search/", "Disallow: /go/", "Disallow: /journey/",
                     "Disallow: /passport/", "Sitemap: http://localhost/sitemap.xml"):
            self.assertIn(line, body)
        self.assertNotIn("GPTBot", body)


class SitemapTests(SeoTestBase):
    def test_sitemap(self):
        body = self.client.get("/sitemap.xml").content.decode()
        self.assertIn('xmlns:image="http://www.google.com/schemas/sitemap-image/1.1"', body)
        self.assertIn("<loc>http://localhost/explore/marian-apparitions/lourdes/</loc><lastmod>", body)
        self.assertNotIn("draft-site", body)

    def test_page_with_own_image_gets_image_entry(self):
        from wagtail.images import get_image_model
        from wagtail.images.tests.utils import get_test_image_file
        image = get_image_model().objects.create(title="lourdes", file=get_test_image_file())
        SacredSitePage.objects.filter(pk=self.lourdes.pk).update(featured_image=image)
        body = self.client.get("/sitemap.xml").content.decode()
        entry = re.search(r"<url><loc>http://localhost/explore/marian-apparitions/lourdes/</loc>.*?</url>", body).group(0)
        self.assertIn("<image:image><image:loc>http://localhost/media/original_images/", entry)


class LlmsTxtTests(SeoTestBase):
    def test_llms_txt(self):
        from django.core.cache import cache
        cache.delete(discovery.LLMS_CACHE_KEY)
        response = self.client.get("/llms.txt")
        self.assertEqual(response["Content-Type"], "text/markdown; charset=utf-8")
        self.assertIn("max-age=3600", response["Cache-Control"])
        body = response.content.decode()
        self.assertTrue(body.startswith("# Sites of Grace\n"))
        self.assertIn("## Marian apparitions", body)
        self.assertIn("- [Our Lady of Lourdes](http://localhost/explore/marian-apparitions/lourdes/): Mary appeared", body)
        self.assertIn("## Pilgrimage routes", body)
        self.assertIn("## Blog", body)
        self.assertIn("## Destinations", body)
        self.assertNotIn("Draft Site", body)
        self.assertEqual(self.client.get("/llms-full.txt").status_code, 404)


class IndexNowTests(SeoTestBase):
    @override_settings(INDEXNOW_KEY="abcd1234efgh5678")
    def test_key_file(self):
        response = self.client.get("/abcd1234efgh5678.txt")
        self.assertEqual(response.content, b"abcd1234efgh5678")
        self.assertEqual(self.client.get("/zzzz1234efgh5678.txt").status_code, 404)

    def test_key_file_404_without_key(self):
        self.assertEqual(self.client.get("/abcd1234efgh5678.txt").status_code, 404)

    def test_publish_queues_only_with_key_and_https(self):
        with mock.patch.object(discovery, "queue_url") as queued:
            self.lourdes.save_revision().publish()
            queued.assert_not_called()
        with override_settings(INDEXNOW_KEY="abcd1234efgh5678"), \
                mock.patch.object(seo, "site_root", return_value="https://sitesofgrace.com"), \
                mock.patch.object(discovery, "queue_url") as queued:
            with mock.patch.object(SacredSitePage, "get_full_url",
                                   return_value="https://sitesofgrace.com/explore/marian-apparitions/lourdes/"):
                self.lourdes.save_revision().publish()
            queued.assert_called_once_with("https://sitesofgrace.com/explore/marian-apparitions/lourdes/",
                                           "https://sitesofgrace.com")

    def test_queue_failure_never_raises(self):
        with override_settings(INDEXNOW_KEY="abcd1234efgh5678"), \
                mock.patch.object(discovery, "queue_url", side_effect=RuntimeError("down")):
            self.lourdes.save_revision().publish()  # no exception

    def test_post_payload(self):
        payload = discovery.payload(["https://sitesofgrace.com/a/"], "https://sitesofgrace.com", "abcd1234efgh5678")
        self.assertEqual(payload, {"host": "sitesofgrace.com", "key": "abcd1234efgh5678",
                                   "keyLocation": "https://sitesofgrace.com/abcd1234efgh5678.txt",
                                   "urlList": ["https://sitesofgrace.com/a/"]})

    def test_submit_command_refuses_without_key(self):
        from django.core.management.base import CommandError
        with self.assertRaises(CommandError):
            call_command("indexnow_submit", "--all", "--dry-run", stdout=StringIO())


@override_settings(GA_MEASUREMENT_ID="G-TEST1234", ALLOWED_HOSTS=["sitesofgrace.com", "localhost"], DEBUG=False)
class AnalyticsTests(SeoTestBase):
    HOST = {"HTTP_HOST": "sitesofgrace.com"}

    def page_html(self, url="/explore/marian-apparitions/lourdes/", **extra):
        response = self.client.get(url, **{**self.HOST, **extra})
        return response.content.decode()

    def assertGa(self, html, present=True):
        (self.assertIn if present else self.assertNotIn)('id="sog-ga-config"', html)
        (self.assertIn if present else self.assertNotIn)("js/sog-analytics", html)

    def test_present_for_a_signed_out_visitor(self):
        html = self.page_html()
        self.assertGa(html)
        config = json.loads(re.search(r'id="sog-ga-config" type="application/json">(.*?)</script>', html).group(1))
        self.assertEqual(config, {"id": "G-TEST1234"})
        self.assertNotIn("googletagmanager", html)  # loaded by the static loader, not inline

    @override_settings(GA_MEASUREMENT_ID="")
    def test_absent_when_unset(self):
        self.assertGa(self.page_html(), present=False)

    def test_absent_on_other_hosts(self):
        self.assertGa(self.client.get("/explore/marian-apparitions/lourdes/").content.decode(), present=False)

    @override_settings(DEBUG=True)
    def test_absent_in_debug(self):
        request = RequestFactory().get("/", HTTP_HOST="sitesofgrace.com")
        request.user = mock.Mock(is_authenticated=False)
        self.assertFalse(analytics.ga_allowed(request))

    def test_absent_for_staff_and_superusers(self):
        User = get_user_model()
        for flags in ({"is_staff": True}, {"is_superuser": True}):
            with self.subTest(**flags):
                user = User.objects.create_user(username=f"u{len(flags)}{list(flags)[0]}", password="x", **flags)
                self.client.force_login(user)
                self.assertGa(self.page_html(), present=False)
                self.client.logout()

    def test_absent_with_sec_gpc(self):
        self.assertGa(self.page_html(HTTP_SEC_GPC="1"), present=False)

    def test_absent_on_excluded_paths(self):
        factory = RequestFactory()
        for path in ("/future-saints/", "/future-saints/saints/x/", "/accounts/login/", "/admin/",
                     "/pilgrims/u/someone/", "/passport/", "/plan/t/token123/", "/plan/trips/",
                     "/support/?thanks=1&session_id=cs_test"):
            with self.subTest(path=path):
                request = factory.get(path, HTTP_HOST="sitesofgrace.com")
                request.user = mock.Mock(is_authenticated=False)
                self.assertFalse(analytics.ga_allowed(request))
        self.assertGa(self.page_html("/accounts/login/"), present=False)

    def test_absent_in_wagtail_preview(self):
        request = RequestFactory().get("/", HTTP_HOST="sitesofgrace.com")
        request.user = mock.Mock(is_authenticated=False)
        request.is_preview = True
        self.assertFalse(analytics.ga_allowed(request))

    def test_future_saints_base_never_has_the_tag(self):
        from pathlib import Path
        from django.conf import settings
        base = Path(settings.BASE_DIR) / "sitesofgrace" / "templates" / "future_saints" / "base.html"
        if not base.exists():
            base = Path(settings.BASE_DIR).parent / "sitesofgrace" / "templates" / "future_saints" / "base.html"
        self.assertNotIn("ga_snippet", base.read_text(encoding="utf-8"))

    def test_loader_config_flags_and_consent_defaults(self):
        from django.contrib.staticfiles import finders
        js = open(finders.find("js/sog-analytics.js"), encoding="utf-8").read()
        self.assertIn("allow_google_signals: false", js)
        self.assertIn("allow_ad_personalization_signals: false", js)
        self.assertIn("navigator.globalPrivacyControl", js)
        self.assertRegex(js, r"analytics_storage: 'denied', region: STRICT_REGIONS")
        self.assertRegex(js, r"analytics_storage: 'granted'")
        self.assertEqual(js.count("ad_storage: 'denied'"), 2)
        for code in ("'DE'", "'FR'", "'GB'", "'CH'", "'NO'", "'IS'", "'LI'"):
            self.assertIn(code, js)
        self.assertNotIn("ad_storage: 'granted'", js)


class CommandTests(SeoTestBase):
    def setUp(self):
        super().setUp()
        self.admin = get_user_model().objects.create_superuser("admin", "a@example.com", "x")

    def setUp_paths(self):
        """Give the test tree production's /home/... url_paths (Wagtail's default
        Welcome page also sits at /home/, so move it aside)."""
        Page.objects.filter(url_path="/home/").exclude(pk=self.home.pk).update(url_path="/welcome-default/")
        Page.objects.filter(pk=self.home.pk).update(url_path="/home/")

    def test_seo_page_text_applies_only_matching_edits_as_revisions(self):
        self.setUp_paths()
        out = StringIO()
        call_command("seo_page_text", "--dry-run", stdout=out)
        self.assertIn("DRY RUN", out.getvalue())
        self.assertEqual(HomePage.objects.get(pk=self.home.pk).seo_title, "")
        out = StringIO()
        call_command("seo_page_text", stdout=out)
        home = HomePage.objects.get(pk=self.home.pk)
        self.assertEqual(home.seo_title, seo.HOME_TITLE, out.getvalue())
        self.assertLessEqual(len(home.search_description), 160)
        self.assertEqual(home.latest_revision.user, self.admin)
        self.assertTrue(home.live and not home.has_unpublished_changes)

    def test_seo_redirects(self):
        from wagtail.contrib.redirects.models import Redirect
        from wagtailmenus.models import FlatMenu, FlatMenuItem
        from store.models import StoreIndexPage
        store =self.home.add_child(instance=StoreIndexPage(title="Store", slug="store"))
        # the command looks pages up by their production url_path (/home/...)
        self.setUp_paths()
        for page in (self.empty_std, self.story, self.map, store):
            Page.objects.filter(pk=page.pk).update(url_path=f"/home/{page.slug}/")
        menu = FlatMenu.objects.create(title="Footer", handle="footer", site=Site.objects.get(is_default_site=True))
        item = FlatMenuItem.objects.create(menu=menu, link_page=self.empty_std, link_text="", sort_order=0)
        Redirect.objects.create(old_path="/store", redirect_page=self.empty_std)
        Redirect.objects.create(old_path="/contact", redirect_link="/home/contact-old/")

        call_command("seo_redirects", "--dry-run", stdout=StringIO())
        self.assertTrue(Page.objects.get(pk=self.empty_std.pk).live)
        self.assertFalse(Redirect.objects.filter(old_path="/map").exists())

        call_command("seo_redirects", stdout=StringIO())
        item.refresh_from_db()
        self.assertEqual((item.link_page_id, item.link_text), (self.story.pk, "About"))
        self.assertEqual(Redirect.objects.get(old_path="/map").redirect_page_id, self.map.pk)
        self.assertTrue(Redirect.objects.get(old_path="/about").is_permanent)
        self.assertEqual(Redirect.objects.get(old_path="/store").redirect_page_id, store.pk)
        self.assertFalse(Redirect.objects.filter(old_path="/contact").exists())
        self.assertFalse(Page.objects.get(pk=self.empty_std.pk).live)
        self.assertTrue(Page.objects.filter(pk=self.empty_std.pk).exists())

        response = self.client.get("/about/")
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response["Location"], "/our-story/")
        self.assertEqual(self.client.get("/map/")["Location"], "/interactive-map/")

    def test_seo_report_runs(self):
        out = StringIO()
        call_command("seo_report", "--sleep", "0", stdout=out)
        text = out.getvalue()
        self.assertIn("Duplicate titles", text)
        self.assertIn("Likely duplicate sacred-site pages", text)
        self.assertIn("without exactly one <h1>", text)


@override_settings(SOG_FUTURE_SAINTS="on", GA_MEASUREMENT_ID="G-TEST1234",
                   ALLOWED_HOSTS=["sitesofgrace.com", "localhost"])
class FutureSaintsSeoTests(SeoTestBase):
    def test_webpage_and_breadcrumbs_only_and_never_analytics(self):
        from future_saints.models import FutureSaintsHomePage
        fs = self.home.add_child(instance=FutureSaintsHomePage(title="Future Saints", slug="future-saints"))
        fs.save_revision().publish()
        response = self.client.get("/future-saints/", HTTP_HOST="sitesofgrace.com")
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        head = html.split("</head>", 1)[0]
        self.assertIn("<title>Future Saints | Sites of Grace</title>", head)
        doc = json.loads(LD_RE.findall(html)[0])
        self.assertEqual(sorted(n["@type"] for n in doc["@graph"]), ["BreadcrumbList", "WebPage"])
        self.assertNotIn("sog-ga-config", html)
        self.assertNotIn("sog-analytics", html)
        self.assertNotIn("Person", html.split('application/ld+json">', 1)[1].split("</script>", 1)[0])


class LegalDraftCommandTests(SeoTestBase):
    def test_saves_a_draft_with_the_new_date_and_never_publishes(self):
        import tempfile
        from pathlib import Path
        get_user_model().objects.create_superuser("admin", "a@example.com", "x")
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "privacy-policy.md").write_text(
                "# Privacy Policy\n\nHow we handle information.\n\n## Analytics\nWe use Google Analytics 4.\n",
                encoding="utf-8")
            out = StringIO()
            call_command("legal_draft_from_md", "--slug", "privacy-policy", "--md-dir", tmp,
                         "--effective", "2027-01-15", "--dry-run", stdout=out)
            self.assertIn("+We use Google Analytics 4.", out.getvalue())
            self.assertFalse(LegalPage.objects.get(pk=self.legal.pk).has_unpublished_changes)
            call_command("legal_draft_from_md", "--slug", "privacy-policy", "--md-dir", tmp,
                         "--effective", "2027-01-15", stdout=StringIO())
        page = LegalPage.objects.get(pk=self.legal.pk)
        self.assertTrue(page.live and page.has_unpublished_changes)
        self.assertEqual(page.effective_date, datetime.date(2026, 11, 5))  # live copy unchanged
        draft = page.get_latest_revision_as_object()
        self.assertEqual(draft.effective_date, datetime.date(2027, 1, 15))
        self.assertIn("Google Analytics", str(draft.body))
        self.assertNotIn("Google Analytics", str(page.body))


class TextHelperTests(TestCase):
    def test_clip(self):
        self.assertEqual(seo.clip("Short."), "Short.")
        text = "word " * 60
        clipped = seo.clip(text)
        self.assertLessEqual(len(clipped), 160)
        self.assertTrue(clipped.endswith("word\u2026"))
        sentence = ("A" * 120) + ". " + "B" * 80
        self.assertEqual(seo.clip(sentence), "A" * 120 + ".")

    def test_plain_strips_markup(self):
        self.assertEqual(seo.plain("<p>One &amp; <b>two</b></p><p>three</p>"), "One & two three")

    def test_first_paragraph(self):
        self.assertEqual(seo.first_paragraph("<h2>Head</h2><p></p><p>First <i>real</i> one.</p><p>Next</p>"),
                         "First real one.")

    def test_future_saints_titles(self):
        page = mock.Mock(seo_title="", title="Saint Carlo Acutis", _meta=mock.Mock(label="future_saints.SaintLearningPage",
                                                                                 app_label="future_saints"))
        self.assertEqual(seo.page_title(page), "Saint Carlo Acutis | Future Saints | Sites of Grace")
        page.title = "Future Saints"
        self.assertEqual(seo.page_title(page), "Future Saints | Sites of Grace")
