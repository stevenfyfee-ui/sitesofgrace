"""
Site-wide settings for Sites of Grace.

These fields power the footer, social links, contact block, newsletter copy,
and the site-wide trust disclaimer. Because this is a BaseSiteSetting, an editor
can change everything here from the Wagtail admin (Settings > Site settings)
without touching code, and the values are available in every template via the
`settings` context processor, e.g.  {{ settings.core.SiteSettings.tagline }}
"""
from django.db import models
from wagtail.admin.panels import FieldPanel, MultiFieldPanel
from wagtail.contrib.settings.models import BaseSiteSetting, register_setting


@register_setting
class SiteSettings(BaseSiteSetting):
    # --- Brand ---
    logo = models.ForeignKey(
        "wagtailimages.Image",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="Header/footer logo. Leave blank to fall back to the text wordmark.",
    )
    tagline = models.CharField(
        max_length=180,
        blank=True,
        default="Discover the sacred places where heaven has touched earth.",
    )
    footer_summary = models.TextField(
        blank=True,
        default=(
            "Sites of Grace is a Catholic pilgrimage and sacred-sites reference: "
            "explore Marian apparitions, Eucharistic miracles, saints' tombs, "
            "shrines, and Holy Land destinations around the world."
        ),
    )

    # --- Social ---
    facebook_url = models.URLField(blank=True)
    instagram_url = models.URLField(blank=True)
    youtube_url = models.URLField(blank=True)
    x_url = models.URLField(blank=True, verbose_name="X (Twitter) URL")

    # --- Contact ---
    contact_email = models.EmailField(blank=True)
    contact_phone = models.CharField(max_length=40, blank=True)

    # --- Newsletter ---
    newsletter_heading = models.CharField(
        max_length=120, blank=True, default="Stay inspired on your journey.",
        help_text=(
            "No longer shown on the site: the footer's Stay Inspired heading and text are "
            "fixed in the template. The note under its Sign Up button is footer_newsletter "
            "in Settings > Legal notices."
        ),
    )
    newsletter_text = models.CharField(
        max_length=240,
        blank=True,
        default="Receive sacred site spotlights, Catholic teaching, pilgrimage ideas, and prayers each week.",
        help_text=(
            "No longer shown on the site: the footer's Stay Inspired heading and text are "
            "fixed in the template. The note under its Sign Up button is footer_newsletter "
            "in Settings > Legal notices."
        ),
    )

    # --- Trust / legal ---
    disclaimer = models.TextField(
        blank=True,
        default=(
            "Sites of Grace is an independent educational Catholic resource and does "
            "not speak officially on behalf of the Catholic Church, any diocese, "
            "shrine, or religious community. Church status information should be "
            "verified through official diocesan or Vatican sources whenever possible."
        ),
        help_text=(
            "No longer shown on the site. The footer now shows footer_independence from "
            "Settings > Legal notices."
        ),
    )

    panels = [
        MultiFieldPanel(
            [FieldPanel("logo"), FieldPanel("tagline"), FieldPanel("footer_summary")],
            heading="Brand",
        ),
        MultiFieldPanel(
            [
                FieldPanel("facebook_url"),
                FieldPanel("instagram_url"),
                FieldPanel("youtube_url"),
                FieldPanel("x_url"),
            ],
            heading="Social links",
        ),
        MultiFieldPanel(
            [FieldPanel("contact_email"), FieldPanel("contact_phone")],
            heading="Contact",
        ),
        MultiFieldPanel(
            [FieldPanel("newsletter_heading"), FieldPanel("newsletter_text")],
            heading="Newsletter",
        ),
        FieldPanel("disclaimer"),
    ]

    class Meta:
        verbose_name = "Site settings"


def _share_image(help_text):
    return models.ForeignKey(
        "wagtailimages.Image", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="+", help_text=help_text,
    )


