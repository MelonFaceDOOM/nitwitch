"""Rare words browser: public, read-only pages over the rarewords library."""

import json

from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape
from django.views.decorators.cache import cache_control
from django.views.decorators.gzip import gzip_page
from django.views.decorators.http import condition, require_GET

from guard.limits import rate_limit

from . import browse, explore, library, wordpage

# The library only changes on deploy, and every API address carries its
# version (?v=), so responses can be cached hard.
API_MAX_AGE = 60 * 60 * 24 * 7
PAGE_MAX_AGE = 60 * 10

LIST_INFO = {
    'words': ('Rare words', 'Words most readers would need to look up, in the order they first appear.'),
    'phrases': ('Phrases', 'Idioms and set phrases that may be unfamiliar.'),
    'senses': ('Old meanings', 'Everyday words used in a meaning they have since lost. '
                               'Only a sample of each word’s uses is checked.'),
    'derived': ('Built from a familiar word', 'Rare as words, but easy to work out from the word they are built on.'),
    'capitalised': ('Capitalised', 'Dictionary words this book nearly always capitalises: places, peoples, myths.'),
    'unknown': ('Not in the dictionary', 'Coinages, dialect, foreign words and misprints. Most used first.'),
}
# The lists the book page offers. The API still serves the others
# (derived, capitalised, unknown); the page no longer links them.
SHOWN_LISTS = ('words', 'phrases', 'senses')
PRESETS = list(zip(library.CUTOFFS, ('Hardest', 'Harder', 'Most', 'All'), (
    'known by at most half of people',
    'known by at most 70% of people',
    'known by at most 85% of people',
    'every word the analysis kept',
)))


def _unavailable(request, as_json=False):
    if as_json:
        return JsonResponse({'error': 'The rare words library is not available right now.'}, status=503)
    return render(request, 'wordbrowser/unavailable.html', {}, status=503)


def _etag(request, *args, **kwargs):
    try:
        return library.version()
    except library.Unavailable:
        return None


def _suggest_config(ver):
    return {'version': ver, 'urls': {
        'words': reverse('wordbrowser:api_suggest', args=['words']),
        'books': reverse('wordbrowser:api_suggest', args=['books']),
        'word': reverse('wordbrowser:word', args=['LEMMA']),
        'book': reverse('wordbrowser:book', args=['KEY']),
        'allWords': reverse('wordbrowser:words'),
        'allBooks': reverse('wordbrowser:books'),
    }}


@require_GET
@cache_control(public=True, max_age=PAGE_MAX_AGE)
def index(request):
    try:
        ver = library.version()
        overview = browse.overview()
        day = browse.word_of_the_day(timezone.localdate())
        progress = browse.progress()
        groups = explore.landing(timezone.localdate())
    except library.Unavailable:
        return _unavailable(request)
    return render(request, 'wordbrowser/index.html', {
        'groups': groups,
        'overview': overview,
        'day': day,
        'progress': progress,
        'config': _suggest_config(ver),
    })


def _query_url(request, **changes):
    """This page's address with some parameters changed (None drops one)."""
    params = request.GET.copy()
    for name, value in changes.items():
        if value in (None, ''):
            params.pop(name, None)
        else:
            params[name] = value
    if 'page' not in changes:
        params.pop('page', None)  # any other change starts again at page 1
    encoded = params.urlencode()
    return request.path + ('?' + encoded if encoded else '')


def _pager(request, found):
    return {
        'prev': _query_url(request, page=found['page'] - 1 if found['page'] > 2 else None)
        if found['page'] > 1 else None,
        'next': _query_url(request, page=found['page'] + 1) if found['page'] < found['pages'] else None,
    }


@require_GET
@cache_control(public=True, max_age=PAGE_MAX_AGE)
def words(request):
    try:
        found = browse.words(request.GET.get('q'), request.GET.get('list', 'words'),
                             request.GET.get('sort', 'books'), browse.page_number(request.GET.get('page')))
        overview = browse.overview()
    except library.Unavailable:
        return _unavailable(request)
    tab = found['tab']
    return render(request, 'wordbrowser/words.html', {
        'found': found,
        'about': browse.WORD_TABS[tab][1],
        'tabs': [{'name': name, 'label': label, 'count': overview['fmt'][name], 'active': name == tab,
                  'url': _query_url(request, list=None if name == 'words' else name)}
                 for name, (label, _) in browse.WORD_TABS.items()],
        'sorts': [{'label': label, 'active': name == found['sort'],
                   'url': _query_url(request, sort=None if name == 'books' else name)}
                  for name, label in browse.WORD_SORTS.items() if not (tab == 'senses' and name == 'rarest')],
        'letters': [{'letter': c.upper(), 'url': _query_url(request, q=c), 'active': found['query'] == c}
                    for c in 'abcdefghijklmnopqrstuvwxyz'],
        'what': browse.WORD_TABS[tab][0].lower(),
        'pager': _pager(request, found),
    })


