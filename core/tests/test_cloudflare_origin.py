"""Behind our own Cloudflare zone (core/origin.py, docs/ops/cloudflare-cutover.md).

Cloudflare reaches the app at the App Platform hostname, so requests can
arrive with Host = sitesofgrace-vs8f9.ondigitalocean.app. These tests send
exactly that and check every URL the app builds still says
https://sitesofgrace.com, Wagtail resolves the right Site, and the origin
lock refuses requests that didn't come through Cloudflare.

Absolute URLs come from two places, and both are covered here:
- the request's host (fixed by CanonicalHostMiddleware): allauth email
  links, the blog absolute_url tag (og:image, JSON-LD), robots.txt's
  fallback, the planner's share links, the ?next= checks, CSRF's Origin check;
- the Wagtail Site record (Host-independent, but only right if the Site
  says sitesofgrace.com:443): Stripe success/cancel URLs, og:url and
  canonical links, the sitemap, RSS.
There are no OAuth providers configured, so no OAuth redirect URIs.
"""
import os
import re
import subprocess
import sys
from unittest import mock
from urllib.parse import urlsplit

from allauth.account.models import EmailAddress
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.http import HttpResponse
from django.template import Context, Template
from django.test import Client, RequestFactory, SimpleTestCase, override_settings
from wagtail.models import Page, Site
from wagtail.test.utils import WagtailPageTestCase

from core.origin import CanonicalHostMiddleware, OriginLockMiddleware
from core.testing import use_only_default_site
from home.models import HomePage, SupportPage

STARTER = "sitesofgrace-vs8f9.ondigitalocean.app"
CANONICAL = "https://sitesofgrace.com"
# Production-like: the starter hostname is deliberately NOT in ALLOWED_HOSTS
# here, to prove the rewrite happens before Django validates the host.
BEHIND_CF = override_settings(
    CANONICAL_HOST="sitesofgrace.com", ORIGIN_HOSTS=(STARTER,),
    ALLOWED_HOSTS=["sitesofgrace.com", "www.sitesofgrace.com"],
    SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"), SECURE_SSL_REDIRECT=False,
)
VIA_CF = {"HTTP_HOST": STARTER, "HTTP_X_FORWARDED_PROTO": "https"}
SECRET = "s" * 40
LOCK_ON = override_settings(ORIGIN_LOCK="on", ORIGIN_LOCK_HEADER="X-Sog-Origin-Auth", ORIGIN_LOCK_SECRET=SECRET)


def seen(request):
    response = HttpResponse("ok")
    response.request_seen = request
    return response


class CanonicalHostMiddlewareTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.mw = CanonicalHostMiddleware(seen)

    @BEHIND_CF
    def test_starter_host_becomes_the_canonical_host(self):
        request = self.factory.get("/x/", **VIA_CF)
        req = self.mw(request).request_seen
        self.assertEqual(req.get_host(), "sitesofgrace.com")
        self.assertEqual(req.build_absolute_uri("/accounts/confirm/"), CANONICAL + "/accounts/confirm/")
        self.assertEqual(req.META["SOG_ORIGINAL_HOST"], STARTER)

    @BEHIND_CF
    def test_matching_ignores_port_and_case(self):
        req = self.mw(self.factory.get("/", HTTP_HOST=STARTER.upper() + ":443")).request_seen
        self.assertEqual(req.get_host(), "sitesofgrace.com")

    @BEHIND_CF
    def test_other_hosts_are_left_for_allowed_hosts(self):
        req = self.mw(self.factory.get("/", HTTP_HOST="www.sitesofgrace.com")).request_seen
        self.assertEqual(req.get_host(), "www.sitesofgrace.com")
        self.assertNotIn("SOG_ORIGINAL_HOST", req.META)

    def test_off_by_default(self):
        self.assertEqual(settings.CANONICAL_HOST, "")
        with override_settings(ALLOWED_HOSTS=[STARTER]):
            req = self.mw(self.factory.get("/", HTTP_HOST=STARTER)).request_seen
            self.assertEqual(req.get_host(), STARTER)

    def test_a_client_header_cannot_pose_as_the_original_host(self):
        req = self.mw(self.factory.get("/", HTTP_SOG_ORIGINAL_HOST="evil.example")).request_seen
        self.assertNotIn("SOG_ORIGINAL_HOST", req.META)


class OriginLockTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.mw = OriginLockMiddleware(seen)

    def test_off_by_default(self):
        self.assertEqual(settings.ORIGIN_LOCK, "off")
        self.assertEqual(self.mw(self.factory.get("/")).status_code, 200)

    @LOCK_ON
    def test_requests_without_the_secret_are_refused(self):
        for headers in ({}, {"HTTP_X_SOG_ORIGIN_AUTH": "wrong"}, {"HTTP_X_SOG_ORIGIN_AUTH": SECRET[:-1]}):
            with self.subTest(headers=list(headers)):
                response = self.mw(self.factory.get("/plan/?t=assisi.3", **headers))
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response["Cache-Control"], "no-store")

    @LOCK_ON
    def test_the_secret_lets_the_request_through_and_is_then_removed(self):
        response = self.mw(self.factory.get("/", HTTP_X_SOG_ORIGIN_AUTH=SECRET))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("HTTP_X_SOG_ORIGIN_AUTH", response.request_seen.META)

    @override_settings(ORIGIN_LOCK="on", ORIGIN_LOCK_SECRET=f"{SECRET}, {'n' * 40}")
    def test_two_secrets_during_rotation(self):
        for value in (SECRET, "n" * 40):
            self.assertEqual(self.mw(self.factory.get("/", HTTP_X_SOG_ORIGIN_AUTH=value)).status_code, 200)
        self.assertEqual(self.mw(self.factory.get("/", HTTP_X_SOG_ORIGIN_AUTH=f"{SECRET}, {'n' * 40}")).status_code,
                         403)

    @LOCK_ON
    def test_health_is_exempt(self):
        self.assertEqual(self.mw(self.factory.get(settings.HEALTH_CHECK_PATH)).status_code, 200)

    @override_settings(ORIGIN_LOCK="on", ORIGIN_LOCK_SECRET="")
    def test_no_secret_configured_refuses_everything(self):
        # production.py refuses to start in this state; this is the backstop.
        self.assertEqual(self.mw(self.factory.get("/", HTTP_X_SOG_ORIGIN_AUTH="")).status_code, 403)

    def test_production_refuses_to_start_with_the_lock_on_and_no_secret(self):
        env = {**os.environ, "DJANGO_SETTINGS_MODULE": "sitesofgrace.settings.production",
               "SECRET_KEY": "x" * 50, "ORIGIN_LOCK": "on", "ORIGIN_LOCK_SECRET": "too-short"}
        code = "import django; django.setup()"
        result = subprocess.run([sys.executable, "-c", code], env=env, cwd=settings.BASE_DIR,
                                capture_output=True, text=True, timeout=120)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ORIGIN_LOCK_SECRET is missing or shorter than 32 characters", result.stderr)


class SiteAndUrlTestCase(WagtailPageTestCase):
    """A Wagtail Site like production's: sitesofgrace.com on port 443."""

    site_is_default = True

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        root = Page.get_first_root_node()
        self.home = root.add_child(instance=HomePage(title="Home", slug="cf-home"))
        if self.site_is_default:
            self.site = use_only_default_site(self, hostname="sitesofgrace.com", port=443, root_page=self.home)
        else:
            # Another Site is the default; ours must be found by its hostname.
            Site.clear_site_root_paths_cache()
            self.addCleanup(Site.clear_site_root_paths_cache)
            Site.objects.update(is_default_site=False)
            Site.objects.create(hostname="default.example", port=80, root_page=root, is_default_site=True)
            self.site = Site.objects.create(hostname="sitesofgrace.com", port=443, root_page=self.home)


@BEHIND_CF
class SiteResolutionTests(SiteAndUrlTestCase):
    def test_the_starter_host_resolves_the_sitesofgrace_site(self):
        request = Client().get("/robots.txt", **VIA_CF).wsgi_request
        self.assertEqual(Site.find_for_request(request), self.site)


@BEHIND_CF
class SiteResolutionNotDefaultTests(SiteAndUrlTestCase):
    site_is_default = False

    def test_matched_by_canonical_host_even_when_not_the_default_site(self):
        request = Client().get("/robots.txt", **VIA_CF).wsgi_request
        self.assertEqual(Site.find_for_request(request), self.site)
        self.assertEqual(Client().get("/", **VIA_CF).status_code, 200)

    def test_without_the_rewrite_the_default_site_would_answer(self):
        with override_settings(CANONICAL_HOST="", ALLOWED_HOSTS=[STARTER, "sitesofgrace.com"]):
            request = Client().get("/robots.txt", **VIA_CF).wsgi_request
            self.assertNotEqual(Site.find_for_request(request), self.site)


