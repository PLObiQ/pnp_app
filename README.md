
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
 python manage.py seed_demo       # opcjonalnie: przykładowe dane
 python manage.py runserver
 ```
 
 Aplikacja: <http://127.0.0.1:8000/>, panel organizatora: <http://127.0.0.1:8000/admin/>.
 
 > `seed_demo --reset` usuwa wszystkie istniejące wydarzenia.
 
 ## Konfiguracja (`.env`)
 
 | Zmienna | Opis |
 |---|---|
 | `DJANGO_SECRET_KEY` | wymagana, unikalny sekret |
 | `DJANGO_DEBUG` | `True` tylko lokalnie, domyślnie wyłączone |
 | `DJANGO_ALLOWED_HOSTS` | opcjonalna lista hostów po przecinku |
 | `BGG_API_TOKEN` | token API BoardGameGeek, potrzebny tylko do importu gier |
 
 Pliku `.env` nie dodawaj do repozytorium.
 
 ## Style
 
 Zbudowany CSS jest w repozytorium. Po zmianie szablonów lub stylów:
 
 ```bash
 npm install
 npm run build      # albo: npm run watch
 ```
 
 ## Testy
 
 ```bash
 python manage.py test
 ```
 
 ## Status
 
 Projekt w trakcie dopracowywania. Nie jest jeszcze gotowy do publicznego wdrożenia.
 
 ## Informacja o użyciu AI
 
 Kod tej aplikacji został w całości wytworzony za pomocą narzędzi sztucznej inteligencji (AI). Może zawierać błędy i luki bezpieczeństwa, dlatego przed użyciem należy go samodzielnie zweryfikować.
 
 ---
 
 Dane o grach pochodzą z BoardGameGeek.
 
 <a href="https://boardgamegeek.com"><img src="boards/static/boards/powered_by_bgg.png" alt="Powered by BoardGameGeek" width="160"></a>