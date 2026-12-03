"""What the gunicorn access log shows of a request's query string.

Loaded by gunicorn.conf.py's logger class in the gunicorn process. Plain
Python with no Django import, so it works there and is easy to test.

- Under /plan/: the full query string, so planner abuse can be diagnosed
  from the log, with `trip` and `saved` values replaced by "REDACTED".
- Anywhere else: only its length ("?[42 chars]"). Query strings elsewhere
  can carry a Stripe Checkout session id or a search term.
- Anything that looks like a Stripe Checkout session id (cs_live_... or
  cs_test_...) is redacted wherever it appears.
- Capped at QUERY_LOG_MAX characters so one request can't flood the log.

path_for_log() replaces the token in a shared-trip link
(/plan/t/<token>/), which grants read access to that trip, with REDACTED.
"""
import re

PLAN_PREFIX = "/plan/"
REDACT_KEYS = ("trip", "saved")
REDACTED = "REDACTED"
QUERY_LOG_MAX = 512
STRIPE_SESSION_RE = re.compile(r"cs_(?:live|test)_[A-Za-z0-9]+")
SHARED_TRIP_RE = re.compile(r"^(/plan/t/)[^/]+")


def path_for_log(path):
    """The request path as logged: a shared-trip token never appears."""
    return SHARED_TRIP_RE.sub(lambda m: m.group(1) + REDACTED, path or "")


def _redact_pair(pair):
    key, sep, _value = pair.partition("=")
    if sep and key in REDACT_KEYS:
        return f"{key}={REDACTED}"
    return pair


def query_for_log(path, query):
    """The text logged after the path: "" for no query string, else "?..."."""
    if not query:
        return ""
    if not (path or "").startswith(PLAN_PREFIX):
        return f"?[{len(query)} chars]"
    shown = "&".join(_redact_pair(pair) for pair in query.split("&"))
    shown = STRIPE_SESSION_RE.sub(REDACTED, shown)
    if len(shown) > QUERY_LOG_MAX:
        shown = shown[:QUERY_LOG_MAX] + f"...[{len(query)} chars]"
    return "?" + shown
