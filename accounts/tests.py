"""Sign-up, log-in, log-out and password-reset flows (django-allauth), plus the
rate limits that keep them from being used to spam email through SES."""

import re
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

User = get_user_model()
PASSWORD = 'correct-horse-battery-9'


class AuthTestCase(TestCase):
    def setUp(self):
        # Rate-limit counters live in the cache; start every test from zero.
        cache.clear()

    def signup(self, email, password=PASSWORD, password2=None):
        return self.client.post(reverse('account_signup'), {
            'email': email,
            'password1': password,
            'password2': password if password2 is None else password2,
        })

    def make_user(self, email='alice@example.com', verified=True):
        from allauth.account.models import EmailAddress
        user = User.objects.create_user(username=email.split('@')[0], email=email, password=PASSWORD)
        EmailAddress.objects.create(user=user, email=email, primary=True, verified=verified)
        return user


@override_settings(ACCOUNT_EMAIL_VERIFICATION='none')
class DevSignupTests(AuthTestCase):
    def test_pages_render(self):
        for name in ('account_signup', 'account_login', 'account_reset_password'):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)

    def test_signup_logs_in(self):
        response = self.signup('bob@example.com')
        self.assertRedirects(response, reverse('index'), fetch_redirect_response=False)
        user = User.objects.get(email='bob@example.com')
        self.assertEqual(int(self.client.session['_auth_user_id']), user.pk)

    def test_signup_requires_matching_passwords(self):
        response = self.signup('bob@example.com', password2='something-else-9')
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(email='bob@example.com').exists())

    def test_signup_grants_admin_only_in_dev(self):
        with patch('accounts.signals.config.DEV', True):
            self.signup('dev@example.com')
        self.client.logout()
        with patch('accounts.signals.config.DEV', False):
            self.signup('prod@example.com')
        self.assertTrue(User.objects.get(email='dev@example.com').is_staff)
        self.assertFalse(User.objects.get(email='prod@example.com').is_staff)

    def test_login_and_logout(self):
        user = self.make_user()
        response = self.client.post(reverse('account_login'), {
            'login': 'alice@example.com', 'password': PASSWORD,
        })
        self.assertRedirects(response, reverse('index'), fetch_redirect_response=False)
        self.assertEqual(int(self.client.session['_auth_user_id']), user.pk)

        response = self.client.post(reverse('account_logout'))
        self.assertRedirects(response, reverse('index'), fetch_redirect_response=False)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_login_wrong_password(self):
        self.make_user()
        response = self.client.post(reverse('account_login'), {
            'login': 'alice@example.com', 'password': 'nope',
        })
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)


class PasswordResetTests(AuthTestCase):
    def test_reset_password_end_to_end(self):
        self.make_user()
        response = self.client.post(reverse('account_reset_password'), {'email': 'alice@example.com'})
        self.assertRedirects(response, reverse('account_reset_password_done'), fetch_redirect_response=False)
        self.assertEqual(len(mail.outbox), 1)

        link = re.search(r'https?://\S+/accounts/password/reset/key/\S+/', mail.outbox[0].body).group(0)
        path = link.split('://', 1)[1].split('/', 1)[1]
        response = self.client.get('/' + path, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context.get('token_fail'))
        self.assertContains(response, 'Choose a New Password')

        new_password = 'another-horse-battery-7'
        response = self.client.post(response.redirect_chain[-1][0], {
            'password1': new_password, 'password2': new_password,
        })
        self.assertRedirects(response, reverse('account_reset_password_from_key_done'),
                             fetch_redirect_response=False)
        self.assertTrue(self.client.login(username='alice', password=new_password))


@override_settings(ACCOUNT_EMAIL_VERIFICATION='mandatory')
class ProdSignupTests(AuthTestCase):
    def test_signup_sends_confirmation_and_blocks_login(self):
        response = self.signup('carol@example.com')
        self.assertRedirects(response, reverse('account_email_verification_sent'),
                             fetch_redirect_response=False)
        self.assertEqual(len(mail.outbox), 1)
        self.assertNotIn('_auth_user_id', self.client.session)

        link = re.search(r'https?://\S+/accounts/confirm-email/\S+/', mail.outbox[0].body).group(0)
        path = '/' + link.split('://', 1)[1].split('/', 1)[1]
        self.assertEqual(self.client.get(path).status_code, 200)
        self.client.post(path)
        response = self.client.post(reverse('account_login'), {
            'login': 'carol@example.com', 'password': PASSWORD,
        })
        self.assertRedirects(response, reverse('index'), fetch_redirect_response=False)


class RateLimitTests(AuthTestCase):
    def test_password_reset_is_rate_limited(self):
        self.make_user()
        statuses = [
            self.client.post(reverse('account_reset_password'), {'email': 'alice@example.com'}).status_code
            for _ in range(5)
        ]
        self.assertEqual(statuses[:3], [302, 302, 302])
        self.assertEqual(statuses[3:], [429, 429])
        self.assertEqual(len(mail.outbox), 3)

    @override_settings(ACCOUNT_EMAIL_VERIFICATION='mandatory')
    def test_signup_is_rate_limited(self):
        statuses = [self.signup(f'user{i}@example.com').status_code for i in range(5)]
        self.assertEqual(statuses[:3], [302, 302, 302])
        self.assertEqual(statuses[3:], [429, 429])
        self.assertEqual(User.objects.count(), 3)

    def test_failed_logins_are_rate_limited(self):
        self.make_user()
        for _ in range(5):
            self.client.post(reverse('account_login'), {'login': 'alice@example.com', 'password': 'nope'})
        # Even the right password is refused once the email is locked out.
        response = self.client.post(reverse('account_login'), {
            'login': 'alice@example.com', 'password': PASSWORD,
        })
        self.assertNotIn('_auth_user_id', self.client.session)
        self.assertContains(response, 'Too many failed login attempts')

    def test_rate_limited_page_uses_site_template(self):
        self.make_user()
        for _ in range(3):
            self.client.post(reverse('account_reset_password'), {'email': 'alice@example.com'})
        response = self.client.post(reverse('account_reset_password'), {'email': 'alice@example.com'})
        self.assertEqual(response.status_code, 429)
        self.assertContains(response, 'Too Many Requests', status_code=429)


class RateLimitSettingsTests(SimpleTestCase):
    def test_one_rate_per_kind_per_action(self):
        # allauth < 65.20 (all the server's Python 3.10 can run) keeps every
        # rate of one kind in a single counter, double-counting requests.
        from django.conf import settings
        for action, spec in settings.ACCOUNT_RATE_LIMITS.items():
            kinds = [rate.strip().rsplit('/', 1)[-1] for rate in spec.split(',')]
            self.assertEqual(len(kinds), len(set(kinds)), f'{action}: {spec}')
