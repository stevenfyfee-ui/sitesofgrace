"""Helpers shared by the SEO management commands."""
from django.contrib.auth import get_user_model
from django.core.management.base import CommandError


def admin_user(username=None):
    """The user content edits are attributed to: --user, else the only active superuser."""
    User = get_user_model()
    if username:
        try:
            return User.objects.get(username=username, is_active=True, is_superuser=True)
        except User.DoesNotExist:
            raise CommandError(f"No active superuser named {username!r}.")
    supers = list(User.objects.filter(is_active=True, is_superuser=True).order_by("pk")[:2])
    if len(supers) != 1:
        raise CommandError("Pass --user <username>: there isn't exactly one active superuser.")
    return supers[0]


def publish_edit(page, user, fields):
    """Set `fields` on the live page and publish them as a new revision by `user`."""
    for name, value in fields.items():
        setattr(page, name, value)
    revision = page.save_revision(user=user, log_action=True, changed=True)
    revision.publish(user=user)
    return revision
