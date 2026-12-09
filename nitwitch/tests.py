from django.contrib.auth import get_user_model
from django.template.loader import render_to_string
from django.test import TestCase
from django.urls import reverse

from articles.models import Article
from photoalbums.models import PhotoAlbum


def _article(title='Ragusa', description='A poem.'):
    return Article.objects.create(title=title, author='melon', description=description,
                                  article_text='x', article_text_formatted='<p>x</p>')


class HeaderTests(TestCase):
    """The site header: every section linked, the current one marked."""

    def test_links_every_section_and_log_in(self):
        response = self.client.get(reverse('index'))
        for name in ('articles:index', 'photoalbums:index', 'movienights:index', 'wordbrowser:index',
                     'account_login'):
            self.assertContains(response, f'href="{reverse(name)}"')
        self.assertContains(response, 'id="paper-toggle"')

    def test_marks_the_current_section(self):
        response = self.client.get(reverse('articles:index'))
        self.assertContains(response, f'href="{reverse("articles:index")}" aria-current="true"', html=False)
        self.assertEqual(response.content.decode().count('aria-current'), 1)

    def test_home_marks_no_section(self):
        self.assertNotContains(self.client.get(reverse('index')), 'aria-current')

    def test_signed_in_users_get_log_out(self):
        user = get_user_model().objects.create_user(username='u', email='u@example.com', password='pw')
        self.client.force_login(user)
        response = self.client.get(reverse('index'))
        self.assertContains(response, f'href="{reverse("account_logout")}"')
        self.assertNotContains(response, f'href="{reverse("account_login")}"')


class HomeTests(TestCase):
    def test_lists_writing_and_albums_newest_first_with_kind_and_date(self):
        _article('Old')
        PhotoAlbum.objects.create(title='Trip', author='melon', description='d')
        response = self.client.get(reverse('index'))
        body = response.content.decode()
        self.assertLess(body.index('Trip'), body.index('Old'))
        self.assertContains(response, 'Pics · ')
        self.assertContains(response, 'Writing · ')
        self.assertContains(response, f'href="{reverse("photoalbums:photoalbum", args=["Trip"])}"')

    def test_empty(self):
        self.assertContains(self.client.get(reverse('index')), 'Nothing here yet.')


class TitleTests(TestCase):
    """Each page names itself in the browser tab and in link previews."""

    def test_titles(self):
        _article()
        for url, title in [
            (reverse('index'), '<title>Nitwitch</title>'),
            (reverse('articles:index'), '<title>Writing — Nitwitch</title>'),
            (reverse('articles:article', args=['Ragusa']), '<title>Ragusa — Nitwitch</title>'),
            (reverse('photoalbums:index'), '<title>Pics — Nitwitch</title>'),
            (reverse('account_login'), '<title>Log in — Nitwitch</title>'),
            (reverse('account_signup'), '<title>Sign up — Nitwitch</title>'),
        ]:
            with self.subTest(url=url):
                self.assertContains(self.client.get(url), title)

    def test_article_preview_tags(self):
        _article()
        response = self.client.get(reverse('articles:article', args=['Ragusa']))
        self.assertContains(response, '<meta name="description" content="A poem.">')
        self.assertContains(response, '<meta property="og:title" content="Ragusa">')
        self.assertContains(response, '<meta property="og:type" content="article">')
        self.assertContains(response, 'content="http://testserver/articles/Ragusa/"')

    def test_article_shows_date_without_clock_time(self):
        article = _article()
        response = self.client.get(reverse('articles:article', args=['Ragusa']))
        self.assertContains(response, f'{article.pub_date:%Y-%m-%d}')
        self.assertNotContains(response, 'a.m.')
        self.assertNotContains(response, 'p.m.')


class ErrorPageTests(TestCase):
    def test_404_is_the_site_page(self):
        # The test runner sets DEBUG = False, so this is the page visitors get.
        response = self.client.get('/no-such-page/')
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, 'Nothing here', status_code=404)
        self.assertContains(response, 'class="nw-head"', status_code=404)

    def test_500_renders_with_no_request_or_context(self):
        # Django's server_error view renders the template with an empty context.
        html = render_to_string('500.html')
        self.assertIn('Something went wrong', html)
        self.assertIn('Log in', html)
