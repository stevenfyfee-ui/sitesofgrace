"""Search and link-preview metadata for every page: one place, no markup.

base.html and future_saints/base.html call {% seo_head %} (core/templatetags/
seo_tags.py), which asks this module for the page's title, meta description,
canonical URL, robots directive, Open Graph image and JSON-LD graph, and
renders includes/_seo_head.html. Nothing here produces visible output.
docs/seo/README.md explains the rules for editors.

Rules (from the SEO brief, 2026-12):
  * Title: "<seo_title or title> | Sites of Grace", dropping the suffix when
    the whole would pass 60 characters (the page name is never cut).
    Future Saints: "<title> | Future Saints | Sites of Grace", same trimming.
    Homepage: its seo_title as is, else HOME_TITLE.
  * Description: the first non-empty of search_description, summary_short,
    significance, excerpt, intro (and lede/teaser/hero_intro/subtitle),
    the first paragraph of the body; plain text, at most 160 characters,
    cut at a word boundary. Never empty: the site summary is the last resort.
  * Canonical: the Wagtail Site's root URL + the request path, query dropped
    (?page=N kept for real pagination). Omitted on noindex pages.
  * og:image: the page's own Wagtail image as a 1200x630 rendition, else the
    section's share image, else the default (SEO & sharing settings). Never a
    hotlinked URL.
  * JSON-LD: only properties we actually store; nothing invented.
"""
import html
import logging
import re

from django.conf import settings
from django.utils.html import strip_tags

logger = logging.getLogger(__name__)

SITE_NAME = "Sites of Grace"
SUFFIX = " | Sites of Grace"
FS_SUFFIX = " | Future Saints"
HOME_TITLE = "Sites of Grace | Catholic Pilgrimage Map, Shrines & Sacred Sites"
HOME_DESCRIPTION = (
    "Catholic pilgrimage sites on one map: Marian apparitions, Eucharistic miracles, "
    "saints' tombs, shrines and the Holy Land, with Church status and visitor guides."
)
TITLE_LIMIT = 60
DESCRIPTION_LIMIT = 160
SUPPORT_EMAIL = "support@sitesofgrace.com"
OG_FILTER = "fill-1200x630|format-jpeg|jpegquality-85"
INDEXABLE = "index, follow, max-image-preview:large"
NOINDEX_FOLLOW = "noindex, follow"
NOINDEX_NOFOLLOW = "noindex, nofollow"

# Text fields tried in order for a description, after search_description.
DESCRIPTION_FIELDS = ("summary_short", "significance", "excerpt", "intro", "lede", "teaser",
                      "hero_intro", "subtitle", "subheading", "hub_intro")
BODY_FIELDS = ("body", "story", "the_story", "why_body")

# Paths that are never meant for search. /pilgrims/ and /accounts/ also get
# X-Robots-Tag from core.middleware.NoindexMiddleware; the meta matches it.
NOINDEX_PREFIXES = (
    ("/pilgrims/", NOINDEX_NOFOLLOW),
    ("/accounts/", NOINDEX_NOFOLLOW),
    ("/passport/", NOINDEX_NOFOLLOW),
    ("/journey/", NOINDEX_NOFOLLOW),
    ("/search/", NOINDEX_FOLLOW),
    ("/future-saints/search/", NOINDEX_FOLLOW),
)

# Directory pages (StandardPage) and sacred-site categories -> share image field.
CATEGORY_SHARE_FIELD = {
    "Marian Apparition": "share_image_marian",
    "Eucharistic Miracle": "share_image_eucharistic",
    "Saints & Tombs": "share_image_saints_tombs",
    "Holy Land": "share_image_holy_land",
    "Shrine & Basilica": "share_image_shrines",
}
DIRECTORY_SLUG_SHARE_FIELD = {
    "marian-apparitions": "share_image_marian",
    "eucharistic-miracles": "share_image_eucharistic",
    "saints-and-tombs": "share_image_saints_tombs",
    "holy-lands": "share_image_holy_land",
    "shrines-and-basilicas": "share_image_shrines",
    "pilgrimage-routes": "share_image_routes",
    "saints": "share_image_saints",
}

# The page's own image, by field, in order of preference.
OWN_IMAGE_FIELDS = ("featured_image", "feature_image", "portrait", "hero_image", "card_image",
                    "hero_illustration")


