"""Read access to the rarewords library: a release folder, built offline.

``RAREWORDS_LIBRARY`` names a release (``rarewords.release``): a folder
holding ``manifest.json``, an index file, and the books' text in parts. The
site never writes to it, and a release never changes once installed: a new
one is installed beside it and the setting's symlink is switched (see the
``rarewords_install`` command). So everything read from it can be cached
until it is replaced: ``version()`` changes with the release, and every
cache below is keyed on it.

The package's ``Reader`` does the reading: it opens every file read-only and
immutable, checks the format, and answers from tables added up when the
release was made, a page at a time. Each worker thread keeps one Reader per
release. Nothing here reads the whole library.

The ``rarewords`` package is imported lazily, so the rest of the site keeps
working on a machine where it, or the library, is missing: every call here
raises ``Unavailable`` instead.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import threading
from contextlib import contextmanager

from django.conf import settings

# The lists a book page shows, in tab order. ("names" exists too: left out.)
LISTS = ('words', 'phrases', 'senses', 'derived', 'capitalised', 'unknown')
# Lists filtered by the rarity control. "unknown" mostly has no score.
SCORED = ('words', 'phrases', 'derived', 'capitalised')
# The rarity control's settings, and where it starts: words known by at most
# this share of people. Entries with no score are always shown. The release
# counts each list at each of these (book_counts' at_50 ... at_95).
CUTOFFS = (0.5, 0.7, 0.85, 0.95)
DEFAULT_CUTOFF = 0.85
# Sentences per request when reading an entry's other uses.
PAGE_SIZE = 10
# Entries whose first sentence one request may ask for.
FIRST_BATCH = 60
# Entries in one page of a book's list.
LIST_PAGE = 50
PAGES_SHOWN = 30       # scan pages listed for a word in a book known by word counts
# Book records kept per worker (a book page and its API calls ask for the same one).
BOOKS_CACHED = 2048

# Stored text has had Project Gutenberg's name removed, but some transcribers'
# notes still carry it; the name is a trademark and must not appear beside
# the text. Sentences that mention it are dropped at display time.
_TRADEMARK = re.compile(r'gutenberg', re.IGNORECASE)
# Book addresses the site's own pages use (the release never gives them to a book).
RESERVED_KEYS = frozenset({'api', 'books', 'credits', 'word', 'words', 'search', 'about', 'sitemap', 'random',
                           'today', 'book', 'static', 'admin'})
# Where a long title's subtitle starts.
_SUBTITLE = re.compile(r'\s*(?:;|\s/\s|\s:\s|:\s)\s*')

# The release formats this site reads.
FORMATS = frozenset({'2'})
MANIFEST = 'manifest.json'


class Unavailable(Exception):
    """The library, or the rarewords package, is missing or cannot be read."""


# ---------------------------------------------------------------- releases

def library_path() -> str:
    """The live release folder, symlinks resolved."""
    return os.path.realpath(settings.RAREWORDS_LIBRARY)


def version() -> str:
    """Changes whenever the release is replaced (also through a symlink)."""
    folder = library_path()
    try:
        st = os.stat(os.path.join(folder, MANIFEST))
    except OSError as error:
        raise Unavailable(f'no release at {settings.RAREWORDS_LIBRARY}') from error
    return hashlib.sha1(f'{folder}|{st.st_mtime_ns}|{st.st_size}'.encode()).hexdigest()[:16]


def open_reader(folder: str):
    """A Reader on a release folder. Raises Unavailable."""
    try:
        from rarewords.reader import Reader, WrongFormat
    except ImportError as error:
        raise Unavailable('the rarewords package is not installed, or is too old to read releases') from error
    try:
        return Reader(folder)
    except (WrongFormat, OSError, ValueError, KeyError, TypeError) as error:
        raise Unavailable(f'cannot read the release at {folder}: {error}') from error
    except Exception as error:  # sqlite3 errors, without importing sqlite3 here
        if type(error).__module__ == 'sqlite3':
            raise Unavailable(f'cannot read the release at {folder}: {error}') from error
        raise


_local = threading.local()


def close() -> None:
    """Drop this thread's Reader (tests, and the benchmark's cold runs)."""
    reader = getattr(_local, 'reader', None)
    if reader is not None:
        reader.close()
    _local.reader = _local.version = None


@contextmanager
def open_store():
    """This thread's Reader on the live release, kept between requests."""
    ver = version()  # raises Unavailable if the release is gone
    if getattr(_local, 'reader', None) is None or _local.version != ver:
        close()
        _local.reader, _local.version = open_reader(library_path()), ver
    yield _local.reader


def clear_caches() -> None:
    """Forget everything read from the library, in this process."""
    from . import browse, explore, wordpage
    for module in (__import__(__name__, fromlist=['x']), browse, explore, wordpage):
        for value in vars(module).values():
            if callable(getattr(value, 'cache_clear', None)):
                value.cache_clear()
    close()


