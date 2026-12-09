
 # 🚏 Przystań na planszówkę
 
 Aplikacja dla klubu gier planszowych w Pruszkowie: wydarzenia, sesje, stoły i zapisy na gry w jednym miejscu, bez zakładania kont przez graczy.
 
 ## Funkcje
 
 - wydarzenia podzielone na sesje, z terminarzem gier,
 - zakładanie stolików przez graczy,
 - zapisy z listą rezerwową i automatycznym awansem po zwolnieniu miejsca,
 - próg rezerwacji: stolik „wirtualny" staje się „zarezerwowany" po zebraniu wymaganej liczby osób,
 - stoły do gier spontanicznych, bez zapisów,
 - import danych i okładek gier z [BoardGameGeek](https://boardgamegeek.com),
 - panel organizatora (Django Admin).
 
 ## Technologie
 
 Python, Django 5, SQLite, Tailwind CSS 4, daisyUI.
 
 ## Uruchomienie lokalne
 
 Wymagany Python 3.10 lub nowszy.
 
 ```bash
 python -m venv .venv
 source .venv/bin/activate        # Windows: .venv\Scripts\activate
 pip install -r requirements.txt
 cp .env.example .env             # uzupełnij wartości
 python manage.py migrate
 python manage.py createsuperuser
 python manage.py fetch_demo_bgg <ID> [<ID> ...]  # opcjonalnie: dane gier z BGG
 python manage.py seed_demo       # opcjonalnie: przykładowe dane
 python manage.py runserver
 ```
 
 Aplikacja: <http://127.0.0.1:8000/>, panel organizatora: <http://127.0.0.1:8000/admin/>.
 
 > `seed_demo --reset` usuwa wszystkie istniejące wydarzenia.

 Kolejność danych demo: `migrate`, opcjonalnie `fetch_demo_bgg <ID>`, na końcu `seed_demo`. Komenda `fetch_demo_bgg` wymaga `BGG_API_TOKEN` i zapisuje dane do lokalnego pliku `boards/management/commands/seed_bgg_games.json`, który jest ignorowany przez git — po świeżym sklonowaniu trzeba go wygenerować ponownie. Bez tego pliku `seed_demo` tworzy tylko gry fikcyjne i informuje o braku danych BGG.
 
 ## Konfiguracja (`.env`)
 
 | Zmienna | Opis |
 |---|---|
 | `DJANGO_SECRET_KEY` | wymagana, unikalny sekret |
 | `DJANGO_DEBUG` | `True` tylko lokalnie, domyślnie wyłączone |
 | `DJANGO_ALLOWED_HOSTS` | opcjonalna lista hostów po przecinku |
| `DJANGO_TRUSTED_PROXY_IPS` | opcjonalna lista zaufanych proxy po przecinku |
| `DJANGO_PROXY_HOPS` | liczba zaufanych proxy przed aplikacją, domyślnie `0` |
| `DJANGO_SECURE_PROXY_SSL_HEADER` | zaufaj nagłówkowi `X-Forwarded-Proto`, domyślnie wyłączone |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | opcjonalna lista zaufanych źródeł CSRF po przecinku |
| `DJANGO_SECURE_SSL_REDIRECT` | wymuś HTTPS, domyślnie wyłączone |
| `DJANGO_SECURE_HSTS_SECONDS` | HSTS w sekundach, domyślnie wyłączony |
| `BGG_API_TOKEN` | token API BoardGameGeek, potrzebny tylko do importu gier |
| `BGG_CACHE_ALIAS` | alias cache dla danych BGG, domyślnie `default` |
| `RATE_LIMIT_CACHE_ALIAS` | alias cache dla limitów zapytań, domyślnie `default` |

Limity zapytań domyślnie korzystają z cache procesu, więc przy wielu procesach warto wskazać wspólny cache w bazie. Przykład w `settings.py`:

```python
CACHES = {
    'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'},
    'ratelimit': {'BACKEND': 'django.core.cache.backends.db.DatabaseCache', 'LOCATION': 'rate_limit_cache'},
}
```

Po dodaniu aliasu uruchom `python manage.py createcachetable`, a w `.env` ustaw `RATE_LIMIT_CACHE_ALIAS=ratelimit`.
 
 Pliku `.env` nie dodawaj do repozytorium.
 
 ## Style
 
 Zbudowany CSS jest w repozytorium. Po zmianie szablonów lub stylów:
 
 ```bash
 npm install
 npm run build      # albo: npm run watch
 ```
 
 ## Testy
 
```bash
DJANGO_SECRET_KEY=test python manage.py test
```

Pomiar pokrycia (progi i zakres w `.coveragerc`, wymagane 100%):

```bash
pip install -r requirements-dev.txt
DJANGO_SECRET_KEY=test coverage run manage.py test
coverage report
```

Pełny raport HTML: `coverage html` (katalog `htmlcov/`). Pokrycie obejmuje kod aplikacji, migracje i konfigurację; próg jest równy 100%.

Testy JavaScript: `npm test` (`node:test`) mierzą pokrycie wydzielonego `boards/static/boards/bgg_utils.js` z progiem 95%; kod zależny od DOM w `create_table.js` pozostaje poza pomiarem z decyzji użytkownika.

 CI (`.github/workflows/ci.yml`) uruchamia testy, sprawdza brakujące migracje oraz audytuje zależności za pomocą `pip-audit`. Audyt lokalnie:

 ```bash
 pip install pip-audit
 pip-audit -r requirements.txt
 ```
 
 ## Status
 
 Projekt w trakcie dopracowywania. Nie jest jeszcze gotowy do publicznego wdrożenia.
 
 ## Informacja o użyciu AI
 
 Kod tej aplikacji został w całości wytworzony za pomocą narzędzi sztucznej inteligencji (AI). Może zawierać błędy i luki bezpieczeństwa, dlatego przed użyciem należy go samodzielnie zweryfikować.
 
 ---
 
 Dane o grach pochodzą z BoardGameGeek.
 
 <a href="https://boardgamegeek.com"><img src="boards/static/boards/powered_by_bgg.png" alt="Powered by BoardGameGeek" width="160"></a>