# --- text -------------------------------------------------------------------

def plain(value):
    """Any field value (str, RichText, StreamValue) as collapsed plain text."""
    if value is None:
        return ""
    source = getattr(value, "source", None)
    text = source if isinstance(source, str) else str(value)
    text = re.sub(r"<(br|/p|/li|/h[1-6])\s*/?>", " ", text, flags=re.I)
    return re.sub(r"\s+", " ", html.unescape(strip_tags(text))).strip()


def first_paragraph(value):
    """The first non-empty <p> of a rich text or StreamField value, as plain text."""
    if value is None:
        return ""
    chunks = []
    if hasattr(value, "raw_data") or (hasattr(value, "__iter__") and not isinstance(value, str)
                                      and not hasattr(value, "source")):
        for block in value:
            inner = getattr(block, "value", block)
            chunks.append(getattr(inner, "source", None) or (inner if isinstance(inner, str) else ""))
    else:
        chunks.append(getattr(value, "source", None) or str(value))
    for chunk in chunks:
        for para in re.findall(r"<p[^>]*>(.*?)</p>", chunk or "", flags=re.S | re.I):
            text = plain(para)
            if text:
                return text
        text = plain(chunk)
        if text and "<p" not in (chunk or ""):
            return text
    return ""


def clip(text, limit=DESCRIPTION_LIMIT):
    """At most `limit` characters, cut at a sentence end if one falls late
    enough, else at a word boundary with an ellipsis. Never mid-word."""
    text = re.sub(r"\s+", " ", text or "").strip()
    if len(text) <= limit:
        return text
    window = text[:limit]
    sentence = max(window.rfind(". "), window.rfind("? "), window.rfind("! "))
    if sentence >= limit * 0.6:
        return window[:sentence + 1]
    cut = text[:limit - 1]
    if text[limit - 1] != " " and " " in cut:
        cut = cut[:cut.rfind(" ")]
    return cut.rstrip(" ,;:-–—(") + "…"


def page_description(page, override=""):
    if override:
        return clip(plain(override))
    if page is not None:
        for field in ("search_description",) + DESCRIPTION_FIELDS:
            text = plain(getattr(page, field, ""))
            if text:
                return clip(text)
        for field in BODY_FIELDS:
            text = first_paragraph(getattr(page, field, None))
            if text:
                return clip(text)
        if is_home(page):
            return HOME_DESCRIPTION
    return ""


# --- page kinds -------------------------------------------------------------

def label(page):
    return page._meta.label if page is not None else ""


def is_home(page):
    return label(page) == "home.HomePage"


def is_future_saints(page, request=None):
    if page is not None and page._meta.app_label == "future_saints":
        return True
    return bool(request and request.path.startswith("/future-saints/"))


# --- title ------------------------------------------------------------------

def page_title(page, override="", request=None):
    name = plain(override)
    if page is not None and is_home(page) and not name:
        return plain(page.seo_title) or HOME_TITLE
    if not name and page is not None:
        name = plain(page.seo_title) or plain(page.title)
    if is_future_saints(page, request):
        if not name or name == "Future Saints":
            return "Future Saints" + SUFFIX
        variants = (name + FS_SUFFIX + SUFFIX, name + FS_SUFFIX, name)
    else:
        if not name:
            return SITE_NAME
        variants = (name + SUFFIX, name)
    for variant in variants:
        if len(variant) <= TITLE_LIMIT:
            return variant
    return name


# --- robots / canonical -----------------------------------------------------

def robots(request, page=None, override=""):
    override = plain(override)
    if override:
        return override
    if request is None:
        return INDEXABLE
    if getattr(request, "sog_robots_noindex", False) or getattr(request, "is_preview", False):
        return NOINDEX_NOFOLLOW
    for prefix, directive in NOINDEX_PREFIXES:
        if request.path.startswith(prefix):
            return directive
    if getattr(settings, "SITE_NOINDEX", False):
        return NOINDEX_NOFOLLOW
    return INDEXABLE


def site_root(request):
    from wagtail.models import Site
    site = Site.find_for_request(request) if request is not None else None
    if site is None:
        site = Site.objects.filter(is_default_site=True).first()
    return site.root_url.rstrip("/") if site else ""


def canonical_url(request, root):
    if request is None:
        return root + "/"
    url = root + request.path
    page_no = request.GET.get("page", "")
    if page_no.isdigit() and int(page_no) > 1:
        url += f"?page={int(page_no)}"
    return url


