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
        'years': (str(first) if first == last else f'{first}–{last}') if first and last else '',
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
            'approximate': record['approximate'], 'kind': record['kind'],
            'words': book.get('rare_words') or 0,
            'phrases': counts.get('phrases', {}).get('at_85', 0),
            'senses': counts.get('senses', {}).get('entries', 0)}


def _book_rows(store, books: list[dict]) -> list[dict]:
    return [_book_row(book, store.book_counts(book['slug'])) for book in books]


def _century_list(figures: dict) -> list[int]:
    first, last = figures.get('first_year'), figures.get('last_year')
    if not first or not last:
        return []
    return list(range(first // 100 * 100, last // 100 * 100 + 1, 100))


@functools.lru_cache(maxsize=256)
def _books(ver: str, query: str, sort: str, century: int | None, page: int) -> dict:
    figures = library.totals()
    library_total = figures['works_text'] + figures['works_counts']
    years = (century, century + 99) if century is not None else None
    with library.open_store() as store:
        total, _ = store.book_list(query, order=sort, limit=0, years=years)
        paging = _paged(total, page)
        _, found = store.book_list(query, order=sort, limit=PAGE, offset=paging['offset'], years=years)
        rows = _book_rows(store, found)
    return {
        'query': query, 'sort': sort, 'written': f'{century}s' if century is not None else '',
        'centuries': [f'{c}s' for c in _century_list(figures)], 'total': total, 'library_total': library_total,
        'library_total_fmt': f'{library_total:,}', 'rows': rows, **paging,
    }


def books(query: str, sort: str, written: str, page: int) -> dict:
    """One page of the book list, for the Books page."""
    query = clean_query(query)
    sort = sort if sort in BOOK_SORTS else 'title'
    try:
        century = int(written.rstrip('s')) if written else None
    except ValueError:
        century = None
    if century not in _century_list(library.totals()):
        century = None
    return _books(library.version(), query, sort, century, page)


def suggest_books(query: str) -> dict:
    query = clean_query(query)
    if not any(char.isalnum() for char in query):
        return {'query': '', 'total': 0, 'rows': []}
    with library.open_store() as store:
        total, found = store.book_list(query, limit=SUGGEST)
        rows = _book_rows(store, found)
    return {'query': query, 'total': total, 'rows': rows}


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
            return {'lemma': lemma, 'known': page['known'], 'summary': page['summary'], 'day': day, **found}
    return None


def word_of_the_day(day: datetime.date) -> dict | None:
    return _word_of_the_day(library.version(), day)