@require_GET
@cache_control(public=True, max_age=PAGE_MAX_AGE)
def books(request):
    try:
        found = browse.books(request.GET.get('q'), request.GET.get('sort', 'title'),
                             request.GET.get('written', ''), browse.page_number(request.GET.get('page')),
                             request.GET.get('kind', ''))
    except library.Unavailable:
        return _unavailable(request)
    return render(request, 'wordbrowser/books.html', {
        'found': found,
        'sorts': [{'label': label, 'active': name == found['sort'],
                   'url': _query_url(request, sort=None if name == 'title' else name)}
                  for name, label in browse.BOOK_SORTS.items()],
        'centuries': [{'label': 'All', 'active': not found['written'], 'url': _query_url(request, written=None)}] + [
            {'label': label, 'active': c == found['written'], 'url': _query_url(request, written=c)}
            for c, label in found['centuries']],
        'kinds': [{'label': label, 'active': name == found['kind'], 'url': _query_url(request, kind=name or None)}
                  for name, label in browse.BOOK_KINDS.items()],
        'pager': _pager(request, found),
    })


@require_GET
@cache_control(public=True, max_age=PAGE_MAX_AGE)
def book(request, key):
    try:
        found, canonical = library.find_book(key)
        ver = library.version()
        marks = explore.book_words(found['slug']) if found and found['kind'] != 'counts' else []
    except library.Unavailable:
        return _unavailable(request)
    if found is None:
        raise Http404('No such book.')
    if not canonical:
        return redirect('wordbrowser:book', key=found['key'], permanent=True)
    def shown(name, cutoff=library.DEFAULT_CUTOFF):
        if name in found['by_cutoff']:
            return found['by_cutoff'][name][cutoff]
        return found['counts'].get(name, 0)

    tabs = [
        {'name': name, 'label': LIST_INFO[name][0], 'about': LIST_INFO[name][1], 'count': shown(name),
         'disabled': not found['counts'].get(name, 0)}
        for name in (('words',) if found['kind'] == 'counts' else SHOWN_LISTS)  # counts: no phrases or old meanings
    ]
    unchecked = [t for t in tabs if t['name'] == 'senses' and not found['checked']['old']]
    for tab in unchecked:  # not "0": nobody has looked yet
        tab.update(count='not checked yet', disabled=True)
    config = {
        'book': found['key'],
        'version': ver,
        'lists': {t['name']: {'count': t['count'] if t in unchecked else found['counts'].get(t['name'], 0), 'label': t['label'],
                              'shown': {str(c): shown(t['name'], c) for c in library.CUTOFFS}} for t in tabs},
        'scored': list(library.SCORED),
        'cutoff': library.DEFAULT_CUTOFF,
        'presets': [{'value': v, 'label': label, 'about': about} for v, label, about in PRESETS],
        'urls': {
            'list': reverse('wordbrowser:api_list', args=[found['key'], 'NAME']),
            'uses': reverse('wordbrowser:api_uses', args=[found['key'], 'NAME']),
            'first': reverse('wordbrowser:api_first', args=[found['key'], 'NAME']),
            'word': reverse('wordbrowser:word', args=['LEMMA']),
        },
        'firstBatch': library.FIRST_BATCH,
        'page': library.LIST_PAGE,
        'hathi': found.get('hathi'),
    }
    return render(request, 'wordbrowser/book.html', {
        'book': found,
        'marks': marks,
        'tabs': tabs,
        'presets': PRESETS,
        'config': config,
    })


