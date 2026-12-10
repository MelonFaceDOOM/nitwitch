"""A word's page: the books in the library that list it, grouped by meaning,
with a chart of where those books fall in time.

Built from ``rarewords.words.page()``, which reads only the library file.
Each book's uses are grouped by the definition judged for each use
(``meanings``); a library file made before uses were judged one by one has
only the definition fitted to one use, and then the whole book sits under
that meaning. A work held twice (``same_as``) is counted once.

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
SPAN = 25                # years per bar, as in rarewords.words.timeline
NONE = '\0none'          # group key: uses no listed definition fits


def plural(n: int, one: str, many: str | None = None) -> str:
    return f'{n} {one if n == 1 else (many or one + "s")}'


def _years(rows: list[dict]) -> str:
    years = [r['year'] for r in rows if r['year']]
    if not years:
        return ''
    lo, hi = min(years), max(years)
    return str(lo) if lo == hi else f'{lo}–{hi}'


# ------------------------------------------------------------------ grouping

def _row(book: dict, places: list[int], **extra) -> dict:
    return {
        'slug': book['slug'],
        'key': book['key'],   # the readable address: the only name the page shows
        'url': reverse('wordbrowser:book', args=[book['key']]),
        'title': book['title'],
        'by': ', '.join(x for x in (book['author'], str(book['year'] or '')) if x),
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


def _rare_groups(page: dict, by_slug: dict) -> list[dict]:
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
        listed = by_slug.get(book['slug'])
        if book['same_as'] or listed is None or listed['slug'] != book['slug']:
            continue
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
            # One use judged (or none): the whole book sits under that meaning.
            places = _ordered(list(range(book['count'])), at)
            if fitted.get('n'):
                key, meaning = (fitted.get('of') or '', fitted['gloss']), fitted
            elif not fitted and page['gloss']:
                # Never fitted: the dictionary's general definition, as on the book page.
                key, meaning = ('', page['gloss']), {'gloss': page['gloss'], 'general': True}
            else:
                key, meaning = NONE, None
            add(key, meaning,
                _row(listed, places, unsure=[], note=plural(book['count'], 'use'), state='first', **common))
    return _finish(list(groups.values()), 'r')


def _note(uses: int, count: int, judged: int, state: str, many: bool) -> str:
    if state == 'some':
        return f'{uses} of {judged} checked'
    if many:
        return f'{uses} of {count} uses'
    return plural(count, 'use')


def _old_groups(old: dict, by_slug: dict) -> list[dict]:
    groups: dict[str, dict] = {}
    order = {meaning: i for i, meaning in enumerate(old['meanings'])}
    for book in old['books']:
        listed = by_slug.get(book['slug'])
        if book['same_as'] or listed is None or listed['slug'] != book['slug']:
            continue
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
        for j, row in enumerate(group['rows']):
            row['id'] = f"{group['key']}-{row['key']}"
            row['hidden'] = j >= BOOKS_SHOWN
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


def _chart(groups: list[dict], timeline: list[dict], chart_id: str, what: str) -> dict | None:
    """Rows, each a whole unit: two for the bars, one per lane, one for the axis.

    Horizontal positions are percentages, so the chart fits any width
    without scaling its rows or dots."""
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
    if not years:
        return None
    hi = max(1950, -(-(max(years) + 1) // SPAN) * SPAN)
    lo = min(min(years) // SPAN * SPAN - SPAN, hi - 150)
    x = lambda year: (year - lo) / (hi - lo) * 100

    bars = 2 * U
    height = bars + len(lanes) * U + U
    spans = []
    peak = max((t['per_million'] for t in timeline), default=0) or 1
    for t in timeline:
        start, end = max(t['from'], lo), min(t['to'] + 1, hi)
        if end <= start:
            continue
        h = max(2.0, t['per_million'] / peak * (bars - 6)) if t['per_million'] else 0
        spans.append({
            'x': _pct(x(start) + .15), 'w': _pct(x(end) - x(start) - .3),
            'thin': t['library_books'] < THIN, 'h': f'{h:.1f}' if h else '', 'y': f'{bars - h:.1f}',
            'title': f"{t['from']}–{t['to']}: {t['per_million']} per million words; "
                     f"{plural(t['books'], 'book')} of {t['library_books']} in the library",
        })

    dots = []
    for i, lane in enumerate(lanes):
        cy = bars + i * U + U / 2
        uses: dict[str, tuple[dict, int, dict]] = {}
        for group in lane['groups']:
            for row in group['rows']:
                if row['year']:
                    seen = uses.get(row['slug'])
                    uses[row['slug']] = (row, (seen[1] if seen else 0) + row['uses'], seen[2] if seen else group)
        for row, n, group in uses.values():
            dots.append({
                'x': _pct(x(row['year'])), 'y': f'{cy:.1f}',
                'r': f"{min(10, 3.2 + 2.2 * math.sqrt(max(n - 1, 0))):.1f}", 'n': n,
                'colour': lane['colour'], 'href': f"{group['key']}-{row['key']}",
                'title': f"{row['title']}, {row['year']}: {plural(n, what)}",
            })
    dots.sort(key=lambda d: -d['n'])  # small dots on top

    step = 100 if hi - lo > 260 else 50
    axis = height - U
    ticks = [{'x': _pct(x(year)), 'year': year} for year in range(-(-lo // step) * step, hi + 1, step)]
    return {
        'id': chart_id, 'lanes': lanes, 'height': height, 'hatch_height': height - U,
        'rules': [bars + i * U + .5 for i in range(len(lanes) + 1)],
        'spans': spans, 'dots': dots, 'ticks': ticks, 'axis': axis, 'axis_text': axis + 19,
        'tick_end': axis + 5,
    }


# ---------------------------------------------------------------------- page

def _summary(rare: dict | None, old: dict | None) -> str:
    parts = []
    if rare:
        what = 'A phrase' if rare['phrase'] else 'A rare word'
        meanings = sum(1 for g in rare['groups'] if not g['none'])
        when = f", {rare['years']}" if rare['years'] else ''
        parts.append(f"{what}, used {plural(rare['uses'], 'time')} in {plural(rare['books'], 'book')}{when}, "
                     f"in {plural(meanings, 'meaning')}.")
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


def _section(groups: list[dict], timeline: list[dict], chart_id: str, what: str) -> dict | None:
    if not groups:
        return None
    rows = {r['slug']: r for g in groups for r in g['rows']}
    return {
        'groups': groups,
        'books': len(rows),
        'uses': sum(r['count'] for r in rows.values()),
        'years': _years(list(rows.values())),
        'chart': _chart(groups, timeline, chart_id, what),
    }


@functools.lru_cache(maxsize=512)
def _build(ver: str, lemma: str) -> dict | None:
    from rarewords import words

    with library.open_store() as store:
        page = words.page(store, lemma)
    if page is None:
        return None
    by_slug = library.catalogue()['by_slug']

    rare = _section(_rare_groups(page, by_slug), page['timeline'], 'rare', 'use')
    if rare:
        rare['phrase'] = all(r['list'] == 'phrases' for g in rare['groups'] for r in g['rows'])
        states = {r['slug']: r['state'] for g in rare['groups'] for r in g['rows']}
        rare['some'] = sum(1 for state in states.values() if state == 'some')
        rare['first'] = sum(1 for state in states.values() if state == 'first')
    old_data = page['old_meanings']
    old = _section(_old_groups(old_data, by_slug), old_data['timeline'], 'old', 'checked use') if old_data else None
    if not rare and not old:
        return None

    places = {}
    for section in (rare, old):
        for group in (section or {}).get('groups', ()):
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
        'rare': rare,
        'old': old,
        'places': places,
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
