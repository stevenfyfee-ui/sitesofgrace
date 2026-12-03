"""{% plan_chrome_cache "name" %}...{% end_plan_chrome_cache %}

Caches the rendered menus and footer links in base.html, but only on the
planner page (core.planner_guard sets request.sog_cache_chrome for GET
/plan/) and only for signed-out visitors. Anywhere else, or for a signed-in
visitor, the block renders as it always did.

Why only there: the planner is what the 2026-12 scraper hits. Its main menu,
mobile menu and footer took ~40% of each render (wagtailmenus plus the
support and legal link lookups) and are the same for every signed-out
visitor to the same page.

The key holds the block name, the Wagtail Site, the path and the content
version (core/content_version.py), so a menu, page or settings edit shows
on the next request in every worker. Stored in the per-process "default"
cache for settings.PLANNER_CHROME_CACHE_SECONDS (0 turns it off).
"""
from django import template
from django.conf import settings
from django.core.cache import cache

from core import content_version

register = template.Library()


class ChromeCacheNode(template.Node):
    def __init__(self, name, nodelist):
        self.name = name
        self.nodelist = nodelist

    def render(self, context):
        request = context.get("request")
        seconds = getattr(settings, "PLANNER_CHROME_CACHE_SECONDS", 0)
        if (not seconds or request is None or not getattr(request, "sog_cache_chrome", False)
                or getattr(getattr(request, "user", None), "is_authenticated", True)):
            return self.nodelist.render(context)
        from wagtail.models import Site

        site = Site.find_for_request(request)
        key = ":".join(("plan-chrome", self.name, str(site.pk if site else ""), request.path,
                        content_version.current(request)))
        html = cache.get(key)
        if html is None:
            html = self.nodelist.render(context)
            cache.set(key, html, seconds)
        return html


@register.tag("plan_chrome_cache")
def plan_chrome_cache(parser, token):
    bits = token.split_contents()
    if len(bits) != 2 or bits[1][0] not in "\"'" or bits[1][0] != bits[1][-1]:
        raise template.TemplateSyntaxError('Usage: {% plan_chrome_cache "name" %}...{% end_plan_chrome_cache %}')
    nodelist = parser.parse(("end_plan_chrome_cache",))
    parser.delete_first_token()
    return ChromeCacheNode(bits[1][1:-1], nodelist)
