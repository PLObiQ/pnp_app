from django.contrib import admin

from .models import Event, EventDay, Game, GameTable, Player


class EventDayInline(admin.TabularInline):
    model = EventDay
    extra = 1


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    list_display = ('name', 'is_archived', 'created_at')
    list_filter = ('is_archived',)
    inlines = [EventDayInline]


class GameTableInline(admin.TabularInline):
    model = GameTable
    extra = 1
    fields = ('table_number', 'table_name', 'host_name', 'is_spontaneous')


@admin.register(EventDay)
class EventDayAdmin(admin.ModelAdmin):
    list_display = ('event', 'day_index', 'day_date', 'start_time', 'end_time')
    list_filter = ('event',)
    inlines = [GameTableInline]


class PlayerInline(admin.TabularInline):
    model = Player
    extra = 0


@admin.register(GameTable)
class GameTableAdmin(admin.ModelAdmin):
    list_display = ('label', 'event', 'day', 'host_name', 'is_spontaneous')
    list_filter = ('event', 'day', 'is_spontaneous')
    fields = ('event', 'day', 'table_number', 'table_name', 'host_name', 'is_spontaneous')


@admin.register(Game)
class GameAdmin(admin.ModelAdmin):
    list_display = (
        'name',
        'table',
        'start_time',
        'length_minutes',
        'max_players',
        'reservation_threshold',
        'status',
        'seats_taken',
        'is_full',
    )
    list_filter = ('table__event', 'table__day', 'table__is_spontaneous')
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
