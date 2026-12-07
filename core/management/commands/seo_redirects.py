"""Step 4e of the SEO brief: retire /about/ and /map/ cleanly.

    python manage.py seo_redirects --dry-run
    python manage.py seo_redirects [--user USERNAME]

In order:
  1. Menu items (main and flat menus) that link to the empty About page
     (/about/) are repointed to Our Story. An item with no link text of its
     own gets "About" written in, so the menu reads exactly as before.
  2. Permanent (301) Wagtail redirects: /map -> Interactive Map,
     /about -> Our Story.
  3. The old /store redirect (pointing at the About page) now points at the
     Store page; the /contact -> contact-old redirect is deleted.
  4. The About page is unpublished (kept in the tree) by the admin user.
Wagtail only applies a redirect to a request that would otherwise 404, so
/about/ starts redirecting once step 4 has run.
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from wagtail.contrib.redirects.models import Redirect
from wagtail.models import Page

from core.management.seo_admin import admin_user


def live_page(url_path, model=None):
    matches = list(Page.objects.filter(url_path=url_path)[:2])
    if len(matches) > 1:
        raise CommandError(f"{url_path} matches more than one page; refusing to guess.")
    if not matches:
        return None
    page = matches[0]
    page = page.specific
    if model and page._meta.label != model:
        raise CommandError(f"{url_path} is a {page._meta.label}, expected {model}.")
    return page


class Command(BaseCommand):
    help = "Repoint menus off /about/, add /map and /about 301s, fix old redirects, unpublish About."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--user", help="Superuser to attribute the unpublish to (default: the only one).")

    def handle(self, *args, dry_run=False, user=None, **options):
        about = live_page("/home/about/", "home.StandardPage")
        story = live_page("/home/our-story/", "home.AboutPage")
        mappage = live_page("/home/interactive-map/", "home.MapPage")
        store = live_page("/home/store/", "store.StoreIndexPage")
        for name, page in (("Our Story", story), ("Interactive Map", mappage), ("Store", store)):
            if page is None or not page.live:
                raise CommandError(f"{name} page is missing or not live.")
        if about is not None and about.get_children().exists():
            raise CommandError("The About page has child pages; not touching it.")
        editor = None if dry_run else admin_user(user)
        p = "DRY RUN: would " if dry_run else ""

        with transaction.atomic():
            # 1. menus
            from wagtailmenus.models import FlatMenuItem, MainMenuItem
            for model in (MainMenuItem, FlatMenuItem):
                items = model.objects.filter(link_page=about) if about else model.objects.none()
                items = list(items) + list(model.objects.filter(link_url__in=["/about/", "/about"]))
                for item in items:
                    label = item.link_text or (about.title if about else "About")
                    menu = getattr(item, "menu", None)
                    self.stdout.write(f"{p}repoint {model.__name__} #{item.pk} in {menu!s:.40}: "
                                      f"'{label}' -> {story.url_path} (link text stays '{label}')")
                    if not dry_run:
                        item.link_page, item.link_url, item.link_text = story, "", label
                        item.save()

            # 2. new permanent redirects
            for old, target in (("/map/", mappage), ("/about/", story)):
                path = Redirect.normalise_path(old)
                existing = Redirect.objects.filter(old_path=path, site__isnull=True).first()
                if existing and existing.redirect_page_id == target.pk and existing.is_permanent:
                    self.stdout.write(f"redirect {path} -> {target.url_path} already exists")
                    continue
                self.stdout.write(f"{p}{'update' if existing else 'add'} 301 {path} -> {target.url_path}")
                if not dry_run:
                    Redirect.objects.update_or_create(
                        old_path=path, site=None,
                        defaults={"redirect_page": target, "redirect_link": "", "is_permanent": True})

            # 3. old redirects
            for r in Redirect.objects.filter(old_path="/store"):
                if r.redirect_page_id != store.pk:
                    self.stdout.write(f"{p}repoint redirect /store -> {store.url_path} "
                                      f"(was {r.redirect_page.url_path if r.redirect_page else r.redirect_link})")
                    if not dry_run:
                        r.redirect_page, r.redirect_link, r.is_permanent = store, "", True
                        r.save()
            for r in Redirect.objects.filter(old_path="/contact"):
                target = r.redirect_page.url_path if r.redirect_page else r.redirect_link
                if "contact-old" in (target or ""):
                    self.stdout.write(f"{p}delete redirect /contact -> {target}")
                    if not dry_run:
                        r.delete()

            # 4. unpublish About
            if about is None:
                self.stdout.write("About page not found; nothing to unpublish.")
            elif not about.live:
                self.stdout.write("About page already unpublished.")
            else:
                self.stdout.write(f"{p}unpublish {about.url_path} ('{about.title}', kept in the tree)")
                if not dry_run:
                    about.unpublish(user=editor, log_action=True)
        self.stdout.write(self.style.SUCCESS(("DRY RUN " if dry_run else "") + "done."))
