"""Library-wide reading: the landing page (numbers, word of the day, short
lists, the finders) and the Words and Books pages.

Everything here is paged or capped, so no page sends the whole library: it is
expected to grow to tens of thousands of books. Like the rest of the app,
every cache is keyed on ``library.version()``.
"""

from __future__ import annotations

import datetime
import functools
import hashlib

from . import library, wordpage

PAGE = 50
SUGGEST = 5
QUERY_MAX = 60

# The Words page's tabs: name -> (label, what the rows are).
WORD_TABS = {
    'words': ('Rare words', 'Words most readers would need to look up, and how many books use each.'),
    'phrases': ('Phrases', 'Idioms and set phrases that may be unfamiliar, and how many books use each.'),
    'senses': ('Old meanings', 'Everyday words used in a meaning they have since lost.'),
}
WORD_SORTS = {'books': 'Most books', 'rarest': 'Rarest', 'az': 'A–Z'}
BOOK_SORTS = {'title': 'Title', 'author': 'Author', 'year': 'Year', 'words': 'Rare words'}

# Word of the day: a word worth meeting, in enough books to have a story,
# with a sentence short enough to read at a glance.
DAY_MIN_BOOKS = 10
DAY_MAX_KNOWN = 0.70
DAY_MAX_SENTENCE = 220
DAY_MAX_GLOSS = 150
DAY_TRIES = 25


def clean_query(text: str | None) -> str:
    return ' '.join((text or '').split())[:QUERY_MAX]


def page_number(text: str | None) -> int:
    try:
        return max(int(text or 1), 1)
    except ValueError:
        return 1