@functools.lru_cache(maxsize=4)
def _progress(ver: str) -> dict:
    with open_store() as store:
        found = store.progress()
        if found is None:
            # A release made before releases counted this: count it here, the package's way. Fine for
            # a small release; a large one carries its own count, so no worker adds up every book.
            from rarewords.release import progress_of
            found = {'as_of': None, 'sources': progress_of(store.db), 'pipeline': None}
    return found


def progress() -> dict:
    """How far the library's books have been checked, by source, and what is still to come
    (``Reader.progress()``'s shape)."""
    return _progress(version())


@functools.lru_cache(maxsize=4)
def _totals(ver: str) -> dict:
    with open_store() as store:
        return store.totals()


def totals() -> dict:
    """The library's figures, added up when the release was made."""
    return _totals(version())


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


def percent(share: float) -> str:
    """A share for reading: "45%", "2.7%", "<0.1%"."""
    value = share * 100
    if 0 < value < 0.1:
        return '<0.1%'
    return f'{value:.0f}%' if value >= 9.95 or value == 0 else f'{value:.1f}%'


def rights_line(book: dict) -> str:
    # Never name Project Gutenberg next to its texts (trademark); the stored
    # rights line of those books says only where they are public domain.
    if book['source'] == 'standard-ebooks':
        return 'Text: public domain in the USA. Standard Ebooks edition, released under CC0.'
    if book['source'] == 'gutenberg':
        return 'Text: public domain in the USA.'
    if book['source'] == 'fadedpage':  # its books are chosen by Canadian law; some are still in copyright in the USA
        return 'Text: public domain in Canada. It may still be in copyright in other countries.'
    if book.get('kind') == 'counts':
        return 'Word counts: HathiTrust Research Center Extracted Features, CC BY 4.0. ' + HATHI_VIEW[hathi_view(book)][1]
    return book['rights'] or ''


# What HathiTrust shows of a volume, by its rights code: (view, said on the book page).
HATHI_VIEW = {
    'full': ('full', 'HathiTrust shows the scanned pages.'),
    'us': ('us', 'HathiTrust shows the scanned pages to readers in the USA.'),
    'search': ('search', 'The book is in copyright: HathiTrust shows only which pages a word is on.'),
}


def hathi_view(book: dict) -> str:
    rights = (book.get('rights') or '').strip().lower()
    if rights in ('pd', 'cc-zero', 'cc-by-4.0', 'cc-by-3.0') or rights.startswith('cc-'):
        return 'full'
    if rights == 'pdus':
        return 'us'
    return 'search'   # ic, und, op and anything not known


def hathi_urls(htid: str) -> dict:
    """Addresses at HathiTrust for one volume: the volume, a scan page (SEQ) and a search in it (WORD)."""
    from urllib.parse import quote
    volume = quote(htid, safe='')
    return {
        'volume': f'https://babel.hathitrust.org/cgi/pt?id={volume}',
        'page': f'https://babel.hathitrust.org/cgi/pt?id={volume}&seq=SEQ',
        'search': f'https://babel.hathitrust.org/cgi/pt/search?q1=WORD&id={volume}',
    }


def year_of(book: dict) -> int | None:
    """The year a reader sees: of the English text where that differs, else of the work."""
    year = book.get('text_year') or book.get('year')
    return year if year and year < 9999 else None


def year_text(year: int) -> str:
    """A year as a reader writes it: 1851, or 416 BC."""
    return f'{-year} BC' if year < 0 else str(year)


def book_record(book: dict, counts: dict | None = None) -> dict:
    """What the pages show of a book (a Reader row), with its list counts when given."""
    title, subtitle = split_title(book['title'])
    record = {
        'slug': book['slug'],
        'key': book['key'],
        'kind': book.get('kind') or 'text',
        'title': title,
        'subtitle': subtitle,
        'full_title': book['title'],
        'author': book['author'] or '',
        'year': year_of(book),
        'approximate': book.get('year_from') == 'author',
        'source': book['source'],
        'rights': rights_line(book),
        'htid': book.get('htid'),
    }
    stats = book.get('stats') or {}
    # Which paid checks the book has had: a meaning for each word, every use, old meanings.
    record['checked'] = {'definitions': bool(stats.get('definitions')), 'every': stats.get('uses_per_word') == 'all',
                         'old': bool(stats.get('old_meanings'))}
    record['when'] = (('c. ' if record['approximate'] else '') + year_text(record['year'])) if record['year'] else ''
    if record['kind'] == 'counts' and record['htid']:
        record['hathi'] = {'view': hathi_view(book), **hathi_urls(record['htid'])}
    if counts is not None:
        record['counts'] = {name: entry['entries'] for name, entry in counts.items()}
        record['by_cutoff'] = {
            name: {cutoff: counts.get(name, {}).get(f'at_{round(cutoff * 100)}', 0) for cutoff in CUTOFFS}
            for name in SCORED
        }
    return record


