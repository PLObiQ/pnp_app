# Plan funkcjonalności: stoły zarezerwowane i wirtualne

**Status:** WDRAŻANIE — plan zaakceptowany, trwa development  
**Data:** 2026-11-27, aktualizacja 2026-12-01  
**Dotyczy:** `boards` — widok planszy wydarzenia, model `GameTable` / `Game` / `Player`, panel admina

> Ten dokument opisuje docelowe zachowanie funkcji.
> Sekcje 1–13 to pierwotna analiza. Sekcja 14 zawiera aktualizację mechanizmu
> (host stolika, dokładnie 2 stałe stoły spontaniczne, tworzenie stołu przez użytkownika).
> W razie przerwania prac: sekcja 15 zawiera stan wdrożenia i kolejne kroki.

---

## 1. Cel

Wprowadzić rozróżnienie gier/stołów na:

- **zarezerwowane** — gra na stole, na którym zebrała się wymagana liczba graczy,
- **wirtualne** — gra zaplanowana, ale jeszcze bez wymaganej liczby graczy,
- **spontaniczne** — stoły dedykowane grze spontanicznej, bez zapisów.

Stoły/gry wirtualne mają być prezentowane po zarezerwowanych. Podział ma być widoczny w UI jako dwie główne sekcje planszy. Dotychczasowe etykiety (np. „Stół 3”, poziom, czas gry) pozostają bez zmian.

---

## 2. Zatwierdzone decyzje

1. **Status liczony per gra/slot**, a nie dla całego stołu w ciągu dnia.
2. **Próg rezerwacji ustawiany osobno dla każdej gry**, nie na stole.
3. **Stoły spontaniczne nie mają zapisów.** Są prezentowane w grupie zarezerwowanych, na jej końcu, z etykietą „Spontaniczny · bez zapisów”.
4. **Stół spontaniczny ma grę-placeholder** (np. „Gry spontaniczne”), żeby pojawiał się na planszy w normalnej osi gier.
5. **Podział planszy jest globalny:** najpierw sekcja zarezerwowanych (w tym spontaniczne na końcu), potem sekcja wirtualnych.
6. Wewnątrz obu głównych grup obowiązuje dotychczasowy algorytm sortowania: `start_time`, `table_number`, `pk`.
7. **Maksymalnie 2 stoły spontaniczne na dzień** — wymuszane walidacją w adminie.
8. **Próg rezerwacji = 0 jest odrzucany walidacją.** Brak rezerwacji ustawiamy jako `null`/puste.

---

## 3. Stan obecny (as-is)

### 3.1. Model danych

- `Event` → `EventDay` → `GameTable` → `Game` → `Player`
- `GameTable` (`boards/models.py:60`) ma:
  - `event`, `day`, `table_number`, `table_name`
  - unikalność `(day, table_number)`
  - domyślne sortowanie: `table_number`
- `Game` (`boards/models.py:82`) ma m.in.:
  - `table`, `name`, `start_time`, `max_players`, `weight`
  - `active_players`, `reserve_players`, `seats_taken`, `is_full`
- `Player` (`boards/models.py:151`) ma:
  - `game`, `name`, `email`, `is_reserve`, `created_at`

### 3.2. Obecne zachowanie

- Widok planszy (`boards/views.py:33`) pobiera gry dnia i sortuje je:
  `start_time`, `table__table_number`, `pk`.
- Gry są grupowane po `start_time` w osi czasu (`schedule`).
- Nie istnieje pojęcie „gra zarezerwowana/wirtualna” ani „stół spontaniczny”.
- Panel boczny pokazuje wszystkie stoły dnia w kolejności `table_number`.
- Brak limitu liczby stołów w modelu — liczba stołów wynika z rekordów `GameTable`.
- Brak rozróżnienia stołów spontanicznych i braku zapisów.

---

## 4. Definicje