# (field name, label, what it covers). core/seo.py maps each page to one of
# these keys; this list is the single source for the panel labels.
SHARE_IMAGE_CATEGORIES = [
    ("share_image_marian", "Marian apparitions", "Marian apparition sites and their directory page."),
    ("share_image_eucharistic", "Eucharistic miracles", "Eucharistic miracle sites and their directory page."),
    ("share_image_saints_tombs", "Saints & tombs", "Saints & Tombs sites and their directory page."),
    ("share_image_holy_land", "Holy Land", "Holy Land sites and their directory page."),
    ("share_image_shrines", "Shrines & basilicas", "Shrine & Basilica sites and their directory page."),
    ("share_image_routes", "Pilgrimage routes", "Trails and the Pilgrimage Routes directory page."),
    ("share_image_saints", "Saints", "Saint pages and the Saints directory."),
    ("share_image_blog", "Blog", "The blog and its posts."),
    ("share_image_future_saints", "Future Saints", "Every Future Saints page."),
]
_FALLBACK = " Optional; falls back to the default share image."


@register_setting(icon="link-external")
class SeoSettings(BaseSiteSetting):
    """Link previews, search verification and structured-data identity.

    Nothing here renders on a page: these feed <head> tags (og:image,
    verification meta) and the JSON-LD built by core/seo.py. See
    docs/seo/README.md.
    """

    default_share_image = _share_image(
        "Fallback link-preview image (og:image) for every page without one of its own. "
        "1200x630 works best. Never shown on the site itself."
    )
    share_image_marian = _share_image(SHARE_IMAGE_CATEGORIES[0][2] + _FALLBACK)
    share_image_eucharistic = _share_image(SHARE_IMAGE_CATEGORIES[1][2] + _FALLBACK)
    share_image_saints_tombs = _share_image(SHARE_IMAGE_CATEGORIES[2][2] + _FALLBACK)
    share_image_holy_land = _share_image(SHARE_IMAGE_CATEGORIES[3][2] + _FALLBACK)
    share_image_shrines = _share_image(SHARE_IMAGE_CATEGORIES[4][2] + _FALLBACK)
    share_image_routes = _share_image(SHARE_IMAGE_CATEGORIES[5][2] + _FALLBACK)
    share_image_saints = _share_image(SHARE_IMAGE_CATEGORIES[6][2] + _FALLBACK)
    share_image_blog = _share_image(SHARE_IMAGE_CATEGORIES[7][2] + _FALLBACK)
    share_image_future_saints = _share_image(SHARE_IMAGE_CATEGORIES[8][2] + _FALLBACK)
    organization_logo = _share_image(
        "Logo for search engines' Organization data. Falls back to the site logo "
        "(Site settings), then the default share image."
    )
    same_as = models.TextField(
        blank=True,
        help_text="The site's official social profiles, one full URL per line (Organization sameAs).",
    )
    google_site_verification = models.CharField(
        max_length=200, blank=True,
        help_text="Google Search Console verification code (the content value only). "
                  "The GOOGLE_SITE_VERIFICATION env var wins if set.",
    )
    bing_site_verification = models.CharField(
        max_length=200, blank=True,
        help_text="Bing Webmaster Tools verification code (the msvalidate.01 content value only). "
                  "The BING_SITE_VERIFICATION env var wins if set.",
    )

    panels = [
        MultiFieldPanel([FieldPanel("default_share_image")], heading="Default share image"),
        MultiFieldPanel(
            [FieldPanel(name, heading=label) for name, label, _ in SHARE_IMAGE_CATEGORIES],
            heading="Share images by section",
        ),
        MultiFieldPanel([FieldPanel("organization_logo"), FieldPanel("same_as")], heading="Organization"),
        MultiFieldPanel(
            [FieldPanel("google_site_verification"), FieldPanel("bing_site_verification")],
            heading="Search console verification (homepage only)",
        ),
    ]

    class Meta:
        verbose_name = "SEO & sharing"

    def same_as_urls(self):
        return [line.strip() for line in (self.same_as or "").splitlines()
                if line.strip().startswith(("https://", "http://"))]


class NewsletterSignup(models.Model):
    email = models.EmailField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.email
