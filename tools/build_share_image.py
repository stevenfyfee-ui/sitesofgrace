"""Build the default link-preview image (1200x630 PNG) for SEO & sharing settings.

    python tools/build_share_image.py core/seo_assets/default-share-image.png

Renders a small HTML card with Playwright (the local sog-shots image has it):
Marian Navy ground, a Sacred Gold rule, "Sites of Grace" in Cinzel and the
tagline in Cormorant Garamond. The fonts load from Google Fonts, exactly as
base.html loads them, so nothing is vendored. The PNG only ever appears in
link previews (og:image); it is uploaded by `manage.py seo_share_image`.
"""
import sys

from playwright.sync_api import sync_playwright

TAGLINE = "Discover the sacred places where heaven has touched earth."

HTML = """<!DOCTYPE html><html><head><meta charset="utf-8">
<link href="https://fonts.googleapis.com/css2?family=Cinzel:wght@500;600&family=Cormorant+Garamond:ital,wght@1,500&display=block" rel="stylesheet">
<style>
  html,body{margin:0;width:1200px;height:630px;}
  body{background:#032553;display:flex;align-items:center;justify-content:center;
       font-synthesis:none;-webkit-font-smoothing:antialiased;}
  .card{position:absolute;inset:28px;border:1.5px solid rgba(199,154,66,.55);}
  .inner{text-align:center;color:#FDF9F2;}
  .cross{width:22px;height:34px;margin:0 auto 30px;position:relative;}
  .cross::before,.cross::after{content:"";position:absolute;background:#C79A42;}
  .cross::before{left:9px;top:0;width:4px;height:34px;}
  .cross::after{left:0;top:9px;width:22px;height:4px;}
  h1{font-family:'Cinzel',serif;font-weight:600;font-size:92px;letter-spacing:.06em;margin:0;line-height:1;}
  .rule{width:300px;height:3px;background:#C79A42;margin:38px auto 34px;}
  p{font-family:'Cormorant Garamond',serif;font-style:italic;font-weight:500;font-size:40px;margin:0;
    color:#F9F1E8;}
  .url{font-family:'Cinzel',serif;font-size:20px;letter-spacing:.32em;color:#C79A42;margin-top:42px;}
</style></head><body><div class="card"></div><div class="inner">
<div class="cross" aria-hidden="true"></div>
<h1>Sites of Grace</h1><div class="rule"></div><p>%s</p>
<div class="url">SITESOFGRACE.COM</div></div></body></html>""" % TAGLINE


def main():
    out = sys.argv[1]
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1200, "height": 630}, device_scale_factor=1)
        page.set_content(HTML, wait_until="networkidle")
        page.evaluate("document.fonts.ready")
        loaded = page.evaluate("""() => ['600 92px Cinzel', 'italic 500 40px "Cormorant Garamond"']
                                   .map(f => document.fonts.check(f))""")
        if not all(loaded):
            sys.exit(f"fonts did not load: {loaded}")
        page.screenshot(path=out, clip={"x": 0, "y": 0, "width": 1200, "height": 630})
        browser.close()
    print("wrote", out)


if __name__ == "__main__":
    main()