@BEHIND_CF
class AbsoluteUrlTests(SiteAndUrlTestCase):
    def test_robots_sitemap_line(self):
        self.assertContains(Client().get("/robots.txt", **VIA_CF), f"Sitemap: {CANONICAL}/sitemap.xml")

    def test_sitemap_locations(self):
        body = Client().get("/sitemap.xml", **VIA_CF).content.decode()
        locs = re.findall(r"<loc>([^<]+)</loc>", body)
        self.assertTrue(locs)
        for loc in locs:
            self.assertTrue(loc.startswith(CANONICAL + "/"), loc)

    def test_og_image_absolute_url_tag(self):
        request = Client().get("/robots.txt", **VIA_CF).wsgi_request
        html = Template("{% load blog_tags %}{% absolute_url '/media/images/x.jpg' %}").render(
            Context({"request": request}))
        self.assertEqual(html, CANONICAL + "/media/images/x.jpg")

    def test_page_full_url_for_canonical_and_og_url(self):
        request = Client().get("/", **VIA_CF).wsgi_request
        self.assertEqual(self.home.get_full_url(request), CANONICAL + "/")

    def test_allauth_password_reset_link(self):
        user = get_user_model().objects.create_user("johndoe", "john@example.com", "pw")
        EmailAddress.objects.create(user=user, email="john@example.com", verified=True, primary=True)
        response = Client().post("/accounts/password/reset/", {"email": "john@example.com"}, **VIA_CF)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(len(mail.outbox), 1)
        links = re.findall(r"https?://[^\s\"'<>]+", mail.outbox[0].body)
        self.assertTrue(any("/accounts/password/reset/key/" in link for link in links), links)
        for link in links:
            self.assertTrue(link.startswith(CANONICAL + "/"), link)

    @override_settings(STRIPE_SECRET_KEY="sk_test_fictitious", STRIPE_SUPPORT_PRODUCT_ID="prod_fictitious",
                       SUPPORT_ENABLED=True)
    def test_stripe_checkout_success_and_cancel_urls(self):
        page = self.home.add_child(instance=SupportPage(title="Support Sites of Grace"))
        with mock.patch("stripe.checkout.Session.create",
                        return_value=mock.Mock(url="https://checkout.stripe.example/x")) as create:
            Client().post(page.url, {"frequency": "once", "amount": "25"}, **VIA_CF)
        kwargs = create.call_args.kwargs
        for key in ("success_url", "cancel_url"):
            url = urlsplit(kwargs[key])
            self.assertEqual((url.scheme, url.netloc), ("https", "sitesofgrace.com"), kwargs[key])
            self.assertEqual(url.path, urlsplit(page.get_full_url()).path)

    def test_next_url_check_accepts_the_canonical_host(self):
        # get_host() is the canonical host, so a full https://sitesofgrace.com
        # URL counts as same-site; another host still doesn't.
        client = Client()
        ok = client.post("/newsletter/signup/", {"email": "", "next": CANONICAL + "/about/"}, **VIA_CF)
        self.assertTrue(ok["Location"].startswith(CANONICAL + "/about/"), ok["Location"])
        bad = client.post("/newsletter/signup/", {"email": "", "next": "https://evil.example/"}, **VIA_CF)
        self.assertTrue(bad["Location"].startswith("/?"), bad["Location"])

    def test_csrf_accepts_the_real_origin_without_listing_the_starter_host(self):
        client = Client(enforce_csrf_checks=True)
        client.get("/", **VIA_CF)
        token = client.cookies[settings.CSRF_COOKIE_NAME].value
        with override_settings(CSRF_TRUSTED_ORIGINS=[]):
            response = client.post("/newsletter/signup/", {"email": "", "next": "/", "csrfmiddlewaretoken": token},
                                   HTTP_ORIGIN=CANONICAL, HTTP_REFERER=CANONICAL + "/", **VIA_CF)
        self.assertEqual(response.status_code, 302)


class AccessLogFieldsTests(SimpleTestCase):
    def test_cutover_fields_are_logged(self):
        conf = (settings.BASE_DIR / "gunicorn.conf.py").read_text(encoding="utf-8")
        for field in ("client=%({do-connecting-ip}i)s", "cf=%({cf-connecting-ip}i)s",
                      'xff="%({x-forwarded-for}i)s"', "host=%({host}i)s"):
            self.assertIn(field, conf)
        self.assertNotIn("x-sog-origin-auth", conf.lower())
