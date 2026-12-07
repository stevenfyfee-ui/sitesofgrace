"""AI and search-engine discovery: /llms.txt and IndexNow.

/llms.txt (https://llmstxt.org): a plain-language Markdown guide to the site
for AI assistants, built from live pages on each (cached) request, never
hand-written. /llms-full.txt is deliberately not served: the full text of the
site's pages is well over the ~500 KB budget (docs/seo/README.md).

IndexNow (https://www.indexnow.org): tells Bing (which feeds ChatGPT search
and Copilot), Yandex and others that a URL changed. Off unless INDEXNOW_KEY
is set. The key file is served at /<key>.txt. Publishing or unpublishing a
page queues its URL; a background thread posts the batch with a 3-second
timeout, and a failure only logs a warning, never blocking a publish.
"""
import json
import logging
import queue
import re
import threading
import urllib.request

from django.conf import settings
from django.core.cache import cache
from django.http import Http404, HttpResponse
from django.views.decorators.http import require_GET

from core import seo

logger = logging.getLogger(__name__)

LLMS_CACHE_KEY = "seo:llms.txt"
LLMS_CACHE_SECONDS = 60 * 60

INTRO = (
    "> Sites of Grace is an independent Catholic pilgrimage and sacred-sites reference. It maps "
    "Marian apparitions, Eucharistic miracles, saints' tombs, shrines and basilicas, and Holy Land "
    "sites around the world, with each place's history, its Church status in plain words, and "
    "practical visitor information, plus pilgrimage routes, saint biographies and a trip planner."
)
NOTES = (
    "Sites of Grace is independently operated and is not an official publication of the Holy See, "
    "a diocese or any shrine (see the Catholic Content Notice below). Please cite the individual "
    "page you draw on."
)

SITE_SECTIONS = [
    ("Marian apparitions", "Marian Apparition"),
    ("Eucharistic miracles", "Eucharistic Miracle"),
    ("Saints & tombs", "Saints & Tombs"),
    ("Holy Land", "Holy Land"),
    ("Shrines & basilicas", "Shrine & Basilica"),
]
POLICY_SLUGS = ("catholic-content-notice", "editorial-approach", "our-story", "contact")


def _summary(page):
    for field in ("summary_short", "excerpt", "lede"):
        text = seo.plain(getattr(page, field, ""))
        if text:
            return seo.clip(text, 200)
    return seo.page_description(page)


def _line(page, request, root):
    summary = _summary(page)
    url = seo.absolute(page.get_url(request=request), root)
    return f"- [{seo.plain(page.title)}]({url})" + (f": {summary}" if summary else "")


def build_llms_txt(request):
    from wagtail.models import Page

    from blog.models import blog_posts
    from catalog.models import PilgrimageTrailPage, SacredSitePage
    from destinations.models import DestinationHubPage
    from learning.models import LearnPage

    root = seo.site_root(request)
    out = ["# Sites of Grace", "", INTRO, "", NOTES, ""]

    def section(heading, pages, intro=None):
        pages = list(pages)
        if not pages:
            return
        out.append(f"## {heading}")
        out.append("")
        if intro:
            out.extend([intro, ""])
        out.extend(_line(p, request, root) for p in pages)
        out.append("")

    sites = SacredSitePage.objects.live().public().order_by("title")
    for heading, category in SITE_SECTIONS:
        section(heading, sites.filter(category=category))
    section("Pilgrimage routes", PilgrimageTrailPage.objects.live().public().order_by("title"))
    learn = list(LearnPage.objects.live().public().order_by("path"))
    saints_index = Page.objects.live().public().filter(url_path__endswith="/learn/saints/").first()
    if saints_index:
        learn.append(saints_index.specific)
    section("Learn", learn)
    section("Blog", blog_posts())
    section("Destinations", DestinationHubPage.objects.live().public().order_by("title"))

    plan = Page.objects.live().public().filter(url_path__endswith="/plan/").first()
    if plan:
        section("Plan a pilgrimage", [plan.specific])

    fs_home = Page.objects.live().public().filter(url_path__endswith="/future-saints/").first()
    if fs_home:
        fs_pages = [fs_home.specific] + [p.specific for p in fs_home.get_children().live().public()
                                         .type(_fs_index_model()).order_by("path")]
        section("Future Saints (for children)", fs_pages,
                intro="A separate, child-friendly section that introduces saints and holy places to young readers.")

    policies = []
    for slug in POLICY_SLUGS:
        page = Page.objects.live().public().filter(slug=slug, depth=3).first()
        if page:
            policies.append(page.specific)
    section("Policies and contact", policies)
    return "\n".join(out).rstrip() + "\n"


