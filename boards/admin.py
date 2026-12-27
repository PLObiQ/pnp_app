from django import forms
from django.contrib import admin
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Count, Max, Q

from .models import Event, EventSession, Game, GameTable, Player


class EventSessionInline(admin.TabularInline):
    model = EventSession
    extra = 1
    fields = ('name', 'start_datetime', 'end_datetime')


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    list_display = (
        'name',
        'is_archived',
        'in_archive',
        'created_at',
        'physical_table_limit',
    )
    list_filter = ('is_archived',)
    inlines = [EventSessionInline]

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .annotate(
                last_session_end=Max('sessions__end_datetime'),
            )
        )

    @admin.display(boolean=True, description='w archiwum')
    def in_archive(self, obj):
        return obj.in_archive


class GameTableInline(admin.TabularInline):
    model = GameTable
    extra = 1
    fields = ('table_number', 'table_name', 'host_name', 'is_spontaneous')


@admin.register(EventSession)
class EventSessionAdmin(admin.ModelAdmin):
    list_display = ('event', 'name', 'start_datetime', 'end_datetime')
    list_filter = ('event',)
    ordering = ('start_datetime', 'pk')
    inlines = [GameTableInline]


class PlayerInlineFormSet(forms.BaseInlineFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        game = self.instance
        if not game.pk:
            return
        active = 0
        for form in self.forms:
            data = getattr(form, 'cleaned_data', None)
            if not data or data.get('DELETE'):
                continue
            if not data.get('is_reserve'):
                active += 1
        if active > game.max_players:
            raise ValidationError(
                f'Liczba aktywnych graczy ({active}) przekracza limit miejsc ({game.max_players}).'
            )


class PlayerInline(admin.TabularInline):
    model = Player
    formset = PlayerInlineFormSet
    extra = 0


@admin.register(GameTable)
class GameTableAdmin(admin.ModelAdmin):
    list_display = ('label', 'session', 'host_name', 'is_spontaneous')
    list_filter = ('session', 'is_spontaneous')
    fields = ('session', 'table_number', 'table_name', 'host_name', 'is_spontaneous')


@admin.register(Game)
class GameAdmin(admin.ModelAdmin):
    list_display = (
        'name',
        'table',
        'start_datetime',
        'length_minutes',
        'max_players',
        'reservation_threshold',
        'status',
        'active_count',
        'is_full',
    )
    list_filter = ('table__session__event', 'table__session', 'table__is_spontaneous')
    search_fields = ('name', 'brings_name')
    inlines = [PlayerInline]
    formfield_overrides = {
        models.URLField: {'assume_scheme': 'https'},
    }

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related('table')
            .annotate(
                active_count_annotated=Count(
                    'players',
                    filter=Q(players__is_reserve=False),
                    distinct=True,
                ),
            )
        )

    @admin.display(description='Status')
    def status(self, obj):
        return obj.status_label


@admin.register(Player)
class PlayerAdmin(admin.ModelAdmin):
    list_display = ('name', 'game', 'is_reserve', 'created_at')
    list_filter = ('is_reserve', 'game__table__session__event')
    search_fields = ('name', 'email')
