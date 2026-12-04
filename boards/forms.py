from django import forms


class CreateTableForm(forms.Form):
    host_name = forms.CharField(
        max_length=120,
        label='Imię osoby przynoszącej grę',
        widget=forms.TextInput(attrs={'class': 'input w-full', 'placeholder': 'Twoje imię'}),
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
    start_time = forms.TimeField(
        label='Godzina startu',
        widget=forms.TimeInput(attrs={'class': 'input w-full', 'type': 'time'}),
    )
    length_minutes = forms.IntegerField(
        min_value=15,
        initial=60,
        label='Czas trwania (min)',
        widget=forms.NumberInput(attrs={'class': 'input w-full'}),
    )
    weight = forms.FloatField(
        min_value=1,
        max_value=5,
        initial=1,
        label='Poziom zaawansowania',
        widget=forms.NumberInput(attrs={'class': 'input w-full', 'step': '0.1'}),
    )
    max_players = forms.IntegerField(
        min_value=1,
        initial=4,
        label='Maksymalna liczba graczy',
        widget=forms.NumberInput(attrs={'class': 'input w-full'}),
    )
    reservation_threshold = forms.IntegerField(
        min_value=1,
        label='Minimalna liczba zapisanych do rezerwacji',
        help_text='Po osiągnięciu tej liczby stolik staje się zarezerwowany.',
        widget=forms.NumberInput(attrs={'class': 'input w-full'}),
    )
    comment = forms.CharField(
        required=False,
        label='Opis',
        widget=forms.Textarea(attrs={'class': 'textarea w-full', 'rows': 3, 'placeholder': 'Kilka słów o grze i zasadach'}),
    )
    link = forms.URLField(
        required=False,
        label='Link do gry',
        widget=forms.URLInput(attrs={'class': 'input w-full', 'placeholder': 'https://...'}),
    )

    def clean(self):
        cleaned_data = super().clean()
        max_players = cleaned_data.get('max_players')
        threshold = cleaned_data.get('reservation_threshold')
        if max_players and threshold and threshold > max_players:
            self.add_error(
                'reservation_threshold',
                'Próg rezerwacji nie może przekraczać maksymalnej liczby graczy.',
            )
        return cleaned_data


class JoinForm(forms.Form):
    name = forms.CharField(
        max_length=120,
        label='Imię',
        widget=forms.TextInput(attrs={'class': 'input w-full', 'placeholder': 'Twoje imię'}),
    )
    email = forms.EmailField(
        required=False,
        label='E-mail (opcjonalnie)',
        widget=forms.EmailInput(attrs={'placeholder': 'tylko dla organizatora'}),
    )