def _fs_index_model():
    from future_saints.models import FutureSaintsIndexPage
    return FutureSaintsIndexPage


@require_GET
def llms_txt(request):
    body = cache.get(LLMS_CACHE_KEY)
    if body is None:
        body = build_llms_txt(request)
        cache.set(LLMS_CACHE_KEY, body, LLMS_CACHE_SECONDS)
    response = HttpResponse(body, content_type="text/markdown; charset=utf-8")
    response["Cache-Control"] = f"public, max-age={LLMS_CACHE_SECONDS}"
    return response


# --- IndexNow -----------------------------------------------------------------

INDEXNOW_ENDPOINT = "https://api.indexnow.org/indexnow"
INDEXNOW_TIMEOUT = 3
KEY_RE = re.compile(r"^[A-Za-z0-9-]{8,128}$")
_queue = queue.Queue()
_worker = None
_worker_lock = threading.Lock()


def indexnow_key():
    key = (getattr(settings, "INDEXNOW_KEY", "") or "").strip()
    return key if KEY_RE.match(key) else ""


@require_GET
def indexnow_key_file(request, key):
    expected = indexnow_key()
    if not expected or key != expected:
        raise Http404
    return HttpResponse(expected, content_type="text/plain; charset=utf-8")


def payload(urls, root, key):
    host = root.split("://", 1)[-1].split("/", 1)[0]
    return {"host": host, "key": key, "keyLocation": f"{root}/{key}.txt", "urlList": list(urls)}


def post(urls, root, key, timeout=INDEXNOW_TIMEOUT):
    """POST one batch. Returns the HTTP status; raises on network errors."""
    body = json.dumps(payload(urls, root, key)).encode()
    req = urllib.request.Request(INDEXNOW_ENDPOINT, data=body, method="POST",
                                 headers={"Content-Type": "application/json; charset=utf-8"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status


def _run_worker():
    while True:
        root, key, url = _queue.get()
        batch = {url}
        try:  # gather whatever else arrives in the next 2 seconds (bulk publishes)
            while len(batch) < 1000:
                more_root, more_key, more_url = _queue.get(timeout=2)
                if (more_root, more_key) == (root, key):
                    batch.add(more_url)
                else:
                    _queue.put((more_root, more_key, more_url))
                    break
        except queue.Empty:
            pass
        try:
            status = post(sorted(batch), root, key)
            logger.info("IndexNow: submitted %d URL(s), HTTP %s", len(batch), status)
        except Exception as exc:
            logger.warning("IndexNow: submit of %d URL(s) failed: %s", len(batch), exc)


def queue_url(url, root):
    """Queue a URL for IndexNow. No-op without a key or outside production URLs."""
    global _worker
    key = indexnow_key()
    if not key or not url.startswith("https://"):
        return False
    _queue.put((root, key, url))
    with _worker_lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_run_worker, name="indexnow", daemon=True)
            _worker.start()
    return True


def _on_page_change(sender, instance, **kwargs):
    try:
        if not indexnow_key():
            return
        root = seo.site_root(None)
        url = instance.get_full_url()
        if url and url.startswith(root + "/"):
            queue_url(url, root)
    except Exception as exc:  # never block publishing
        logger.warning("IndexNow: could not queue %s: %s", getattr(instance, "pk", None), exc)


def connect():
    from wagtail.signals import page_published, page_unpublished

    page_published.connect(_on_page_change, dispatch_uid="core.discovery.indexnow.published")
    page_unpublished.connect(_on_page_change, dispatch_uid="core.discovery.indexnow.unpublished")
