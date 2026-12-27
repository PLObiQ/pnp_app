from django import forms
from django.utils import timezone

from .models import (
    GAME_COMMENT_MAX_LENGTH,
    GAME_MAX_LENGTH_MINUTES,
    GAME_MAX_PLAYERS,
    GAME_MIN_LENGTH_MINUTES,
    GAME_MIN_PLAYERS,
    EventSession,
    Game,
    game_validation_errors,
)
from .services.bgg import sanitize_bgg_image_url

JOIN_NAME_MAX_LENGTH = 120


class CreateTableForm(forms.Form):
    bgg_query = forms.CharField(
        required=False,
        max_length=500,
        label='ID lub URL gry z BoardGameGeek',
        widget=forms.TextInput(
            attrs={
                'class': 'input w-full',
                'placeholder': 'np. 459928 lub https://boardgamegeek.com/boardgame/459928/',
            }
        ),
    )
    session = forms.ModelChoiceField(
        queryset=EventSession.objects.none(),
        label='Sesja',
        widget=forms.Select(attrs={'class': 'select w-full'}),
    )
    host_name = forms.CharField(
        max_length=120,
        label='Imię lub nick osoby przynoszącej grę',
        widget=forms.TextInput(
            attrs={'class': 'input w-full', 'placeholder': 'Twoje imię lub nick'},
        ),
    )
    auto_join = forms.BooleanField(
        required=False,
        initial=True,
        label='Automatycznie wpisz mnie na listę graczy',
        widget=forms.CheckboxInput(attrs={'class': 'checkbox'}),
    )
    name = forms.CharField(
        max_length=200,
        label='Nazwa gry',
        widget=forms.TextInput(attrs={'class': 'input w-full', 'placeholder': 'np. Catan'}),
    )
    start_datetime = forms.DateTimeField(
        label='Data i godzina startu',
        widget=forms.DateTimeInput(
            format='%Y-%m-%dT%H:%M',
            attrs={'class': 'input w-full', 'type': 'datetime-local'},
        ),
    )
    length_minutes = forms.IntegerField(
        min_value=GAME_MIN_LENGTH_MINUTES,
        max_value=GAME_MAX_LENGTH_MINUTES,
        initial=60,
        label='Czas trwania (min)',
        widget=forms.NumberInput(attrs={'class': 'input w-full'}),
    )
    weight = forms.FloatField(
        min_value=1,
        max_value=5,
        initial=1,
        label='Poziom zaawansowania',
        widget=forms.NumberInput(attrs={'class': 'input w-full', 'step': '0.01'}),
    )
    min_players = forms.IntegerField(
        required=False,
        min_value=GAME_MIN_PLAYERS,
        max_value=GAME_MAX_PLAYERS,
        label='Minimalna liczba graczy',
        help_text='Dane z BGG są opcjonalne i można je zmienić ręcznie.',
        widget=forms.NumberInput(attrs={'class': 'input w-full'}),
    )
    max_players = forms.IntegerField(
        min_value=GAME_MIN_PLAYERS,
        max_value=GAME_MAX_PLAYERS,
        initial=4,
        label='Maksymalna liczba graczy',
        widget=forms.NumberInput(attrs={'class': 'input w-full'}),
    )
    best_players = forms.IntegerField(
        required=False,
        min_value=GAME_MIN_PLAYERS,
        max_value=GAME_MAX_PLAYERS,
        label='Najlepsza liczba graczy',
        help_text='Rekomendacja BGG; nie musi być równa maksymalnej liczbie graczy.',
        widget=forms.NumberInput(attrs={'class': 'input w-full'}),
    )
    reservation_threshold = forms.IntegerField(
        min_value=GAME_MIN_PLAYERS,
        max_value=GAME_MAX_PLAYERS,
        required=False,
        label='Minimalna liczba zapisanych do rezerwacji',
        help_text='Po osiągnięciu tej liczby stolik staje się zarezerwowany.',
        widget=forms.NumberInput(attrs={'class': 'input w-full'}),
    )
    comment = forms.CharField(
        required=False,
        max_length=GAME_COMMENT_MAX_LENGTH,
        label='Opis',
        widget=forms.Textarea(
            attrs={
                'class': 'textarea w-full',
                'rows': 3,
                'placeholder': 'Kilka słów o grze i zasadach',
            },
        ),
    )
    link = forms.URLField(
        required=False,
        assume_scheme='https',
        label='Link do gry',
        widget=forms.URLInput(attrs={'class': 'input w-full', 'placeholder': 'https://...'}),
    )
    bgg_id = forms.IntegerField(
        required=False,
        min_value=1,
        widget=forms.HiddenInput(),
    )
    bgg_thumbnail = forms.CharField(
        required=False,
        max_length=500,
        widget=forms.HiddenInput(),
    )

    def __init__(self, *args, event=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.event = event
        if event is not None:
            self.fields['session'].queryset = event.sessions.filter(
                start_datetime__gt=timezone.now()
            ).order_by(
                'start_datetime',
                'pk',
            )

    def clean_weight(self):
        weight = self.cleaned_data.get('weight')
        if weight is None:
            return weight
        return round(weight, 2)

    def clean_bgg_thumbnail(self):
        return sanitize_bgg_image_url(self.cleaned_data.get('bgg_thumbnail'))

    def clean(self):
        cleaned_data = super().clean()
        session = cleaned_data.get('session')
        start_datetime = cleaned_data.get('start_datetime')
        length_minutes = cleaned_data.get('length_minutes')
        min_players = cleaned_data.get('min_players')
        max_players = cleaned_data.get('max_players')
        best_players = cleaned_data.get('best_players')
        threshold = cleaned_data.get('reservation_threshold')

        if session and self.event and session.event_id != self.event.pk:
            self.add_error('session', 'Wybrana sesja nie należy do tego wydarzenia.')

        game = Game(
            name=cleaned_data.get('name') or '',
            start_datetime=start_datetime,
            length_minutes=length_minutes,
            min_players=min_players,
            max_players=max_players,
            best_players=best_players,
            reservation_threshold=threshold,
        )
        errors = game_validation_errors(game, session)
        for field, message in errors.items():
            self.add_error(field, message)

        threshold_error = errors.get('reservation_threshold')
        if threshold_error is None and game.reservation_threshold is None:
            self.add_error(
                'reservation_threshold',
                'Podaj próg rezerwacji. BGG nie udostępniło rekomendacji Best.',
            )
        elif threshold_error is None:
            cleaned_data['reservation_threshold'] = game.reservation_threshold
        return cleaned_data


class JoinForm(forms.Form):
    name = forms.CharField(
        max_length=JOIN_NAME_MAX_LENGTH,
        label='Imię lub nick',
        error_messages={
            'required': 'Podaj imię, żeby się zapisać.',
            'max_length': (f'Imię może mieć maksymalnie {JOIN_NAME_MAX_LENGTH} znaków.'),
        },
        widget=forms.TextInput(
            attrs={'class': 'input w-full', 'placeholder': 'Twoje imię lub nick'},
        ),
    )
    email = forms.EmailField(
        required=False,
        label='E-mail',
        help_text='Opcjonalnie. Adres widzi tylko organizator.',
        error_messages={'invalid': 'Podaj poprawny adres e-mail.'},
        widget=forms.EmailInput(attrs={'placeholder': 'Opcjonalnie'}),
    )
