from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from guard.models import RateBucket


class Command(BaseCommand):
    help = 'Delete rate-limit counters whose windows ended long ago. Run daily (cron or a systemd timer).'

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=3,
                            help='keep counters from the last N days (default 3; the longest window is 1 day)')

    def handle(self, *args, days, **options):
        cutoff = timezone.now() - timedelta(days=days)
        deleted, _ = RateBucket.objects.filter(window_start__lt=cutoff).delete()
        self.stdout.write(f'deleted {deleted} rate-limit counters older than {days} days')
