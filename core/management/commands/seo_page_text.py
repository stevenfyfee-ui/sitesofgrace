"""Apply the reviewed SEO text edits (homepage title/description, shorter legal descriptions).

    python manage.py seo_page_text --dry-run
    python manage.py seo_page_text [--user USERNAME]

Reads core/seo_assets/page_text_2026-12.json. Each edit names a page by
url_path, a field (seo_title or search_description), the exact text it must
hold now (`before`) and the new text (`after`). An edit is skipped when the
field no longer holds `before` (someone changed it since), and a page is
skipped entirely when it has unpublished draft changes (publishing would push
the draft live too). Applied edits are saved as one new revision per page by
the admin user and published, so they show in the page's history.
"""
import json
from collections import OrderedDict
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from wagtail.models import Page

from core.management.seo_admin import admin_user, publish_edit

DATA = Path(__file__).resolve().parents[2] / "seo_assets" / "page_text_2026-12.json"
ALLOWED_FIELDS = {"seo_title", "search_description"}
LIMITS = {"search_description": 160}


class Command(BaseCommand):
    help = "Apply the reviewed SEO title/description edits as new page revisions."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--user", help="Superuser to attribute revisions to (default: the only one).")

    def handle(self, *args, dry_run=False, user=None, **options):
        edits = json.loads(DATA.read_text(encoding="utf-8"))["edits"]
        by_page = OrderedDict()
        for edit in edits:
            if edit["field"] not in ALLOWED_FIELDS:
                raise CommandError(f"Field not allowed: {edit['field']}")
            limit = LIMITS.get(edit["field"])
            if limit and len(edit["after"]) > limit:
                raise CommandError(f"{edit['url_path']} {edit['field']} is over {limit} characters.")
            by_page.setdefault(edit["url_path"], []).append(edit)

        editor = None if dry_run else admin_user(user)
        if editor:
            self.stdout.write(f"Revisions by: {editor.get_username()}")
        prefix = "DRY RUN " if dry_run else ""
        applied = skipped = 0
        for url_path, page_edits in by_page.items():
            matches = list(Page.objects.filter(url_path=url_path)[:2])
            if len(matches) > 1:
                raise CommandError(f"{url_path} matches more than one page; refusing to guess.")
            page = matches[0] if matches else None
            if page is None:
                self.stdout.write(self.style.WARNING(f"SKIP {url_path}: no such page"))
                skipped += len(page_edits)
                continue
            page = page.specific
            if page.has_unpublished_changes:
                self.stdout.write(self.style.WARNING(f"SKIP {url_path}: has unpublished draft changes"))
                skipped += len(page_edits)
                continue
            changes = {}
            self.stdout.write(f"\n{prefix}{url_path}  ({page.title})")
            for edit in page_edits:
                current = getattr(page, edit["field"]) or ""
                if current == edit["after"]:
                    self.stdout.write(f"  {edit['field']}: already set")
                    continue
                if current != edit["before"]:
                    self.stdout.write(self.style.WARNING(
                        f"  SKIP {edit['field']}: changed since this edit was written ({len(current)} chars now)"))
                    skipped += 1
                    continue
                self.stdout.write(f"  {edit['field']}:")
                self.stdout.write(f"    before ({len(current)}): {current or '(empty)'}")
                self.stdout.write(f"    after  ({len(edit['after'])}): {edit['after']}")
                changes[edit["field"]] = edit["after"]
            if changes and not dry_run:
                with transaction.atomic():
                    revision = publish_edit(page, editor, changes)
                self.stdout.write(self.style.SUCCESS(f"  published revision {revision.pk}"))
            applied += len(changes)
        self.stdout.write(f"\n{prefix}{applied} edit(s) {'would be ' if dry_run else ''}applied, {skipped} skipped.")
