"""Step 4f report (read-only): duplicate titles and descriptions, title length,
<h1> count, and likely duplicate sacred-site pages.

    python manage.py seo_report [--no-render] [--sleep 0.2]

Renders each live, public, indexable page in-process (signed out, as the
default Site) and reads its <title>, meta description and <h1> count from the
HTML, so template overrides count. --no-render computes title/description
from core/seo.py instead and skips the <h1> check. Changes nothing.
"""
import html
import re
import time
from collections import defaultdict

from django.core.management.base import BaseCommand
from django.test import Client
from wagtail.models import Page, Site

from core import seo


def norm(text):
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


GENERIC_WORDS = re.compile(r"\b(the|basilica|church|shrine|cathedral|sanctuary|national|of|st|saint|our|lady)\b")


def name_key(site):
    return " ".join(GENERIC_WORDS.sub(" ", norm(site.title)).split())


class Command(BaseCommand):
    help = "Report duplicate titles/descriptions, long titles, <h1> problems and likely duplicate site pages."

    def add_arguments(self, parser):
        parser.add_argument("--no-render", action="store_true")
        parser.add_argument("--sleep", type=float, default=0.2, help="Pause between renders (seconds).")

    def handle(self, *args, no_render=False, sleep=0.2, **options):
        site = Site.objects.get(is_default_site=True)
        client = Client(HTTP_HOST=site.hostname)
        rows = []
        pages = site.root_page.get_descendants(inclusive=True).live().public().specific().order_by("path")
        for page in pages:
            url = page.get_url()
            if not url:
                continue
            if no_render:
                rows.append((url, seo.page_title(page), seo.page_description(page), None, "index"))
                continue
            response = client.get(url, secure=site.port == 443)
            if response.status_code != 200:
                rows.append((url, f"[HTTP {response.status_code}]", "", None, "?"))
                continue
            body = response.content.decode("utf-8", "replace")
            head = (re.search(r"<head>(.*?)</head>", body, re.S) or [None, ""])[1]
            title = re.search(r"<title>(.*?)</title>", head, re.S)
            desc = re.search(r'<meta name="description" content="(.*?)"', head, re.S)
            robots = re.search(r'<meta name="robots" content="(.*?)"', head, re.S)
            rows.append((url, html.unescape(title.group(1)).strip() if title else "",
                         html.unescape(desc.group(1)).strip() if desc else "",
                         len(re.findall(r"<h1[\s>]", body)), robots.group(1) if robots else ""))
            if sleep:
                time.sleep(sleep)

        indexable = [r for r in rows if "noindex" not in (r[4] or "")]
        out = self.stdout.write
        out(f"SEO report: {len(rows)} live pages, {len(indexable)} indexable"
            + (" (computed, not rendered)" if no_render else " (rendered)"))

        for label, col in (("Duplicate titles", 1), ("Duplicate meta descriptions", 2)):
            groups = defaultdict(list)
            for r in indexable:
                if r[col]:
                    groups[r[col]].append(r[0])
            dups = {k: v for k, v in groups.items() if len(v) > 1}
            out(f"\n## {label}: {len(dups)} group(s)")
            for text, urls in sorted(dups.items(), key=lambda kv: -len(kv[1])):
                out(f"- \"{text[:90]}\" x{len(urls)}")
                for u in urls:
                    out(f"    {u}")

        long_titles = [r for r in indexable if len(r[1]) > seo.TITLE_LIMIT]
        out(f"\n## Titles over {seo.TITLE_LIMIT} characters: {len(long_titles)} (set seo_title by hand)")
        for r in sorted(long_titles, key=lambda r: -len(r[1])):
            out(f"- ({len(r[1])}) {r[1]}  {r[0]}")

        empty = [r for r in indexable if not r[2]]
        out(f"\n## Empty meta descriptions: {len(empty)}")
        for r in empty:
            out(f"- {r[0]}")

        if not no_render:
            bad = [r for r in rows if r[3] is not None and r[3] != 1]
            out(f"\n## Pages without exactly one <h1>: {len(bad)}")
            for r in bad:
                out(f"- {r[3]} x <h1>  {r[0]}")

        self.duplicate_sites(out)

    def duplicate_sites(self, out):
        from catalog.models import SacredSitePage
        sites = list(SacredSitePage.objects.live().public().order_by("title"))
        checks = {
            "same summary": lambda s: norm(s.summary_short),
            "same coordinates (~100 m)": lambda s: (round(float(s.latitude), 3), round(float(s.longitude), 3))
            if s.latitude is not None and s.longitude is not None else None,
            "same name (ignoring punctuation and words like basilica/church/st)": name_key,
        }
        out("\n## Likely duplicate sacred-site pages")
        seen_pairs = set()
        for label, keyfn in checks.items():
            groups = defaultdict(list)
            for s in sites:
                key = keyfn(s)
                if key:
                    groups[key].append(s)
            dups = [g for g in groups.values() if len(g) > 1]
            out(f"\n### {label}: {len(dups)} group(s)")
            for group in dups:
                ids = tuple(sorted(s.pk for s in group))
                flag = "" if ids not in seen_pairs else "  (also above)"
                seen_pairs.add(ids)
                out("- " + "  |  ".join(f"{s.title} ({s.category}) {s.url_path.replace('/home', '', 1)}"
                                         for s in group) + flag)