- **Gra/stoło-slot** — konkretna gra (`Game`) przypisana do stołu i godziny.
- **Próg rezerwacji** — minimalna liczba aktywnych graczy gry, przy której gra staje się zarezerwowana.
- **Gra zarezerwowana** — gra, której liczba aktywnych graczy jest ≥ progu rezerwacji.
- **Gra wirtualna** — gra, która nie osiągnęła progu rezerwacji.
- **Stół spontaniczny** — stół, na którym nie obowiązują zapisy; jego gry są zawsze prezentowane w grupie zarezerwowanych, na końcu, z etykietą „Spontaniczny”.
- **Aktywny gracz** — `Player.is_reserve = False`; lista rezerwowa nie liczy się do progu.

---

## 5. Wymagania funkcjonalne

### 5.1. Konfiguracja gry

Dla każdej gry organizator może określić:

1. **Próg rezerwacji** — liczba aktywnych graczy, od której gra jest zarezerwowana.
2. **Brak progu** — gra zawsze wirtualna.

Wymagania:

- Próg jest liczbą całkowitą ≥ 1.
- Próg powinien być ≤ `max_players` gry; walidować przy zapisie.
- Próg pusty/`null` oznacza brak rezerwacji (gra zawsze wirtualna).
- Próg nie dotyczy stołów spontanicznych.

### 5.2. Konfiguracja stołu

Dla stołu organizator może oznaczyć:

- **`is_spontaneous`** — stół dedykowany grze spontanicznej.
- Stół spontaniczny:
  - nie ma zapisów,
  - nie ma progu rezerwacji,
  - jego gry są zawsze w grupie zarezerwowanych na końcu,
  - ma etykietę „Spontaniczny · bez zapisów”,
  - ma przypisaną grę-placeholder (np. „Gry spontaniczne”), która zapewnia mu widoczność na planszy,
  - maksymalnie 2 takie stoły na dzień (walidacja).

### 5.3. Wyliczanie statusu

Status jest **wyliczany**, nie zapisywany na stałe:

- `game.table.is_spontaneous` → **spontaniczny** (grupa prezentacyjna: zarezerwowane, na końcu),
- w przeciwnym razie, jeśli próg jest ustawiony:
  - `active_players_count >= próg` → **zarezerwowany**,
  - w przeciwnym razie → **wirtualny**,
- brak progu → **wirtualny**.

Zmiana statusu następuje automatycznie po:

- zapisie gracza,
- wypisaniu gracza,
- promocji gracza z listy rezerwowej,
- zmianie progu gry w adminie,
- zmianie `max_players` gry (jeśli wpływa na próg),
- oznaczeniu stołu jako spontaniczny.

Nie przewidujemy ręcznego przełączania statusu.

### 5.4. Sortowanie i grupowanie

Wymagane:

- globalnie: najpierw zarezerwowane, potem wirtualne,
- w grupie zarezerwowanych: najpierw zwykłe zarezerwowane, na końcu spontaniczne,
- wewnątrz każdej podgrupy dotychczasowy algorytm: `start_time`, `table__table_number`, `pk`,
- brak duplikatów gier między sekcjami.

Prezentacja:

- dwie główne sekcje: **„Zarezerwowane”** i **„Wirtualne”**,
- w sekcji „Zarezerwowane” na końcu wyróżniona podsekcja **„Spontaniczne”** (lub karty z badge’em),
- wewnątrz każdej sekcji zachować dotychczasowe nagłówki godzin dla czytelności; ten sam slot może wystąpić w obu sekcjach.

### 5.5. Prezentacja

- Zachować dotychczasowe etykiety:
  - „Stół 3” / „Stół 3 · nazwa”,
  - czas trwania,
  - poziom (`weight`),
  - liczba miejsc.
- Dodać wyraźne oznaczenie:
  - sekcja „Zarezerwowane”,
  - sekcja „Wirtualne”,
  - badge „Spontaniczny · bez zapisów” dla stołów spontanicznych.
- Gra wirtualna nadal jest widoczna — nie ukrywamy jej.
- Gra, która spadnie poniżej progu, wraca do sekcji wirtualnych.

