from django.apps import AppConfig


class CoreConfig(AppConfig):
    name = 'core'

    def ready(self):
        # Keeps per-process caches (planner data, /plan/ chrome) in step
        # with admin edits across workers: core/content_version.py.
        from core import content_version

        content_version.connect()

        # IndexNow on publish/unpublish (no-op unless INDEXNOW_KEY is set).
        from core import discovery

        discovery.connect()
