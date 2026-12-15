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

from . import browse, explore, library, wordpage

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
    # A book with old meanings listed was checked for them (as every such book in the library is).
    return {'stats': {'tokens': 1000, 'chars': 5000, 'old_meanings': 'senses' in lists}, 'names': {}, **lists}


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


def add_later_books(path):
    """Books of the kinds the library gains after the seed books: one known only by its
    scan's word counts, and one whose definitions came from the words' records."""
    from rarewords.store import Store

    scan = _book('A Scanned Novel', 'Writer, Late', 'pd')
    scan.kind, scan.htid = 'counts', 'mdp.39015000000001'
    record = {'n': 1, 'pos': 'noun', 'gloss': 'a fine film of cobwebs', 'sure': True, 'by': 'record'}
    with Store(path) as store:
        store.save('ht-mdp-39015000000001', scan, {
            'stats': {'tokens': 50000, 'chars': 250000, 'kind': 'counts', 'definitions': False, 'old_meanings': False},
            'names': {},
            'words': [_word('provender', [], pages=[[7, 1], [3, 2]]) | {'count': 3, 'pages': [[7, 1], [3, 2]]},
                      _word('gossamer', [], known=0.5) | {'count': 1, 'pages': [[5, 1]]},
                      _word('someplace', [], known=0.3) | {'count': 2, 'pages': [[9, 2]]}],
        }, source='hathitrust')
        store.save('shelley_poems', _book('Later Poems', 'Percy Shelley', 'Public domain in the USA.',
                                          _section(None, *POEMS)), {
            'stats': {'tokens': 1000, 'chars': 5000, 'definitions': True, 'uses_per_word': 0,
                      'definitions_fitted': 1, 'definitions_from_record': 1,
                      'old_meanings': True, 'old_meanings_taken': 0, 'old_meanings_judged': 4},
            'names': {},
            'words': [_word('gossamer', [_at(POEMS, 0, 'gossamer')], known=0.5, definition=record)],
        }, source='gutenberg')
        with store.db:
            store.db.execute("UPDATE books SET year = 1955 WHERE slug = 'ht-mdp-39015000000001'")
            store.db.execute("UPDATE books SET year = 1820 WHERE slug = 'shelley_poems'")