### 5.6. Brak zapisów na stołach spontanicznych

- Formularz zapisu nie jest renderowany dla gier na stołach spontanicznych.
- Endpoint zapisu odrzuca próbę zapisu na taką grę (walidacja po stronie serwera, nie tylko ukrycie UI).
- Lista graczy/rezerwowa dla takich gier nie powinna być pokazywana jako aktywne zapisy.
- Etykieta „Spontaniczny · bez zapisów” informuje, że obowiązuje gra spontaniczna.
- Gra-placeholder (np. „Gry spontaniczne”) jest widoczna na planszy, ale nie ma zapisów.

### 5.7. Lista rezerwowa

- Gracze z `is_reserve=True` **nie** wliczają się do progu.
- Jeśli gracz aktywny wypisze się, a system promuje pierwszego z rezerwy (obecna logika `Game.remove_player`), liczba aktywnych może pozostać bez zmian → gra pozostaje zarezerwowana.
- Jeśli po wypisie liczba aktywnych spadnie poniżej progu → gra wraca do wirtualnych.

---

## 6. Propozycja modelu danych

### 6.1. `Game`

Dodać pole:

| Pole | Typ | Opis |
|---|---|---|
| `reservation_threshold` | `PositiveIntegerField(null=True, blank=True)` | Minimalna liczba aktywnych graczy do statusu zarezerwowanego; `null` = brak rezerwacji. |

Uwagi:

- Próg jest per gra, zgodnie z decyzją.
- Status nie jest przechowywany w bazie — jest pochodną danych.
- `reservation_threshold` nie dotyczy gier na stołach spontanicznych.

### 6.2. `GameTable`

Dodać pole:

| Pole | Typ | Opis |
|---|---|---|
| `is_spontaneous` | `BooleanField(default=False)` | Stół dedykowany grze spontanicznej; brak zapisów, gry zawsze w grupie zarezerwowanych na końcu. Wymaga gry-placeholder. |

### 6.3. Status na poziomie gry

Rekomendowane właściwości:

```python
Game.is_table_spontaneous
Game.is_reserved
Game.is_virtual
Game.display_group  # "reserved" | "virtual" | "spontaneous"
```

lub jedna właściwość `Game.table_status` zwracająca `reserved` / `virtual` / `spontaneous`.

### 6.4. Wydajność

W widoku planszy unikać N+1:

- użyć adnotacji `Count` z filtrem `is_reserve=False`,
- ewentualnie `select_related('table')` i `prefetch_related` dla graczy.

---

## 7. Panel organizatora

- Pole `reservation_threshold` dostępne w `GameAdmin` oraz inline gier.
- Pole `is_spontaneous` dostępne w `GameTableAdmin` i inline `GameTableInline`.
- Walidacja:
  - próg ≥ 1 (0 odrzucane),
  - próg ≤ `max_players` gry,
  - stół spontaniczny nie wymaga progu; próg na jego grach jest ignorowany,
  - maksymalnie 2 stoły spontaniczne na dzień,
  - stół spontaniczny musi mieć przypisaną grę-placeholder (np. „Gry spontaniczne”).
- W listach admina pokazać próg gry i oznaczenie stołu spontanicznego.

---

## 8. Migracja danych

- Dodać pola z wartościami domyślnymi:
  - `Game.reservation_threshold = null`,
  - `GameTable.is_spontaneous = False`.
- Po migracji istniejące gry będą **wirtualne** do momentu ustawienia progu.
- Nie ustawiać automatycznie progu = 1, bo to natychmiast oznaczyłoby wszystkie istniejące gry jako zarezerwowane.
- Stoły spontaniczne oznaczyć ręcznie w adminie i przypisać im grę-placeholder.
- Ewentualne dane demo (`seed_demo`) uzupełnić o przykładowe progi i 2 stoły spontaniczne — tylko jeśli zdecydujemy się zmieniać seed.

---

## 9. Przypadki brzegowe

