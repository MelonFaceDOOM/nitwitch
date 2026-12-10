"""Rare words browser: public, read-only pages over the rarewords library."""

import json

from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import cache_control
from django.views.decorators.gzip import gzip_page
from django.views.decorators.http import condition, require_GET

from guard.limits import rate_limit

from . import library, wordpage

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
PRESETS = [
    (0.5, 'Hardest', 'known by at most half of people'),
    (0.7, 'Harder', 'known by at most 70% of people'),
    (0.85, 'Most', 'known by at most 85% of people'),
    (0.95, 'All', 'every word the analysis kept'),
]


def _unavailable(request, as_json=False):
    if as_json:
        return JsonResponse({'error': 'The rare words library is not available right now.'}, status=503)
    return render(request, 'wordbrowser/unavailable.html', {}, status=503)


def _etag(request, *args, **kwargs):
    try:
        return library.version()
    except library.Unavailable:
        return None


@require_GET
@cache_control(public=True, max_age=PAGE_MAX_AGE)
def index(request):
    try:
        books = library.catalogue()['books']
    except library.Unavailable:
        return _unavailable(request)
    total = {
        'books': len(books),
        'words': sum(b['counts'].get('words', 0) for b in books),
    }
    return render(request, 'wordbrowser/index.html', {
        'books': books,
        'total': total,
        'cutoff_percent': round(library.DEFAULT_CUTOFF * 100),
    })


@require_GET
@cache_control(public=True, max_age=PAGE_MAX_AGE)
def book(request, key):
    try:
        found, canonical = library.find_book(key)
        ver = library.version()
    except library.Unavailable:
        return _unavailable(request)
    if found is None:
        raise Http404('No such book.')
    if not canonical:
        return redirect('wordbrowser:book', key=found['key'], permanent=True)
    tabs = [
        {'name': name, 'label': LIST_INFO[name][0], 'about': LIST_INFO[name][1],
         'count': found['counts'].get(name, 0)}
        for name in SHOWN_LISTS
    ]
    config = {
        'book': found['key'],
        'version': ver,
        'lists': {t['name']: {'count': t['count'], 'label': t['label']} for t in tabs},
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
    }
    return render(request, 'wordbrowser/book.html', {
        'book': found,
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
    return render(request, 'wordbrowser/word.html', {
        'word': found,
        'config': {
            'lemma': found['lemma'],
            'version': ver,
            'urls': {'uses': reverse('wordbrowser:api_word_uses')},
        },
    })


@require_GET
@cache_control(public=True, max_age=PAGE_MAX_AGE)
def credits(request):
    return render(request, 'wordbrowser/credits.html', {})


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
        body = library.list_json(_book_or_404(key)['slug'], name)
    except library.Unavailable:
        return _unavailable(request, as_json=True)
    except KeyError:
        return JsonResponse({'error': 'not found'}, status=404)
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