def build_release(folder, name='test', later=False):
    """The test library, made into a release in `folder` (as the rarewords build makes one).
    With ``later``, add_later_books() too."""
    from rarewords.release import export

    source = os.path.join(folder, 'library.sqlite')
    build_library(source)
    if later:
        add_later_books(source)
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
        self.assertNotContains(response, 'rw-stats')  # the figures are on the progress page
        self.assertContains(response, f'href="{reverse("wordbrowser:words")}?sort=rarest">Rarest</a>')
        self.assertContains(response, f'href="{reverse("wordbrowser:words")}?list=senses">Changed meaning</a>')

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
        # By surname (rarewords a90ba45 and later): Dickinson, Keats, Melville.
        self.assertEqual([r['key'] for r in found['rows']], ['poems', 'poems-keats', 'moby-dick'])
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
        self.assertNotIn('word counts', day['summary'])  # gossamer's scan is left out of the short summary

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
        url = reverse('wordbrowser:word', args=['gossamer'])
        self.assertEqual(self.client.get(url, {'kind': 'text'}).context['books']['total'], 2)
        response = self.client.get(url, {'kind': 'counts'})
        self.assertEqual((response.context['books']['total'], response.context['books']['rows']), (0, []))
        self.assertContains(response, 'known by word counts')
        self.assertEqual(self.client.get(url, {'kind': 'other'}).context['books']['kind'], '')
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

    def test_chart_breaks_bars_that_would_flatten_the_rest(self):
        def span(year, per_million, books):
            return {'from': year, 'to': year + 24, 'per_million': per_million, 'books': 1, 'library_books': books}
        later = [span(1850, 2.1, 7058), span(1875, 1.4, 11786)]
        chart = wordpage._chart([], [span(1375, 903.9, 9), *later], 'rare', 'use', True)
        self.assertEqual([s['broken'] for s in chart['spans']], [True, False, False])
        self.assertEqual(chart['broken'], '904')
        self.assertGreater(float(chart['spans'][1]['h']), 25)
        # Early books only a little above the rest are drawn to scale.
        chart = wordpage._chart([], [span(1375, 5.0, 9), *later], 'rare', 'use', True)
        self.assertEqual(([s['broken'] for s in chart['spans']], chart['broken']), ([False] * 3, ''))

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
@unittest.skipUnless(HAVE_RAREWORDS, 'the rarewords package is not installed')
class LaterBooksTests(TestCase):
    """Books known only by word counts, definitions from a word's record, and the progress panel."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.path = build_release(cls._dir.name, later=True)
        cls._settings = override_settings(RAREWORDS_LIBRARY=cls.path)
        cls._settings.enable()
        with library.open_store() as store:
            cls.scan = store.book('ht-mdp-39015000000001')['key']
            cls.shelley = store.book('shelley_poems')['key']

    @classmethod
    def tearDownClass(cls):
        cls._settings.disable()
        library.clear_caches()
        cls._dir.cleanup()
        super().tearDownClass()

    def test_scan_book_page(self):
        response = self.client.get(reverse('wordbrowser:book', args=[self.scan]))
        self.assertEqual([tab['name'] for tab in response.context['tabs']], ['words'])  # no phrases or old meanings
        self.assertContains(response, 'The text of this book is not in the library')
        self.assertContains(response, 'HathiTrust Research Center Extracted Features, CC BY 4.0')
        self.assertContains(response, 'HathiTrust shows the scanned pages.')  # rights "pd"
        hathi = response.context['config']['hathi']
        self.assertEqual(hathi['view'], 'full')
        self.assertEqual(hathi['page'], 'https://babel.hathitrust.org/cgi/pt?id=mdp.39015000000001&seq=SEQ')

    def test_scan_book_list_has_pages(self):
        url = reverse('wordbrowser:api_list', args=[self.scan, 'words'])
        data = json.loads(self.client.get(url, {'cutoff': 0.95}).content)
        provender = next(e for e in data['entries'] if e['lemma'] == 'provender')
        self.assertEqual((provender['pages'], provender['first'], provender['places']), ([[3, 2], [7, 1]], None, 2))

    def test_long_section_names_are_shortened(self):
        self.assertEqual(library.place_name('CHAPTER I. Mrs. Rachel Lynde Is Surprised'), 'CHAPTER I. Mrs. Rachel Lynde Is Surprised')
        self.assertEqual(library.place_name('VOLUME LXXV: July to December, 1923: THE DIAL PUBLISHING COMPANY: BY VIRGINIA WOOLF'),
                         'BY VIRGINIA WOOLF')
        cut = library.place_name('CHAPTER IV. WHY THE KINGDOM OF DARIUS, CONQUERED BY ALEXANDER, DID NOT REBEL AGAINST')
        self.assertTrue(cut.endswith('…') and len(cut) <= library.PLACE_MAX, cut)
        self.assertEqual(library.place_name(None), '')

    def test_hathi_view_by_rights(self):
        self.assertEqual([library.hathi_view({'rights': r}) for r in ('pd', 'pdus', 'ic', 'und', None)],
                         ['full', 'us', 'search', 'search', 'search'])

    def test_word_page_keeps_scans_out_of_meanings(self):
        response = self.client.get(reverse('wordbrowser:word', args=['gossamer']))
        rare = response.context['word']['rare']
        listed = {row['key'] for group in rare['groups'] for row in group['rows']}
        self.assertNotIn(self.scan, listed)
        self.assertEqual((rare['books'], rare['with_text'], rare['by_counts']), (4, 3, 1))
        self.assertContains(response, '(1 of them known by word counts)')
        # The record's definition and the books never checked are told apart.
        self.assertEqual((rare['record'], rare['unchecked']), (1, 2))
        self.assertContains(response, 'given the definition the word has in most books')
        books = response.context['books']
        self.assertEqual(books['total'], 4)
        self.assertEqual([row['key'] for row in books['rows'] if row['counts']], [self.scan])
        counted = self.client.get(reverse('wordbrowser:word', args=['gossamer']), {'kind': 'counts'})
        self.assertEqual(counted.context['books']['total'], 1)

    def test_word_whose_scans_are_left_out(self):
        """As the release makes it for "morrow": no scans in any figure, and spans with no books with text at all."""
        from rarewords.reader import Reader
        real = Reader.page

        def page(store, lemma, *args, **kwargs):
            found = real(store, lemma, *args, **kwargs)
            spans = [{**t, 'library_books': 0, 'library_words': 0, 'books': 0, 'uses': 0, 'per_million': 0.0}
                     if t['from'] >= 1900 else t for t in found['timeline']]
            return {**found, 'timeline': spans, 'scans_left_out': {'share_counts': 0.907, 'share_text': 0.356, 'from': 1850, 'to': 1924}}

        library.clear_caches()
        self.addCleanup(library.clear_caches)
        url = reverse('wordbrowser:word', args=['gossamer'])
        self.assertNotContains(self.client.get(url), 'Only books with text are counted')
        library.clear_caches()
        with mock.patch.object(Reader, 'page', page):
            response = self.client.get(url)
        self.assertContains(response, 'it is in 91% of the scanned books of 1850 to 1924, and listed in 36% of those with text')
        self.assertContains(response, 'fewer than 5 books with text in the library')
        self.assertEqual(response.context['book_kinds'], [])

    def test_word_only_scans_use(self):
        response = self.client.get(reverse('wordbrowser:word', args=['someplace']))
        self.assertEqual(response.status_code, 200)
        rare = response.context['word']['rare']
        self.assertEqual((rare['groups'], rare['books'], rare['by_counts']), ([], 1, 1))
        self.assertNotContains(response, 'id="meanings"')
        self.assertContains(response, 'Books known only by word counts are not drawn as dots')

    def test_old_meanings_tab_says_when_not_checked(self):
        checked = self.client.get(reverse('wordbrowser:book', args=[self.shelley]))
        tab = next(t for t in checked.context['tabs'] if t['name'] == 'senses')
        self.assertNotEqual(tab['count'], 'not checked yet')
        keats = library.find_book('poems-keats')[0]
        self.assertFalse(keats['checked']['old'])
        unchecked = self.client.get(reverse('wordbrowser:book', args=['poems-keats']))
        tab = next(t for t in unchecked.context['tabs'] if t['name'] == 'senses')
        self.assertEqual((tab['count'], tab['disabled']), ('not checked yet', True))
        self.assertEqual(unchecked.context['config']['lists']['senses']['count'], 'not checked yet')

    def test_record_definition_on_the_book_page(self):
        url = reverse('wordbrowser:api_list', args=[self.shelley, 'words'])
        entry = json.loads(self.client.get(url).content)['entries'][0]
        self.assertEqual(entry['definition'], {'text': 'a fine film of cobwebs', 'fitted': True, 'of': None, 'usual': True})

    def test_books_page_kinds(self):
        response = self.client.get(reverse('wordbrowser:books'), {'kind': 'counts'})
        self.assertEqual([row['key'] for row in response.context['found']['rows']], [self.scan])
        self.assertContains(response, 'word counts</span>')
        self.assertContains(response, 'known by word counts')
        with_text = self.client.get(reverse('wordbrowser:books'), {'kind': 'text'}).context['found']
        self.assertNotIn(self.scan, [row['key'] for row in with_text['rows']])

    def test_progress_page(self):
        home = self.client.get(reverse('wordbrowser:index'))  # only a line about it, with a link
        self.assertContains(home, '1 of the 4 books with text have a meaning for each rare word so far.')
        self.assertContains(home, reverse('wordbrowser:progress'))
        self.assertNotContains(home, 'rw-progress-table')
        self.assertTrue(reverse('wordbrowser:progress').startswith('/rarewords/about/'))  # a book is called "progress"
        response = self.client.get(reverse('wordbrowser:progress'))
        self.assertContains(response, '<dd>old meanings</dd>')  # the library's figures, moved from the landing page
        progress = response.context['progress']
        rows = {row['label']: row for row in progress['rows']}
        self.assertEqual(list(rows)[-1], 'HathiTrust scans')  # scans after the books with text
        self.assertEqual([item['cell'] for item in rows['HathiTrust scans']['cells'][1:]], [None, None, None])
        volunteers = rows['Volunteer transcriptions']
        # Dickinson and Keats (no checks) and Shelley (definitions from its first uses, old meanings).
        self.assertEqual(volunteers['works'], '3')
        self.assertEqual([item['cell']['n'] for item in volunteers['cells']], [3, 1, 0, 1])
        self.assertEqual(volunteers['cells'][3]['check'], 'Old meanings checked')
        self.assertEqual(progress['left'], {'defined': '3', 'every': '4', 'old': '2'})  # Moby Dick has old meanings
        self.assertContains(response, 'How far the books are checked')
        self.assertContains(response, '1 of them the meaning the word has in most books')
        self.assertNotContains(response, 'Gutenberg')

    GROUPS = {
        'periods': [
            {'label': '1700s', 'from': 1700, 'to': 1799, 'kind': 'text', 'works': 1233,
             'words': [{'lemma': 'provender', 'gloss': 'dry food', 'share': 0.42, 'elsewhere': 0.051}]},
            {'label': '1800–1849', 'from': 1800, 'to': 1849, 'kind': 'counts', 'works': 4097,
             'words': [{'lemma': 'gossamer', 'gloss': 'a fine film', 'share': 0.4, 'elsewhere': 0.0004}]}],
        'changed': {'old': [1800, 1899], 'recent': [1975, 2024], 'works_old': 19076, 'works_recent': 37691,
                    'spans': [1800, 1975], 'new': [],
                    'lost': [{'lemma': 'gossamer', 'gloss': 'a fine film', 'old': 0.448, 'recent': 0.027, 'shares': [0.5, 0.0]}]}}

    def test_words_in_groups(self):
        from rarewords.reader import Reader
        keys = {name: reverse(f'wordbrowser:{name}') for name in ('periods', 'lost', 'new', 'classics', 'authors')}
        slug = 'shelley_poems'
        with mock.patch.object(explore, 'CLASSICS', ((slug, 'Poems of Shelley'),)), \
                mock.patch.object(explore, 'AUTHORS', ('Percy Shelley', 'Nobody')), \
                mock.patch.object(Reader, 'explore', lambda store: self.GROUPS, create=True), \
                mock.patch.object(Reader, 'book_marks', lambda store, s: [{'lemma': 'gossamer', 'count': 3, 'works': 9}] if s == slug else [], create=True), \
                mock.patch.object(Reader, 'author_marks', lambda store, a: {'author': a, 'works': 6, 'words': [{'lemma': 'provender', 'works': 4}]}
                                  if a == 'Percy Shelley' else None, create=True):
            library.clear_caches()
            self.addCleanup(library.clear_caches)
            home = self.client.get(reverse('wordbrowser:index'))
            for text in ('Words of their time', 'Gone out of use', '45% &rarr; 2.7%', 'Name the book', 'Poems of Shelley'):
                self.assertContains(home, text)
            self.assertNotContains(home, 'Come into use')  # none in this release
            periods = self.client.get(keys['periods'])
            self.assertEqual(periods.context['shown']['key'], '1800')  # the first one counted from novels
            self.assertContains(periods, 'in 40% of these novels &middot; &lt;0.1% of the others')
            self.assertContains(self.client.get(reverse('wordbrowser:period', args=['1700'])), 'books of every kind')
            self.assertEqual(self.client.get(reverse('wordbrowser:period', args=['1650'])).status_code, 404)
            self.assertContains(self.client.get(keys['lost']), '19,076 scanned novels')
            self.assertEqual(self.client.get(keys['new']).status_code, 404)
            self.assertContains(self.client.get(keys['classics']), 'gossamer')
            self.assertEqual([row['author'] for row in self.client.get(keys['authors']).context['rows']], ['Percy Shelley'])
            key = library.find_book(slug)[0]['key']
            self.assertContains(self.client.get(reverse('wordbrowser:book', args=[key])), 'Words that mark this book')
            self.assertNotContains(self.client.get(reverse('wordbrowser:book', args=[self.scan])), 'Words that mark this book')
            sitemap = self.client.get(reverse('wordbrowser:sitemap', args=['books', 1]))
            self.assertContains(sitemap, keys['lost'])
            self.assertNotContains(sitemap, keys['new'])

    def test_release_without_groups(self):
        from rarewords.reader import Reader
        with mock.patch.object(Reader, 'explore', lambda store: None, create=True), \
                mock.patch.object(Reader, 'book_marks', lambda store, s: [], create=True), \
                mock.patch.object(Reader, 'author_marks', lambda store, a: None, create=True):
            library.clear_caches()
            self.addCleanup(library.clear_caches)
            home = self.client.get(reverse('wordbrowser:index'))
            self.assertEqual(home.status_code, 200)
            self.assertNotContains(home, 'Words of their time')
            for name in ('periods', 'lost', 'new', 'classics', 'authors'):
                self.assertEqual(self.client.get(reverse(f'wordbrowser:{name}')).status_code, 404)

    def test_progress_says_why_books_are_not_in(self):
        row = {'found': 9235, 'in_library': 6619, 'held': 1300, 'to_look_at': 1316,
               'held_for': {'another_copy': 1253, 'too_short': 47, 'periodical': 0}, 'waiting': {'fails_rule': 16, 'new_kind': 1300}}
        found = {**library.progress(), 'pipeline': {'fadedpage': row}}
        with mock.patch.object(library, 'progress', return_value=found):
            faded = browse._progress.__wrapped__('x')['pipeline'][0]
        self.assertEqual(faded['held_for'], ['1,253 copies of a book already in', '47 too short'])
        self.assertEqual(faded['waiting'], ['1,300 new kind', '16 not free in Canada yet'])  # an unknown reason still shows

    def test_faded_page_rights(self):
        line = library.rights_line({'source': 'fadedpage', 'kind': 'text', 'rights': ''})
        self.assertIn('public domain in Canada', line)
        self.assertContains(self.client.get(reverse('wordbrowser:credits')), 'https://www.fadedpage.com/')

    def test_crawlers(self):
        robots = self.client.get('/robots.txt')
        self.assertContains(robots, 'Disallow: /rarewords/api/')
        self.assertContains(robots, 'Sitemap: http://testserver/rarewords/sitemap.xml')
        index = self.client.get(reverse('wordbrowser:sitemap_index'))
        self.assertContains(index, '<loc>http://testserver/rarewords/sitemap-books-1.xml</loc>')
        self.assertContains(index, 'sitemap-words-1.xml')
        books = self.client.get(reverse('wordbrowser:sitemap', args=['books', 1]))
        self.assertContains(books, f'<loc>http://testserver/rarewords/{self.scan}/</loc>')
        self.assertContains(books, '<loc>http://testserver/rarewords/</loc>')
        self.assertNotContains(books, 'poems-keats-2')  # a second copy is not a page of its own
        words = self.client.get(reverse('wordbrowser:sitemap', args=['words', 1]))
        self.assertContains(words, '<loc>http://testserver/rarewords/word/someplace/</loc>')
        self.assertEqual(self.client.get(reverse('wordbrowser:sitemap', args=['words', 9])).status_code, 404)
        # The release says where each file starts; an older one is read by offset, with the same result.
        ver = library.version()
        self.assertIsNotNone(browse._starts(ver))
        keyed = {kind: browse._sitemap.__wrapped__(ver, kind, 1) for kind in ('books', 'words', 'phrases')}
        with mock.patch.object(browse, '_starts', return_value=None):
            for kind, paths in keyed.items():
                self.assertEqual(browse._sitemap.__wrapped__(ver, kind, 1), paths)
            self.assertEqual(browse._sitemap_parts.__wrapped__(ver), browse.sitemap_parts())
        page = self.client.get(reverse('wordbrowser:word', args=['gossamer']), {'sort': 'year'})
        self.assertContains(page, '<link rel="canonical" href="http://testserver/rarewords/word/gossamer/">')

    def test_undated_books_with_text(self):
        # Translations whose English text has no date are left undated (year and year_from None).
        keats = library.find_book('poems-keats')[0]
        self.assertEqual((keats['kind'], keats['year'], keats['approximate'], keats['when']), ('text', None, False, ''))
        for url, params in [(reverse('wordbrowser:book', args=['poems-keats']), {}),
                            (reverse('wordbrowser:word', args=['gossamer']), {}),
                            (reverse('wordbrowser:word', args=['gossamer']), {'sort': 'year'}),
                            (reverse('wordbrowser:word', args=['gossamer']), {'sort': 'year', 'kind': 'text'}),
                            (reverse('wordbrowser:books'), {'sort': 'year'}),
                            (reverse('wordbrowser:books'), {'written': '1800'}),
                            (reverse('wordbrowser:index'), {})]:
            with self.subTest(url=url, params=params):
                self.assertEqual(self.client.get(url, params).status_code, 200)
        rows = self.client.get(reverse('wordbrowser:word', args=['gossamer']), {'sort': 'year'}).context['books']['rows']
        self.assertIn('poems-keats', [row['key'] for row in rows])
        rare = self.client.get(reverse('wordbrowser:word', args=['gossamer'])).context['word']['rare']
        self.assertEqual(rare['years'], '1820–1955')  # undated books are left out of the span

    def test_written_before_1500(self):
        self.assertEqual(browse._century_list({'first_year': -416, 'last_year': 1955})[:2], [1499, 1500])
        self.assertEqual(browse._century_list({'first_year': 1820, 'last_year': 1955}), [1800, 1900])
        # This library has nothing before 1500, so that choice is not offered and falls back to all books.
        found = browse.books('', 'title', 'before-1500', 1)
        self.assertEqual((found['written'], found['total']), ('', 5))


class InstallCommandTests(SimpleTestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._dir.cleanup)
        self.addCleanup(library.clear_caches)  # runs first: closes the connection so the folder can go
        self.live = os.path.join(self._dir.name, 'live', 'library.sqlite')

    def run_install(self, source, *args):
        from io import StringIO

        from django.core.management import call_command
        out = StringIO()
        with self.settings(RAREWORDS_LIBRARY=self.live):
            call_command('rarewords_install', *(a for a in (source, *args) if a), stdout=out)
        return out.getvalue()

    def uploaded(self, name='r1'):
        """A release as the publish tool leaves it: in releases/.<name>.upload/ beside the live one."""
        import shutil
        built = self.make_release(name)
        staging = os.path.join(os.path.dirname(self.live), 'releases', f'.{name}.upload')
        os.makedirs(os.path.dirname(staging), exist_ok=True)
        open(os.path.join(os.path.dirname(self.live), '.rarewords-releases'), 'a').close()  # the tool marks the folder
        shutil.move(built, staging)
        return staging

    def test_move_installs_without_copying(self):
        try:
            os.symlink('x', os.path.join(self._dir.name, 'probe'))
        except OSError:
            self.skipTest('this machine cannot make symlinks')
        staging = self.uploaded()
        output = self.run_install(staging, '--move')
        self.assertIn('(3 works)', output)
        self.assertFalse(os.path.exists(staging))
        self.assertEqual(os.path.realpath(self.live),
                         os.path.realpath(os.path.join(os.path.dirname(self.live), 'releases', 'r1')))

    def test_clean_up_leaves_uploads_in_progress(self):
        try:
            os.symlink('x', os.path.join(self._dir.name, 'probe'))
        except OSError:
            self.skipTest('this machine cannot make symlinks')
        import shutil
        releases = os.path.join(os.path.dirname(self.live), 'releases')
        self.run_install(self.uploaded('r1'), '--move')
        partial = os.path.join(releases, 'r9.partial')  # an upload some other way, mid-way
        shutil.copytree(os.path.join(releases, 'r1'), partial)
        self.run_install(self.uploaded('r2'), '--move', '--keep', '1')
        self.assertTrue(os.path.isdir(os.path.join(releases, 'r1')))  # kept: `previous` points at it
        output = self.run_install(self.uploaded('r3'), '--move', '--keep', '1')
        self.assertIn('Removed releases/r1', output)
        self.assertTrue(os.path.isdir(os.path.join(releases, 'r2')))  # now the previous one
        self.assertTrue(os.path.isdir(partial))
        self.assertNotIn('r9.partial', output)

    def test_clean_up_goes_by_age_not_name(self):
        try:
            os.symlink('x', os.path.join(self._dir.name, 'probe'))
        except OSError:
            self.skipTest('this machine cannot make symlinks')
        releases = os.path.join(os.path.dirname(self.live), 'releases')
        for n, name in enumerate(('z-old', 'a-mid', 'm-new')):
            staged = self.uploaded(name)
            when = 1_700_000_000 + n * 1000
            os.utime(os.path.join(staged, 'manifest.json'), (when, when))
            self.run_install(staged, '--move')
        # Listed ahead: m-new stays live... until the next install, when it becomes previous.
        self.assertEqual(self.run_install(None, '--removals').split(), ['z-old'])
        staged = self.uploaded('b-newest')
        os.utime(os.path.join(staged, 'manifest.json'), (1_700_009_000, 1_700_009_000))
        output = self.run_install(staged, '--move')
        self.assertIn('Removed releases/z-old', output)  # by name it would have been a-mid
        self.assertEqual(sorted(os.listdir(releases)), ['a-mid', 'b-newest', 'm-new'])

    def test_refuses_to_replace_a_file_with_a_link(self):
        try:
            os.symlink('x', os.path.join(self._dir.name, 'probe'))
        except OSError:
            self.skipTest('this machine cannot make symlinks')
        from django.core.management import CommandError
        self.run_install(self.uploaded('r1'), '--move')
        notes = os.path.join(os.path.dirname(self.live), 'previous')
        with open(notes, 'w') as handle:
            handle.write('not a link')
        with self.assertRaisesMessage(CommandError, 'is not a symlink'):
            self.run_install(self.uploaded('r2'), '--move')
        self.assertEqual(open(notes).read(), 'not a link')
        self.assertEqual(os.path.basename(os.path.realpath(self.live)), 'r1')

    def test_rollback_swaps_back(self):
        try:
            os.symlink('x', os.path.join(self._dir.name, 'probe'))
        except OSError:
            self.skipTest('this machine cannot make symlinks')
        from django.core.management import CommandError
        folder = os.path.dirname(self.live)
        self.run_install(self.uploaded('r1'), '--move')
        with self.assertRaisesMessage(CommandError, 'no previous release'):
            self.run_install('--rollback')
        self.run_install(self.uploaded('r2'), '--move')
        self.assertEqual(os.readlink(os.path.join(folder, 'previous')), os.path.join('releases', 'r1'))
        output = self.run_install('--rollback')
        self.assertIn('-> releases/r1', output)
        self.assertEqual(os.path.basename(os.path.realpath(self.live)), 'r1')
        self.assertEqual(os.path.basename(os.path.realpath(os.path.join(folder, 'previous'))), 'r2')
        self.run_install('--rollback')  # and forward again
        self.assertEqual(os.path.basename(os.path.realpath(self.live)), 'r2')

    def test_refuses_a_folder_in_other_use(self):
        from django.core.management import CommandError
        folder = os.path.dirname(self.live)
        os.makedirs(folder)
        open(os.path.join(folder, 'notes.txt'), 'w').close()
        with self.assertRaisesMessage(CommandError, 'not marked as a rare words library folder'):
            self.run_install(self.make_release('r1'))
        self.assertEqual(sorted(os.listdir(folder)), ['notes.txt'])

    def test_move_refuses_a_damaged_release_and_leaves_it(self):
        from django.core.management import CommandError
        staging = self.uploaded()
        manifest_path = os.path.join(staging, 'manifest.json')
        manifest = json.loads(open(manifest_path, encoding='utf-8').read())
        manifest['files']['library']['sha256'] = '0' * 64
        with open(manifest_path, 'w', encoding='utf-8') as handle:
            json.dump(manifest, handle)
        with self.assertRaisesMessage(CommandError, 'does not match its sha256'):
            self.run_install(staging, '--move')
        self.assertTrue(os.path.isdir(staging))  # left for the publish tool to fix and retry
        self.assertFalse(os.path.lexists(self.live))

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
