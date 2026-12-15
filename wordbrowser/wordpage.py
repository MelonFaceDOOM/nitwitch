"""A word's page: the books in the library that list it, grouped by meaning,
with a chart of where those books fall in time.

Built from the release Reader's ``page()``. Each book's uses are grouped by
the definition judged for each use (``meanings``); a book where only one use
was judged sits wholly under that meaning, and a book where none was (most
books outside the seed set) under the dictionary's general definition. A work
held twice is counted once.

A common word is in thousands of books. The page reads at most
``BOOKS_READ`` of them (the ones that use it most); its figures (books, uses,
the timeline) are the release's totals over every book. Each meaning shows
its first ``BOOKS_SHOWN`` books in the HTML and the rest come from
``rows()`` when asked for. The chart has a dot per book only while it can
show every book in at most ``DOTS_MAX`` dots. ``books()`` pages through
every book that uses the word.

Everything here is cached per library version and headword.
"""

from __future__ import annotations

import functools
import math

from django.urls import reverse

from . import library

U = 26                   # the grid unit, in pixels: chart rows are whole units
COLOURS = ('#2f6b4a', '#a4502a', '#3b5d8f', '#7d3c6e')   # each >= 4.5:1 against white text
GREY = '#6b6257'
LANES = 4                # coloured lanes; further meanings share one grey lane
BOOKS_SHOWN = 6          # books listed under a meaning before "All N books"
THIN = 5                 # spans with fewer books in the library are hatched
COVERED = 100            # spans with this many books set the bars' scale when the others would flatten them
SPAN = 25                # years per bar, as in rarewords.words.timeline
NONE = '\0none'          # group key: uses no listed definition fits
BOOKS_READ = 300         # books a word page reads (most uses first); the rest are counted, not listed
DOTS_MAX = 300           # more dots than this and the chart shows bars only
MORE_ROWS = 50           # books of one meaning loaded at a time after the first BOOKS_SHOWN
BOOKS_PAGE = 50          # books a page in the Books section
BOOKS_ORDERS = {'uses': 'Most uses', 'year': 'By year'}
BOOKS_KINDS = {'': 'All', 'text': 'With text', 'counts': 'Word counts'}


def plural(n: int, one: str, many: str | None = None) -> str:
    return f'{n:,} {one if n == 1 else (many or one + "s")}'


def _span(lo: int, hi: int) -> str:
    return library.year_text(lo) if lo == hi else f'{library.year_text(lo)}–{library.year_text(hi)}'


def _years(rows: list[dict]) -> str:
    years = [r['year'] for r in rows if r['year']]
    if not years:
        return ''
    lo, hi = min(years), max(years)
    return _span(lo, hi)


# ------------------------------------------------------------------ grouping

def _listed(book: dict) -> dict:
    """What a row needs of a book (a Reader row, with its key)."""
    title, _ = library.split_title(book['title'])
    year = library.year_of(book)
    approximate = book.get('year_from') == 'author'
    return {'slug': book['slug'], 'key': book['key'], 'title': title, 'author': book['author'] or '',
            'year': year, 'when': (('c. ' if approximate else '') + library.year_text(year)) if year else ''}


def _row(book: dict, places: list[int], **extra) -> dict:
    return {
        'slug': book['slug'],
        'key': book['key'],   # the readable address: the only name the page shows
        'url': reverse('wordbrowser:book', args=[book['key']]),
        'title': book['title'],
        'by': ', '.join(x for x in (book['author'], book['when']) if x),
        'year': book['year'],
        'places': places,
        'uses': len(places),
        **extra,
    }


def _ordered(places: list[int], first: int | None) -> list[int]:
    """Book order, but the use a definition was fitted to comes first."""
    places = sorted(set(places))
    if first in places:
        places.remove(first)
        places.insert(0, first)
    return places


