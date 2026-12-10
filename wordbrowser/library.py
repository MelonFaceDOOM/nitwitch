"""Read access to the rarewords library: one SQLite file, built offline.

The site never writes to the library. It is replaced as a whole when books
are added (see README, "Rare words browser"), so everything read from it can
be cached until the file changes: ``version()`` changes with the file, and
every cache below is keyed on it.

The ``rarewords`` package is imported lazily, so the rest of the site keeps
working on a machine where it, or the library file, is missing: every call
here raises ``Unavailable`` instead.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
from contextlib import contextmanager

from django.conf import settings
from django.utils.text import slugify

# The lists a book page shows, in tab order. ("names" exists too: left out.)
LISTS = ('words', 'phrases', 'senses', 'derived', 'capitalised', 'unknown')
# Lists filtered by the rarity control. "unknown" mostly has no score.
SCORED = ('words', 'phrases', 'derived', 'capitalised')
# The rarity control's settings, and where it starts: words known by at most
# this share of people. Entries with no score are always shown.
CUTOFFS = (0.5, 0.7, 0.85, 0.95)
DEFAULT_CUTOFF = 0.85
# Sentences per request when reading an entry's other uses.
PAGE_SIZE = 10
# Entries whose first sentence one request may ask for.
FIRST_BATCH = 60

# Stored text has had Project Gutenberg's name removed, but some transcribers'
# notes still carry it; the name is a trademark and must not appear beside
# the text. Sentences that mention it are dropped at display time.
_TRADEMARK = re.compile(r'gutenberg', re.IGNORECASE)
# Book addresses the site's own pages use.
RESERVED_KEYS = frozenset({'api', 'books', 'credits', 'word', 'words'})
# Where a long title's subtitle starts.
_SUBTITLE = re.compile(r'\s*(?:;|\s/\s|\s:\s|:\s)\s*')


class Unavailable(Exception):
    """The library file or the rarewords package is missing."""


def library_path() -> str:
    return settings.RAREWORDS_LIBRARY


def version() -> str:
    """Changes whenever the library file is replaced (also through a symlink)."""
    path = library_path()
    try:
        real = os.path.realpath(path)
        st = os.stat(real)
    except OSError as error:
        raise Unavailable(f'no library at {path}') from error
    return hashlib.sha1(f'{real}|{st.st_mtime_ns}|{st.st_size}'.encode()).hexdigest()[:16]


@contextmanager
def open_store():
    try:
        from rarewords.store import Store
    except ImportError as error:
        raise Unavailable('the rarewords package is not installed') from error
    version()  # raises Unavailable if the file is gone
    store = Store(library_path())
    try:
        yield store
    finally:
        store.close()


# ---------------------------------------------------------------- catalogue

def split_title(title: str) -> tuple[str, str]:
    """'Moby Dick; Or, The Whale' -> ('Moby Dick', 'Or, The Whale').

    A separator inside brackets ('(part 1 of 4: A-D)') does not count."""
    title = (title or '').strip()
    for match in _SUBTITLE.finditer(title):
        before = title[:match.start()]
        if before.count('(') == before.count(')') and before.strip():
            return before.strip(), title[match.end():].strip()
    return title, ''


def rights_line(book: dict) -> str:
    # Never name Project Gutenberg next to its texts (trademark); the stored
    # rights line of those books says only where they are public domain.
    if book['source'] == 'standard-ebooks':
        return 'Text: public domain in the USA. Standard Ebooks edition, released under CC0.'
    if book['source'] == 'gutenberg':
        return 'Text: public domain in the USA.'
    return book['rights'] or ''


def _url_key(text: str, limit: int = 60) -> str:
    key = slugify(text)
    if len(key) > limit:
        key = key[:limit].rsplit('-', 1)[0]
    return key or 'book'


@functools.lru_cache(maxsize=4)
def _catalogue(ver: str) -> dict:
    with open_store() as store:
        books = store.books()
        counts = store.counts()
        # How many entries a reader sees at each rarity setting (unscored
        # entries always show), so every count on the site agrees with the list.
        sums = ', '.join('SUM(known IS NULL OR known <= ?)' for _ in CUTOFFS)
        by_cutoff = {}
        for book_id, bucket, *ns in store.db.execute(
            f'SELECT book_id, bucket, {sums} FROM book_words GROUP BY book_id, bucket', CUTOFFS,
        ):
            by_cutoff[(book_id, bucket)] = dict(zip(CUTOFFS, ns))
    from rarewords.store import BUCKETS

    def shown(book_id, name):
        return by_cutoff.get((book_id, BUCKETS.index(name)), dict.fromkeys(CUTOFFS, 0))

    visible = []
    for book in books:
        if book['same_as']:
            continue  # a second copy of a work already listed
        title, subtitle = split_title(book['title'])
        surname = (book['author'] or '').split()[-1:] or ['']
        visible.append({
            'slug': book['slug'],
            'title': title,
            'subtitle': subtitle,
            'full_title': book['title'],
            'author': book['author'] or '',
            'surname': surname[0],
            'year': book['text_year'] or book['year'],
            'source': book['source'],
            'rights': rights_line(book),
            'tokens': book['stats'].get('tokens', 0),
            'counts': counts.get(book['slug'], {}),
            'by_cutoff': {name: shown(book['id'], name) for name in SCORED},
            'at_default': {name: shown(book['id'], name)[DEFAULT_CUTOFF] for name in ('words', 'phrases')},
        })

    # Readable addresses: the short title, then the author if two books share
    # it, then the internal name as a last resort. Internal names still work.
    by_title: dict[str, list[dict]] = {}
    for book in visible:
        by_title.setdefault(_url_key(book['title']), []).append(book)
    for key, group in by_title.items():
        for book in group:
            alone = len(group) == 1 and key not in RESERVED_KEYS
            book['key'] = key if alone else _url_key(f"{book['title']} {book['surname']}")
    seen: dict[str, int] = {}
    for book in visible:
        seen[book['key']] = seen.get(book['key'], 0) + 1
    for book in visible:
        if seen[book['key']] > 1 or book['key'] in RESERVED_KEYS:
            book['key'] = f"{book['key']}-{book['slug'].lower()}"

    visible.sort(key=lambda b: (b['title'].lower().removeprefix('the ').removeprefix('a '), b['slug']))
    by_key = {book['key']: book for book in visible}
    by_slug = {book['slug']: book for book in visible}
    # A hidden copy's internal name leads to the copy that is listed.
    for book in books:
        if book['same_as'] and book['same_as'] in by_slug:
            by_slug.setdefault(book['slug'], by_slug[book['same_as']])
    return {'books': visible, 'by_key': by_key, 'by_slug': by_slug}


def catalogue() -> dict:
    return _catalogue(version())


def find_book(key: str) -> tuple[dict | None, bool]:
    """(book, is_canonical_address) for a readable key or an internal slug."""
    cat = catalogue()
    if key in cat['by_key']:
        return cat['by_key'][key], True
    if key in cat['by_slug']:
        return cat['by_slug'][key], False
    return None, False


# -------------------------------------------------------------------- lists

def _printed(forms: dict) -> str | None:
    return max(forms.items(), key=lambda kv: kv[1])[0] if forms else None


def _definition(word: dict) -> dict | None:
    """Which definition to show (PROJECT_SUMMARY, "Display rules")."""
    fitted = word.get('definition') or {}
    if fitted.get('n', 0) > 0 and fitted.get('gloss'):
        return {'text': fitted['gloss'], 'fitted': True, 'of': fitted.get('of')}
    if word.get('gloss'):
        return {'text': word['gloss'], 'fitted': False, 'of': None}
    return None


def _first(entry: dict) -> list[int] | None:
    places = entry['occurrences']
    return [places[0]['section'], places[0]['para'], places[0]['start']] if places else None


def _word_entry(word: dict, name: str) -> dict:
    printed = _printed(word['forms'])
    return {
        'lemma': word['lemma'],
        'printed': printed if printed and printed.lower() != word['lemma'].lower() else None,
        'count': word['count'],
        'known': word['known'],
        'labels': word['labels'] or [],
        'built_from': word.get('built_from'),
        'definition': _definition(word),
        'places': len(word['occurrences']),
        'first': _first(word),
    }


def _sense_entry(sense: dict) -> dict:
    printed = _printed(sense['forms'])
    return {
        'lemma': sense['lemma'],
        'printed': printed if printed and printed.lower() != sense['lemma'].lower() else None,
        'meaning': sense['meaning'],
        'count': sense['count'],
        'checked': sense['checked'],
        'uses': sense['uses'],
        'places': len(sense['occurrences']),
        'first': _first(sense),
    }


@functools.lru_cache(maxsize=24)
def _list_json(ver: str, slug: str, name: str) -> bytes:
    with open_store() as store:
        if name == 'senses':
            entries = [_sense_entry(sense) for sense in store.senses(slug)]
        else:
            entries = [_word_entry(word, name) for word in store.words(slug, name)]
    if name == 'unknown':
        entries.sort(key=lambda e: (-e['count'], e['lemma']))
    else:
        # The order a reader meets them in.
        entries.sort(key=lambda e: (e['first'] is None, e['first'] or [0, 0, 0], e['lemma']))
    return json.dumps(entries, ensure_ascii=False, separators=(',', ':')).encode('utf-8')


def list_json(slug: str, name: str) -> bytes:
    if name not in LISTS:
        raise KeyError(name)
    return _list_json(version(), slug, name)


# ---------------------------------------------------------------- sentences

def _clean_use(use: dict, title: str | None) -> dict | None:
    if _TRADEMARK.search(use['sentence']):
        return None
    return {
        'sentence': use['sentence'],
        'hit': use['hit'],
        'before': '' if _TRADEMARK.search(use['before']) else use['before'],
        'after': '' if _TRADEMARK.search(use['after']) else use['after'],
        'pos': use['pos'],
        'section': use['section'],
        'title': title or '',
    }


clean_use = _clean_use


def uses(slug: str, name: str, lemma: str, offset: int = 0) -> dict:
    """One page of an entry's sentences, in book order."""
    if name not in LISTS:
        raise KeyError(name)
    offset = max(int(offset), 0)
    with open_store() as store:
        titles = store.section_titles(slug)
        places = store.occurrences(slug, name, lemma)
        page = [
            _clean_use(store.with_context(slug, place), titles[place['section']])
            for place in places[offset:offset + PAGE_SIZE]
        ]
    return {'total': len(places), 'offset': offset, 'size': PAGE_SIZE, 'uses': [u for u in page if u]}


def first_uses(slug: str, name: str, lemmas: list[str]) -> dict:
    """The first sentence of each of several entries: {lemma: use or None}."""
    if name not in LISTS:
        raise KeyError(name)
    found = {}
    with open_store() as store:
        titles = store.section_titles(slug)
        for lemma in lemmas[:FIRST_BATCH]:
            try:
                places = store.occurrences(slug, name, lemma)
            except KeyError:
                continue
            use = None
            for place in places[:3]:  # skip a first sentence that cannot be shown
                use = _clean_use(store.with_context(slug, place), titles[place['section']])
                if use:
                    break
            found[lemma] = use
    return found
