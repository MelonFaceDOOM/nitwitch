"""Tests for the rare words browser, against a small library built here."""

import importlib.util
import json
import os
import tempfile
import unittest
from types import SimpleNamespace

from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from . import library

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
        cls.path = os.path.join(cls._dir.name, 'library.sqlite')
        build_library(cls.path)
        cls._settings = override_settings(RAREWORDS_LIBRARY=cls.path)
        cls._settings.enable()

    @classmethod
    def tearDownClass(cls):
        cls._settings.disable()
        cls._dir.cleanup()
        super().tearDownClass()

    def api(self, kind, key, name, **params):
        response = self.client.get(reverse(f'wordbrowser:api_{kind}', args=[key, name]), params)
        return response, (json.loads(response.content) if response['Content-Type'].startswith('application/json') else None)

    # ------------------------------------------------------------ catalogue
    def test_keys_and_hidden_copies(self):
        books = library.catalogue()['books']
        self.assertEqual([b['key'] for b in books], ['moby-dick', 'poems-dickinson', 'poems-keats'])
        moby = books[0]
        self.assertEqual(moby['subtitle'], 'Or, The Whale')
        self.assertEqual(moby['year'], 1851)
        self.assertEqual(moby['at_default'], {'words': 1, 'phrases': 1})  # ishmael (0.9) is above the cutoff

    def test_rights_lines_never_name_gutenberg(self):
        rights = {b['key']: b['rights'] for b in library.catalogue()['books']}
        self.assertIn('Standard Ebooks', rights['moby-dick'])
        self.assertEqual(rights['poems-keats'], 'Text: public domain in the USA.')

    # ------------------------------------------------------------ pages
    def test_index(self):
        response = self.client.get(reverse('wordbrowser:index'))
        self.assertContains(response, 'Moby Dick')
        self.assertContains(response, reverse('wordbrowser:book', args=['poems-keats']))
        self.assertNotContains(response, 'keats_poems-copy')

    def test_book_page(self):
        response = self.client.get(reverse('wordbrowser:book', args=['moby-dick']))
        self.assertContains(response, 'Herman Melville, 1851')
        self.assertContains(response, 'id="rw-config"')
        self.assertNotContains(response, 'Gutenberg')
        config = response.context['config']
        self.assertEqual(config['lists']['words']['count'], 3)
        self.assertEqual(set(config['lists']), {'words', 'phrases', 'senses'})
        self.assertEqual(config['urls']['word'], reverse('wordbrowser:word', args=['LEMMA']))
        self.assertNotContains(response, 'Not in the dictionary')

    def test_internal_names_redirect(self):
        response = self.client.get(reverse('wordbrowser:book', args=['herman-melville_moby-dick']))
        self.assertRedirects(response, reverse('wordbrowser:book', args=['moby-dick']), status_code=301)
        response = self.client.get(reverse('wordbrowser:book', args=['keats_poems-copy']))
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
        self.assertEqual([e['lemma'] for e in data], ['ishmael', 'leviathan', 'dusk'])  # order met
        leviathan = data[1]
        self.assertEqual(leviathan['definition'], {'text': 'a sea monster', 'fitted': True, 'of': None})
        self.assertEqual(leviathan['places'], 3)
        self.assertEqual(data[2]['definition'], {'text': 'twilight', 'fitted': False, 'of': None})

    def test_list_senses(self):
        _, data = self.api('list', 'moby-dick', 'senses')
        self.assertEqual(data[0]['meaning'], 'a band of people')
        self.assertEqual((data[0]['count'], data[0]['checked'], data[0]['uses']), (1, 1, 1))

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
        self.assertEqual(os.listdir(os.path.dirname(self.live)), [])

    def test_installs_and_switches(self):
        source = os.path.join(self._dir.name, 'library.sqlite')
        build_library(source)
        try:
            os.symlink('x', os.path.join(self._dir.name, 'probe'))
        except OSError:
            self.skipTest('this machine cannot make symlinks')
        output = self.run_install(source)
        self.assertIn('(3 books)', output)
        self.assertTrue(os.path.islink(self.live))
        with self.settings(RAREWORDS_LIBRARY=self.live):
            self.assertEqual(len(library.catalogue()['books']), 3)