1. Gra bez graczy → wirtualna.
2. Próg pusty/`null` → gra zawsze wirtualna.
3. Próg = 0 → walidacja odrzuca; brak progu ustawiamy jako `null`.
4. Próg większy niż `max_players` → walidacja lub gra nigdy niezarezerwowana.
5. Stół spontaniczny z jakimikolwiek graczami → nadal bez zapisów; gracze nie powinni móc się zapisać.
6. Wypis gracza poniżej progu → natychmiast wirtualna.
7. Wypis aktywnego z promocją rezerwy → liczba aktywnych bez zmian, status się nie zmienia.
8. Ten sam stół, różne gry/godziny → status liczony osobno dla każdej gry.
9. Zmiana progu w adminie → status zmienia się przy następnym renderze.
10. Wydarzenie archiwalne → funkcja działa tak samo.
11. Stół spontaniczny bez gry → walidacja wymaga gry-placeholder; bez niej stół nie pojawi się w osi czasu.
12. Próba dodania trzeciego stołu spontanicznego w dniu → błąd walidacji.

---

## 10. Testy i kryteria akceptacji

### 10.1. Testy jednostkowe

- status wirtualny przy liczbie aktywnych < próg,
- status zarezerwowany przy liczbie aktywnych == próg,
- status zarezerwowany przy liczbie aktywnych > próg,
- rezerwa (`is_reserve=True`) nie podnosi statusu,
- brak progu → zawsze wirtualna,
- stół spontaniczny → status spontaniczny, brak zapisów,
- wypis gracza powoduje powrót do wirtualnej,
- promocja z rezerwy utrzymuje status zarezerwowany,
- zmiana progu zmienia status,
- wiele gier na tym samym stole liczbowych niezależnie,
- próba zapisu na grę przy stole spontanicznym jest odrzucana,
- próg 0 jest odrzucany walidacją,
- trzeci stół spontaniczny w dniu jest odrzucany walidacją,
- stół spontaniczny bez gry-placeholder jest odrzucany walidacją.

### 10.2. Testy widoku

- globalny podział: zarezerwowane przed wirtualnymi,
- w grupie zarezerwowanych spontaniczne na końcu,
- sortowanie wewnątrz grup zgodne z dotychczasowym: `start_time`, `table_number`, `pk`,
- stare etykiety („Stół X”, poziom, czas) nadal widoczne,
- badge „Spontaniczny · bez zapisów”,
- gra-placeholder stołu spontanicznego jest widoczna na końcu sekcji zarezerwowanych,
- brak formularza zapisu przy stołach spontanicznych,
- brak regresji w zapisach/wypisach i liście rezerwowej.

### 10.3. Kryteria akceptacji

- [ ] Organizator może ustawić próg rezerwacji osobno dla każdej gry.
- [ ] Organizator może oznaczyć stół jako spontaniczny.
- [ ] Status gry wynika automatycznie z liczby aktywnych graczy.
- [ ] Globalnie zarezerwowane są przed wirtualnymi.
- [ ] Spontaniczne są w grupie zarezerwowanych, na końcu, z etykietą „Spontaniczny · bez zapisów”.
- [ ] Każdy stół spontaniczny ma grę-placeholder i maksymalnie 2 takie stoły na dzień.
- [ ] Wewnątrz grup obowiązuje dotychczasowa kolejność.
- [ ] Gra wraca do wirtualnych po spadku poniżej progu.
- [ ] Na stołach spontanicznych nie da się zapisać (UI + backend).
- [ ] Dotychczasowe etykiety i wygląd kart pozostają zachowane.
- [ ] Testy istniejące i nowe przechodzą.

---

## 11. Założenia doprecyzowujące

- Domyślna nazwa gry-placeholder: **„Gry spontaniczne”** (możliwa zmiana w adminie).
- W obu globalnych sekcjach zachowujemy wewnętrzne nagłówki godzin (`start_time`) dla czytelności.
- Status wirtualny/zarezerwowany dotyczy gry, a stół spontaniczny jest traktowany jako grupa prezentacyjna „zarezerwowane” na końcu.
- Brak otwartych pytań blokujących implementację.

