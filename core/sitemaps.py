"""/sitemap.xml: Wagtail's sitemap plus image entries, minus noindex URLs.

Every live, public page under the site root, with lastmod from
last_published_at (Wagtail's own rule). Pages with their own Wagtail image
(core.seo.OWN_IMAGE_FIELDS) get an <image:image> entry pointing at the
original file. Never a hotlinked URL. Anything core.seo would mark noindex
by path is left out. Unpublished pages (drafts) are never items.
"""
from wagtail.contrib.sitemaps import Sitemap
from wagtail.images import get_image_model

from core import seo


class SeoSitemap(Sitemap):
    def _urls(self, page, protocol, domain):
        objects = list(self.paginator.page(page).object_list)
        image_ids = {}
        for item in objects:
            for field in seo.OWN_IMAGE_FIELDS:
                image_id = getattr(item, f"{field}_id", None)
                if image_id:
                    image_ids[item.pk] = image_id
                    break
        images = get_image_model().objects.in_bulk(set(image_ids.values()))
        root = seo.site_root(self.request)

        urls, last_mods = [], set()
        for item in objects:
            for info in item.get_sitemap_urls(self.request):
                path = info["location"].split("://", 1)[-1]
                path = "/" + path.split("/", 1)[1] if "/" in path else "/"
                if any(path.startswith(prefix) for prefix, _ in seo.NOINDEX_PREFIXES):
                    continue
                image = images.get(image_ids.get(item.pk))
                if image is not None:
                    url = seo.original_url(image, root)
                    if url:
                        info = {**info, "images": [url]}
                urls.append(info)
                last_mods.add(info.get("lastmod"))
        if last_mods and None not in last_mods:
            self.latest_lastmod = max(last_mods)
        return urls
