"""Gunicorn settings for the App Platform web service (Dockerfile CMD).

Every number can be changed with an env var on the web component, no code
change needed. Sized for one shared 1 vCPU / 1 GiB instance:

- 2 workers x 4 threads (gthread). Python work is CPU-bound, so more
  workers than cores mostly adds memory; threads cover the time spent
  waiting on Postgres and Spaces. core/planner_guard.py lets at most
  PLANNER_MAX_CONCURRENT (2) of each worker's 4 threads run planner
  requests, so static files, the map and /health/ always get a thread.
- timeout 30s: a request stuck longer than that is killed and the worker
  replaced, instead of holding a thread for a minute.
- max_requests 1000 + jitter 100: workers are recycled now and then so
  slow memory growth can't build up, and not all at the same moment.

Access log: the connecting client's address (do-connecting-ip), Cloudflare's
CF-Connecting-IP, the full X-Forwarded-For chain, the Host the request
arrived with, and the load balancer's address, then the request line. cf=,
xff= and host= are there for the Cloudflare cutover
(docs/ops/cloudflare-cutover.md): they show which header carries the
visitor's address once our own zone is in front. Drop xff= after cutover. The query string is shown in full only under /plan/ (with trip/saved
values redacted) and as a length elsewhere; see core/access_log.py.
"""
import os
import sys

from gunicorn.glogging import Logger

# Import the redaction at boot, from this file's directory (the app root),
# so a problem shows up when gunicorn starts rather than on the first request.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from core.access_log import path_for_log, query_for_log  # noqa: E402


def _int(name, default):
    return int(os.environ.get(name, default))


bind = "0.0.0.0:" + os.environ.get("PORT", "8080")
worker_class = "gthread"
workers = _int("WEB_CONCURRENCY", 2)
threads = _int("GUNICORN_THREADS", 4)
timeout = _int("GUNICORN_TIMEOUT", 30)
graceful_timeout = _int("GUNICORN_GRACEFUL_TIMEOUT", 30)
keepalive = _int("GUNICORN_KEEPALIVE", 5)
max_requests = _int("GUNICORN_MAX_REQUESTS", 1000)
max_requests_jitter = _int("GUNICORN_MAX_REQUESTS_JITTER", 100)

accesslog = "-"
errorlog = "-"
access_log_format = (
    'client=%({do-connecting-ip}i)s cf=%({cf-connecting-ip}i)s xff="%({x-forwarded-for}i)s" '
    'host=%({host}i)s lb=%(h)s %(t)s '
    '"%(m)s %(U)s%(Q)s %(H)s" %(s)s %(b)s %(M)sms "%(a)s"'
)


class QueryRedactingLogger(Logger):
    """%(U)s without shared-trip tokens, and the %(Q)s atom: the query
    string as core/access_log.py allows."""

    def atoms(self, resp, req, environ, request_time):
        atoms = super().atoms(resp, req, environ, request_time)
        atoms["U"] = path_for_log(environ.get("PATH_INFO", ""))
        atoms["Q"] = query_for_log(environ.get("PATH_INFO", ""), environ.get("QUERY_STRING", ""))
        return atoms


logger_class = QueryRedactingLogger
