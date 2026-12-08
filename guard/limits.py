"""Site-wide rate limits and IP bans, shared by every gunicorn worker.

Counters live in Postgres (``guard_ratebucket``), so a limit holds however
many worker processes serve the site. Every limited view goes through
``rate_limit``:

    @rate_limit('comment')
    def submit_article_comment(request, article_id): ...

The rates for each scope are in ``DEFAULT_RATES`` below; override any of them
with ``GUARD_RATES = {'comment': '3/10m,20/d'}`` in settings. Set
``GUARD_ENABLED = False`` to switch counting off (bans still apply).

A rate is ``<count>/<period>``; the period is a number (default 1) and a unit
of ``s``, ``m``, ``h`` or ``d``: ``5/10m`` is five per ten minutes. Several
rates are separated by commas and all must hold. Windows are fixed (they start
on multiples of their length), which is simple and good enough here.
"""

import functools
import math
import re
from datetime import datetime, timezone as dt_timezone

from django.conf import settings
from django.db import connection
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import render
from django.utils import timezone

from accounts.models import is_ip_banned

from .ip import client_ip
from .models import RateBucket

DEFAULT_RATES = {
    # Anonymous comments on articles, albums and images (each IP).
    'comment': '5/10m,30/d',
    # Ambiguity votes on images and comments (each IP).
    'vote': '60/h,300/d',
    # Movienights writes (each Discord user): suggest, rate, review, ...
    'movienights_write': '30/m,500/d',
    # Discord OAuth round trips (each IP): each one calls Discord's API.
    'oauth': '20/10m',
    # Rare words browser JSON (each IP): reading sentences costs some CPU.
    'rarewords_api': '600/10m,3000/d',
}

_RATE_RE = re.compile(r'^\s*(\d+)\s*/\s*(\d*)\s*([smhd])\s*$')
_UNIT_SECONDS = {'s': 1, 'm': 60, 'h': 3600, 'd': 86400}


def parse_rates(spec):
    """``'5/10m,30/d'`` -> ``[(5, 600), (30, 86400)]``."""
    rates = []
    for part in spec.split(','):
        if not part.strip():
            continue
        m = _RATE_RE.match(part)
        if not m:
            raise ValueError(f'bad rate {part!r}: expected like "5/10m"')
        count, mult, unit = m.groups()
        rates.append((int(count), int(mult or 1) * _UNIT_SECONDS[unit]))
    return rates


def rates_for(scope):
    spec = getattr(settings, 'GUARD_RATES', {}).get(scope) or DEFAULT_RATES.get(scope)
    if spec is None:
        raise KeyError(f'no rate configured for scope {scope!r}')
    return parse_rates(spec)


def _window_start(now, seconds):
    epoch = int(now.timestamp())
    return datetime.fromtimestamp(epoch - epoch % seconds, tz=dt_timezone.utc)


def hit(key, limit, seconds, now=None):
    """Count one hit on ``key`` in the current window; return the new count.

    One atomic statement, so concurrent workers never lose a count."""
    now = now or timezone.now()
    start = _window_start(now, seconds)
    table = RateBucket._meta.db_table
    q = connection.ops.quote_name
    sql = (
        f'INSERT INTO {q(table)} ({q("key")}, {q("window_start")}, {q("hits")}, {q("limit")}, {q("last_hit")}) '
        f'VALUES (%s, %s, 1, %s, %s) '
        f'ON CONFLICT ({q("key")}, {q("window_start")}) DO UPDATE SET '
        f'{q("hits")} = {q(table)}.{q("hits")} + 1, '
        f'{q("limit")} = EXCLUDED.{q("limit")}, '
        f'{q("last_hit")} = EXCLUDED.{q("last_hit")} '
        f'RETURNING {q("hits")}'
    )
    with connection.cursor() as cursor:
        cursor.execute(sql, [key, start, limit, now])
        return cursor.fetchone()[0]


def check(scope, who, now=None):
    """Count a hit for ``who`` in ``scope`` against every rate of the scope.

    Returns None when allowed, or the number of seconds until the exceeded
    window resets (for a ``Retry-After`` header)."""
    if not getattr(settings, 'GUARD_ENABLED', True):
        return None
    now = now or timezone.now()
    retry_after = None
    for limit, seconds in rates_for(scope):
        count = hit(f'{scope}:{who}:{seconds}', limit, seconds, now)
        if count > limit:
            reset = _window_start(now, seconds).timestamp() + seconds
            wait = max(1, math.ceil(reset - now.timestamp()))
            retry_after = max(retry_after or 0, wait)
    return retry_after


def too_many_requests(request, retry_after=None, as_json=False):
    if as_json:
        response = JsonResponse(
            {'status': 'error', 'message': 'Too many requests. Try again later.'}, status=429)
    else:
        response = render(request, '429.html', status=429)
    if retry_after:
        response['Retry-After'] = str(retry_after)
    return response


def forbidden(request, as_json=False):
    if as_json:
        return JsonResponse({'status': 'error', 'message': 'Forbidden.'}, status=403)
    return HttpResponseForbidden('Forbidden.')


def _who(request, key):
    if key == 'global':
        return 'all'
    if callable(key):
        who = key(request)
        if who is not None:
            return str(who)
    elif key != 'ip':
        raise ValueError(f"key must be 'ip', 'global' or a callable, not {key!r}")
    return client_ip(request) or 'unknown'


def rate_limit(scope, key='ip', methods=('POST',), check_ban=True, as_json=False):
    """Limit a view to the rates configured for ``scope``.

    ``key``: ``'ip'`` (default), ``'global'`` (one counter for everyone), or a
    callable ``request -> str | None``; None falls back to the IP.
    ``methods``: only these methods are counted; None counts every method.
    ``check_ban``: refuse IPs in ``accounts.BannedIP`` with 403 first.
    ``as_json``: answer refusals with JSON (for fetch() callers).
    """
    rates_for(scope)  # fail at import time on a typo'd scope

    def decorator(view):
        @functools.wraps(view)
        def wrapped(request, *args, **kwargs):
            if methods is None or request.method in methods:
                if check_ban:
                    ip = client_ip(request)
                    if ip and is_ip_banned(ip):
                        return forbidden(request, as_json)
                retry_after = check(scope, _who(request, key))
                if retry_after is not None:
                    return too_many_requests(request, retry_after, as_json)
            return view(request, *args, **kwargs)
        return wrapped
    return decorator