def _paged(total: int, page: int) -> dict:
    pages = max((total + PAGE - 1) // PAGE, 1)
    page = min(page, pages)
    return {'page': page, 'pages': pages, 'offset': (page - 1) * PAGE, 'total_fmt': f'{total:,}',
            'first': (page - 1) * PAGE + 1 if total else 0, 'last': min(page * PAGE, total)}


def _word_row(row: dict) -> dict:
    return {'lemma': row['lemma'], 'gloss': row['gloss'] or '', 'books': row['books'], 'uses': row['uses'],
            'known': row['known'], 'phrase': row.get('lists') == ['phrases']}


# ------------------------------------------------------------------ senses

@functools.lru_cache(maxsize=4)
def _senses(ver: str) -> list[dict]:
    """Every word listed in an old meaning, one of its old meanings, and its
    totals over the books the site shows."""
    shown = {book['slug'] for book in library.catalogue()['books']}
    found: dict[str, dict] = {}
    with library.open_store() as store:
        for word, meaning, count, slug in store.db.execute(
            'SELECT s.word, s.meaning, s.count, b.slug FROM book_senses s JOIN books b ON b.id = s.book_id'
        ):
            if slug not in shown:
                continue
            row = found.setdefault(word, {'lemma': word, 'gloss': meaning or '', 'books': 0, 'uses': 0,
                                          'known': None, 'phrase': False})
            row['books'] += 1
            row['uses'] += count
    return sorted(found.values(), key=lambda r: (-r['books'], -r['uses'], r['lemma']))


# ------------------------------------------------------------------ numbers

@functools.lru_cache(maxsize=4)
def _overview(ver: str) -> dict:
    books = library.catalogue()['books']
    years = [b['year'] for b in books if b['year']]
    with library.open_store() as store:
        words, _ = store.word_index('', ('words',), 'books', 1)
        phrases, _ = store.word_index('', ('phrases',), 'books', 1)
        _, by_known = store.word_index('', ('words',), 'known', 60)
        _, by_books = store.word_index('', ('words',), 'books', 60)
    senses = _senses(ver)
    counts = {'books': len(books), 'words': words, 'phrases': phrases, 'senses': len(senses)}
    return {
        **counts,
        'fmt': {name: f'{n:,}' for name, n in counts.items()},
        'years': '–'.join(sorted({str(min(years)), str(max(years))})) if years else '',
        # The short lists under "Explore".
        'rarest': [r['lemma'] for r in by_known if r['books'] >= 2][:5],
        'everywhere': [r['lemma'] for r in by_books
                       if r['known'] is not None and r['known'] <= library.DEFAULT_CUTOFF][:5],
        'changed': [r['lemma'] for r in senses[:5]],
    }


def overview() -> dict:
    return _overview(library.version())


# ------------------------------------------------------------------ words

# Queries this long or longer go to the library's own index, which also
# matches the forms a word was met in ("tinged" finds "tinge"). Shorter ones,
# and browsing with no query, read a whole list kept in memory per library
# file: counting the whole library on every request takes seconds.
INDEX_QUERY = 3
_ORDERS = {
    'books': lambda r: (-r['books'], -r['uses'], r['lemma']),
    'rarest': lambda r: (r['known'] is None, r['known'] or 0, r['lemma']),
    'az': lambda r: r['lemma'],
}


@functools.lru_cache(maxsize=4)
def _headwords(ver: str, tab: str) -> tuple[dict, ...]:
    with library.open_store() as store:
        total, _ = store.word_index('', (tab,), 'az', 1)
        _, rows = store.word_index('', (tab,), 'az', total)
    return tuple(_word_row(r) for r in rows)


@functools.lru_cache(maxsize=12)
def _sorted(ver: str, tab: str, sort: str) -> tuple[dict, ...]:
    rows = _senses(ver) if tab == 'senses' else _headwords(ver, tab)
    return tuple(sorted(rows, key=_ORDERS[sort]))


def words(query: str, tab: str, sort: str, page: int) -> dict:
    """One page of headwords across the library, for the Words page."""
    query = clean_query(query).lower()
    tab = tab if tab in WORD_TABS else 'words'
    sort = sort if sort in WORD_SORTS else 'books'
    ver = library.version()
    if tab == 'senses' and sort == 'rarest':
        sort = 'books'
    if tab == 'senses' or len(query) < INDEX_QUERY:
        rows = _sorted(ver, tab, sort)
        if query:
            rows = [r for r in rows if r['lemma'].startswith(query)]
        total = len(rows)
        paging = _paged(total, page)
        rows = list(rows[paging['offset']:paging['offset'] + PAGE])
    else:
        order = {'books': 'books', 'rarest': 'known', 'az': 'az'}[sort]
        with library.open_store() as store:
            total, _ = store.word_index(query, (tab,), order, 1)
            paging = _paged(total, page)
            _, found = store.word_index(query, (tab,), order, PAGE, paging['offset'])
        rows = [_word_row(r) for r in found]
    return {'query': query, 'tab': tab, 'sort': sort, 'total': total, 'rows': rows, **paging}


def suggest_words(query: str) -> dict:
    """The first few headwords (words and phrases) starting with `query`."""
    query = clean_query(query).lower()
    if not query:
        return {'query': query, 'total': 0, 'rows': []}
    with library.open_store() as store:
        total, found = store.word_index(query, ('words', 'phrases'), 'books', SUGGEST)
    return {'query': query, 'total': total, 'rows': [_word_row(r) for r in found]}


# ------------------------------------------------------------------ books

def _century(year: int | None) -> int | None:
    return year // 100 * 100 if year else None


def _book_row(book: dict) -> dict:
    counts = book['counts']
    return {'key': book['key'], 'title': book['title'], 'author': book['author'], 'year': book['year'],
            'words': book['at_default']['words'], 'phrases': book['at_default']['phrases'],
            'senses': counts.get('senses', 0)}


def _match(book: dict, terms: list[str]) -> bool:
    text = f"{book['full_title']} {book['author']}".lower()
    return all(term in text for term in terms)


def books(query: str, sort: str, written: str, page: int) -> dict:
    """One page of the book list, for the Books page."""
    query = clean_query(query)
    sort = sort if sort in BOOK_SORTS else 'title'
    everything = library.catalogue()['books']
    centuries = sorted({c for c in (_century(b['year']) for b in everything) if c is not None})
    try:
        century = int(written.rstrip('s')) if written else None
    except ValueError:
        century = None
    if century not in centuries:
        century = None
    terms = query.lower().split()
    found = [b for b in everything
             if (century is None or _century(b['year']) == century) and (not terms or _match(b, terms))]
    article = ('the ', 'a ', 'an ')

    def title_key(b):
        title = b['title'].lower()
        for word in article:
            title = title.removeprefix(word)
        return title

    keys = {
        'title': lambda b: (title_key(b), b['key']),
        'author': lambda b: (b['surname'].lower(), b['author'].lower(), title_key(b)),
        'year': lambda b: (b['year'] is None, b['year'] or 0, title_key(b)),
        'words': lambda b: (-b['at_default']['words'], title_key(b)),
    }
    found.sort(key=keys[sort])
    paging = _paged(len(found), page)
    return {
        'query': query, 'sort': sort, 'written': f'{century}s' if century is not None else '',
        'centuries': [f'{c}s' for c in centuries], 'total': len(found), 'library_total': len(everything),
        'rows': [_book_row(b) for b in found[paging['offset']:paging['offset'] + PAGE]], **paging,
    }


def suggest_books(query: str) -> dict:
    terms = clean_query(query).lower().split()
    if not terms:
        return {'query': '', 'total': 0, 'rows': []}
    found = [b for b in library.catalogue()['books'] if _match(b, terms)]
    found.sort(key=lambda b: (not b['title'].lower().startswith(terms[0]), b['title'].lower()))
    return {'query': ' '.join(terms), 'total': len(found), 'rows': [_book_row(b) for b in found[:SUGGEST]]}


# ------------------------------------------------------------------ word of the day

@functools.lru_cache(maxsize=4)
def _pool(ver: str) -> tuple[str, ...]:
    with library.open_store() as store:
        _, rows = store.word_index('', ('words',), 'books', 3000)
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
