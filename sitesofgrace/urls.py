from django.conf import settings
from django.urls import include, path, re_path
from django.contrib import admin

from wagtail.admin import urls as wagtailadmin_urls
from wagtail import urls as wagtail_urls
from wagtail.contrib.sitemaps.views import sitemap
from wagtail.documents import urls as wagtaildocs_urls

from catalog import views as catalog_views
from core import discovery as core_discovery
from core import views as core_views
from core.sitemaps import SeoSitemap
from pilgrims import views as pilgrims_views
from planner import views as planner_views
from search import views as search_views
from store import views as store_views

urlpatterns = [
    path(settings.HEALTH_CHECK_PATH.lstrip("/"), core_views.health, name="health"),
    path("robots.txt", core_views.robots_txt, name="robots_txt"),
    path("sitemap.xml", sitemap, {"sitemaps": {"wagtail": SeoSitemap}, "template_name": "seo/sitemap.xml"},
         name="sitemap"),
    path("llms.txt", core_discovery.llms_txt, name="llms_txt"),
    # IndexNow key file: 404 unless the path is exactly INDEXNOW_KEY.
    re_path(r"^(?P<key>[A-Za-z0-9-]{8,128})\.txt$", core_discovery.indexnow_key_file, name="indexnow_key"),
    path("django-admin/", admin.site.urls),
    path("admin/", include(wagtailadmin_urls)),
    path("documents/", include(wagtaildocs_urls)),
    path("search/suggest.json", search_views.suggest, name="search_suggest"),
    path("search/", search_views.search, name="search"),
    path("sacred-sites.json", catalog_views.sites_json, name="sacred_sites_json"),
    path("pilgrimage-trails.json", catalog_views.trails_json, name="pilgrimage_trails_json"),
    path("go/lodging/<int:pk>/", catalog_views.go_lodging, name="go_lodging"),
    # Trip Planner v2 booking links (404 unless SOG_PLANNER_V2 and booking links are on).
    path("go/planner/<int:pk>/", planner_views.go_planner, name="go_planner"),
    path("newsletter/signup/", core_views.newsletter_signup, name="newsletter_signup"),
    path("store/waitlist/", store_views.waitlist_signup, name="waitlist_signup"),
    path("accounts/", include("allauth.urls")),
    # Names below (journey_set, passport, passport_journey_json,
    # passport_profile_edit) are kept exactly as they were under the former
    # `community` app: home_page.html, catalog/sacred_site_page.html, and
    # home/map_page.html all reference them by name and needed zero changes
    # when that app was absorbed into `pilgrims`.
    path("journey/set/", pilgrims_views.site_visit_toggle, name="journey_set"),
    path("passport/", pilgrims_views.passport_dashboard, name="passport"),
    path("passport/journey.json", pilgrims_views.passport_journey_json, name="passport_journey_json"),
    path("passport/profile/", pilgrims_views.passport_profile_edit, name="passport_profile_edit"),
    path("pilgrims/", include("pilgrims.urls")),
    # v2 guided pilgrimages: /go/tour/<id>/ and /tours/interest/ (404 unless v2 is on).
    path("", include("tours.urls")),
]


if settings.DEBUG:
    from django.conf.urls.static import static
    from django.contrib.staticfiles.urls import staticfiles_urlpatterns

    # Serve static and media files from development server
    urlpatterns += staticfiles_urlpatterns()
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

urlpatterns = urlpatterns + [
    # For anything not caught by a more specific rule above, hand over to
    # Wagtail's page serving mechanism. This should be the last pattern in
    # the list:
    path("", include(wagtail_urls)),
    # Alternatively, if you want Wagtail pages to be served from a subpath
    # of your site, rather than the site root:
    #    path("pages/", include(wagtail_urls)),
]