def absolute(url, root):
    if not url:
        return ""
    if url.startswith("//"):
        return "https:" + url
    return root + url if url.startswith("/") else url


# --- images -----------------------------------------------------------------

def own_image(page):
    for field in OWN_IMAGE_FIELDS:
        image = getattr(page, field, None) if page is not None else None
        if image is not None and hasattr(image, "get_rendition"):
            return image
    return None


def share_field(page, request=None):
    if page is None:
        return None
    if is_future_saints(page, request):
        return "share_image_future_saints"
    kind = label(page)
    if kind == "catalog.SacredSitePage":
        return CATEGORY_SHARE_FIELD.get(page.category)
    if kind == "catalog.PilgrimageTrailPage":
        return "share_image_routes"
    if kind == "catalog.SaintPage":
        return "share_image_saints"
    if page._meta.app_label == "blog":
        return "share_image_blog"
    if kind == "home.StandardPage":
        return DIRECTORY_SLUG_SHARE_FIELD.get(page.slug)
    return None


def rendition(image, root):
    """(url, width, height, alt) of the 1200x630 og rendition, or None."""
    try:
        r = image.get_rendition(OG_FILTER)
    except Exception as exc:  # a missing source file must never break a page
        logger.warning("seo: no og rendition for image %s: %s", getattr(image, "pk", None), exc)
        return None
    alt = getattr(image, "default_alt_text", "") or image.title
    return absolute(r.url, root), r.width, r.height, plain(alt)


def og_image(page, seo_settings, root, request=None):
    """(url, width, height, alt, is_own) or None."""
    image = own_image(page)
    if image is not None:
        found = rendition(image, root)
        if found:
            return found + (True,)
    for field in (share_field(page, request), "default_share_image"):
        image = getattr(seo_settings, field, None) if (field and seo_settings) else None
        if image is not None:
            found = rendition(image, root)
            if found:
                return found + (False,)
    return None


def original_url(image, root):
    try:
        return absolute(image.file.url, root)
    except Exception:
        return ""


# --- JSON-LD ----------------------------------------------------------------

def prune(value):
    """Drop None, empty strings, empty lists and dicts, recursively."""
    if isinstance(value, dict):
        out = {k: prune(v) for k, v in value.items()}
        return {k: v for k, v in out.items() if v not in (None, "", [], {})}
    if isinstance(value, list):
        return [v for v in (prune(v) for v in value) if v not in (None, "", [], {})]
    return value


def _url(page, request, root):
    return absolute(page.get_url(request=request), root)


def item_list(pages, request, root, name=""):
    elements = []
    for position, p in enumerate(pages, start=1):
        elements.append({"@type": "ListItem", "position": position, "name": plain(p.title),
                         "url": _url(p, request, root)})
    if not elements:
        return None
    return {"@type": "ItemList", "name": name, "numberOfItems": len(elements), "itemListElement": elements}


def breadcrumbs(page, request, root, extra=()):
    """Home > ... > page, from live public ancestors (plus routed extras)."""
    if page is None:
        return None
    chain = list(page.get_ancestors().live().public().filter(depth__gte=2)) + [page]
    items = [(("Home" if is_home(p) else plain(p.title)), _url(p, request, root)) for p in chain]
    items += list(extra)
    if len(items) < 2:
        return None
    return {"@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": i, "name": name, "item": url}
        for i, (name, url) in enumerate(items, start=1)]}


def organization(root, seo_settings, site_settings):
    logo = None
    for image in (getattr(seo_settings, "organization_logo", None), getattr(site_settings, "logo", None),
                  getattr(seo_settings, "default_share_image", None)):
        if image is not None:
            logo = original_url(image, root)
            if logo:
                break
    return {
        "@type": "Organization", "@id": root + "/#organization", "name": SITE_NAME, "url": root + "/",
        "logo": {"@type": "ImageObject", "url": logo} if logo else None,
        "email": SUPPORT_EMAIL,
        "sameAs": seo_settings.same_as_urls() if seo_settings else None,
    }


def website(root):
    return {
        "@type": "WebSite", "@id": root + "/#website", "name": SITE_NAME, "url": root + "/",
        "inLanguage": "en-US", "publisher": {"@id": root + "/#organization"},
        "potentialAction": {
            "@type": "SearchAction",
            "target": {"@type": "EntryPoint", "urlTemplate": root + "/search/?query={search_term_string}"},
            "query-input": "required name=search_term_string",
        },
    }


