from django.urls import path

from . import views

app_name = 'wordbrowser'
urlpatterns = [
    path('', views.index, name='index'),
    path('credits/', views.credits, name='credits'),
    path('api/book/<str:key>/list/<slug:name>/', views.api_list, name='api_list'),
    path('api/book/<str:key>/uses/<slug:name>/', views.api_uses, name='api_uses'),
    path('api/book/<str:key>/first/<slug:name>/', views.api_first, name='api_first'),
    path('api/word/uses/', views.api_word_uses, name='api_word_uses'),
    path('word/<path:lemma>/', views.word, name='word'),
    path('<str:key>/', views.book, name='book'),
]
