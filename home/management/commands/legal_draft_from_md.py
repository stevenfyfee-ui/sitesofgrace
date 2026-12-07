"""Save a new DRAFT revision of a live legal page from its Markdown source. Never publishes.

    python manage.py legal_draft_from_md --slug privacy-policy --slug cookie-notice \
        --md-dir /tmp/legal --effective 2027-01-15 --dry-run
    python manage.py legal_draft_from_md ... --user <username>

For each slug: reads <md-dir>/<slug>.md, converts it with the same helpers
create_legal_pages uses (home.legal), and prints a block-by-block diff against
the page's live text. Without --dry-run it saves the new body and effective
date as one draft revision by the admin user. The live page is untouched until
someone presses Publish in the admin (which also runs the legal publish guard).

publish_legal_pages --effective refuses pages that are already live, so this
is how an update to a live legal page gets its new date: the date travels in
the draft and goes live with it.

Refuses a page that is not live, that already has unpublished changes (an
earlier draft would be buried), or whose Markdown title differs from the page.
"""
import datetime
import difflib
import html
import re
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.management.seo_admin import admin_user
from home import legal
from home.models import LegalPage


def blocks(markup):
    markup = re.sub(r' data-block-key="[^"]*"', "", str(markup))
    out = []
    for block in re.split(r"(?=<(?:h2|h3|p|li|ul|ol)>)", markup):
        text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", block))).strip()
        if text:
            out.append(text)
    return out


class Command(BaseCommand):
    help = "Save a draft revision of live legal pages from their Markdown files (never publishes)."

    def add_arguments(self, parser):
        parser.add_argument("--slug", action="append", required=True)
        parser.add_argument("--md-dir", default=str(Path(__file__).resolve().parents[3] / "legal" / "content"))
        parser.add_argument("--effective", required=True, metavar="YYYY-MM-DD")
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--user")

    def handle(self, *args, slug, md_dir, effective, dry_run=False, user=None, **options):
        try:
            effective_date = datetime.date.fromisoformat(effective)
        except ValueError:
            raise CommandError("--effective: use YYYY-MM-DD.")
        editor = None if dry_run else admin_user(user)
        plans = []
        for s in slug:
            page = LegalPage.objects.filter(slug=s).first()
            if page is None:
                raise CommandError(f"{s}: no such LegalPage.")
            if not page.live:
                raise CommandError(f"{s}: not live; use publish_legal_pages for first publication.")
            if page.has_unpublished_changes:
                raise CommandError(f"{s}: already has unpublished changes; review that draft first.")
            path = Path(md_dir) / f"{s}.md"
            title, body_md = legal.parse_content_file(path.read_text(encoding="utf-8"))
            if title.strip() != page.title.strip():
                raise CommandError(f"{s}: Markdown title {title!r} differs from page title {page.title!r}.")
            new_body = legal.markdown_to_richtext(body_md)
            plans.append((page, new_body))

            self.stdout.write(f"\n=== {s} (page {page.pk}): effective {page.effective_date} -> {effective_date}")
            diff = list(difflib.unified_diff(blocks(page.body), blocks(new_body),
                                             fromfile="live", tofile="draft", lineterm="", n=0))
            if not diff:
                self.stdout.write("  (text unchanged)")
            for line in diff:
                self.stdout.write("  " + line)

        if dry_run:
            self.stdout.write(self.style.SUCCESS("\nDRY RUN: nothing saved."))
            return
        with transaction.atomic():
            for page, new_body in plans:
                draft = page.get_latest_revision_as_object()
                draft.body = new_body
                draft.effective_date = effective_date
                revision = draft.save_revision(user=editor, log_action=True)
                self.stdout.write(self.style.SUCCESS(
                    f"{page.slug}: saved draft revision {revision.pk} by {editor.get_username()} (not published)"))
