from itertools import chain
from operator import attrgetter
from django.http import HttpResponse
from django.urls import reverse
from django.views import generic
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_GET
from articles.models import Article
from photoalbums.models import PhotoAlbum


# def index(request):
    # simplest home page
    # return render(request, 'index.html')

    # just 1 article for home page
    # article = get_object_or_404(Article, title='Stupid Shapes')
    # return render(request, 'articles/article.html', {'article': article})
    

class IndexView(generic.ListView):
    context_object_name = "recent_publications"
    template_name = "index.html"

    def get_queryset(self):
        articles = Article.objects.all()
        photoalbums = PhotoAlbum.objects.all()
        for article in articles:
            article.kind = 'Writing'
        for photoalbum in photoalbums:
            photoalbum.kind = 'Pics'
        combined_list = list(chain(articles, photoalbums))
        combined_list.sort(key=attrgetter('pub_date'), reverse=True)
        recent_publications = combined_list[:10]
        return recent_publications


# Crawlers: the rare words pages are found through their sitemaps, so the
# lists' sorted, filtered and paged variants (any address with a query) and
# the JSON API are left alone. The rest of the site has no rules.
ROBOTS = """User-agent: *
Disallow: /rarewords/api/
Disallow: /rarewords/*?

Sitemap: {sitemap}
"""


@require_GET
@cache_control(public=True, max_age=24 * 3600)
def robots_txt(request):
    sitemap = request.build_absolute_uri(reverse('wordbrowser:sitemap_index'))
    return HttpResponse(ROBOTS.format(sitemap=sitemap), content_type='text/plain; charset=utf-8')
