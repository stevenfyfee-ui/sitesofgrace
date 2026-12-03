"""Create the "shared" DatabaseCache table (sog_shared_cache), which holds
the site-wide content version (core/content_version.py). Kept apart from
the rate-limit table so culling per-IP counters can never evict it.

Same approach as 0005: createcachetable skips tables that already exist,
and reversing leaves the table in place.
"""
from django.core.management import call_command
from django.db import migrations


def create_cache_tables(apps, schema_editor):
    call_command("createcachetable", database=schema_editor.connection.alias, verbosity=0)


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0005_create_cache_table"),
    ]

    operations = [
        migrations.RunPython(create_cache_tables, migrations.RunPython.noop),
    ]