---

## 12. Poza zakresem

- Wysyłka maili i powiadomień.
- Rezerwacja stołu przez użytkownika bez gry.
- Automatyczne przydzielanie stołów.
- Zmiana liczby stołów w wydarzeniu (poza standardowym CRUD).
- Przebudowa wyglądu poza dodaniem grup/etykiet statusu.
- Uprawnienia organizatorów.

---

## 13. Kolejne kroki (po akceptacji planu)

1. Rozstrzygnąć pozostałe pytania z sekcji 11.
2. Dodać pola modelu + migrację.
3. Dodać wyliczanie statusu i globalne grupowanie w widoku.
4. Dodać sekcje/etykiety w szablonach.
5. Zablokować zapisy na stołach spontanicznych (UI + backend).
6. Rozszerzyć admin i walidację.
7. Dopisać testy i uruchomić cały zestaw.

---

## 14. Aktualizacja mechanizmu (2026-12-01)

Poniższe ustalenia **modyfikują** wcześniejsze założenia z sekcji 2–13. W razie sprzeczności
obowiązuje ta sekcja.

### 14.1. Nowe pojęcia

- **Host stolika** — osoba, która pojawia się na spotkaniu ze swoją grą i tworzy stolik,
  żeby znaleźć chętnych. Host nie musi mieć konta; podaje imię przy tworzeniu stolika.
  „Host” jest nazwą techniczną — w UI pokazujemy po staremu „przynosi [imię]”.
- **Stolik wirtualny** — świeżo utworzony stolik z grą, który nie zebrał jeszcze wymaganej
  liczby zapisanych osób.
- **Stolik zarezerwowany** — stolik, na którym liczba aktywnych graczy osiągnęła próg
  rezerwacji, oraz każdy stolik spontaniczny.
- **Próg rezerwacji** — liczba aktywnych graczy wymagana, aby stolik zmienił się
  z wirtualnego na zarezerwowany. Host podaje go obowiązkowo przy tworzeniu stolika.
- **Maksymalna liczba graczy** — limit miejsc podawany przez hosta przy tworzeniu stolika.

### 14.2. Stoliki spontaniczne — zmiana względem sekcji 2 pkt 7

- **Dokładnie 2 stoły spontaniczne na każdy dzień wydarzenia** (nie „maksymalnie 2”).
- Są zawsze traktowane jako zarezerwowane i prezentowane w sekcji „Zarezerwowane”
  na jej końcu, z etykietą „Spontaniczny · bez zapisów”.
- System automatycznie zapewnia ich istnienie dla każdego dnia (`ensure_spontaneous_tables`).
- Każdy taki stół ma automatycznie utworzoną grę-placeholder „Gry spontaniczne”.
- Nie mają zapisów i nie mają progu rezerwacji.

### 14.3. Tworzenie stolika przez hosta

Nowy formularz publiczny (bez logowania), dostępny z planszy dnia:

Ścieżka: `events/<event_id>/day/<day_index>/tables/new/`

Host podaje:

- imię hosta,
- nazwę gry,
- opis/komentarz (opcjonalnie),
- link do gry (opcjonalnie),
- godzinę startu,
- czas trwania,
- poziom (`weight`),
- **maksymalną liczbę graczy** (`max_players`),
- **próg rezerwacji** (`reservation_threshold`, wymagany, ≥ 1).

Zasady:

- nowy stolik dostaje najniższy wolny numer stołu w danym dniu,
- stolik startuje jako wirtualny (o ile próg nie jest spełniony od razu),
- `host_name` zapisujemy na `GameTable`, a `brings_name` gry ustawiamy na imię hosta,
- formularz ma zaznaczony domyślnie checkbox „Automatycznie wpisz mnie na listę graczy”;
  po utworzeniu stolika host jest dopisywany jako aktywny gracz (można to odznaczyć),
