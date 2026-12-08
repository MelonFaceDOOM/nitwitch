"""The one place that decides a request's client IP.

Behind nginx, ``REMOTE_ADDR`` is nginx itself (or empty, over a unix socket),
so every visitor would share one address: one ban would block everyone and
per-IP limits would be site-wide. Set ``TRUSTED_CLIENT_IP_HEADER`` (env, read
in settings) to the header *your own proxy* sets, e.g. ``X-Real-IP`` with
nginx's ``proxy_set_header X-Real-IP $remote_addr;`` or ``CF-Connecting-IP``
behind Cloudflare. Never trust a header the proxy does not overwrite: a
client could then pick its own address.
"""

import ipaddress

from django.conf import settings


def _header_meta_key(header):
    return 'HTTP_' + header.strip().upper().replace('-', '_')


def _valid(value):
    value = (value or '').strip()
    if not value:
        return None
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        return None


def client_ip(request):
    """The client's IP address as a normalised string, or None if unknown."""
    header = getattr(settings, 'GUARD_CLIENT_IP_HEADER', None)
    if header:
        raw = request.META.get(_header_meta_key(header), '')
        # X-Forwarded-For style lists: the last entry is the one our proxy
        # appended; earlier ones were supplied by the client.
        ip = _valid(raw.split(',')[-1]) if raw else None
        if ip:
            return ip
    return _valid(request.META.get('REMOTE_ADDR'))
