"""Upload the default link-preview image and set it in SEO & sharing settings.

    python manage.py seo_share_image --dry-run
    python manage.py seo_share_image

Uploads core/seo_assets/default-share-image.png (built by
tools/build_share_image.py) as a Wagtail image, once: an image with the same
title is reused rather than uploaded again. Then sets it as the default share
image of the default Site's SEO & sharing settings, only if that field is
empty (code never overwrites a filled field). organization_logo is left alone:
core/seo.py already falls back to the site logo, then this default image.
"""
from pathlib import Path

from django.core.files.images import ImageFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from wagtail.images import get_image_model
from wagtail.models import Collection, Site

from core.models import SeoSettings

ASSET = Path(__file__).resolve().parents[2] / "seo_assets" / "default-share-image.png"
TITLE = "Sites of Grace - default share image (link previews only)"


class Command(BaseCommand):
    help = "Upload the default share image and set it in SEO & sharing settings (if empty)."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Report what would change; write nothing.")

    def handle(self, *args, dry_run=False, **options):
        if not ASSET.exists():
            raise CommandError(f"Missing {ASSET}. Build it with tools/build_share_image.py.")
        site = Site.objects.filter(is_default_site=True).first()
        if site is None:
            raise CommandError("No default Wagtail Site.")
        Image = get_image_model()
        prefix = "DRY RUN: " if dry_run else ""
        self.stdout.write(f"Site: {site.hostname}:{site.port}")
        self.stdout.write(f"Asset: {ASSET.name} ({ASSET.stat().st_size} bytes)")

        with transaction.atomic():
            image = Image.objects.filter(title=TITLE).order_by("pk").first()
            if image:
                self.stdout.write(f"Image already uploaded: id={image.pk} ({image.width}x{image.height})")
            elif dry_run:
                self.stdout.write(f"{prefix}would upload a new image titled {TITLE!r}")
            else:
                with ASSET.open("rb") as fh:
                    image = Image(title=TITLE, collection=Collection.get_first_root_node(),
                                  file=ImageFile(fh, name=ASSET.name))
                    image.save()
                self.stdout.write(f"Uploaded image id={image.pk} ({image.width}x{image.height}) -> {image.file.name}")

            seo = SeoSettings.for_site(site)
            if seo.default_share_image_id:
                self.stdout.write(f"default_share_image already set (image id={seo.default_share_image_id}); left as is.")
            elif dry_run:
                self.stdout.write(f"{prefix}would set default_share_image to the uploaded image")
            else:
                seo.default_share_image = image
                seo.save(update_fields=["default_share_image"])
                self.stdout.write(f"Set default_share_image = image id={image.pk}")
            self.stdout.write(
                "organization_logo: " + (f"set (image id={seo.organization_logo_id})" if seo.organization_logo_id
                                         else "empty; falls back to the site logo, then this image")
            )
        self.stdout.write(self.style.SUCCESS(prefix + "done."))
