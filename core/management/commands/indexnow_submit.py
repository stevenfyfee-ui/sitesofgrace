"""Submit every sitemap URL to IndexNow once (Bing, which feeds ChatGPT search and Copilot).

    python manage.py indexnow_submit --all --dry-run
    python manage.py indexnow_submit --all

Needs INDEXNOW_KEY (served at /<key>.txt, which IndexNow fetches to verify).
Builds the URL list from the same sitemap /sitemap.xml serves (live, public,
indexable pages of the default Site) and posts it in batches of up to 10,000.
Day to day, publishing a page submits its URL by itself (core/discovery.py).
"""
from django.core.management.base import BaseCommand, CommandError
from django.test import RequestFactory
from wagtail.models import Site

from core import discovery, seo
from core.sitemaps import SeoSitemap

BATCH = 10000


def sitemap_urls():
    site = Site.objects.get(is_default_site=True)
    request = RequestFactory().get("/sitemap.xml", HTTP_HOST=site.hostname, secure=site.port == 443)
    sitemap = SeoSitemap(request)
    urls = []
    for number in sitemap.paginator.page_range:
        urls += [u["location"] for u in sitemap._urls(number, "https", site.hostname)]
    return urls, seo.site_root(request)


class Command(BaseCommand):
    help = "Push every sitemap URL to IndexNow (one-time)."

    def add_arguments(self, parser):
        parser.add_argument("--all", action="store_true", required=True, help="Submit every sitemap URL.")
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, dry_run=False, **options):
        key = discovery.indexnow_key()
        if not key:
            raise CommandError("INDEXNOW_KEY is not set (or not 8-128 letters, digits and dashes).")
        urls, root = sitemap_urls()
        if not root.startswith("https://"):
            raise CommandError(f"The default Site's root URL isn't https ({root}); refusing to submit.")
        self.stdout.write(f"{len(urls)} URLs from the sitemap for {root}; key file {root}/<key>.txt")
        for u in urls[:5]:
            self.stdout.write(f"  {u}")
        if len(urls) > 5:
            self.stdout.write(f"  ... and {len(urls) - 5} more")
        if dry_run:
            self.stdout.write(self.style.SUCCESS(f"DRY RUN: would POST {len(urls)} URLs to {discovery.INDEXNOW_ENDPOINT}"))
            return
        for start in range(0, len(urls), BATCH):
            batch = urls[start:start + BATCH]
            try:
                status = discovery.post(batch, root, key, timeout=30)
            except Exception as exc:
                raise CommandError(f"IndexNow POST failed: {exc}")
            self.stdout.write(f"POST {len(batch)} URLs -> HTTP {status}")
        self.stdout.write(self.style.SUCCESS("done (HTTP 200 or 202 means accepted)."))
