"""Tests for the rare words browser, against a small library built here."""

import importlib.util
import json
import os
import tempfile
import unittest
from unittest import mock
from types import SimpleNamespace

from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from . import library, wordpage

HAVE_RAREWORDS = importlib.util.find_spec('rarewords') is not None


def _section(title, *paragraphs):
    return SimpleNamespace(title=title, paragraphs=list(paragraphs), headings=set(), foreign={})


def _book(title, author, rights, *sections):
    return SimpleNamespace(title=title, author=author, language='en', rights=rights, sections=list(sections))


def _at(paragraphs, para, word, nth=0, section=0):
    """The stored place of the nth `word` in paragraph `para`."""
    start = -1
    for _ in range(nth + 1):
        start = paragraphs[para].index(word, start + 1)
    return {'section': section, 'para': para, 'start': start, 'end': start + len(word)}


def _word(lemma, places, known=0.4, gloss='a gloss', definition=None, **extra):
    return {
        'lemma': lemma, 'gloss': gloss, 'labels': extra.get('labels', []), 'senses': 1, 'dated_senses': 0,
        'named_entity': False, 'built_from': extra.get('built_from'), 'count': len(places), 'zipf': 1.5,
        'known': known, 'known_source': 'prevalence', 'kind': 'word', 'in_dict': True,
        'forms': extra.get('forms', {lemma: len(places)}), 'occurrences': places, 'definition': definition,
        'meanings': extra.get('meanings'),
    }


def _result(**lists):
    return {'stats': {'tokens': 1000, 'chars': 5000}, 'names': {}, **lists}


MOBY = [
    'Call me Ishmael. The leviathan swam past the ship. Nobody spoke.',
    'A note from the Project Gutenberg volunteers mentions the leviathan here.',
    'At dusk the Leviathans rose, and the crew gave chase.',
]
POEMS = ['Hope is the thing with feathers, a gossamer thing.']


def build_library(path):
    from rarewords.store import Store

    with Store(path) as store:
        store.save('herman-melville_moby-dick', _book(
            'Moby Dick; Or, The Whale', 'Herman Melville',
            'Standard Ebooks: CC0', _section('Chapter 1', *MOBY),
        ), _result(
            words=[
                _word('leviathan', [_at(MOBY, 0, 'leviathan'), _at(MOBY, 1, 'leviathan'), _at(MOBY, 2, 'Leviathans')],
                      known=0.6, definition={'n': 1, 'pos': 'noun', 'gloss': 'a sea monster', 'of': None,
                                             'sure': True, 'at': 1},
                      meanings={'state': 'all', 'judged': 3, 'none': [], 'unsure': [2], 'list': [
                          {'n': 1, 'pos': 'noun', 'gloss': 'a sea monster', 'uses': [0, 1]},
                          {'n': 2, 'pos': 'noun', 'gloss': 'anything very large', 'uses': [2]},
                      ]}),
                _word('ishmael', [_at(MOBY, 0, 'Ishmael')], known=0.9),
                _word('dusk', [_at(MOBY, 2, 'dusk')], known=None, gloss='twilight'),
            ],
            phrases=[_word('gave chase', [_at(MOBY, 2, 'gave chase')], known=0.7)],
            unknown=[_word('nobody', [_at(MOBY, 0, 'Nobody')], known=None)],
            senses=[{'lemma': 'crew', 'meaning': 'a band of people', 'count': 1, 'uses': 1, 'checked': 1,
                     'forms': {'crew': 1}, 'occurrences': [_at(MOBY, 2, 'crew')],
                     'by_meaning': [{'meaning': 'a band of people', 'uses': [0]}]}],
        ), source='standard-ebooks')
        for slug, author in (('dickinson_poems', 'Emily Dickinson'), ('keats_poems', 'John Keats'),
                             ('keats_poems-copy', 'John Keats')):
            store.save(slug, _book('Poems', author, 'Public domain in the USA.', _section(None, *POEMS)),
                       _result(words=[_word('gossamer', [_at(POEMS, 0, 'gossamer')], known=0.5)]),
                       source='gutenberg')
        with store.db:
            store.db.execute("UPDATE books SET same_as = 'keats_poems' WHERE slug = 'keats_poems-copy'")
            store.db.execute("UPDATE books SET year = 1851 WHERE slug = 'herman-melville_moby-dick'")


