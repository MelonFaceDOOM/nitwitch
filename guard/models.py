import ipaddress

from django.db import models


class RateBucket(models.Model):
    """One counter: how many times ``key`` was hit in the window starting at
    ``window_start``. Rows are written only by ``guard.limits.hit`` (an atomic
    upsert) and removed by ``manage.py guard_cleanup``.

    ``key`` is ``<scope>:<who>:<window seconds>``, e.g. ``comment:203.0.113.9:600``.
    ``limit`` is the limit in force at the last hit, so the admin page can list
    the keys that went over it.
    """
    key = models.CharField(max_length=200)
    window_start = models.DateTimeField()
    hits = models.PositiveIntegerField(default=0)
    limit = models.PositiveIntegerField(default=0)
    last_hit = models.DateTimeField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['key', 'window_start'], name='guard_ratebucket_key_window'),
        ]
        indexes = [models.Index(fields=['window_start'], name='guard_ratebucket_window')]

    @property
    def scope(self):
        return self.key.split(':', 1)[0]

    @property
    def who(self):
        # Between the first and the last colon: IPv6 addresses contain colons.
        return self.key.split(':', 1)[1].rsplit(':', 1)[0]

    @property
    def window_seconds(self):
        return int(self.key.rsplit(':', 1)[1])

    @property
    def who_is_ip(self):
        try:
            ipaddress.ip_address(self.who)
            return True
        except ValueError:
            return False

    @property
    def window_label(self):
        seconds = self.window_seconds
        for unit, size in (('d', 86400), ('h', 3600), ('m', 60)):
            if seconds % size == 0:
                return f'{seconds // size}{unit}'
        return f'{seconds}s'

    def __str__(self):
        return f'{self.key} @ {self.window_start:%Y-%m-%d %H:%M}: {self.hits}/{self.limit}'