- walidacja: `reservation_threshold ≤ max_players` oraz `reservation_threshold ≥ 1`,
- po utworzeniu przekierowanie na planszę dnia.

### 14.4. Wyliczanie statusu — doprecyzowanie

Status jest wyliczany na bieżąco (bez zapisu w bazie):

1. `table.is_spontaneous` → grupa „zarezerwowane” / podgrupa „spontaniczne”.
2. w przeciwnym razie, jeśli `reservation_threshold` jest ustawiony:
   - `active_players >= reservation_threshold` → **zarezerwowany**,
   - w przeciwnym razie → **wirtualny**.
3. brak progu (`null`) → **wirtualny**.

Równość liczy się jako osiągnięcie progu (`>=`). Rezerwa (`is_reserve=True`) nie podnosi statusu.
Po wypisie gracza poniżej progu stolik natychmiast wraca do wirtualnych.

### 14.5. Prezentacja

- Główna plansza dzieli się na dwie sekcje w kolejności:
  1. **„Zarezerwowane”** — stoliki zarezerwowane, a na końcu podsekcja **„Spontaniczne”**,
  2. **„Wirtualne”** — pozostałe stoliki.
- W obu sekcjach zachowane są wewnętrzne nagłówki godzin (`start_time`) i dotychczasowe sortowanie:
  `start_time`, `table__table_number`, `pk`.
- Karty pokazują status: „Zarezerwowany”, „Wirtualny”, „Spontaniczny · bez zapisów”.
- Karty pokazują hosta i próg rezerwacji (np. „min. 3 osoby”), o ile dotyczą.
- Karty i strona gry pokazują postęp do progu, np. „Próg rezerwacji: 3 os. (1/3)”,
  „brakuje 2 os.” albo „Próg rezerwacji 3 os. osiągnięty”.
- Próg ma też osobną plakietkę „próg X”, a plakietka zajętości jest opisana
  „X/Y zapisanych”, żeby nie mylić progu z liczbą zapisanych graczy.
- Dla stolika spontanicznego formularz zapisu jest ukryty, a endpoint `join` odrzuca zapis.

### 14.6. Zmiany w modelu wynikające z aktualizacji

| Model | Pole | Opis |
|---|---|---|
| `GameTable` | `host_name` | Imię hosta tworzącego stolik (puste dla stolików admina). |
| `GameTable` | `is_spontaneous` | Stolik spontaniczny; system utrzymuje dokładnie 2 na dzień. |
| `Game` | `reservation_threshold` | Próg rezerwacji; `null` = zawsze wirtualny. |

Pozostałe ustalenia z sekcji 6 i 8 pozostają aktualne (status wyliczany, migracja z `null`/`False`).

### 14.7. Przypadki brzegowe — uzupełnienie

- Host nie jest liczony jako zapisany gracz.
- Nowy stolik hosta nie może użyć numeru zajętego przez stół spontaniczny.
- System uzupełnia brakujące stoły spontaniczne przy wejściu na planszę dnia;
  istniejące stoły spontaniczne nie są duplikowane.
- Ręczne oznaczenie trzeciego stołu jako spontaniczny jest odrzucane walidacją.
- Gra-placeholder stołu spontanicznego nie może być celem zapisu.

---

## 15. Stan wdrożenia i kolejne kroki (aktualizacja 2026-12-01)

> Ta sekcja jest listą kontrolną. Aktualizować po każdym większym kroku, żeby po odświeżeniu
> limitu można było kontynuować bez ponownej analizy.

### 15.1. Kolejność prac

1. **[x] Dokumentacja** — dopisanie sekcji 14 i 15.
2. **[x] Modele** (`boards/models.py`):
   - `GameTable.host_name`, `GameTable.is_spontaneous`,
   - `Game.reservation_threshold`,
   - `GameTable.clean` (limit 2 spontanicznych),
   - `Game.clean` (próg 1..`max_players`),
   - właściwości `Game.active_count`, `is_spontaneous`, `is_reserved`, `is_virtual`, `display_group`, `status_label`,
   - helper `ensure_spontaneous_tables(day)` i `next_table_number(day)`.
