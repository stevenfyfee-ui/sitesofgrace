"""{% seo_head %}: the one place <head> SEO tags come from.

    {% seo_head %}{% block title %}{% endblock %}{% seo_part %}{% block meta_description %}{% endblock %}{% seo_part %}{% block robots %}{% endblock %}{% endseo_head %}

The three parts are ordinary template blocks, so a child template can still
override the title, description or robots directive the way it always has;
whatever a part renders is used as an override, and an empty part falls back
to the rules in core/seo.py. Renders includes/_seo_head.html.
"""
import json

from django import template
from django.template.loader import render_to_string
from django.utils.html import _json_script_escapes
from django.utils.safestring import mark_safe

from core import seo

register = template.Library()


class SeoHeadNode(template.Node):
    child_nodelists = ("title_nodes", "description_nodes", "robots_nodes")

    def __init__(self, title_nodes, description_nodes, robots_nodes):
        self.title_nodes = title_nodes
        self.description_nodes = description_nodes
        self.robots_nodes = robots_nodes

    def render(self, context):
        request = context.get("request")
        page = context.get("page")
        if page is not None and not hasattr(page, "get_ancestors"):
            page = None  # a view's own "page" (e.g. a Paginator page), not a Wagtail page
        meta = seo.head_meta(
            request, page,
            title_override=self.title_nodes.render(context),
            description_override=self.description_nodes.render(context),
            robots_override=self.robots_nodes.render(context),
            context=context.flatten(),
        )
        meta["jsonld"] = jsonld(meta.pop("graph"))
        return render_to_string("includes/_seo_head.html", meta)


def jsonld(graph):
    """The graph as one JSON-LD document, escaped like json_script."""
    if not graph:
        return ""
    doc = {"@context": "https://schema.org", "@graph": graph}
    return mark_safe(json.dumps(doc, ensure_ascii=False, separators=(",", ":"), default=str)
                     .translate(_json_script_escapes))


@register.simple_tag(takes_context=True)
def ga_snippet(context):
    """GA4 config + self-hosted loader, only when core.analytics.ga_allowed().

    Never used by future_saints/base.html. Renders nothing visible: a JSON
    config script and an async script tag.
    """
    from django.templatetags.static import static
    from django.utils.html import format_html, json_script

    from core import analytics

    request = context.get("request")
    if not analytics.ga_allowed(request):
        return ""
    return format_html('{}\n  <script src="{}" async></script>',
                       json_script(analytics.ga_config(), "sog-ga-config"), static("js/sog-analytics.js"))


@register.tag("seo_head")
def do_seo_head(parser, token):
    parts = []
    while True:
        nodes = parser.parse(("seo_part", "endseo_head"))
        parts.append(nodes)
        if parser.next_token().contents == "endseo_head":
            break
    if len(parts) != 3:
        raise template.TemplateSyntaxError("{% seo_head %} takes exactly three parts: title, description, robots.")
    return SeoHeadNode(*parts)