@require_GET
@cache_control(public=True, max_age=PAGE_MAX_AGE)
def word(request, lemma):
    try:
        found, moved = wordpage.find(lemma)
        ver = library.version()
    except library.Unavailable:
        return _unavailable(request)
    if moved:
        return redirect('wordbrowser:word', lemma=moved)
    if found is None:
        raise Http404('No book in the library lists this word.')
    books = pager = sorts = kinds = None
    if found['rare']:
        try:
            books = wordpage.books(found['lemma'], request.GET.get('sort', 'uses'), request.GET.get('kind', ''),
                                   browse.page_number(request.GET.get('page')))
        except library.Unavailable:
            return _unavailable(request)
        pager = {name: url and url + '#books' for name, url in _pager(request, books).items()}
        sorts = [{'label': label, 'active': name == books['order'],
                  'url': _query_url(request, sort=None if name == 'uses' else name) + '#books'}
                 for name, label in wordpage.BOOKS_ORDERS.items()]
        kinds = [{'label': label, 'active': name == books['kind'],
                  'url': _query_url(request, kind=name or None) + '#books'}
                 for name, label in wordpage.BOOKS_KINDS.items()] if not found['rare']['left_out'] else []  # all have text
    return render(request, 'wordbrowser/word.html', {
        'word': found,
        'books': books,
        'book_sorts': sorts,
        'book_kinds': kinds,
        'pager': pager,
        'config': {
            'lemma': found['lemma'],
            'version': ver,
            'urls': {'uses': reverse('wordbrowser:api_word_uses'), 'rows': reverse('wordbrowser:api_word_rows')},
        },
    })


@require_GET
@cache_control(public=True, max_age=PAGE_MAX_AGE)
def credits(request):
    return render(request, 'wordbrowser/credits.html', {})


@require_GET
@cache_control(public=True, max_age=PAGE_MAX_AGE)
def progress(request):
    """How many books there are from each source and how far each has been checked."""
    try:
        found = browse.progress()
        overview = browse.overview()
    except library.Unavailable:
        return _unavailable(request)
    return render(request, 'wordbrowser/progress.html', {'progress': found, 'overview': overview})


# ------------------------------------------------------------------ words in groups

@require_GET
@cache_control(public=True, max_age=PAGE_MAX_AGE)
def periods(request, period=None):
    """The words typical of one period; the first from 1800 on when none is named."""
    try:
        found = explore.groups()
    except library.Unavailable:
        return _unavailable(request)
    if not found or not found['periods']:
        raise Http404('This release has no periods.')
    shown = next((p for p in found['periods'] if (p['key'] == period if period else p['novels'])), None)
    if shown is None:
        if period:
            raise Http404('No such period.')
        shown = found['periods'][0]
    return render(request, 'wordbrowser/periods.html', {'periods': found['periods'], 'shown': shown})


@require_GET
@cache_control(public=True, max_age=PAGE_MAX_AGE)
def changed(request, which):
    """Words that went out of use since the 1800s, and words that came in."""
    try:
        found = explore.groups()
    except library.Unavailable:
        return _unavailable(request)
    if not found or not found[which]:
        raise Http404('This release has no such words.')
    return render(request, 'wordbrowser/changed.html', {'found': found, 'which': which, 'rows': found[which]})


@require_GET
@cache_control(public=True, max_age=PAGE_MAX_AGE)
def classics(request):
    try:
        rows = explore.classics()
    except library.Unavailable:
        return _unavailable(request)
    if not rows:
        raise Http404('This release has no such words.')
    return render(request, 'wordbrowser/marks.html', {'which': 'classics', 'rows': rows})


@require_GET
@cache_control(public=True, max_age=PAGE_MAX_AGE)
def authors(request):
    try:
        rows = explore.authors()
    except library.Unavailable:
        return _unavailable(request)
    if not rows:
        raise Http404('This release has no such words.')
    return render(request, 'wordbrowser/marks.html', {'which': 'authors', 'rows': rows})


# ------------------------------------------------------------------ crawlers

SITEMAP_MAX_AGE = 24 * 3600


@require_GET
@cache_control(public=True, max_age=SITEMAP_MAX_AGE)
def sitemap_index(request):
    """The list of sitemap files: every book and word page, in files of SITEMAP_SIZE addresses."""
    try:
        parts = browse.sitemap_parts()
    except library.Unavailable:
        return _unavailable(request)
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    lines += [f'<sitemap><loc>{escape(request.build_absolute_uri(reverse("wordbrowser:sitemap", args=[kind, n])))}'
              '</loc></sitemap>' for kind, n in parts]
    lines.append('</sitemapindex>')
    return HttpResponse('\n'.join(lines), content_type='application/xml; charset=utf-8')


