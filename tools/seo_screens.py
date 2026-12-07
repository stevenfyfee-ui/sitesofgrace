"""Full-page screenshots of the SEO step-0 pages at 1440 and 390.

    python tools/seo_screens.py <base_url> <out_dir> <set>     set = local | prod

Run in the sog-shots image (Playwright). Baselines go to docs/seo/baseline/<set>/,
later shots to docs/seo/after/<set>/ (both gitignored); compare them with
tools/seo_pixel_diff.py.

Signed out, animations off, waits for network idle plus 1.5 s so map tiles
settle. Writes <slug>-<width>.png into out_dir.
"""
import os
import re
import sys

from playwright.sync_api import sync_playwright

PAGES = {
    "local": {
        "home": "/", "lourdes": "/explore/marian-apparitions/lourdes/",
        "saints-tombs": "/explore/saints-and-tombs/basilica-of-st-francis-of-assisi/",
        "saint": "/learn/saints/st-agatha/", "hub": "/destinations/assisi-umbria/",
        "map": "/interactive-map/", "plan": "/plan/", "fs-home": "/future-saints/",
        "fs-profile": "/future-saints/saints/st-francis-of-assisi-sample/",
        "learn": "/learn/what-is-a-pilgrimage-and-why-go/",
    },
    "prod": {
        "home": "/", "lourdes": "/explore/marian-apparitions/lourdes/",
        "saints-tombs": "/explore/saints-and-tombs/basilica-of-st-francis-of-assisi/",
        "saint": "/learn/saints/st-agatha/",
        "blog-post": "/blog/st-carlo-acutis-his-life-his-tomb-and-why-pilgrims-are-traveling-to-assisi/",
        "hub": "/destinations/assisi-umbria/", "map": "/interactive-map/", "plan": "/plan/",
        "fs-home": "/future-saints/", "fs-profile": "/future-saints/saints/carlo-acutis/",
    },
}


def main():
    base, out, which = sys.argv[1].rstrip("/"), sys.argv[2], sys.argv[3]
    os.makedirs(out, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for width in (1440, 390):
            ctx = browser.new_context(viewport={"width": width, "height": 900}, reduced_motion="reduce",
                                      device_scale_factor=1, is_mobile=width < 500, has_touch=width < 500)
            page = ctx.new_page()
            for slug, path in PAGES[which].items():
                resp = page.goto(base + path, wait_until="networkidle", timeout=90000)
                page.add_style_tag(content="*,*::before,*::after{animation:none!important;transition:none!important;caret-color:transparent!important}")
                page.wait_for_timeout(1500)
                fn = os.path.join(out, f"{slug}-{width}.png")
                page.screenshot(path=fn, full_page=True)
                print(width, slug, resp.status if resp else None, fn)
            ctx.close()
        browser.close()


if __name__ == "__main__":
    main()
