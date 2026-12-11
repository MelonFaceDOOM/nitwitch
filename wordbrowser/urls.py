from django.urls import path

from . import views

app_name = 'wordbrowser'
urlpatterns = [
    path('', views.index, name='index'),
    path('credits/', views.credits, name='credits'),
    path('words/', views.words, name='words'),
    path('books/', views.books, name='books'),
    path('api/suggest/<slug:kind>/', views.api_suggest, name='api_suggest'),
    path('api/book/<str:key>/list/<slug:name>/', views.api_list, name='api_list'),
    path('api/book/<str:key>/uses/<slug:name>/', views.api_uses, name='api_uses'),
    path('api/book/<str:key>/first/<slug:name>/', views.api_first, name='api_first'),
    path('api/word/uses/', views.api_word_uses, name='api_word_uses'),
    path('api/word/rows/', views.api_word_rows, name='api_word_rows'),
    path('sitemap.xml', views.sitemap_index, name='sitemap_index'),
    path('sitemap-<slug:kind>-<int:n>.xml', views.sitemap, name='sitemap'),
    path('word/<path:lemma>/', views.word, name='word'),
    path('<str:key>/', views.book, name='book'),
]