def _rare_groups(page: dict) -> list[dict]:
    groups: dict[object, dict] = {}

    def add(key, meaning: dict | None, row: dict) -> None:
        group = groups.setdefault(key, {
            'none': key == NONE,
            'gloss': (meaning or {}).get('gloss'),
            'pos': (meaning or {}).get('pos') or '',
            'of': (meaning or {}).get('of') or '',
            'n': (meaning or {}).get('n') or 0,
            'general': (meaning or {}).get('general', False),
            'rows': [],
        })
        group['rows'].append(row)

    for book in page['books']:
        listed = _listed(book)
        split, fitted = book.get('meanings'), book.get('definition') or {}
        at = fitted.get('at')
        common = {'list': book['list'], 'count': book['count']}
        if split and (split['list'] or split['none']):
            unsure = set(split['unsure'])
            many = len(split['list']) + bool(split['none']) > 1
            for meaning in split['list']:
                places = _ordered(meaning['uses'], at)
                add((meaning.get('of') or '', meaning['gloss']), meaning, _row(
                    listed, places, unsure=[p for p in places if p in unsure],
                    note=_note(len(places), book['count'], split['judged'], split['state'], many),
                    state=split['state'], **common))
            if split['none']:
                places = _ordered(split['none'], at)
                add(NONE, None, _row(
                    listed, places, unsure=[p for p in places if p in unsure],
                    note=_note(len(places), book['count'], split['judged'], split['state'], many),
                    state=split['state'], **common))
        else:
            # One use judged, or the word's usual definition from its record, or nothing
            # asked: the whole book sits under that meaning.
            places = _ordered(list(range(book['count'])), at)
            state = 'record' if fitted.get('by') == 'record' else 'first' if fitted else 'unchecked'
            if fitted.get('n'):
                key, meaning = (fitted.get('of') or '', fitted['gloss']), fitted
            elif not fitted and page['gloss']:
                # Never fitted: the dictionary's general definition, as on the book page.
                key, meaning = ('', page['gloss']), {'gloss': page['gloss'], 'general': True}
            else:
                key, meaning = NONE, None
            add(key, meaning,
                _row(listed, places, unsure=[], note=plural(book['count'], 'use'), state=state, **common))
    return _finish(list(groups.values()), 'r')


def _note(uses: int, count: int, judged: int, state: str, many: bool) -> str:
    if state == 'some':
        return f'{uses} of {judged} checked'
    if many:
        return f'{uses} of {count} uses'
    return plural(count, 'use')


def _old_groups(old: dict, keys: dict) -> list[dict]:
    groups: dict[str, dict] = {}
    order = {meaning: i for i, meaning in enumerate(old['meanings'])}
    for book in old['books']:
        if book['same_as'] or book['slug'] not in keys:
            continue
        listed = _listed({**book, 'key': keys[book['slug']]})
        split = book.get('by_meaning') or [
            # An older file: only the combined label, so each part gets every stored use.
            {'meaning': part, 'uses': list(range(book['count']))} for part in book['meaning'].split(' / ')
        ]
        for entry in split:
            groups.setdefault(entry['meaning'], {
                'none': False, 'gloss': entry['meaning'], 'pos': '', 'of': '',
                'n': order.get(entry['meaning'], len(order)), 'rows': [],
            })['rows'].append(_row(
                listed, sorted(entry['uses']), list='senses', count=book['uses'], unsure=[], state='checked',
                note=f"{len(entry['uses'])} of {book['checked']} checked",
                count_title=f"used {plural(book['uses'], 'time')} in all; {book['checked']} checked",
            ))
    return _finish(list(groups.values()), 'o')


def _finish(groups: list[dict], prefix: str) -> list[dict]:
    """Order, number and colour the meanings; tag books that are under two."""
    groups.sort(key=lambda g: (g['none'], -len(g['rows']), -sum(r['uses'] for r in g['rows']), g['n']))
    for i, group in enumerate(groups):
        group['key'] = f'{prefix}{i + 1}'
        group['num'] = i + 1
        group['colour'] = GREY if group['none'] or i >= LANES else COLOURS[i]
        group['rows'].sort(key=lambda r: (r['year'] is None, r['year'] or 0, r['title']))
        group['books'] = len(group['rows'])
        group['uses'] = sum(r['uses'] for r in group['rows'])
        group['years'] = _years(group['rows'])
        group['more'] = group['books'] > BOOKS_SHOWN
        group['shown'] = group['rows'][:BOOKS_SHOWN]
        for row in group['rows']:
            row['id'] = f"{group['key']}-{row['key']}"
    homes: dict[str, list[dict]] = {}
    for group in groups:
        for row in group['rows']:
            homes.setdefault(row['slug'], []).append(group)
    for group in groups:
        for row in group['rows']:
            row['also'] = [{'num': g['num'], 'colour': g['colour']} for g in homes[row['slug']] if g is not group]
    if groups and groups[0]['rows']:
        groups[0]['rows'][0]['open'] = True
    return groups


# --------------------------------------------------------------------- chart

def _pct(value: float) -> str:
    return f'{value:.2f}%'


