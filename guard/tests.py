from datetime import datetime, timedelta, timezone as dt_timezone
from io import StringIO

from django.core.management import call_command
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from accounts.models import BannedIP
from articles.models import Article, ArticleComment

from .ip import client_ip
from .limits import check, hit, parse_rates, rate_limit
from .models import RateBucket

RF = RequestFactory()


class ClientIpTests(SimpleTestCase):
    def test_remote_addr_without_header_setting(self):
        request = RF.get('/', REMOTE_ADDR='203.0.113.9', HTTP_X_REAL_IP='198.51.100.1')
        with self.settings(GUARD_CLIENT_IP_HEADER=None):
            self.assertEqual(client_ip(request), '203.0.113.9')

    def test_trusted_header_wins(self):
        request = RF.get('/', REMOTE_ADDR='127.0.0.1', HTTP_X_REAL_IP='198.51.100.1')
        with self.settings(GUARD_CLIENT_IP_HEADER='X-Real-IP'):
            self.assertEqual(client_ip(request), '198.51.100.1')

    def test_forwarded_for_takes_entry_our_proxy_appended(self):
        request = RF.get('/', REMOTE_ADDR='127.0.0.1',
                         HTTP_X_FORWARDED_FOR='6.6.6.6, 198.51.100.7')
        with self.settings(GUARD_CLIENT_IP_HEADER='X-Forwarded-For'):
            self.assertEqual(client_ip(request), '198.51.100.7')

    def test_garbage_header_falls_back(self):
        request = RF.get('/', REMOTE_ADDR='203.0.113.9', HTTP_X_REAL_IP='not-an-ip')
        with self.settings(GUARD_CLIENT_IP_HEADER='X-Real-IP'):
            self.assertEqual(client_ip(request), '203.0.113.9')

    def test_unix_socket_gives_none(self):
        request = RF.get('/', REMOTE_ADDR='')
        with self.settings(GUARD_CLIENT_IP_HEADER=None):
            self.assertIsNone(client_ip(request))

    def test_ipv6_normalised(self):
        request = RF.get('/', REMOTE_ADDR='2001:DB8:0:0::1')
        with self.settings(GUARD_CLIENT_IP_HEADER=None):
            self.assertEqual(client_ip(request), '2001:db8::1')


class ParseRatesTests(SimpleTestCase):
    def test_forms(self):
        self.assertEqual(parse_rates('5/10m, 30/d'), [(5, 600), (30, 86400)])
        self.assertEqual(parse_rates('1/s'), [(1, 1)])
        self.assertEqual(parse_rates('2/3h'), [(2, 10800)])

    def test_bad(self):
        with self.assertRaises(ValueError):
            parse_rates('5 per minute')

    def test_unknown_scope_fails_at_decoration(self):
        with self.assertRaises(KeyError):
            rate_limit('no-such-scope')


NOW = datetime(2026, 12, 7, 12, 0, 30, tzinfo=dt_timezone.utc)


class CounterTests(TestCase):
    def test_hit_counts_up_within_window(self):
        self.assertEqual(hit('t:a:60', 5, 60, NOW), 1)
        self.assertEqual(hit('t:a:60', 5, 60, NOW + timedelta(seconds=20)), 2)
        self.assertEqual(RateBucket.objects.get().hits, 2)

    def test_new_window_restarts(self):
        hit('t:a:60', 5, 60, NOW)
        self.assertEqual(hit('t:a:60', 5, 60, NOW + timedelta(seconds=40)), 1)

    def test_keys_are_separate(self):
        hit('t:a:60', 5, 60, NOW)
        self.assertEqual(hit('t:b:60', 5, 60, NOW), 1)

    @override_settings(GUARD_RATES={'comment': '2/m,3/h'})
    def test_check_blocks_over_any_rate_with_retry_after(self):
        self.assertIsNone(check('comment', 'x', NOW))
        self.assertIsNone(check('comment', 'x', NOW))
        # third in the minute: over 2/m; resets at 12:01:00, 30 s away
        self.assertEqual(check('comment', 'x', NOW), 30)
        # next minute: 2/m is fine again but 3/h is now exceeded
        later = NOW + timedelta(minutes=1)
        self.assertEqual(check('comment', 'x', later), 3600 - 90)

    @override_settings(GUARD_ENABLED=False)
    def test_disabled(self):
        for _ in range(100):
            self.assertIsNone(check('comment', 'x', NOW))
        self.assertFalse(RateBucket.objects.exists())

    def test_cleanup_command(self):
        hit('t:a:60', 5, 60, NOW - timedelta(days=10))
        hit('t:a:60', 5, 60)
        call_command('guard_cleanup', stdout=StringIO())
        self.assertEqual(RateBucket.objects.count(), 1)


