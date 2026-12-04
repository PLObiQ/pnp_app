from django.urls import path

from . import views

app_name = 'boards'

urlpatterns = [
    path('', views.index, name='index'),
    path('events/<int:event_id>/', views.board, name='board'),
    path('events/<int:event_id>/day/<int:day_index>/', views.board, name='board_day'),
    path('events/<int:event_id>/day/<int:day_index>/tables/new/', views.create_table, name='create_table'),
    path('games/<int:game_id>/', views.game_detail, name='game_detail'),
    path('games/<int:game_id>/join/', views.join, name='join'),
    path('players/<int:player_id>/leave/', views.leave, name='leave'),
]
