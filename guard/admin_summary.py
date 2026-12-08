"""What the admin page shows about rate limiting."""

from datetime import timedelta

from django.db.models import F
from django.utils import timezone

from .models import RateBucket


def recent_limited(hours=24, limit=100):
    """Counters that went over their limit in the last ``hours``, worst first."""
    since = timezone.now() - timedelta(hours=hours)
    return list(
        RateBucket.objects
        .filter(last_hit__gte=since, hits__gt=F('limit'))
        .order_by('-last_hit')[:limit]
    )