def _ok(request):
    return HttpResponse('ok')


@override_settings(GUARD_CLIENT_IP_HEADER=None, GUARD_RATES={'comment': '2/h'})
class DecoratorTests(TestCase):
    def post(self, view, ip='203.0.113.9', **extra):
        return view(RF.post('/', REMOTE_ADDR=ip, **extra))

    def test_limits_per_ip(self):
        view = rate_limit('comment')(_ok)
        self.assertEqual(self.post(view).status_code, 200)
        self.assertEqual(self.post(view).status_code, 200)
        response = self.post(view)
        self.assertEqual(response.status_code, 429)
        self.assertIn('Retry-After', response)
        self.assertEqual(self.post(view, ip='203.0.113.10').status_code, 200)

    def test_get_not_counted_by_default(self):
        view = rate_limit('comment')(_ok)
        for _ in range(5):
            self.assertEqual(view(RF.get('/', REMOTE_ADDR='203.0.113.9')).status_code, 200)

    def test_global_key(self):
        view = rate_limit('comment', key='global')(_ok)
        self.post(view, ip='203.0.113.1')
        self.post(view, ip='203.0.113.2')
        self.assertEqual(self.post(view, ip='203.0.113.3').status_code, 429)

    def test_callable_key_falls_back_to_ip(self):
        view = rate_limit('comment', key=lambda r: r.POST.get('user'))(_ok)
        for _ in range(2):
            self.assertEqual(view(RF.post('/', {'user': 'u1'}, REMOTE_ADDR='203.0.113.9')).status_code, 200)
        # same user from another IP: still limited, because the key is the user
        self.assertEqual(view(RF.post('/', {'user': 'u1'}, REMOTE_ADDR='203.0.113.50')).status_code, 429)
        self.assertEqual(view(RF.post('/', {'user': 'u2'}, REMOTE_ADDR='203.0.113.50')).status_code, 200)
        # no user at all: counted by IP
        view(RF.post('/', REMOTE_ADDR='203.0.113.9'))
        self.assertTrue(RateBucket.objects.filter(key__startswith='comment:203.0.113.9:').exists())

    def test_banned_ip_forbidden(self):
        BannedIP.objects.create(ip_address='203.0.113.9')
        view = rate_limit('comment')(_ok)
        self.assertEqual(self.post(view).status_code, 403)
        self.assertEqual(rate_limit('comment', as_json=True)(_ok)(
            RF.post('/', REMOTE_ADDR='203.0.113.9')).status_code, 403)

    def test_json_refusal(self):
        view = rate_limit('comment', as_json=True)(_ok)
        self.post(view)
        self.post(view)
        response = self.post(view)
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response['Content-Type'], 'application/json')


@override_settings(GUARD_CLIENT_IP_HEADER='X-Real-IP', GUARD_RATES={'comment': '2/h'})
class CommentEndpointTests(TestCase):
    def setUp(self):
        self.article = Article.objects.create(title='t', author='a', article_text='x', article_text_formatted='x')
        self.url = reverse('articles:submit_article_comment', args=(self.article.id,))

    def comment(self, text='hello', ip='198.51.100.1'):
        return self.client.post(self.url, {'article_comment_text': text}, HTTP_X_REAL_IP=ip)

    def test_stores_real_client_ip_and_limits(self):
        self.assertEqual(self.comment().status_code, 302)
        self.assertEqual(ArticleComment.objects.get().ip_address, '198.51.100.1')
        self.comment()
        self.assertEqual(self.comment().status_code, 429)
        self.assertEqual(ArticleComment.objects.count(), 2)

    def test_empty_and_overlong_rejected(self):
        self.comment(text='   ')
        self.comment(text='x' * 401, ip='198.51.100.2')
        self.assertFalse(ArticleComment.objects.exists())

    def test_get_not_allowed(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)


class ManagePageTests(TestCase):
    def test_lists_keys_over_their_limit(self):
        from django.contrib.auth import get_user_model
        hit('comment:203.0.113.9:600', 1, 600)
        hit('comment:203.0.113.9:600', 1, 600)   # over
        hit('vote:203.0.113.8:3600', 5, 3600)    # under
        admin = get_user_model().objects.create_user('admin', 'admin@example.com', 'pw', is_staff=True)
        self.client.force_login(admin)
        response = self.client.get(reverse('manage'))
        self.assertContains(response, '203.0.113.9')
        self.assertContains(response, '2 / 1')
        self.assertContains(response, '10m')
        self.assertNotContains(response, '203.0.113.8')