3. **[x] Migracja** `boards/migrations/0002_*.py`:
   - pola schematu,
   - migracja danych: po 2 stoły spontaniczne + gry-placeholder dla istniejących dni.
4. **[x] Formularz** `CreateTableForm` (`boards/forms.py`):
   - pola gry + `host_name`,
   - walidacja progu i limitu graczy.
5. **[x] Widoki** (`boards/views.py`):
   - `create_table` (GET/POST),
   - `board` — sekcje `reserved_schedule` / `virtual_schedule` / `spontaneous_schedule`,
   - blokada `join` dla stolika spontanicznego,
   - `URL` `boards:create_table`.
6. **[x] Szablony**:
   - `board.html` — dwie sekcje, podsekcja spontaniczna, przycisk „Załóż stolik”,
   - `_game_card.html` — status, host, próg, brak zapisu dla spontanicznych,
   - `game_detail.html` — status, host, próg, brak zapisu dla spontanicznych,
   - `create_table.html` — formularz hosta.
7. **[x] Admin** (`boards/admin.py`):
   - pola `host_name`, `is_spontaneous`, `reservation_threshold` w listach/inline,
   - walidacja modelu aktywna przez formularze admina.
8. **[x] Seed** (`seed_demo.py`):
   - progi i hostowie dla przykładowych gier,
   - wywołanie `ensure_spontaneous_tables` dla dni.
9. **[x] Testy** (`boards/tests.py`):
   - progi: poniżej / równo / powyżej,
   - rezerwa nie podnosi statusu,
   - powrót do wirtualnego po wypisie,
   - dokładnie 2 stoły spontaniczne na dzień i brak duplikatów,
   - blokada zapisu na grze spontanicznej,
   - tworzenie stolika przez hosta i walidacje,
   - kolejność sekcji na planszy (zarezerwowane przed wirtualnymi, spontaniczne na końcu).
10. **[x] Weryfikacja**:
    - `python manage.py makemigrations --check`,
    - `python manage.py test`,
    - `python manage.py check`.

### 15.2. Ustalone założenia wdrożeniowe

- Jednostką prezentacji pozostaje gra/przypisanie gry do stołu i godziny; stolik fizyczny
  z wieloma grami może mieć gry w różnych sekcjach.
- Brak systemu kont — host identyfikowany imieniem.
- `ensure_spontaneous_tables` uruchamiane przy renderze planszy dnia (idempotentnie).
- Stół spontaniczny ma grę-placeholder o nazwie „Gry spontaniczne”, start = start dnia.


### 15.3. Wynik wdrożenia (2026-12-01)

- Wszystkie punkty z 15.1 wykonane.
- `python manage.py check` — bez błędów.
- `python manage.py makemigrations --check --dry-run` — brak oczekujących zmian.
- `python manage.py test` — 26 testy, wszystkie przechodzą.
- `npm run build` nie został uruchomiony (brak `node`/`npm` w środowisku). W nowych szablonach użyto klas obecnych już w `boards/static/boards/tailwind.css`, żeby uniknąć braków stylów. Po dodaniu node warto przebudować CSS.
- Migracja `0002_table_hosts_and_reservation` zaaplikowana na lokalnej bazie;
  istniejące dni otrzymały po 2 stoły spontaniczne z grą-placeholder.


### 15.4. Pliki zmienione w tej iteracji

- `boards/models.py`
- `boards/forms.py`
- `boards/views.py`
- `boards/urls.py`
- `boards/admin.py`
- `boards/management/commands/seed_demo.py`
- `boards/migrations/0002_table_hosts_and_reservation.py`
- `boards/tests.py`
- `boards/templates/boards/board.html`
- `boards/templates/boards/_schedule.html` (nowy)
- `boards/templates/boards/_game_card.html`
- `boards/templates/boards/game_detail.html`
- `boards/templates/boards/create_table.html` (nowy)
- `docs/plan-stoliki.md`
