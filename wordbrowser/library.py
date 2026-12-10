"""Read access to the rarewords library, built offline.

The site never writes to the library. ``RAREWORDS_LIBRARY`` names either one
SQLite file or a release folder: a folder holding the library's files and a
``manifest.json`` that names them with their checksums. Either way a release
never changes once installed; a new one is installed beside it and the
setting's symlink is switched (see the ``rarewords_install`` command). So
everything read from it can be cached until it is replaced: ``version()``
changes with the release, and every cache below is keyed on it.

Each worker thread keeps one read-only connection per release, opened with
``mode=ro`` (and ``immutable=1`` outside development, where the file can be
rebuilt under a running server). Opening never writes, even to bring an
older library's tables up to date: that happens once, at install.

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
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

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

# The library formats this site can read: meta.format_version, when the
# library states one (libraries before it was introduced state none).
FORMATS = frozenset({'1'})
# What this site reads, by table. A library missing any of it is refused
# with a clear message instead of failing inside a page.
REQUIRED = {
    'books': {'id', 'slug', 'source', 'title', 'author', 'rights', 'stats', 'year', 'text_year', 'same_as'},
    'lemmas': {'id', 'lemma', 'gloss', 'labels'},
    'book_words': {'book_id', 'lemma_id', 'bucket', 'count', 'known', 'forms', 'occurrences', 'definition',
                   'meanings'},
    'book_senses': {'book_id', 'word', 'meaning', 'count', 'uses', 'checked', 'occurrences', 'by_meaning'},
    'word_forms': {'form', 'lemma_id'},
    'sections': {'book_id', 'idx', 'title', 'body'},
}
MANIFEST = 'manifest.json'
# Read-only file mapping: the OS keeps the hot pages of the library in memory.
MMAP_BYTES = 1 << 30


class Unavailable(Exception):
    """The library, or the rarewords package, is missing or cannot be read."""


# ---------------------------------------------------------------- releases

@functools.lru_cache(maxsize=8)
def _manifest(folder: str, stamp: int) -> dict:
    try:
        with open(os.path.join(folder, MANIFEST), encoding='utf-8') as handle:
            manifest = json.load(handle)
        manifest['files']['library']['path']  # noqa: B018 - must be there
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise Unavailable(f'{folder} has no readable {MANIFEST}: {error}') from error
    return manifest


def manifest_of(folder: str) -> dict:
    """The manifest of a release folder, read once per change to it."""
    try:
        stamp = os.stat(os.path.join(folder, MANIFEST)).st_mtime_ns
    except OSError as error:
        raise Unavailable(f'no {MANIFEST} in {folder}') from error
    return _manifest(folder, stamp)


def library_path() -> str:
    """The library's SQLite file, through the release folder if there is one."""
    configured = settings.RAREWORDS_LIBRARY
    real = os.path.realpath(configured)
    if os.path.isdir(real):
        return os.path.join(real, manifest_of(real)['files']['library']['path'])
    return configured


def version() -> str:
    """Changes whenever the library is replaced (also through a symlink)."""
    path = library_path()
    try:
        real = os.path.realpath(path)
        st = os.stat(real)
    except OSError as error:
        raise Unavailable(f'no library at {path}') from error
    return hashlib.sha1(f'{real}|{st.st_mtime_ns}|{st.st_size}'.encode()).hexdigest()[:16]


# ---------------------------------------------------------------- reading

def check_format(db: sqlite3.Connection) -> None:
    """Refuse a library this site cannot read. Raises Unavailable."""
    try:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if 'meta' in tables:
            row = db.execute("SELECT value FROM meta WHERE key = 'format_version'").fetchone()
            if row and row[0] not in FORMATS:
                raise Unavailable(f'library format {row[0]} is newer than this site reads ({", ".join(sorted(FORMATS))})')
        for table, columns in REQUIRED.items():
            if table not in tables:
                raise Unavailable(f'the library has no {table} table')
            have = {row[1] for row in db.execute(f'PRAGMA table_info({table})')}
            missing = columns - have
            if missing:
                raise Unavailable(f'the library\'s {table} table lacks {", ".join(sorted(missing))}')
    except sqlite3.DatabaseError as error:
        raise Unavailable(f'not a library: {error}') from error


def connect(path: str, immutable: bool) -> sqlite3.Connection:
    """A read-only connection that never writes to the file, not even a journal."""
    uri = Path(os.path.realpath(path)).as_uri() + '?mode=ro' + ('&immutable=1' if immutable else '')
    try:
        db = sqlite3.connect(uri, uri=True)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA query_only = ON')
        db.execute(f'PRAGMA mmap_size = {MMAP_BYTES}')
    except sqlite3.Error as error:
        raise Unavailable(f'cannot open {path}: {error}') from error
    return db


def _immutable() -> bool:
    return getattr(settings, 'RAREWORDS_IMMUTABLE', not settings.DEBUG)


_local = threading.local()


def _reader_class():
    try:
        from rarewords.store import Store
    except ImportError as error:
        raise Unavailable('the rarewords package is not installed') from error

    class Reader(Store):
        """The package's queries over a read-only connection that outlives a request.

        Store's own constructor opens the file for writing and adds missing
        columns; this one only takes a connection."""

        def __init__(self, path: str, db: sqlite3.Connection):  # noqa: super().__init__ deliberately not called
            self.path = Path(path)
            self.db = db
            self._sections = {}

        def close(self) -> None:
            pass  # kept for the next request; replaced when the release changes

    return Reader


def close() -> None:
    """Drop this thread's connection (tests, and the benchmark's cold runs)."""
    reader = getattr(_local, 'reader', None)
    if reader is not None:
        reader.db.close()
    _local.reader = _local.version = None


@contextmanager
def open_store():
    """The package's Store queries over this thread's read-only connection."""
    Reader = _reader_class()
    ver = version()  # raises Unavailable if the library is gone
    if getattr(_local, 'reader', None) is None or _local.version != ver:
        close()
        path = library_path()
        db = connect(path, _immutable())
        try:
            check_format(db)
        except Unavailable:
            db.close()
            raise
        _local.reader, _local.version = Reader(path, db), ver
    yield _local.reader


def clear_caches() -> None:
    """Forget everything read from the library, in this process."""
    from . import browse, wordpage
    for module in (__import__(__name__, fromlist=['x']), browse, wordpage):
        for value in vars(module).values():
            if callable(getattr(value, 'cache_clear', None)):
                value.cache_clear()
    close()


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
