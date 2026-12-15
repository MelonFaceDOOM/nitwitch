"""Library-wide reading: the landing page (numbers, word of the day, short
lists, the finders) and the Words and Books pages.

Nothing here adds up the library: the figures and the orders come from the
tables the release was made with, and every list is read one page at a time
(``PAGE`` rows, at most ``MAX_PAGES`` pages deep). Like the rest of the app,
every cache is keyed on ``library.version()``.
"""

from __future__ import annotations

import datetime
import functools
import hashlib

from django.urls import reverse

from . import library, wordpage

PAGE = 50
# The deepest page a list goes to; past it, the page asks for a narrower search.
MAX_PAGES = 200
SUGGEST = 5
QUERY_MAX = 60

# The Words page's tabs: name -> (label, what the rows are).
WORD_TABS = {
    'words': ('Rare words', 'Words most readers would need to look up, and how many books use each.'),
    'phrases': ('Phrases', 'Idioms and set phrases that may be unfamiliar, and how many books use each.'),
    'senses': ('Old meanings', 'Everyday words used in a meaning they have since lost.'),
}
WORD_SORTS = {'books': 'Most books', 'rarest': 'Rarest', 'az': 'A–Z'}
_WORD_ORDERS = {'books': 'books', 'rarest': 'known', 'az': 'az'}
BOOK_SORTS = {'title': 'Title', 'author': 'Author', 'year': 'Year', 'words': 'Rare words'}

# Word of the day: a word worth meeting, in enough books to have a story,
# with a sentence short enough to read at a glance.
DAY_MIN_BOOKS = 10
DAY_MAX_KNOWN = 0.70
DAY_MAX_SENTENCE = 220
DAY_MAX_GLOSS = 150
DAY_TRIES = 25
DAY_POOL = 3000


def clean_query(text: str | None) -> str:
    return ' '.join((text or '').split())[:QUERY_MAX]


def page_number(text: str | None) -> int:
    try:
        return min(max(int(text or 1), 1), MAX_PAGES)
    except ValueError:
        return 1


