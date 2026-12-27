from django.urls import path

from . import views

app_name = 'boards'

urlpatterns = [
    path('', views.index, name='index'),
    path('events/<int:event_id>/', views.board, name='board'),
    path(
        'events/<int:event_id>/sessions/<int:session_id>/tables/new/',
        views.create_table,
        name='create_table',
    ),
    path('games/bgg/fetch/', views.fetch_bgg_game, name='fetch_bgg_game'),
    path('games/<int:game_id>/', views.game_detail, name='game_detail'),
    path('games/<int:game_id>/join/', views.join, name='join'),
    path('tables/<int:table_id>/delete/', views.delete_table, name='delete_table'),
    path('players/<int:player_id>/leave/', views.leave, name='leave'),
]