def _children(page):
    return page.get_children().live().public().specific().order_by("path")


def page_graph(page, request, root, meta, seo_settings=None, site_settings=None, context=None):
    """The JSON-LD @graph (list of nodes) for a page, or [] when none fits."""
    if page is None:
        return []
    context = context or {}
    kind = label(page)
    url = meta["canonical"] or _url(page, request, root)
    name = plain(page.title)
    desc = meta["description"]
    image = meta["og_image"][0] if meta.get("og_image") and meta["og_image"][4] else None
    base = {"name": name, "description": desc, "url": url}
    part_of = {"@id": root + "/#website"}
    nodes = []
    extra_crumbs = ()

    if is_home(page):
        return prune([website(root), organization(root, seo_settings, site_settings),
                      {"@type": "WebPage", "@id": url + "#webpage", **base, "name": SITE_NAME, "isPartOf": part_of,
                       "about": {"@id": root + "/#organization"}}])

    if context.get("seo_view") == "gallery":
        photos = list(context.get("photos_page") or [])
        site_url = _url(page, request, root)
        if photos:
            nodes.append({
                "@type": "ImageGallery", "name": f"Pilgrim Photos — {name}",
                "url": canonical_url(request, root), "about": {"@type": "TouristAttraction", "name": name, "url": site_url},
                "associatedMedia": [{
                    "@type": "ImageObject", "contentUrl": absolute(p.public_large.url, root),
                    "thumbnailUrl": absolute(p.public_thumb.url, root), "caption": plain(p.caption),
                    "creditText": plain(p.public_credit_label),
                    "uploadDate": p.public_shared_at.isoformat() if p.public_shared_at else None,
                } for p in photos],
            })
        nodes.append(breadcrumbs(page, request, root, extra=[("Pilgrim Photos", canonical_url(request, root))]))
        return prune(nodes)

    if is_future_saints(page, request):
        nodes.append({"@type": "WebPage", **base, "isPartOf": part_of})
    elif kind == "catalog.SacredSitePage":
        types = ["TouristAttraction"]
        if page.category == "Shrine & Basilica":
            types.append("Church")
        elif page.worship_status:
            types.append("PlaceOfWorship")
        node = {"@type": types, **base, "image": image}
        if page.latitude is not None and page.longitude is not None:
            node["geo"] = {"@type": "GeoCoordinates", "latitude": float(page.latitude),
                           "longitude": float(page.longitude)}
        node["address"] = {"@type": "PostalAddress", "addressLocality": page.locality,
                           "addressCountry": page.country_code or page.country}
        if (getattr(page, "admission", "") or "").strip() == "Free":
            node["isAccessibleForFree"] = True
        saint = page.associated_saint
        if saint is not None and saint.live:
            node["about"] = {"@type": "Person", "name": plain(saint.title), "url": _url(saint, request, root)}
        nodes.append(node)
    elif kind == "catalog.SaintPage":
        nodes.append({"@type": "Person", **base, "image": image})
    elif kind == "catalog.PilgrimageTrailPage":
        stops = [s.site for s in page.ordered_stops if s.site_id and s.site.live]
        itinerary = item_list(stops, request, root, name=f"Stops on {name}")
        nodes.append({"@type": "TouristTrip", **base, "image": image, "itinerary": itinerary})
    elif kind == "destinations.DestinationHubPage":
        nodes.append({"@type": "TouristDestination", **base, "image": image})
        nodes.append(item_list(page.sites, request, root, name=f"Sacred sites in {name}"))
    elif kind == "learning.LearnPage":
        nodes.append(_article("Article", page, base, image, root, author=None))
    elif kind == "blog.BlogPostPage":
        node = _article("BlogPosting", page, base, image, root, author=plain(page.author_name))
        if page.date:
            node["datePublished"] = page.date.isoformat()
        nodes.append(node)
    elif kind == "blog.BlogIndexPage":
        from blog.models import blog_posts
        posts = blog_posts().child_of(page)
        category = context.get("active_category")
        if category is not None:
            posts = posts.filter(categories=category)
            base["url"] = canonical_url(request, root)
            extra_crumbs = [(plain(category.name), base["url"])]
        nodes.append({"@type": "CollectionPage", **base, "isPartOf": part_of,
                      "mainEntity": item_list(list(posts), request, root)})
    elif kind == "home.MapPage":
        from catalog.models import SacredSitePage
        sites = SacredSitePage.objects.live().public().order_by("title")
        nodes.append({"@type": "CollectionPage", **base, "isPartOf": part_of,
                      "mainEntity": item_list(list(sites), request, root, name="Sacred sites on the map")})
    elif kind in ("home.StandardPage", "destinations.DestinationIndexPage"):
        children = list(_children(page))
        if children:
            nodes.append({"@type": "CollectionPage", **base, "isPartOf": part_of,
                          "mainEntity": item_list(children, request, root)})
        else:
            nodes.append({"@type": "WebPage", **base, "isPartOf": part_of})
    elif kind == "home.ContactPage":
        nodes.append({"@type": "ContactPage", **base, "isPartOf": part_of,
                      "about": {"@id": root + "/#organization"}})
    elif kind == "home.AboutPage":
        nodes.append({"@type": "AboutPage", **base, "isPartOf": part_of,
                      "about": {"@id": root + "/#organization"}})
    else:
        nodes.append({"@type": "WebPage", **base, "isPartOf": part_of})

    nodes.append(breadcrumbs(page, request, root, extra=extra_crumbs))
    return prune([n for n in nodes if n])


