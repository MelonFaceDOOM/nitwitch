from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.votes import apply_vote

from .models import Article, ArticleComment, ArticleCommentAmbiguityVote

A, B = '198.51.100.1', '198.51.100.2'


def _comment():
    article = Article.objects.create(title='t', author='a', article_text='x', article_text_formatted='x')
    return ArticleComment.objects.create(article=article, comment_text='c', ip_address='203.0.113.1')


def _ambiguity(comment):
    comment.refresh_from_db()
    return comment.ambiguity


class ApplyVoteTests(TestCase):
    """One vote per IP; the count always equals the votes on record."""

    def setUp(self):
        self.comment = _comment()

    def vote(self, ip, vote_type):
        apply_vote(self.comment, ArticleCommentAmbiguityVote, ip, vote_type)

    def test_two_ips_vote_independently(self):
        # Used to fail: the lookup ignored the IP, so B's vote found A's.
        self.vote(A, 'increase')
        self.vote(B, 'decrease')
        self.assertEqual(ArticleCommentAmbiguityVote.objects.count(), 2)
        self.assertEqual(_ambiguity(self.comment), 0)
        self.vote(B, 'remove_decrease')
        self.assertEqual(_ambiguity(self.comment), 1)
        self.assertEqual(ArticleCommentAmbiguityVote.objects.get().ip_address, A)

    def test_repeat_is_a_no_op(self):
        self.vote(A, 'increase')
        self.vote(A, 'increase')
        self.assertEqual(_ambiguity(self.comment), 1)

    def test_switch(self):
        self.vote(A, 'increase')
        self.vote(A, 'decrease')
        self.assertEqual(_ambiguity(self.comment), -1)
        self.assertEqual(ArticleCommentAmbiguityVote.objects.get().vote_type, 'decrease')

    def test_remove_without_vote_creates_nothing(self):
        # Used to create a phantom 'increase' vote with no count change.
        self.vote(A, 'remove_increase')
        self.assertFalse(ArticleCommentAmbiguityVote.objects.exists())
        self.assertEqual(_ambiguity(self.comment), 0)

    def test_remove_wrong_kind_is_ignored(self):
        self.vote(A, 'increase')
        self.vote(A, 'remove_decrease')
        self.assertEqual(_ambiguity(self.comment), 1)

    def test_bad_type(self):
        with self.assertRaises(ValueError):
            self.vote(A, 'explode')

    def test_admin_delete_undoes_count_once(self):
        # accounts.delete_object used to undo the count twice.
        self.vote(A, 'increase')
        self.vote(B, 'increase')
        admin = get_user_model().objects.create_user('admin', 'admin@example.com', 'pw', is_staff=True)
        self.client.force_login(admin)
        vote = ArticleCommentAmbiguityVote.objects.get(ip_address=A)
        response = self.client.post(
            reverse('delete_object'),
            {'object_type': 'ArticleCommentAmbiguityVote', 'object_id': vote.id},
            content_type='application/json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(_ambiguity(self.comment), 1)

    def test_admin_delete_requires_csrf(self):
        from django.test import Client
        admin = get_user_model().objects.create_user('admin', 'admin@example.com', 'pw', is_staff=True)
        client = Client(enforce_csrf_checks=True)
        client.force_login(admin)
        response = client.post(reverse('delete_object'), {'object_type': 'ArticleComment', 'object_id': self.comment.id},
                               content_type='application/json')
        self.assertEqual(response.status_code, 403)
        self.assertTrue(ArticleComment.objects.filter(pk=self.comment.pk).exists())


@override_settings(GUARD_CLIENT_IP_HEADER='X-Real-IP')
class VoteEndpointTests(TestCase):
    def setUp(self):
        self.comment = _comment()
        self.url = reverse('articles:article_comment_ambiguity_vote')

    def post(self, data, ip=A):
        return self.client.post(self.url, data, HTTP_X_REAL_IP=ip)

    def test_vote(self):
        response = self.post({'vote_type': 'increase', 'ambiguity_object_id': self.comment.id})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(ArticleCommentAmbiguityVote.objects.get().ip_address, A)

    def test_bad_input_is_4xx_not_500(self):
        self.assertEqual(self.post({'vote_type': 'increase', 'ambiguity_object_id': 'abc'}).status_code, 400)
        self.assertEqual(self.post({'vote_type': 'increase', 'ambiguity_object_id': 999999}).status_code, 404)
        self.assertEqual(self.post({'vote_type': 'x', 'ambiguity_object_id': self.comment.id}).status_code, 400)

    def test_banned_ip_gets_403_not_500(self):
        from accounts.models import BannedIP
        BannedIP.objects.create(ip_address=A)
        response = self.post({'vote_type': 'increase', 'ambiguity_object_id': self.comment.id})
        self.assertEqual(response.status_code, 403)