def _chart(groups: list[dict], timeline: list[dict], chart_id: str, what: str, every_book: bool,
           text_only: bool = False) -> dict | None:
    """Rows, each a whole unit: two for the bars, one per lane, one for the axis.

    The lanes of dots are drawn only when ``every_book`` is read and there
    are at most ``DOTS_MAX`` dots; otherwise the chart is bars only.
    Horizontal positions are percentages, so the chart fits any width
    without scaling its rows or dots. ``text_only``: the scans are left out
    of this word's figures, so the library's books are those with text.

    A few early books can use a word hundreds of times as often as all later
    ones ("fro" was "from" to Chaucer). Where they would flatten the rest,
    the bars are scaled to the spans with ``COVERED`` books or more, and a
    bar too tall for that is drawn broken, its figure in the caption."""
    if len(groups) > LANES + 1:
        lanes = [*({'groups': [g]} for g in groups[:LANES]), {'groups': groups[LANES:]}]
    else:
        lanes = [{'groups': [g]} for g in groups]
    for lane in lanes:
        first = lane['groups'][0]
        if len(lane['groups']) == 1:
            lane.update(num=first['num'], colour=first['colour'], href=first['key'],
                        label='No listed meaning fits' if first['none'] else first['gloss'])
        else:
            lane.update(num='+', colour=GREY, href=first['key'], label='Other meanings')

    years = [r['year'] for g in groups for r in g['rows'] if r['year']]
    dated = [t for t in timeline if t['books']]
    if not years and not dated:
        return None
    first_year = min([*years, *(t['from'] for t in dated)])
    last_year = max([*years, *(t['to'] for t in dated)])
    hi = max(1950, -(-(last_year + 1) // SPAN) * SPAN)
    lo = min(first_year // SPAN * SPAN - SPAN, hi - 150)
    x = lambda year: (year - lo) / (hi - lo) * 100

    bars = 2 * U
    for i, lane in enumerate(lanes):
        uses: dict[str, tuple[dict, int, dict]] = {}
        for group in lane['groups']:
            for row in group['rows']:
                if row['year']:
                    seen = uses.get(row['slug'])
                    uses[row['slug']] = (row, (seen[1] if seen else 0) + row['uses'], seen[2] if seen else group)
        lane['dots'] = sorted(({
            'x': _pct(x(row['year'])), 'n': n,
            'r': f"{min(10, 3.2 + 2.2 * math.sqrt(max(n - 1, 0))):.1f}",
            'href': f"{group['key']}-{row['key']}",
            'title': f"{row['title']}, {library.year_text(row['year'])}: {plural(n, what)}",
        } for row, n, group in uses.values()), key=lambda d: -d['n'])  # small dots on top
    dots = sum(len(lane['dots']) for lane in lanes)
    no_dots = '' if groups else 'counts'
    if not every_book or dots > DOTS_MAX:
        lanes, dots, no_dots = [], 0, no_dots or 'many'
    for i, lane in enumerate(lanes):
        lane['cy'] = f'{bars + i * U + U / 2:.1f}'

    height = bars + len(lanes) * U + U
    spans = []
    peak = max((t['per_million'] for t in timeline), default=0) or 1
    covered = max((t['per_million'] for t in timeline if t['library_books'] >= COVERED), default=0)
    broken = peak if covered and peak > 3 * covered else 0
    if broken:
        peak = covered * 1.5
    for t in timeline:
        start, end = max(t['from'], lo), min(t['to'] + 1, hi)
        if end <= start:
            continue
        h = max(2.0, min(1, t['per_million'] / peak) * (bars - 6)) if t['per_million'] else 0
        spans.append({
            'x': _pct(x(start) + .15), 'w': _pct(x(end) - x(start) - .3),
            'broken': t['per_million'] > peak, 'thin': t['library_books'] < THIN, 'h': f'{h:.1f}' if h else '', 'y': f'{bars - h:.1f}',
            'title': f"{t['from']}–{t['to']}: {t['per_million']} per million words; "
                     f"{plural(t['books'], 'book')} of {t['library_books']} {'with text' if text_only else 'in the library'}",
        })

    step = next(step for step in (50, 100, 200, 500, 1000) if (hi - lo) / step <= 10)  # at most ten labels
    axis = height - U
    ticks = [{'x': _pct(x(year)), 'year': library.year_text(year)} for year in range(-(-lo // step) * step, hi + 1, step)]
    return {
        'id': chart_id, 'lanes': lanes, 'dots': dots, 'no_dots': no_dots, 'text_only': text_only, 'broken': f'{broken:,.0f}' if broken >= 10 else f'{broken:.1f}' if broken else '',
        'height': height, 'hatch_height': height - U, 'broken_height': bars - 15,
        'rules': [bars + i * U + .5 for i in range(len(lanes) + 1)],
        'spans': spans, 'ticks': ticks, 'axis': axis, 'axis_text': axis + 19,
        'tick_end': axis + 5,
    }


# ---------------------------------------------------------------------- page

def _summary(rare: dict | None, old: dict | None, counted: bool = True) -> str:
    """One or two sentences on the word; counted=False leaves out how many books are known by word counts."""
    parts = []
    if rare:
        what = 'A phrase' if rare['phrase'] else 'A rare word'
        meanings = sum(1 for g in rare['groups'] if not g['none'] and not g.get('general'))
        when = f", {rare['years']}" if rare['years'] else ''
        by_counts = f" ({rare['by_counts']:,} of them known by word counts)" if counted and rare['by_counts'] else ''
        parts.append(f"{what}, used {plural(rare['uses'], 'time')} in {plural(rare['books'], 'book')}{by_counts}{when}"
                     + (f", in {plural(meanings, 'meaning')}." if meanings > 1 else '.'))
    if old:
        when = f", {old['years']}" if old['years'] else ''
        meanings = plural(len(old['groups']), 'meaning')
        if rare:
            parts.append(f"As an everyday word, {plural(old['books'], 'book')} also use it in "
                         f"{'a meaning' if len(old['groups']) == 1 else meanings} it has since lost.")
        else:
            parts.append(f"An everyday word that {plural(old['books'], 'book')} in the library{when} "
                         f"also use in {'a meaning' if len(old['groups']) == 1 else meanings} it has since lost.")
    return ' '.join(parts)


def _section(groups: list[dict], timeline: list[dict], chart_id: str, what: str,
             totals: dict | None = None, left_out: dict | None = None) -> dict | None:
    """One part of the page. With ``totals`` (the rare-word part) it is there
    even with no groups: a word only books known by word counts use."""
    if not groups and not totals:
        return None
    rows = {r['slug']: r for g in groups for r in g['rows']}
    books = totals['books'] if totals else len(rows)
    with_text = totals['with_text'] if totals else books
    return {
        'groups': groups,
        'books': books,
        'with_text': with_text,
        'by_counts': books - with_text,
        'listed': len(rows),
        'uses': totals['uses'] if totals else sum(r['count'] for r in rows.values()),
        'years': totals['years'] if totals else _years(list(rows.values())),
        'left_out': left_out,
        'chart': _chart(groups, timeline, chart_id, what, every_book=len(rows) >= with_text, text_only=bool(left_out)),
    }


def _left_out(found: dict | None) -> dict | None:
    """Why the scans are not counted for a word: they take phrases apart, so "to-morrow" counts there as "morrow"."""
    if not found:
        return None
    return {'scans': library.percent(found['share_counts']), 'text': library.percent(found['share_text']),
            'from': found['from'], 'to': found['to']}


def _keys(store, slugs: set[str]) -> dict[str, str]:
    """The readable address of each of some books, by internal name (works only)."""
    found, slugs = {}, sorted(slugs)
    for start in range(0, len(slugs), 500):
        part = slugs[start:start + 500]
        found.update(store.db.execute(
            f"SELECT slug, key FROM books WHERE work_id = id AND slug IN ({','.join('?' * len(part))})", part))
    return found


@functools.lru_cache(maxsize=512)
def _build(ver: str, lemma: str) -> dict | None:
    with library.open_store() as store:
        page = store.page(lemma, order='uses', limit=0)
        if page is None:
            return None
        with_text = page['totals']['books'] - page['totals'].get('books_by_counts', 0)
        # Meanings come only from books with text: a book known by word counts has no sentences to judge.
        page['books'] = store.word_books(lemma, 'uses', limit=BOOKS_READ, kind='text')[1] if with_text else []
        summary = store.word_summary(lemma) if page['totals']['books'] else None
        old_data = page['old_meanings']
        keys = _keys(store, {book['slug'] for book in old_data['books']}) if old_data else {}

    rare = None
    if summary:
        first = [entry['first_year'] for entry in summary['lists'] if entry['first_year'] and entry['first_year'] < 9999]
        last = [entry['last_year'] for entry in summary['lists'] if entry['last_year'] and entry['last_year'] < 9999]
        span = _span(min(first), max(last)) if first and last else ''
        rare = _section(_rare_groups(page), page['timeline'], 'rare', 'use',
                        {'books': page['totals']['books'], 'with_text': with_text,
                         'uses': page['totals']['uses'], 'years': span},
                        _left_out(page.get('scans_left_out')))
    if rare:
        rare['phrase'] = all(entry['list'] == 'phrases' for entry in summary['lists'])
        states = {r['slug']: r['state'] for g in rare['groups'] for r in g['rows']}
        for state in ('some', 'first', 'record', 'unchecked'):
            rare[state] = sum(1 for found in states.values() if found == state)
    old = _section(_old_groups(old_data, keys), old_data['timeline'], 'old', 'checked use') if old_data else None
    if not rare and not old:
        return None

    places, groups = {}, {}
    for section in (rare, old):
        for group in (section or {}).get('groups', ()):
            groups[group['key']] = group
            for row in group['rows']:
                places[(group['key'], row['key'])] = {
                    'slug': row['slug'], 'list': row['list'], 'places': row['places'], 'unsure': set(row['unsure']),
                }
    return {
        'lemma': page['lemma'],
        'labels': page['labels'] or [],
        'known': page['known'] if rare else None,
        'everyday': bool(old) and not rare,
        'summary': _summary(rare, old),
        'short_summary': _summary(rare, old, counted=False),
        'rare': rare,
        'old': old,
        'places': places,
        'groups': groups,
    }


def find(lemma: str) -> tuple[dict | None, str | None]:
    """(page, None), or (None, headword) when the word is filed under another
    headword, or (None, None)."""
    ver = library.version()
    found = _build(ver, lemma)
    if found:
        return found, None
    if lemma.lower() != lemma and _build(ver, lemma.lower()):
        return None, lemma.lower()
    with library.open_store() as store:
        homes = store.headwords_of(lemma.lower())
    # A spelling filed under one headword (or under several, only one of
    # which any book still lists, as "chimaera" now is under "chimera").
    homes = [home for home in homes[:5] if home != lemma and _build(ver, home)]
    if len(homes) == 1:
        return None, homes[0]
    return None, None


def rows(lemma: str, meaning: str, offset: int) -> dict:
    """More books under one meaning, ``MORE_ROWS`` from ``offset``, as the
    page's own rows are. KeyError if unknown."""
    found = _build(library.version(), lemma)
    if found is None:
        raise KeyError(lemma)
    group = found['groups'][meaning]
    offset = max(int(offset), 0)
    return {
        'total': group['books'], 'offset': offset,
        'rows': [{'id': row['id'], 'b': row['key'], 'url': row['url'], 'title': row['title'], 'by': row['by'],
                  'note': row['note'], 'count_title': row.get('count_title', ''), 'also': row['also']}
                 for row in group['rows'][offset:offset + MORE_ROWS]],
    }


@functools.lru_cache(maxsize=512)
def _books(ver: str, lemma: str, order: str, kind: str, page: int) -> dict:
    from .browse import _paged
    with library.open_store() as store:
        total, _ = store.word_books(lemma, order, limit=0, details=False, kind=kind or None)
        paging = _paged(total, page)
        _, found = store.word_books(lemma, order, limit=BOOKS_PAGE, offset=paging['offset'], details=False,
                                    kind=kind or None)
    rows = []
    for book in found:
        listed = _listed(book)
        rows.append({'key': listed['key'], 'url': reverse('wordbrowser:book', args=[listed['key']]),
                     'title': listed['title'], 'by': ', '.join(x for x in (listed['author'], listed['when']) if x),
                     'uses': book['count'], 'counts': book['kind'] == 'counts'})
    return {'order': order, 'kind': kind, 'total': total, 'rows': rows, **paging}


def books(lemma: str, order: str, kind: str, page: int) -> dict:
    """One page of every book that uses a word (``BOOKS_PAGE`` a page), by
    uses or by year, of either kind or only those with text or by counts."""
    return _books(library.version(), lemma, order if order in BOOKS_ORDERS else 'uses',
                  kind if kind in BOOKS_KINDS else '', page)


SENTENCES = 10


def uses(lemma: str, meaning: str, book: str, offset: int = 0, size: int = SENTENCES) -> dict:
    """Sentences of one book (its readable key) under one meaning, the evidence
    first. KeyError if unknown."""
    found = _build(library.version(), lemma)
    if found is None:
        raise KeyError(lemma)
    entry = found['places'][(meaning, book)]
    slug = entry['slug']
    offset, size = max(int(offset), 0), min(max(int(size), 1), SENTENCES)
    page = []
    with library.open_store() as store:
        titles = store.section_titles(slug)
        stored = store.occurrences(slug, entry['list'], found['lemma'])
        for place in entry['places'][offset:offset + size]:
            if place >= len(stored):
                continue
            use = library.clean_use(store.with_context(slug, stored[place]), titles[stored[place]['section']])
            if use:
                use['unsure'] = place in entry['unsure']
                page.append(use)
    return {'total': len(entry['places']), 'offset': offset, 'size': size, 'uses': page}
