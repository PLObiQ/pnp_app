from django.contrib import admin

from .models import Event, EventSession, Game, GameTable, Player


class EventSessionInline(admin.TabularInline):
    model = EventSession
    extra = 1
    fields = ('name', 'start_datetime', 'end_datetime')


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    list_display = ('name', 'is_archived', 'created_at')
    list_filter = ('is_archived',)
    inlines = [EventSessionInline]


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


class PlayerInline(admin.TabularInline):
    model = Player
    extra = 0


@admin.register(GameTable)
class GameTableAdmin(admin.ModelAdmin):
    list_display = ('label', 'event', 'session', 'host_name', 'is_spontaneous')
    list_filter = ('event', 'session', 'is_spontaneous')
    fields = ('event', 'session', 'table_number', 'table_name', 'host_name', 'is_spontaneous')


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
        'seats_taken',
        'is_full',
    )
    list_filter = ('table__event', 'table__session', 'table__is_spontaneous')
    search_fields = ('name', 'brings_name')
    inlines = [PlayerInline]

    @admin.display(description='Status')
    def status(self, obj):
        return obj.status_label


@admin.register(Player)
class PlayerAdmin(admin.ModelAdmin):
    list_display = ('name', 'game', 'is_reserve', 'created_at')
    list_filter = ('is_reserve', 'game__table__event')
    search_fields = ('name', 'email')