@require_GET
@gzip_page
@cache_control(public=True, max_age=SITEMAP_MAX_AGE)
def sitemap(request, kind, n):
    try:
        paths = browse.sitemap(kind, n)
    except library.Unavailable:
        return _unavailable(request)
    except KeyError:
        raise Http404('No such sitemap.')
    base = request.build_absolute_uri('/').rstrip('/')
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    if kind == 'books' and n == 1:
        groups = explore.groups()
        grouped = [reverse('wordbrowser:period', args=[p['key']]) for p in groups['periods']] if groups else []
        grouped += [reverse(f'wordbrowser:{name}') for name in ('lost', 'new') if groups and groups[name]]
        grouped += [reverse(f'wordbrowser:{name}') for name, rows in (('classics', explore.classics()), ('authors', explore.authors())) if rows]
        lines += [f'<url><loc>{escape(base + path)}</loc></url>' for path in grouped]
        lines += [f'<url><loc>{escape(base + reverse(name))}</loc></url>'
                  for name in ('wordbrowser:index', 'wordbrowser:words', 'wordbrowser:books',
                               'wordbrowser:progress', 'wordbrowser:credits')]
    lines += [f'<url><loc>{escape(base + path)}</loc></url>' for path in paths]
    lines.append('</urlset>')
    return HttpResponse('\n'.join(lines), content_type='application/xml; charset=utf-8')


# ----------------------------------------------------------------------- API

def _api(view):
    """Shared wrapping for the JSON endpoints, outermost first: a generous
    per-IP limit (the sentence endpoints cost CPU), gzip, long caching, and
    ETag revalidation on the library version."""
    view = condition(etag_func=_etag)(view)
    view = cache_control(public=True, max_age=API_MAX_AGE)(view)
    view = gzip_page(view)
    view = require_GET(view)
    return rate_limit('rarewords_api', methods=('GET',), as_json=True)(view)


def _book_or_404(key):
    found, _ = library.find_book(key)
    if found is None:
        raise KeyError(key)
    return found


@_api
def api_list(request, key, name):
    try:
        cutoff = float(request.GET['cutoff']) if request.GET.get('cutoff') else None
        offset = int(request.GET.get('offset', 0))
        body = library.list_page(_book_or_404(key)['slug'], name, cutoff, offset)
    except library.Unavailable:
        return _unavailable(request, as_json=True)
    except KeyError:
        return JsonResponse({'error': 'not found'}, status=404)
    except ValueError:
        return JsonResponse({'error': f'cutoff is one of {", ".join(map(str, library.CUTOFFS))}; '
                                      'offset is a whole number'}, status=400)
    return HttpResponse(body, content_type='application/json; charset=utf-8')


@_api
def api_uses(request, key, name):
    try:
        offset = int(request.GET.get('offset', 0))
        data = library.uses(_book_or_404(key)['slug'], name, request.GET['lemma'], offset)
    except library.Unavailable:
        return _unavailable(request, as_json=True)
    except (KeyError, ValueError):
        return JsonResponse({'error': 'not found'}, status=404)
    return JsonResponse(data, json_dumps_params={'ensure_ascii': False})


@_api
def api_suggest(request, kind):
    try:
        if kind == 'words':
            data = browse.suggest_words(request.GET.get('q'))
        elif kind == 'books':
            data = browse.suggest_books(request.GET.get('q'))
        else:
            return JsonResponse({'error': 'not found'}, status=404)
    except library.Unavailable:
        return _unavailable(request, as_json=True)
    return JsonResponse(data, json_dumps_params={'ensure_ascii': False})


@_api
def api_word_uses(request):
    try:
        data = wordpage.uses(request.GET['w'], request.GET['m'], request.GET['b'],
                             request.GET.get('offset', 0), request.GET.get('size', wordpage.SENTENCES))
    except library.Unavailable:
        return _unavailable(request, as_json=True)
    except (KeyError, ValueError):
        return JsonResponse({'error': 'not found'}, status=404)
    return JsonResponse(data, json_dumps_params={'ensure_ascii': False})


@_api
def api_word_rows(request):
    try:
        data = wordpage.rows(request.GET['w'], request.GET['m'], request.GET.get('offset', 0))
    except library.Unavailable:
        return _unavailable(request, as_json=True)
    except (KeyError, ValueError):
        return JsonResponse({'error': 'not found'}, status=404)
    return JsonResponse(data, json_dumps_params={'ensure_ascii': False})


@_api
def api_first(request, key, name):
    lemmas = request.GET.getlist('l')
    if not lemmas or len(lemmas) > library.FIRST_BATCH:
        return JsonResponse({'error': f'ask for 1 to {library.FIRST_BATCH} entries'}, status=400)
    try:
        data = library.first_uses(_book_or_404(key)['slug'], name, lemmas)
    except library.Unavailable:
        return _unavailable(request, as_json=True)
    except KeyError:
        return JsonResponse({'error': 'not found'}, status=404)
    return HttpResponse(json.dumps(data, ensure_ascii=False, separators=(',', ':')),
                        content_type='application/json; charset=utf-8')