@functools.lru_cache(maxsize=BOOKS_CACHED)
def _find_book(ver: str, key: str) -> tuple[dict | None, bool]:
    with open_store() as store:
        book = store.book_by_key(key)
        canonical = book is not None
        if book is None:
            book = store.book(key)  # an internal name still finds its book
        if book is not None and book['work_id'] != book['id']:
            # A second copy of a work: its address leads to the copy that stands for the work.
            row = store.db.execute('SELECT * FROM books WHERE id = ?', (book['work_id'],)).fetchone()
            book, canonical = (store._book(row), False) if row else (book, canonical)
        if book is None:
            return None, False
        return book_record(book, store.book_counts(book['slug'])), canonical


def find_book(key: str) -> tuple[dict | None, bool]:
    """(book, is_canonical_address) for a readable key, a copy's key or an internal slug."""
    return _find_book(version(), key)


# -------------------------------------------------------------------- lists

def _printed(forms: dict) -> str | None:
    return max(forms.items(), key=lambda kv: kv[1])[0] if forms else None


def _definition(word: dict) -> dict | None:
    """Which definition to show (PROJECT_SUMMARY, "Display rules")."""
    fitted = word.get('definition') or {}
    if fitted.get('n', 0) > 0 and fitted.get('gloss'):
        found = {'text': fitted['gloss'], 'fitted': True, 'of': fitted.get('of')}
        if fitted.get('by') == 'record':
            found['usual'] = True  # from the word's record in other books: no sentence here was judged
        return found
    if word.get('gloss'):
        return {'text': word['gloss'], 'fitted': False, 'of': None}
    return None


def _first(entry: dict) -> list[int] | None:
    first = entry.get('first')
    if first is None and entry.get('occurrences'):
        first = entry['occurrences'][0]
    return [first['section'], first['para'], first['start']] if first else None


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
        'places': word['places'] if word.get('places') is not None else len(word['occurrences'] or ()),
        'first': _first(word),
        # A book known by word counts: the scan pages the word is on, [sequence, uses], first PAGES_SHOWN.
        'pages': [list(p) for p in sorted(word['pages'])[:PAGES_SHOWN]] if word.get('pages') else None,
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


def _reading_order(entry: dict) -> tuple:
    return (entry['first'] is None, entry['first'] or [0, 0, 0], entry['lemma'])


@functools.lru_cache(maxsize=512)
def _list_page(ver: str, slug: str, name: str, cutoff: float | None, offset: int) -> bytes:
    with open_store() as store:
        counts = store.book_counts(slug).get(name, {})
        if name == 'senses':
            # Old meanings: a few dozen per seed book at most, so sorted here.
            entries = sorted((_sense_entry(sense) for sense in store.senses(slug)), key=_reading_order)
            total, entries = len(entries), entries[offset:offset + LIST_PAGE]
        else:
            scored = name in SCORED
            total = counts.get(f'at_{round(cutoff * 100)}' if scored else 'entries', 0)
            rows = store.words(slug, name, max_known=cutoff if scored else None, unscored=True,
                               order='rarity' if name == 'unknown' else 'reading',
                               limit=LIST_PAGE, offset=offset, occurrences=False)
            entries = [_word_entry(word, name) for word in rows]
    body = {'total': total, 'offset': offset, 'size': LIST_PAGE, 'entries': entries}
    return json.dumps(body, ensure_ascii=False, separators=(',', ':')).encode('utf-8')


def list_page(slug: str, name: str, cutoff: float | None = None, offset: int = 0) -> bytes:
    """One page of a book's list, as JSON: in reading order (unknown words: most used first), and
    for a scored list only the entries known by at most ``cutoff`` (unscored ones always)."""
    if name not in LISTS:
        raise KeyError(name)
    if name in SCORED:
        cutoff = DEFAULT_CUTOFF if cutoff is None else cutoff
        if cutoff not in CUTOFFS:
            raise ValueError(f'cutoff is one of {CUTOFFS}')
    else:
        cutoff = None
    return _list_page(version(), slug, name, cutoff, max(int(offset), 0))


# ---------------------------------------------------------------- sentences

PLACE_MAX = 60   # characters of a section's name shown under a sentence


def place_name(title: str | None) -> str:
    """A section's name short enough for the line under a sentence. Some names are several
    headings joined with ': ' (a part and its chapter, or a title page the build took in):
    a long one keeps its last heading, or failing that is cut."""
    title = ' '.join((title or '').split())
    if len(title) <= PLACE_MAX:
        return title
    last = title.rsplit(': ', 1)[-1]
    if 0 < len(last) <= PLACE_MAX:
        return last
    return title[:PLACE_MAX - 1].rsplit(' ', 1)[0].rstrip(' :;,.') + '…'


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
        'title': place_name(title),
        'full_title': title or '',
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
