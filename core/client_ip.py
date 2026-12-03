"""The real client IP behind DigitalOcean App Platform's load balancer.

REMOTE_ADDR on App Platform is the load balancer (100.127.x.x), never the
visitor. In order:

1. settings.CLIENT_IP_HEADER (default the `do-connecting-ip` header, which
   App Platform's edge sets to the address that connected to it). Set the
   env var CLIENT_IP_HEADER to "" to stop trusting it without a code change.
2. X-Forwarded-For, counted settings.TRUSTED_PROXY_COUNT hops from the
   RIGHT. On App Platform the header arrives as "<client>,<DO's Cloudflare
   edge>" (seen in production 2026-12-02), so the default is 2: the
   right-most entry is the edge, the one before it the client. Never the
   leftmost entry as such: a client can send its own X-Forwarded-For, and
   each proxy appends to it, so anything left of the trusted hops is
   whatever the client chose (a bot could rotate it to dodge a per-IP limit).
3. REMOTE_ADDR.

A value that doesn't parse as an IP address is skipped, so a garbage header
can't become a rate-limit key.
"""
import ipaddress

from django.conf import settings


def _valid_ip(value):
    value = (value or "").strip()
    if not value:
        return ""
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        return ""


def client_ip(request):
    meta = request.META
    header = getattr(settings, "CLIENT_IP_HEADER", "")
    if header:
        ip = _valid_ip(meta.get(header))
        if ip:
            return ip

    trusted_count = getattr(settings, "TRUSTED_PROXY_COUNT", 2)
    if trusted_count > 0:
        forwarded = meta.get("HTTP_X_FORWARDED_FOR")
        if forwarded:
            hops = [hop.strip() for hop in forwarded.split(",") if hop.strip()]
            if len(hops) >= trusted_count:
                ip = _valid_ip(hops[-trusted_count])
                if ip:
                    return ip

    return meta.get("REMOTE_ADDR", "")