def build_release(folder, name='test'):
    """The test library, made into a release in `folder` (as the rarewords build makes one)."""
    from rarewords.release import export

    source = os.path.join(folder, 'library.sqlite')
    build_library(source)
    release = os.path.join(folder, name)
    export(source, release, name=name, report=lambda *args: None)
    return release


class SplitTitleTests(SimpleTestCase):
    def test_splits(self):
        self.assertEqual(library.split_title('Moby Dick; Or, The Whale'), ('Moby Dick', 'Or, The Whale'))
        self.assertEqual(library.split_title("A Doll's House : a play"), ("A Doll's House", 'a play'))
        self.assertEqual(library.split_title('Jane Eyre: An Autobiography'), ('Jane Eyre', 'An Autobiography'))
        self.assertEqual(library.split_title('Emma'), ('Emma', ''))

    def test_not_inside_brackets(self):
        title = "Chambers's Dictionary (part 1 of 4: A-D)"
        self.assertEqual(library.split_title(title), (title, ''))


@unittest.skipUnless(HAVE_RAREWORDS, 'the rarewords package is not installed')
class BrowserTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.path = build_release(cls._dir.name)
        cls._settings = override_settings(RAREWORDS_LIBRARY=cls.path)
        cls._settings.enable()

    @classmethod
    def tearDownClass(cls):
        cls._settings.disable()
        library.clear_caches()
        cls._dir.cleanup()
        super().tearDownClass()

    def api(self, kind, key, name, **params):
        response = self.client.get(reverse(f'wordbrowser:api_{kind}', args=[key, name]), params)
        return response, (json.loads(response.content) if response['Content-Type'].startswith('application/json') else None)

    # ------------------------------------------------------------ books
    def test_book_records_and_copies(self):
        moby, canonical = library.find_book('moby-dick')
        self.assertTrue(canonical)
        self.assertEqual((moby['title'], moby['subtitle'], moby['year']), ('Moby Dick', 'Or, The Whale', 1851))
        # ishmael (0.9) is above the default cutoff; dusk has no score, so it always shows.
        self.assertEqual(moby['by_cutoff']['words'], {0.5: 1, 0.7: 2, 0.85: 2, 0.95: 3})
        self.assertEqual(moby['counts']['words'], 3)
        # Keats's second copy is found by its own address and its internal name, and leads to the work.
        for name in ('poems-keats-2', 'keats_poems-copy'):
            copy, canonical = library.find_book(name)
            self.assertEqual((copy['key'], canonical), ('poems-keats', False))
        self.assertEqual(library.find_book('nope'), (None, False))

    def test_rights_lines_never_name_gutenberg(self):
        self.assertIn('Standard Ebooks', library.find_book('moby-dick')[0]['rights'])
        self.assertEqual(library.find_book('poems-keats')[0]['rights'], 'Text: public domain in the USA.')

    # ------------------------------------------------------------ pages
    def test_index(self):
        response = self.client.get(reverse('wordbrowser:index'))
        overview = response.context['overview']
        self.assertEqual((overview['books'], overview['years']), (3, '1851'))
        self.assertEqual((overview['words'], overview['phrases'], overview['senses']), (4, 1, 1))
        self.assertEqual(overview['changed'], ['crew'])
        self.assertContains(response, reverse('wordbrowser:words'))
        self.assertContains(response, reverse('wordbrowser:books'))
        self.assertNotContains(response, 'keats_poems')

    def test_words_page(self):
        response = self.client.get(reverse('wordbrowser:words'))
        found = response.context['found']
        # Most books, then most uses, first; the Keats copy counts once.
        self.assertEqual([r['lemma'] for r in found['rows']], ['gossamer', 'leviathan', 'dusk', 'ishmael'])
        self.assertEqual(found['rows'][0]['books'], 2)
        self.assertContains(response, reverse('wordbrowser:word', args=['leviathan']))
        found = self.client.get(reverse('wordbrowser:words'), {'q': 'lev'}).context['found']
        self.assertEqual([r['lemma'] for r in found['rows']], ['leviathan'])
        found = self.client.get(reverse('wordbrowser:words'), {'q': 'L'}).context['found']
        self.assertEqual([r['lemma'] for r in found['rows']], ['leviathan'])
        found = self.client.get(reverse('wordbrowser:words'), {'sort': 'rarest'}).context['found']
        self.assertEqual(found['rows'][0]['lemma'], 'gossamer')
        found = self.client.get(reverse('wordbrowser:words'), {'list': 'senses'}).context['found']
        self.assertEqual(found['rows'][0]['gloss'], 'a band of people')
        found = self.client.get(reverse('wordbrowser:words'), {'list': 'nope', 'sort': 'nope', 'page': 'x'}).context['found']
        self.assertEqual((found['tab'], found['sort'], found['page']), ('words', 'books', 1))

    def test_words_paging(self):
        from . import browse
        library.clear_caches()
        self.addCleanup(library.clear_caches)
        with self.settings():
            old = browse.PAGE
            browse.PAGE = 3
            try:
                response = self.client.get(reverse('wordbrowser:words'), {'sort': 'az', 'page': 2})
            finally:
                browse.PAGE = old
        found = response.context['found']
        self.assertEqual((found['page'], found['pages'], found['first'], found['last']), (2, 2, 4, 4))
        self.assertEqual(response.context['pager']['prev'], reverse('wordbrowser:words') + '?sort=az')
        self.assertIsNone(response.context['pager']['next'])

    def test_books_page(self):
        response = self.client.get(reverse('wordbrowser:books'))
        self.assertEqual([r['key'] for r in response.context['found']['rows']], ['moby-dick', 'poems', 'poems-keats'])
        moby = response.context['found']['rows'][0]
        self.assertEqual((moby['words'], moby['phrases'], moby['senses']), (2, 1, 1))
        self.assertNotContains(response, 'keats_poems')
        found = self.client.get(reverse('wordbrowser:books'), {'q': 'keats'}).context['found']
        self.assertEqual([r['key'] for r in found['rows']], ['poems-keats'])
        found = self.client.get(reverse('wordbrowser:books'), {'written': '1800s'}).context['found']
        self.assertEqual([r['key'] for r in found['rows']], ['moby-dick'])
        found = self.client.get(reverse('wordbrowser:books'), {'sort': 'author'}).context['found']
        self.assertEqual([r['key'] for r in found['rows']], ['poems', 'moby-dick', 'poems-keats'])
        found = self.client.get(reverse('wordbrowser:books'), {'sort': 'words'}).context['found']
        self.assertEqual(found['rows'][0]['key'], 'moby-dick')

    def test_suggest(self):
        response = self.client.get(reverse('wordbrowser:api_suggest', args=['words']), {'q': ' Go '})
        data = json.loads(response.content)
        self.assertEqual((data['query'], data['total']), ('go', 1))
        self.assertEqual(data['rows'][0]['lemma'], 'gossamer')
        data = json.loads(self.client.get(reverse('wordbrowser:api_suggest', args=['books']), {'q': 'melville'}).content)
        self.assertEqual([r['key'] for r in data['rows']], ['moby-dick'])
        data = json.loads(self.client.get(reverse('wordbrowser:api_suggest', args=['words']), {'q': ''}).content)
        self.assertEqual(data['rows'], [])
        self.assertEqual(self.client.get(reverse('wordbrowser:api_suggest', args=['nope'])).status_code, 404)

    def test_word_of_the_day(self):
        import datetime

        from . import browse
        old = browse.DAY_MIN_BOOKS, browse.DAY_MAX_KNOWN
        browse.DAY_MIN_BOOKS, browse.DAY_MAX_KNOWN = 1, 0.7
        try:
            browse._pool.cache_clear()
            browse._word_of_the_day.cache_clear()
            day = browse.word_of_the_day(datetime.date(2026, 12, 10))
        finally:
            browse.DAY_MIN_BOOKS, browse.DAY_MAX_KNOWN = old
            browse._pool.cache_clear()
            browse._word_of_the_day.cache_clear()
        # gossamer (0.5) and leviathan (0.6) qualify; either way the sentence has the word marked.
        self.assertIn(day['lemma'], ('gossamer', 'leviathan'))
        self.assertEqual(day['hit'].lower().rstrip('s'), day['lemma'])
        self.assertNotIn('Gutenberg', day['before'] + day['hit'] + day['after'])

    def test_reserved_keys(self):
        self.assertTrue(library.RESERVED_KEYS >= {'words', 'books'})
        keys = {r['key'] for r in self.client.get(reverse('wordbrowser:books')).context['found']['rows']}
        self.assertFalse(keys & library.RESERVED_KEYS)

    def test_book_page(self):
        response = self.client.get(reverse('wordbrowser:book', args=['moby-dick']))
        self.assertContains(response, 'Herman Melville, 1851')
        self.assertContains(response, 'id="rw-config"')
        self.assertNotContains(response, 'Gutenberg')
        config = response.context['config']
        self.assertEqual(config['lists']['words']['count'], 3)
        self.assertEqual(config['lists']['words']['shown'], {'0.5': 1, '0.7': 2, '0.85': 2, '0.95': 3})
        self.assertEqual([t['count'] for t in response.context['tabs']], [2, 1, 1])
        self.assertEqual(set(config['lists']), {'words', 'phrases', 'senses'})
        self.assertEqual(config['urls']['word'], reverse('wordbrowser:word', args=['LEMMA']))
        self.assertNotContains(response, 'Not in the dictionary')

    def test_internal_names_redirect(self):
        response = self.client.get(reverse('wordbrowser:book', args=['herman-melville_moby-dick']))
        self.assertRedirects(response, reverse('wordbrowser:book', args=['moby-dick']), status_code=301)
        for name in ('keats_poems-copy', 'poems-keats-2'):
            response = self.client.get(reverse('wordbrowser:book', args=[name]))
            self.assertRedirects(response, reverse('wordbrowser:book', args=['poems-keats']), status_code=301)

    def test_unknown_book(self):
        self.assertEqual(self.client.get(reverse('wordbrowser:book', args=['nope'])).status_code, 404)

    def test_credits(self):
        response = self.client.get(reverse('wordbrowser:credits'))
        self.assertContains(response, 'CC BY-NC-SA 4.0')

    # ------------------------------------------------------------ word pages
    def word(self, lemma):
        return self.client.get(reverse('wordbrowser:word', args=[lemma]))

    def test_word_page_groups_uses_by_meaning(self):
        response = self.word('leviathan')
        self.assertContains(response, 'A rare word, used 3 times in 1 book, 1851, in 2 meanings.')
        self.assertContains(response, 'anything very large')
        self.assertNotContains(response, 'herman-melville_moby-dick')  # internal names stay internal
        rare = response.context['word']['rare']
        first, second = rare['groups']
        self.assertEqual((first['gloss'], first['uses'], first['num']), ('a sea monster', 2, 1))
        self.assertEqual(first['rows'][0]['note'], '2 of 3 uses')
        self.assertEqual(first['rows'][0]['places'], [1, 0])  # the fitted use first
        self.assertEqual(first['rows'][0]['also'], [{'num': 2, 'colour': second['colour']}])
        self.assertEqual(second['rows'][0]['url'], reverse('wordbrowser:book', args=['moby-dick']))
        chart = rare['chart']
        self.assertEqual([lane['num'] for lane in chart['lanes']], [1, 2])
        self.assertEqual(chart['height'], 26 * (2 + 2 + 1))  # bars, lanes, axis: whole units

    def test_word_uses_api(self):
        url = reverse('wordbrowser:api_word_uses')
        slug = 'moby-dick'
        data = json.loads(self.client.get(url, {'w': 'leviathan', 'm': 'r1', 'b': slug}).content)
        self.assertEqual(data['total'], 2)
        # Use 1 (fitted, so first) mentions the trademark and is dropped.
        self.assertEqual([u['sentence'] for u in data['uses']], ['The leviathan swam past the ship.'])
        data = json.loads(self.client.get(url, {'w': 'leviathan', 'm': 'r2', 'b': slug}).content)
        self.assertTrue(data['uses'][0]['unsure'])
        for params in ({'w': 'leviathan', 'm': 'r9', 'b': slug}, {'w': 'nope', 'm': 'r1', 'b': slug},
                       {'w': 'leviathan', 'm': 'r1'}):
            self.assertEqual(self.client.get(url, params).status_code, 404)

    def test_word_books_section(self):
        response = self.word('gossamer')
        books = response.context['books']
        self.assertEqual(books['total'], 2)
        self.assertEqual({row['key'] for row in books['rows']}, {'poems', 'poems-keats'})
        self.assertContains(response, 'id="books"')
        self.assertEqual([s['active'] for s in response.context['book_sorts']], [True, False])
        response = self.client.get(reverse('wordbrowser:word', args=['gossamer']), {'sort': 'year'})
        self.assertEqual(response.context['books']['order'], 'year')
        self.assertIsNone(self.word('crew').context['books'])  # only old meanings: no Books section

    def test_word_rows_beyond_the_first_few(self):
        with mock.patch.object(wordpage, 'BOOKS_SHOWN', 0):
            library.clear_caches()
            try:
                response = self.word('leviathan')
                self.assertNotContains(response, 'id="r1-moby-dick"')
                self.assertContains(response, 'All 1 books')
                url = reverse('wordbrowser:api_word_rows')
                data = json.loads(self.client.get(url, {'w': 'leviathan', 'm': 'r1'}).content)
                self.assertEqual(data['total'], 1)
                row = data['rows'][0]
                self.assertEqual((row['id'], row['b'], row['note']), ('r1-moby-dick', 'moby-dick', '2 of 3 uses'))
                self.assertEqual(json.loads(self.client.get(url, {'w': 'leviathan', 'm': 'r1', 'offset': 1}).content)['rows'], [])
                for params in ({'w': 'leviathan', 'm': 'r9'}, {'w': 'nope', 'm': 'r1'}, {'w': 'leviathan'},
                               {'w': 'leviathan', 'm': 'r1', 'offset': 'x'}):
                    self.assertEqual(self.client.get(url, params).status_code, 404)
            finally:
                library.clear_caches()

    def test_chart_without_dots(self):
        with mock.patch.object(wordpage, 'DOTS_MAX', 0):
            library.clear_caches()
            try:
                response = self.word('leviathan')
                chart = response.context['word']['rare']['chart']
                self.assertEqual((chart['lanes'], chart['dots'], chart['height']), ([], 0, 26 * 3))  # bars and axis
                self.assertContains(response, 'too many books to draw a dot for each')
                self.assertNotContains(response, 'class="wp-dots"')
            finally:
                library.clear_caches()

    def test_old_meaning_word(self):
        response = self.word('crew')
        self.assertContains(response, 'everyday word')
        self.assertContains(response, 'a band of people')
        self.assertContains(response, '1 of 1 checked')
        self.assertIsNone(response.context['word']['rare'])

    def test_word_held_twice_counts_once(self):
        response = self.word('gossamer')
        rare = response.context['word']['rare']
        self.assertEqual(rare['books'], 2)  # Dickinson and Keats, not Keats's second copy
        self.assertIsNone(rare['chart'])    # neither has a year
        self.assertContains(response, '(general definition)')

    def test_word_redirects_and_404(self):
        self.assertRedirects(self.word('Leviathan'), reverse('wordbrowser:word', args=['leviathan']))
        self.assertEqual(self.word('nope').status_code, 404)
        self.assertEqual(self.word('gave chase').status_code, 200)

    # ------------------------------------------------------------ API
    def test_list(self):
        response, data = self.api('list', 'moby-dick', 'words')
        self.assertEqual(response.status_code, 200)
        self.assertIn('max-age=604800', response['Cache-Control'])
        self.assertTrue(response.has_header('ETag'))
        # The default setting leaves out ishmael (known by 90%); dusk has no score, so it stays.
        self.assertEqual((data['total'], data['offset'], data['size']), (2, 0, library.LIST_PAGE))
        self.assertEqual([e['lemma'] for e in data['entries']], ['leviathan', 'dusk'])
        leviathan = data['entries'][0]
        self.assertEqual(leviathan['definition'], {'text': 'a sea monster', 'fitted': True, 'of': None})
        self.assertEqual(leviathan['places'], 3)
        self.assertEqual(leviathan['first'], [0, 0, 21])  # section, paragraph, character
        self.assertEqual(data['entries'][1]['definition'], {'text': 'twilight', 'fitted': False, 'of': None})
        _, data = self.api('list', 'moby-dick', 'words', cutoff='0.95')
        self.assertEqual([e['lemma'] for e in data['entries']], ['ishmael', 'leviathan', 'dusk'])  # order met

    def test_list_pages(self):
        old = library.LIST_PAGE
        library.LIST_PAGE = 1
        library.clear_caches()
        try:
            _, first = self.api('list', 'moby-dick', 'words', cutoff='0.95')
            _, third = self.api('list', 'moby-dick', 'words', cutoff='0.95', offset=2)
        finally:
            library.LIST_PAGE = old
            library.clear_caches()
        self.assertEqual(([e['lemma'] for e in first['entries']], first['total']), (['ishmael'], 3))
        self.assertEqual([e['lemma'] for e in third['entries']], ['dusk'])

    def test_list_refuses_other_settings(self):
        for params in ({'cutoff': '0.6'}, {'cutoff': 'x'}, {'offset': 'x'}):
            self.assertEqual(self.api('list', 'moby-dick', 'words', **params)[0].status_code, 400)

    def test_list_senses(self):
        _, data = self.api('list', 'moby-dick', 'senses')
        entry = data['entries'][0]
        self.assertEqual(entry['meaning'], 'a band of people')
        self.assertEqual((entry['count'], entry['checked'], entry['uses']), (1, 1, 1))

    def test_etag_revalidates(self):
        response, _ = self.api('list', 'moby-dick', 'words')
        again = self.client.get(reverse('wordbrowser:api_list', args=['moby-dick', 'words']),
                                HTTP_IF_NONE_MATCH=response['ETag'])
        self.assertEqual(again.status_code, 304)

    def test_uses_drop_trademark_sentences(self):
        _, data = self.api('uses', 'moby-dick', 'words', lemma='leviathan', offset=0)
        self.assertEqual(data['total'], 3)
        sentences = [u['sentence'] for u in data['uses']]
        self.assertEqual(len(sentences), 2)
        self.assertFalse(any('Gutenberg' in s for s in sentences))
        first = data['uses'][0]
        self.assertEqual(first['sentence'][first['hit'][0]:first['hit'][1]], 'leviathan')
        self.assertEqual(first['title'], 'Chapter 1')
        for use in data['uses']:
            self.assertNotIn('Gutenberg', use['before'] + use['after'])

    def test_first_uses(self):
        _, data = self.api('first', 'moby-dick', 'words', l=['leviathan', 'dusk', 'missing'])
        self.assertEqual(data['leviathan']['sentence'], 'The leviathan swam past the ship.')
        self.assertIn('dusk', data['dusk']['sentence'])
        self.assertNotIn('missing', data)

    def test_first_uses_limits(self):
        response, _ = self.api('first', 'moby-dick', 'words')
        self.assertEqual(response.status_code, 400)
        response, _ = self.api('first', 'moby-dick', 'words', l=['x'] * (library.FIRST_BATCH + 1))
        self.assertEqual(response.status_code, 400)

    def test_api_not_found(self):
        self.assertEqual(self.api('list', 'nope', 'words')[0].status_code, 404)
        self.assertEqual(self.api('list', 'moby-dick', 'names')[0].status_code, 404)
        self.assertEqual(self.api('uses', 'moby-dick', 'words', lemma='nope')[0].status_code, 404)
        self.assertEqual(self.api('uses', 'moby-dick', 'words')[0].status_code, 404)