def _paged(total: int, page: int) -> dict:
    pages = max((total + PAGE - 1) // PAGE, 1)
    reachable = min(pages, MAX_PAGES)
    page = min(page, reachable)
    return {'page': page, 'pages': reachable, 'more_pages': pages > reachable, 'offset': (page - 1) * PAGE,
            'total_fmt': f'{total:,}', 'first': (page - 1) * PAGE + 1 if total else 0,
            'last': min(page * PAGE, total)}


def _word_row(row: dict) -> dict:
    return {'lemma': row['lemma'], 'gloss': row['gloss'] or '', 'books': row['books'], 'uses': row['uses'],
            'known': row['known'], 'phrase': row.get('lists') == ['phrases']}


# ------------------------------------------------------------------ senses

@functools.lru_cache(maxsize=4)
def _senses(ver: str) -> tuple[dict, ...]:
    """Every word listed in an old meaning, one of its old meanings, and its totals.

    Old meanings were judged in the seed books only: a few hundred headwords,
    so the whole list is small enough to keep."""
    with library.open_store() as store:
        meanings = dict(store.db.execute('SELECT word, MIN(meaning) FROM book_senses GROUP BY word'))
        rows = store.sense_words()
    return tuple(
        {'lemma': row['word'], 'gloss': meanings.get(row['word']) or '', 'books': row['books'],
         'uses': row['count'], 'known': None, 'phrase': False}
        for row in sorted(rows, key=lambda r: (-r['books'], -r['count'], r['word']))
    )


# ------------------------------------------------------------------ numbers

def _fmt(n: int) -> str:
    return f'{n:,}'


@functools.lru_cache(maxsize=4)
def _overview(ver: str) -> dict:
    figures = library.totals()
    with library.open_store() as store:
        _, by_known = store.word_index('', ('words',), 'known', 60)
        _, by_books = store.word_index('', ('words',), 'books', 60)
    senses = _senses(ver)
    counts = {
        'books': figures['works_text'] + figures['works_counts'],
        'books_text': figures['works_text'],
        'books_counts': figures['works_counts'],
        'words': figures['words'],
        'phrases': figures['phrases'],
        'senses': len(senses),
    }
    first, last = figures.get('first_year'), figures.get('last_year')
    return {
        **counts,
        'fmt': {name: _fmt(n) for name, n in counts.items()},
        'years': (library.year_text(first) if first == last else f'{library.year_text(first)}–{library.year_text(last)}')
                 if first is not None and last is not None else '',
        # The short lists under "Explore".
        'rarest': [r['lemma'] for r in by_known if r['books'] >= 2][:5],
        'everywhere': [r['lemma'] for r in by_books
                       if r['known'] is not None and r['known'] <= library.DEFAULT_CUTOFF][:5],
        'changed': [r['lemma'] for r in senses[:5]],
    }


def overview() -> dict:
    return _overview(library.version())


# ------------------------------------------------------------------ words

def _sense_page(ver: str, query: str, sort: str, page: int) -> tuple[int, dict, list[dict]]:
    rows = _senses(ver)
    if query:
        rows = [r for r in rows if r['lemma'].startswith(query)]
    if sort == 'az':
        rows = sorted(rows, key=lambda r: r['lemma'])
    paging = _paged(len(rows), page)
    return len(rows), paging, list(rows[paging['offset']:paging['offset'] + PAGE])


@functools.lru_cache(maxsize=256)
def _words(ver: str, query: str, tab: str, sort: str, page: int) -> dict:
    if tab == 'senses':
        total, paging, rows = _sense_page(ver, query, sort, page)
    else:
        order = _WORD_ORDERS[sort]
        with library.open_store() as store:
            total, _ = store.word_index(query, (tab,), order, 1)
            paging = _paged(total, page)
            _, found = store.word_index(query, (tab,), order, PAGE, paging['offset'])
        rows = [_word_row(r) for r in found]
    return {'query': query, 'tab': tab, 'sort': sort, 'total': total, 'rows': rows, **paging}


def words(query: str, tab: str, sort: str, page: int) -> dict:
    """One page of headwords across the library, for the Words page."""
    query = clean_query(query).lower()
    tab = tab if tab in WORD_TABS else 'words'
    sort = sort if sort in WORD_SORTS else 'books'
    if tab == 'senses' and sort == 'rarest':
        sort = 'books'
    return _words(library.version(), query, tab, sort, page)


def suggest_words(query: str) -> dict:
    """The first few headwords (words and phrases) starting with `query`."""
    query = clean_query(query).lower()
    if not query:
        return {'query': query, 'total': 0, 'rows': []}
    with library.open_store() as store:
        total, found = store.word_index(query, ('words', 'phrases'), 'books', SUGGEST)
    return {'query': query, 'total': total, 'rows': [_word_row(r) for r in found]}


# ------------------------------------------------------------------ books

def _book_row(book: dict, counts: dict) -> dict:
    record = library.book_record(book)
    return {'key': record['key'], 'title': record['title'], 'author': record['author'], 'year': record['year'],
            'approximate': record['approximate'], 'when': record['when'], 'kind': record['kind'],
            'words': book.get('rare_words') or 0,
            'phrases': counts.get('phrases', {}).get('at_85', 0),
            'senses': counts.get('senses', {}).get('entries', 0)}


def _book_rows(store, books: list[dict]) -> list[dict]:
    return [_book_row(book, store.book_counts(book['slug'])) for book in books]


EARLY = 1500   # books written before this year are one choice on the Books page, "Before 1500"


def _century_list(figures: dict) -> list[int]:
    """The choices under "Written": the start of each century, and EARLY - 1 standing for every year before EARLY."""
    first, last = figures.get('first_year'), figures.get('last_year')
    if first is None or last is None:
        return []
    centuries = list(range(max(first, EARLY) // 100 * 100, last // 100 * 100 + 1, 100))
    return ([EARLY - 1] if first < EARLY else []) + centuries


def _written(century: int) -> str:
    return f'before-{EARLY}' if century == EARLY - 1 else f'{century}s'


def _written_label(century: int) -> str:
    return f'Before {EARLY}' if century == EARLY - 1 else f'{century}s'


BOOK_KINDS = {'': 'All', 'text': 'With text', 'counts': 'Word counts'}


@functools.lru_cache(maxsize=256)
def _books(ver: str, query: str, sort: str, century: int | None, kind: str, page: int) -> dict:
    figures = library.totals()
    library_total = figures['works_text'] + figures['works_counts']
    years = None if century is None else (None, EARLY - 1) if century == EARLY - 1 else (century, century + 99)
    with library.open_store() as store:
        total, _ = store.book_list(query, kind=kind or None, order=sort, limit=0, years=years)
        paging = _paged(total, page)
        _, found = store.book_list(query, kind=kind or None, order=sort, limit=PAGE, offset=paging['offset'],
                                   years=years)
        rows = _book_rows(store, found)
    return {
        'query': query, 'sort': sort, 'kind': kind, 'written': _written(century) if century is not None else '',
        'written_label': _written_label(century) if century is not None else '',
        'centuries': [(_written(c), _written_label(c)) for c in _century_list(figures)], 'total': total, 'library_total': library_total,
        'library_total_fmt': f'{library_total:,}', 'rows': rows, **paging,
    }


def books(query: str, sort: str, written: str, page: int, kind: str = '') -> dict:
    """One page of the book list, for the Books page."""
    query = clean_query(query)
    sort = sort if sort in BOOK_SORTS else 'title'
    try:
        century = (EARLY - 1 if written == f'before-{EARLY}' else int(written.rstrip('s'))) if written else None
    except ValueError:
        century = None
    if century not in _century_list(library.totals()):
        century = None
    return _books(library.version(), query, sort, century, kind if kind in BOOK_KINDS else '', page)


SUGGESTIONS_CACHED = 1024  # queries a worker remembers: the common prefixes ("t", "th", "the") are typed over and over


@functools.lru_cache(maxsize=SUGGESTIONS_CACHED)
def _suggest_books(ver: str, query: str) -> dict:
    with library.open_store() as store:
        total, found = store.book_list(query, limit=SUGGEST)
        rows = _book_rows(store, found)
    return {'query': query, 'total': total, 'rows': rows}


def suggest_books(query: str) -> dict:
    """The first few books matching `query`, and how many match. A search that matches most of the
    library counts tens of thousands of books (50–75 ms at full size), so results are kept."""
    query = clean_query(query)
    if not any(char.isalnum() for char in query):
        return {'query': '', 'total': 0, 'rows': []}
    return _suggest_books(library.version(), query)


# ------------------------------------------------------------------ progress

# What each source is called on the landing page. The volunteer transcriptions are not named
# after the project that made them (its name is a trademark the site does not use).
SOURCES = {
    'gutenberg': ('Volunteer transcriptions', 'public-domain books, typed and proofread by volunteers'),
    'standard-ebooks': ('Standard Ebooks', 'carefully edited public-domain books'),
    'fadedpage': ('Faded Page', 'public-domain books from Distributed Proofreaders Canada'),
    'hathitrust': ('HathiTrust scans', 'word counts only: the text is not in the library'),
}
# The checks, in the order a book gets them: (key, heading, what a reader gets).
CHECKS = (
    ('found', 'Rare words found', 'Every book is read for the words most readers would need to look up, '
                                  'with the sentences they are in (or, for scans, the pages).'),
    ('defined', 'A meaning for each word', 'A language model picked the dictionary definition that fits each '
                                           'word’s first use in the book.'),
    ('every', 'Every use matched', 'The same for every use of the word, so a word used in two senses is '
                                   'listed under both.'),
    ('old', 'Old meanings checked', 'Everyday words read sentence by sentence for meanings they have since lost.'),
)


def _cell(n: int, of: int) -> dict:
    share = 100 * n / of if of else 0
    return {'n': n, 'fmt': f'{n:,}', 'pct': f'{share:.1f}' if 0 < share < 1 else f'{share:.0f}', 'width': f'{100 * n / of:.1f}%' if of else '0%'}


def _progress_row(label: str, note: str, works: int, done: dict | None) -> dict:
    cells = [_cell(works, works)]
    for key, _, _ in CHECKS[1:]:
        cells.append(_cell(done[key], works) if done is not None else None)
    return {'label': label, 'note': note, 'works': f'{works:,}', 'cells': _labelled(cells)}


def _labelled(cells: list) -> list[dict]:
    """Each cell with its check's name, for the narrow layout where a row becomes a block."""
    return [{'check': heading, 'cell': cell} for (_, heading, _), cell in zip(CHECKS, cells)]


# Why a source's other books are not in the library (releases from 2026-12-11 on say).
HELD_FOR = {'another_copy': 'copies of a book already in', 'has_text': 'already in with their text',
            'too_short': 'too short', 'not_english': 'not in English', 'reference': 'reference books',
            'periodical': 'periodicals', 'other': 'for other reasons'}
WAITING = {'fails_rule': 'not free in Canada yet', 'dates_unknown': 'whose author’s dates are unknown',
           'no_named_writer': 'with no named writer', 'to_fetch': 'to fetch', 'no_file': 'with no usable file',
           'to_bring_in': 'ready to bring in'}


def _reasons(counts: dict | None, labels: dict) -> list[str]:
    found = sorted((counts or {}).items(), key=lambda item: -item[1])
    return [f"{n:,} {labels.get(key, key.replace('_', ' '))}" for key, n in found if n]


@functools.lru_cache(maxsize=4)
def _progress(ver: str) -> dict:
    found = library.progress()
    rows, total, checkable = [], {'defined': 0, 'every': 0, 'old': 0}, 0
    some = first_confirmed = works_all = 0
    entries = {'rare_words': 0, 'defined': 0, 'from_record': 0, 'uses_judged': 0, 'old_judged': 0}
    for entry in sorted(found.get('sources') or [], key=lambda e: (e['kind'] == 'counts', -e['works'])):
        label, note = SOURCES.get(entry['source'], (entry['source'].replace('-', ' ').title(), ''))
        works = entry['works']
        works_all += works
        for key in entries:
            entries[key] += (entry.get('entries') or {}).get(key) or 0
        if entry['kind'] == 'counts' or entry.get('definitions') is None:
            rows.append(_progress_row(label, note, works, None))
            continue
        d, o = entry['definitions'], entry['old_meanings']
        done = {'defined': d['first'] + d['some'] + d['all'], 'every': d['all'],
                'old': o['first_confirmed'] + o['all']}
        some += d['some']
        first_confirmed += o['first_confirmed']
        checkable += works
        for key in total:
            total[key] += done[key]
        rows.append(_progress_row(label, note, works, done))
    left = {key: checkable - n for key, n in total.items()}
    pipeline = []
    for source, row in sorted((found.get('pipeline') or {}).items(),
                              key=lambda item: (list(SOURCES).index(item[0]) if item[0] in SOURCES else len(SOURCES), item[0])):
        label = SOURCES.get(source, (source.replace('-', ' ').title(), ''))[0]
        pipeline.append({'label': label, **{key: f"{row.get(key, 0):,}" for key in ('found', 'in_library', 'held', 'to_look_at')},
                         'any_held': bool(row.get('held')), 'any_left': bool(row.get('to_look_at')),
                         'held_for': _reasons(row.get('held_for'), HELD_FOR), 'waiting': _reasons(row.get('waiting'), WAITING)})
    return {
        'as_of': found.get('as_of'),
        'checks': [{'key': key, 'label': label, 'about': about} for key, label, about in CHECKS],
        'rows': rows,
        'total': _progress_row('All books', '', works_all, None) | {
            'cells': _labelled([_cell(works_all, works_all)] + [_cell(total[key], checkable) for key, _, _ in CHECKS[1:]]),
        } if len(rows) > 1 else None,
        'checkable': f'{checkable:,}',
        'defined': _cell(total['defined'], checkable),
        'left': {key: f'{n:,}' for key, n in left.items()},
        'anything_left': any(left.values()),
        'some': some,
        'first_confirmed': first_confirmed,
        'entries': {key: f'{n:,}' for key, n in entries.items()},
        'has_entries': bool(entries['defined'] or entries['old_judged']),
        'pipeline': pipeline,
    }


def progress() -> dict:
    """How far the books have been checked, for the progress page and the landing page's line about it."""
    return _progress(library.version())


# ------------------------------------------------------------------ sitemaps

SITEMAP_SIZE = 10_000   # addresses a sitemap file (search engines take up to 50,000)
SITEMAP_KINDS = ('books', 'words', 'phrases', 'senses')


@functools.lru_cache(maxsize=4)
def _starts(ver: str) -> dict | None:
    """Where each sitemap file of books and of each word list starts, so a deep file reads as quickly
    as the first: {'books': [None, [title, slug], ...], 'words': [...], 'phrases': [...]}. None for a
    release from before 2026-12-11, or one paged at another size; those are read by offset."""
    with library.open_store() as store:
        pages = store.pages() if hasattr(store, 'pages') else None
    if not pages or pages.get('size') != SITEMAP_SIZE:
        return None
    return {'books': pages['books'], 'words': pages['words']['words'], 'phrases': pages['words']['phrases']}


@functools.lru_cache(maxsize=4)
def _sitemap_parts(ver: str) -> tuple[tuple[str, int], ...]:
    starts = _starts(ver)
    if starts:
        files = {kind: len(starts[kind]) for kind in ('books', 'words', 'phrases')}
    else:
        figures = library.totals()
        sizes = {'books': figures['works_text'] + figures['works_counts'], 'words': figures['words'],
                 'phrases': figures['phrases']}
        files = {kind: -(-n // SITEMAP_SIZE) for kind, n in sizes.items()}
    files['senses'] = -(-len(_senses(ver)) // SITEMAP_SIZE)
    return tuple((kind, n) for kind in SITEMAP_KINDS for n in range(1, files[kind] + 1))


def sitemap_parts() -> tuple[tuple[str, int], ...]:
    """The sitemap files: (kind, number from 1)."""
    return _sitemap_parts(library.version())


def _address(name: str):
    """A fast reverse() for one URL pattern with one argument: thousands of addresses at a time."""
    from urllib.parse import quote
    before, after = reverse(name, args=['ARG']).split('ARG')
    return lambda value: before + quote(value, safe="!$&'()*+,;=/~:@") + after  # as reverse() quotes


@functools.lru_cache(maxsize=16)
def _sitemap(ver: str, kind: str, n: int) -> tuple[str, ...]:
    offset = (n - 1) * SITEMAP_SIZE
    word = _address('wordbrowser:word')
    if kind == 'senses':
        return tuple(word(row['lemma']) for row in _senses(ver)[offset:offset + SITEMAP_SIZE])
    starts = _starts(ver)
    # From where the file before stopped when the release says where that is; else by offset.
    paging = {'after': starts[kind][n - 1]} if starts else {'offset': offset}
    with library.open_store() as store:
        if kind == 'books':
            _, found = store.book_list('', order='title', limit=SITEMAP_SIZE, **paging)
            book = _address('wordbrowser:book')
            return tuple(book(row['key']) for row in found)
        _, found = store.word_index('', (kind,), 'az', SITEMAP_SIZE, **paging)
    return tuple(word(row['lemma']) for row in found)


def sitemap(kind: str, n: int) -> tuple[str, ...]:
    """The paths in one sitemap file. KeyError if there is no such file."""
    if (kind, n) not in sitemap_parts():
        raise KeyError((kind, n))
    return _sitemap(library.version(), kind, n)


# ------------------------------------------------------------------ word of the day

@functools.lru_cache(maxsize=4)
def _pool(ver: str) -> tuple[str, ...]:
    with library.open_store() as store:
        _, rows = store.word_index('', ('words',), 'books', DAY_POOL)
    return tuple(sorted(
        r['lemma'] for r in rows
        if r['books'] >= DAY_MIN_BOOKS and r['known'] is not None and r['known'] <= DAY_MAX_KNOWN and r['gloss']
    ))


def _first_sentence(lemma: str, page: dict) -> dict | None:
    """A short sentence from the word's main meaning, with its book."""
    for group in page['rare']['groups']:
        if group['none'] or group['general'] or not group['gloss'] or len(group['gloss']) > DAY_MAX_GLOSS:
            return None  # only a word whose main meaning reads well in a line or two
        for row in group['rows'][:6]:
            found = wordpage.uses(lemma, group['key'], row['key'], 0, 3)
            for use in found['uses']:
                if len(use['sentence']) <= DAY_MAX_SENTENCE and not use['unsure']:
                    text, (start, end) = use['sentence'], use['hit']
                    return {'gloss': group['gloss'], 'book': row,
                            'before': text[:start], 'hit': text[start:end], 'after': text[end:]}
        return None
    return None


@functools.lru_cache(maxsize=8)
def _word_of_the_day(ver: str, day: datetime.date) -> dict | None:
    pool = _pool(ver)
    if not pool:
        return None
    start = int(hashlib.sha1(day.isoformat().encode()).hexdigest(), 16) % len(pool)
    for step in range(min(DAY_TRIES, len(pool))):
        lemma = pool[(start + step) % len(pool)]
        page = wordpage._build(ver, lemma)
        if not page or not page['rare']:
            continue
        found = _first_sentence(lemma, page)
        if found:
            return {'lemma': lemma, 'known': page['known'], 'summary': page['short_summary'], 'day': day, **found}
    return None


def word_of_the_day(day: datetime.date) -> dict | None:
    return _word_of_the_day(library.version(), day)
