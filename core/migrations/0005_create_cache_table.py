"""Create the DatabaseCache table(s) in settings.CACHES (the "ratelimit"
alias, table sog_cache).

As a migration so the PRE_DEPLOY migrate job creates it before the new web
containers start, with no change to the job's run command. createcachetable
skips tables that already exist, so this is safe to run again, and Django's
test runner calls it too. Reversing leaves the table in place: an unused
cache table is harmless, and dropping it under a running app is not.
"""
from django.core.management import call_command
from django.db import migrations


def create_cache_tables(apps, schema_editor):
    call_command("createcachetable", database=schema_editor.connection.alias, verbosity=0)


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0004_alter_sitesettings_disclaimer_and_more"),
    ]

    operations = [
        migrations.RunPython(create_cache_tables, migrations.RunPython.noop),
    ]