class MissingLibraryTests(TestCase):
    @override_settings(RAREWORDS_LIBRARY=os.path.join(tempfile.gettempdir(), 'no-such-library.sqlite'))
    def test_unavailable(self):
        self.assertEqual(self.client.get(reverse('wordbrowser:index')).status_code, 503)
        self.assertEqual(self.client.get(reverse('wordbrowser:words')).status_code, 503)
        self.assertEqual(self.client.get(reverse('wordbrowser:books')).status_code, 503)
        response = self.client.get(reverse('wordbrowser:api_suggest', args=['words']), {'q': 'a'})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.client.get(reverse('wordbrowser:book', args=['x'])).status_code, 503)
        self.assertEqual(self.client.get(reverse('wordbrowser:word', args=['x'])).status_code, 503)
        response = self.client.get(reverse('wordbrowser:api_list', args=['x', 'words']))
        self.assertEqual(response.status_code, 503)
        self.assertIn('error', json.loads(response.content))
        # Pages that do not need the library still work.
        self.assertEqual(self.client.get(reverse('wordbrowser:credits')).status_code, 200)


@unittest.skipUnless(HAVE_RAREWORDS, 'the rarewords package is not installed')
class InstallCommandTests(SimpleTestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._dir.cleanup)
        self.addCleanup(library.clear_caches)  # runs first: closes the connection so the folder can go
        self.live = os.path.join(self._dir.name, 'live', 'library.sqlite')

    def run_install(self, source):
        from io import StringIO

        from django.core.management import call_command
        out = StringIO()
        with self.settings(RAREWORDS_LIBRARY=self.live):
            call_command('rarewords_install', source, stdout=out)
        return out.getvalue()

    def test_refuses_a_file_that_is_not_a_library(self):
        from django.core.management import CommandError
        bad = os.path.join(self._dir.name, 'bad.sqlite')
        with open(bad, 'wb') as handle:
            handle.write(b'not a database at all' * 100)
        with self.assertRaises(CommandError):
            self.run_install(bad)
        # Nothing was left behind or made live.
        self.assertEqual(os.listdir(os.path.join(os.path.dirname(self.live), 'releases')), [])
        self.assertFalse(os.path.lexists(self.live))

    def test_installs_and_switches(self):
        source = os.path.join(self._dir.name, 'library.sqlite')
        build_library(source)
        try:
            os.symlink('x', os.path.join(self._dir.name, 'probe'))
        except OSError:
            self.skipTest('this machine cannot make symlinks')
        output = self.run_install(source)
        self.assertIn('(3 works)', output)
        self.assertTrue(os.path.islink(self.live))
        with self.settings(RAREWORDS_LIBRARY=self.live):
            self.assertIsNotNone(library.find_book('moby-dick')[0])

    def make_release(self, name='r1'):
        return build_release(self._dir.name, name)

    def test_release_folder_is_read_through_its_manifest(self):
        release = self.make_release()
        with self.settings(RAREWORDS_LIBRARY=release):
            self.assertEqual(library.library_path(), os.path.realpath(release))
            self.assertEqual(library.totals()['works_text'], 3)
            self.assertIsNotNone(library.find_book('moby-dick')[0])

    def test_refuses_a_release_of_another_format(self):
        from django.core.management import CommandError
        release = self.make_release()
        manifest_path = os.path.join(release, 'manifest.json')
        manifest = json.loads(open(manifest_path, encoding='utf-8').read())
        manifest['format'] = '1'
        with open(manifest_path, 'w', encoding='utf-8') as handle:
            json.dump(manifest, handle)
        with self.assertRaisesMessage(CommandError, "release format '1'"):
            self.run_install(release)

    def test_refuses_a_release_whose_file_does_not_match(self):
        from django.core.management import CommandError
        release = self.make_release()
        manifest_path = os.path.join(release, 'manifest.json')
        manifest = json.loads(open(manifest_path, encoding='utf-8').read())
        manifest['files']['library']['sha256'] = '0' * 64
        with open(manifest_path, 'w', encoding='utf-8') as handle:
            json.dump(manifest, handle)
        with self.assertRaisesMessage(CommandError, 'does not match its sha256'):
            self.run_install(release)
        # Nothing was left behind or made live: no release, no partial copy.
        self.assertEqual(os.listdir(os.path.join(os.path.dirname(self.live), 'releases')), [])
        self.assertFalse(os.path.lexists(self.live))

    def test_refuses_a_release_with_an_unsafe_path(self):
        from django.core.management import CommandError
        release = self.make_release()
        manifest_path = os.path.join(release, 'manifest.json')
        manifest = json.loads(open(manifest_path, encoding='utf-8').read())
        manifest['files']['library']['path'] = '../library.sqlite'
        with open(manifest_path, 'w', encoding='utf-8') as handle:
            json.dump(manifest, handle)
        with self.assertRaisesMessage(CommandError, 'relative path'):
            self.run_install(release)