def _article(kind, page, base, image, root, author):
    published = page.first_published_at
    modified = page.last_published_at or page.latest_revision_created_at
    return {
        "@type": kind, "headline": base["name"], **base, "image": image,
        "mainEntityOfPage": base["url"],
        "datePublished": published.isoformat() if published else None,
        "dateModified": modified.isoformat() if modified else None,
        "author": ({"@type": "Person", "name": author} if author
                   else {"@type": "Organization", "@id": root + "/#organization", "name": SITE_NAME}),
        "publisher": {"@type": "Organization", "@id": root + "/#organization", "name": SITE_NAME},
    }


# --- everything for the head include -----------------------------------------

def verification_codes(seo_settings):
    import os
    google = os.environ.get("GOOGLE_SITE_VERIFICATION", "").strip() or getattr(seo_settings, "google_site_verification", "")
    bing = os.environ.get("BING_SITE_VERIFICATION", "").strip() or getattr(seo_settings, "bing_site_verification", "")
    return (google or "").strip(), (bing or "").strip()


def head_meta(request, page=None, title_override="", description_override="", robots_override="",
              context=None):
    """Everything {% seo_head %} renders, as a dict."""
    from core.models import SeoSettings, SiteSettings

    root = site_root(request)
    seo_settings = site_settings = None
    if request is not None:
        try:
            seo_settings = SeoSettings.for_request(request)
            site_settings = SiteSettings.for_request(request)
        except Exception:
            logger.warning("seo: settings unavailable", exc_info=True)
    directive = robots(request, page, robots_override)
    indexable = "noindex" not in directive
    # A noindex page gets no canonical, except /plan/: a plan in the query string is
    # noindex (request.sog_robots_noindex) but still points at the bare /plan/, as on main.
    on_plan = request is not None and request.path == "/plan/"
    canonical = canonical_url(request, root) if indexable or on_plan else ""
    description = page_description(page, description_override)
    if not description and site_settings is not None:
        description = clip(plain(site_settings.footer_summary))
    meta = {
        "title": page_title(page, title_override, request),
        "description": description,
        "robots": directive,
        "canonical": canonical,
        "og_url": canonical or canonical_url(request, root),
        "og_type": "article" if label(page) in ("blog.BlogPostPage", "learning.LearnPage") else "website",
        "og_image": og_image(page, seo_settings, root, request),
        "published": page.date.isoformat() if label(page) == "blog.BlogPostPage" and page.date else "",
    }
    meta["og_title"] = meta["title"]
    meta["verification"] = (verification_codes(seo_settings)
                            if page is not None and is_home(page) and request is not None and request.path == "/"
                            else ("", ""))
    meta["graph"] = []
    if indexable:
        try:
            meta["graph"] = page_graph(page, request, root, meta, seo_settings, site_settings, context)
        except Exception:  # structured data must never break a page
            logger.warning("seo: JSON-LD failed for %s", request.path if request else "?", exc_info=True)
    return meta