@unittest.skipUnless(HAVE_RAREWORDS, 'the rarewords package is not installed')
class ReaderTests(TestCase):
    """The site opens the release read-only, and refuses one it cannot read."""

    def setUp(self):
        self._dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._dir.cleanup)
        self.addCleanup(library.clear_caches)
        self.path = build_release(self._dir.name)

    def snapshot(self):
        return sorted((name, os.stat(os.path.join(self.path, name)).st_mtime_ns,
                       os.stat(os.path.join(self.path, name)).st_size) for name in os.listdir(self.path))

    def test_reading_never_writes(self):
        before = self.snapshot()
        with self.settings(RAREWORDS_LIBRARY=self.path):
            for url in (reverse('wordbrowser:index'), reverse('wordbrowser:words'), reverse('wordbrowser:books'),
                        reverse('wordbrowser:book', args=['moby-dick']), reverse('wordbrowser:word', args=['leviathan']),
                        reverse('wordbrowser:api_list', args=['moby-dick', 'words'])):
                self.assertEqual(self.client.get(url).status_code, 200, url)
            with library.open_store() as store:
                with self.assertRaises(Exception):
                    store.db.execute("INSERT INTO meta VALUES ('x', 'y')")
        self.assertEqual(self.snapshot(), before)  # no journal, no change to any file

    def test_one_reader_per_thread(self):
        with self.settings(RAREWORDS_LIBRARY=self.path):
            with library.open_store() as first:
                pass
            with library.open_store() as second:
                self.assertIs(first, second)
                second.db.execute('SELECT 1')  # still open after the first request ended

    def test_refuses_another_format(self):
        manifest_path = os.path.join(self.path, 'manifest.json')
        manifest = json.loads(open(manifest_path, encoding='utf-8').read())
        manifest['format'] = '99'
        with open(manifest_path, 'w', encoding='utf-8') as handle:
            json.dump(manifest, handle)
        with self.settings(RAREWORDS_LIBRARY=self.path):
            with self.assertRaisesMessage(library.Unavailable, "'99'"):
                library.totals()
            self.assertEqual(self.client.get(reverse('wordbrowser:index')).status_code, 503)

    def test_refuses_a_plain_library_file(self):
        with self.settings(RAREWORDS_LIBRARY=os.path.join(self._dir.name, 'library.sqlite')):
            with self.assertRaises(library.Unavailable):
                library.totals()


@unittest.skipUnless(HAVE_RAREWORDS, 'the rarewords package is not installed')
class BenchCommandTests(TestCase):
    def test_runs_every_case(self):
        from io import StringIO

        from django.core.management import call_command
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        self.addCleanup(library.clear_caches)
        path = build_release(directory.name)
        out = StringIO()
        call_command('rarewords_bench', path, runs=1, stdout=out)
        text = out.getvalue()
        for case in ('fresh worker: landing', 'words: last page', 'books: search', 'book: biggest (moby-dick)',
                     'word: most books', 'api first uses', 'api suggest books'):
            self.assertIn(case, text)
