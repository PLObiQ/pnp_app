# Plan rozwoju aplikacji Pnp App

## Cel dokumentu

Dokument przedstawia plan dalszego rozwoju aplikacji PnP App – systemu wspierającego organizację spotkań klubu gier planszowych „Przystań na planszówkę”.

Plan obejmuje zarówno poprawę istniejących mechanizmów, jak i rozwój nowych funkcjonalności, poprawę bezpieczeństwa, wygody użytkowania oraz przygotowanie aplikacji do stabilnego działania produkcyjnego.

Każdy obszar został podzielony na mniejsze zadania. Przy każdym zadaniu znajduje się opis wyjaśniający, co należy zrobić i jaki efekt powinien zostać osiągnięty.

> **Ważne:** jest to lista planowanych prac, a nie stwierdzenie, że wszystkie wymienione funkcjonalności są obecnie nieobecne lub niepoprawne. Przed realizacją każdego zadania należy zweryfikować aktualny stan kodu.

## 1. Stabilizacja i poprawa logiki biznesowej

**Cel:** zapewnienie, że najważniejsze mechanizmy aplikacji działają prawidłowo również w nietypowych sytuacjach, przy błędach użytkowników i równoczesnym wykonywaniu operacji.

### 1.1. Weryfikacja poprawności zapisów na stoliki

Sprawdzenie całego procesu zapisywania uczestnika na stolik. Należy zweryfikować, czy system poprawnie kontroluje dostępność miejsc, limity uczestników, możliwość wielokrotnego zapisu oraz sytuacje, w których uczestnik próbuje zapisać się na nieaktualny lub niedostępny stolik.

### 1.2. Uporządkowanie mechanizmu rezerwacji miejsc

Przegląd zasad rezerwowania miejsc przy stolikach. Należy jasno określić, kiedy miejsce jest zajęte, kiedy zarezerwowane, a kiedy dostępne dla pozostałych uczestników. Wszystkie operacje powinny korzystać ze spójnych zasad.

### 1.3. Weryfikacja działania list rezerwowych

Sprawdzenie, czy lista rezerwowa prawidłowo obsługuje uczestników, którzy nie zmieścili się przy stoliku. Należy zweryfikować kolejność zapisów, liczbę osób na liście oraz zachowanie systemu przy zmianach limitu miejsc.

### 1.4. Poprawa automatycznego awansowania uczestników z listy rezerwowej

Po zwolnieniu miejsca system powinien automatycznie przenieść odpowiedniego uczestnika z listy rezerwowej na listę zapisanych. Należy sprawdzić, czy operacja nie powoduje podwójnych zapisów, pomijania uczestników lub przekroczenia limitu miejsc.

### 1.5. Obsługa jednoczesnego zapisywania się i rezygnowania

Zabezpieczenie systemu przed sytuacją, w której kilka osób wykonuje operacje na tym samym stoliku w tym samym czasie. Przykładowo dwie osoby próbują zapisać się na ostatnie wolne miejsce albo jedna rezygnuje, gdy inna właśnie próbuje się zapisać.

### 1.6. Weryfikacja limitów miejsc i liczby uczestników

Sprawdzenie, czy wszystkie limity są respektowane w każdym miejscu aplikacji. Dotyczy to zarówno minimalnej i maksymalnej liczby graczy, jak i dostępnych miejsc oraz ograniczeń związanych z rezerwacjami.

### 1.7. Obsługa usuwania i edycji stolików

Określenie, co powinno się wydarzyć, gdy organizator zmieni parametry stolika lub go usunie. Należy uwzględnić uczestników zapisanych, osoby na liście rezerwowej oraz ewentualne powiadomienia o zmianach.

### 1.8. Ujednolicenie walidacji danych

Przeniesienie i uporządkowanie reguł sprawdzania poprawności danych. Te same zasady powinny obowiązywać niezależnie od tego, czy dane zostały przesłane przez formularz, panel administracyjny czy inny mechanizm aplikacji.

## 2. Rozwój systemu użytkowników i uczestników

**Cel:** uporządkowanie sposobu identyfikowania uczestników oraz rozwój funkcjonalności związanych z ich kontami i uprawnieniami.

### 2.1. Uporządkowanie identyfikacji uczestników

Przegląd obecnego sposobu rozpoznawania uczestników, w tym identyfikatorów przechowywanych w sesji przeglądarki. Należy ustalić, jak system powinien identyfikować osobę i jak zabezpieczyć jej zapisy przed podszywaniem się przez innych użytkowników.

### 2.2. Rozwój mechanizmu profili użytkowników

Przygotowanie lub rozwój profilu uczestnika, w którym przechowywane będą jego podstawowe informacje. Profil powinien być centralnym miejscem przechowywania danych wykorzystywanych podczas zapisów na wydarzenia.

### 2.3. Możliwość edycji własnych danych

Dodanie możliwości samodzielnej zmiany danych profilu przez uczestnika. Należy określić, które dane można zmieniać i czy niektóre zmiany wymagają dodatkowej weryfikacji.

### 2.4. Historia uczestnictwa w wydarzeniach

Umożliwienie sprawdzenia, w jakich wydarzeniach dana osoba brała udział. Historia powinna pozwalać na przeglądanie wcześniejszych spotkań i uczestnictwa w poszczególnych grach.

### 2.5. Historia zapisów i rezygnacji

Zapisanie informacji o wcześniejszych zapisach, rezygnacjach oraz zmianach statusu uczestnika. Pozwoli to odtworzyć przebieg zapisów i lepiej analizować aktywność uczestników.

### 2.6. Rozdzielenie uprawnień użytkowników

Wprowadzenie czytelnego podziału ról, np. uczestnik, organizator i administrator. Każda rola powinna mieć jasno określone możliwości. Uczestnik nie powinien móc wykonywać operacji zarezerwowanych dla organizatora.

### 2.7. Weryfikacja bezpieczeństwa operacji użytkowników

Sprawdzenie, czy każda operacja dotycząca danych uczestnika jest wykonywana przez osobę posiadającą odpowiednie uprawnienia. Dotyczy to przede wszystkim zapisów, rezygnacji, edycji profilu i zarządzania cudzymi danymi.

## 3. Rozwój zarządzania wydarzeniami

**Cel:** ułatwienie organizatorom przygotowywania spotkań klubowych oraz zarządzania ich przebiegiem.

### 3.1. Usprawnienie tworzenia wydarzeń

Uproszczenie procesu tworzenia nowego wydarzenia. Formularz powinien zawierać najważniejsze informacje, takie jak nazwa, opis, data, godziny, lokalizacja i podstawowe ustawienia zapisów.

### 3.2. Rozwój konfiguracji sesji wydarzeń

Rozbudowa mechanizmu dzielenia wydarzenia na sesje lub bloki czasowe. Należy umożliwić definiowanie godzin rozpoczęcia i zakończenia, zasad zapisów oraz powiązanych z nimi stolików.

### 3.3. Możliwość kopiowania wydarzeń i sesji

Dodanie możliwości skopiowania wcześniej utworzonego wydarzenia lub jego sesji. Dzięki temu organizator nie będzie musiał za każdym razem ręcznie wprowadzać podobnych danych i ustawień.

### 3.4. Usprawnienie zarządzania harmonogramem

Poprawa sposobu planowania i prezentowania godzin poszczególnych sesji oraz stolików. Należy zadbać o wykrywanie konfliktów czasowych i czytelność całego harmonogramu.

### 3.5. Obsługa zmian w opublikowanych wydarzeniach

Określenie, jakie zmiany organizator może wprowadzać po opublikowaniu wydarzenia. Należy uwzględnić sytuację, w której uczestnicy są już zapisani, a zmiana dotyczy np. godziny lub miejsca spotkania.

### 3.6. Zamykanie i archiwizowanie wydarzeń

Dodanie możliwości zakończenia wydarzenia i przeniesienia go do archiwum. Zakończone wydarzenia powinny być dostępne do przeglądania, ale nie powinny pozwalać na wykonywanie nowych zapisów.

### 3.7. Rozbudowa informacji o wydarzeniu

Możliwość prezentowania dodatkowych informacji, takich jak opis spotkania, zasady uczestnictwa, wskazówki dojazdu, informacje organizacyjne i inne komunikaty dla uczestników.

### 3.8. Lepsza prezentacja dostępnych miejsc i stolików

Poprawienie sposobu wyświetlania informacji o liczbie wolnych miejsc, zapisanych uczestnikach i osobach na liście rezerwowej. Uczestnik powinien szybko zrozumieć, jakie ma możliwości zapisania się na wydarzenie.

## 4. Rozwój systemu stolików i zapisów

**Cel:** zwiększenie elastyczności zarządzania stolikami oraz usprawnienie całego procesu organizowania wspólnego grania.

### 4.1. Rozbudowa konfiguracji stolików

Dodanie możliwości określania większej liczby parametrów stolika, np. nazwy, opisu, prowadzącego, godziny, gry i zasad uczestnictwa.

### 4.2. Obsługa różnych typów stolików

Rozróżnienie stolików według ich przeznaczenia, np. standardowy stolik z zapisami, stolik spontaniczny lub stolik demonstracyjny. Każdy typ może mieć inne zasady działania.

### 4.3. Określanie minimalnej i maksymalnej liczby graczy

Możliwość ustawienia zarówno minimalnej, jak i maksymalnej liczby uczestników. Pozwoli to uwzględnić specyfikę poszczególnych gier i uniknąć sytuacji, w których stolik jest zapełniony niewystarczającą liczbą graczy.

### 4.4. Rozbudowa zasad rezerwacji

Możliwość określenia dodatkowych reguł dotyczących rezerwacji, np. momentu rozpoczęcia i zakończenia zapisów oraz tego, kiedy miejsce staje się dostępne dla kolejnej osoby.

### 4.5. Zarządzanie uczestnikami przez organizatora

Umożliwienie organizatorowi ręcznego dodawania i usuwania uczestników ze stolika. Wszystkie takie operacje powinny być odpowiednio walidowane i odnotowywane.

### 4.6. Usprawnienie rezygnowania z udziału

Poprawa procesu wypisywania się ze stolika. Po rezygnacji miejsce powinno zostać prawidłowo zwolnione, a system powinien obsłużyć listę rezerwową zgodnie z przyjętymi zasadami.

### 4.7. Obsługa stolików spontanicznych

Rozwój stolików, przy których można dołączyć bez wcześniejszego zapisywania się. Należy określić sposób prezentowania dostępności, liczby graczy i zasad dołączania.

### 4.8. Informowanie o wolnych miejscach

Wyraźne prezentowanie liczby wolnych miejsc na każdym stoliku. Informacja powinna być aktualna i uwzględniać również osoby na liście rezerwowej.

### 4.9. Możliwość zamykania zapisów na konkretny stolik

Dodanie funkcji pozwalającej organizatorowi zakończyć zapisy na wybranym stoliku bez konieczności zamykania całego wydarzenia. Przydatne np. wtedy, gdy gra ma już komplet uczestników lub organizator musi przygotować stolik.

## 5. Rozwój katalogu gier i integracji BoardGameGeek

**Cel:** stworzenie wygodnego katalogu gier planszowych, który będzie podstawą do tworzenia stolików i prezentowania informacji o grach.

### 5.1. Usprawnienie wyszukiwania gier

Poprawa wyszukiwarki gier w katalogu. Powinna umożliwiać wyszukiwanie po nazwie oraz wygodne przeglądanie dostępnych pozycji.

### 5.2. Rozbudowa importu danych z BoardGameGeek

Usprawnienie pobierania danych o grach z BGG. Należy zadbać o poprawną obsługę różnych odpowiedzi API, błędów połączenia i sytuacji, w których gra nie posiada wszystkich informacji.

### 5.3. Aktualizacja danych zaimportowanych gier

Dodanie możliwości odświeżania danych gry pobranych wcześniej z BGG. System powinien aktualizować wybrane informacje bez niepotrzebnego nadpisywania danych wprowadzonych ręcznie przez organizatorów.

### 5.4. Rozbudowa informacji o grze

Dodanie lub poprawienie prezentacji informacji o grze, takich jak opis, liczba graczy, czas rozgrywki, sugerowany wiek, poziom trudności i inne dane dostępne w źródłach.

### 5.5. Obsługa zdjęć i okładek

Usprawnienie pobierania, przechowywania i wyświetlania grafik gier. Należy uwzględnić sytuacje, w których BGG nie udostępnia zdjęcia lub zewnętrzny adres grafiki przestaje działać.

### 5.6. Dodawanie własnych gier spoza BGG

Umożliwienie ręcznego dodawania gier, których nie ma w BoardGameGeek. Takie pozycje powinny mieć możliwość uzupełnienia podstawowych danych i grafiki.

### 5.7. Oznaczanie gier dostępnych w klubie

Dodanie informacji, które gry znajdują się w klubowej kolekcji. Pozwoli to odróżnić gry dostępne na miejscu od pozycji dodanych jedynie do katalogu.

### 5.8. Filtrowanie i sortowanie katalogu

Możliwość przeglądania gier według wybranych kryteriów, np. liczby graczy, czasu rozgrywki, kategorii czy dostępności w klubie.

### 5.9. Oznaczanie ulubionych gier

Dodanie możliwości oznaczania ulubionych pozycji przez uczestników. Pozwoli to łatwiej odnajdywać interesujące gry i może być podstawą przyszłych funkcji rekomendacji.

## 6. Rozwój interfejsu użytkownika (UX/UI)

**Cel:** poprawa wygody korzystania z aplikacji i sprawienie, aby najważniejsze funkcje były łatwe do znalezienia i zrozumienia.

### 6.1. Ujednolicenie wyglądu aplikacji

Przegląd wszystkich podstron i komponentów oraz dostosowanie ich do jednego spójnego stylu wizualnego. Dotyczy to kolorów, typografii, przycisków, formularzy, kart i komunikatów.

### 6.2. Poprawa responsywności na telefonach

Dostosowanie wszystkich najważniejszych widoków do urządzeń mobilnych. Szczególną uwagę należy zwrócić na harmonogramy, listy stolików, formularze i panel uczestnika.

### 6.3. Usprawnienie nawigacji

Uproszczenie poruszania się po aplikacji. Użytkownik powinien łatwo znaleźć aktualne wydarzenia, swoje zapisy, katalog gier i najważniejsze informacje organizacyjne.

### 6.4. Poprawa czytelności wydarzeń i harmonogramów

Przebudowa prezentacji wydarzeń i sesji w taki sposób, aby najważniejsze informacje były widoczne od razu. Należy ograniczyć konieczność przechodzenia pomiędzy wieloma podstronami.

### 6.5. Lepsza prezentacja stolików i dostępności miejsc

Poprawienie wyglądu kart stolików i informacji o zapisach. Użytkownik powinien bez problemu rozpoznać grę, godzinę, liczbę miejsc, uczestników i możliwość dołączenia.

### 6.6. Czytelniejsze formularze

Uproszczenie formularzy i poprawa ich opisów. Należy zadbać o zrozumiałe nazwy pól, podpowiedzi oraz czytelne wskazanie pól wymaganych.

### 6.7. Komunikaty o błędach i powodzeniu operacji

Dodanie spójnych komunikatów informujących użytkownika o wyniku wykonywanych operacji. Dotyczy to np. zapisania się na stolik, rezygnacji, utworzenia wydarzenia czy nieudanej walidacji formularza.

### 6.8. Potwierdzanie ważnych operacji

Dodanie potwierdzeń przed wykonaniem operacji, które mogą mieć istotne konsekwencje, np. usunięciem stolika, rezygnacją z udziału lub zamknięciem wydarzenia.

### 6.9. Poprawa dostępności interfejsu

Dostosowanie aplikacji do podstawowych standardów dostępności. Należy zwrócić uwagę na kontrast, obsługę klawiaturą, etykiety formularzy, czytelność tekstów i poprawną strukturę elementów.

### 6.10. Ograniczenie liczby kroków potrzebnych do zapisania się na grę

Przeanalizowanie całego procesu zapisu i usunięcie zbędnych przejść między podstronami. Celem jest umożliwienie uczestnikowi szybkiego zapisania się bez niepotrzebnego komplikowania procesu.

## 7. Powiadomienia i komunikacja

**Cel:** zapewnienie uczestnikom aktualnych informacji o ich zapisach i zmianach dotyczących wydarzeń.

### 7.1. Powiadomienia o zapisaniu się na stolik

Wyświetlanie informacji potwierdzającej poprawne zapisanie uczestnika. W przyszłości może to obejmować również wiadomość e-mail z informacjami o grze i godzinie.

### 7.2. Powiadomienia o rezygnacji

Informowanie uczestnika o poprawnym wypisaniu się ze stolika. Powiadomienie powinno jasno wskazywać, że miejsce zostało zwolnione.

### 7.3. Informowanie o awansie z listy rezerwowej

Powiadamianie uczestnika, gdy zwolni się miejsce i zostanie przeniesiony z listy rezerwowej na listę zapisanych.

### 7.4. Informowanie o zmianach w wydarzeniu

Powiadamianie zapisanych uczestników o zmianach dotyczących terminu, lokalizacji, harmonogramu lub zasad uczestnictwa.

### 7.5. Powiadomienia o odwołaniu stolika

Informowanie uczestników, gdy organizator odwoła stolik lub zmieni jego status. Wiadomość powinna zawierać powód lub dodatkowe informacje, jeśli zostały podane.

### 7.6. System powiadomień e-mail

Przygotowanie mechanizmu wysyłania wiadomości e-mail z aplikacji. Należy zadbać o szablony wiadomości, konfigurację wysyłki, obsługę błędów i rejestrowanie nieudanych prób.

### 7.7. Powiadomienia wewnątrz aplikacji

Dodanie centrum powiadomień dostępnego po zalogowaniu. Użytkownik powinien móc przeglądać wcześniejsze komunikaty i oznaczać je jako przeczytane.

### 7.8. Zarządzanie preferencjami powiadomień

Umożliwienie użytkownikowi określenia, jakie wiadomości chce otrzymywać i jakim kanałem. Należy uwzględnić również wymagania dotyczące zgód na komunikację.

## 8. Panel organizatora i administracja

**Cel:** stworzenie wygodnego narzędzia do zarządzania klubem i wydarzeniami bez konieczności wykonywania wszystkich operacji bezpośrednio w Django Admin.

### 8.1. Rozbudowa panelu zarządzania wydarzeniami

Przygotowanie wygodnego widoku organizatora, w którym będzie można przeglądać wydarzenia, tworzyć nowe, edytować istniejące i kontrolować ich status.

### 8.2. Usprawnienie zarządzania uczestnikami

Dodanie widoku pozwalającego organizatorowi przeglądać uczestników wydarzenia i ich aktualne zapisy. Powinien umożliwiać szybkie sprawdzenie, kto bierze udział w konkretnym spotkaniu.

### 8.3. Zarządzanie zapisami i listami rezerwowymi

Przygotowanie narzędzi do podglądu zapisanych osób, zarządzania listami rezerwowymi i ręcznego rozwiązywania problematycznych sytuacji.

### 8.4. Ręczne przypisywanie uczestników do stolików

Umożliwienie organizatorowi zapisania uczestnika na konkretny stolik w jego imieniu. Operacja powinna uwzględniać wszystkie limity i reguły biznesowe.

### 8.5. Przenoszenie uczestników między stolikami

Dodanie możliwości zmiany stolika uczestnika bez konieczności ręcznego wypisywania go i ponownego zapisywania. Należy zadbać o poprawne zwolnienie starego miejsca i sprawdzenie dostępności nowego.

### 8.6. Podgląd obłożenia wydarzeń

Przygotowanie czytelnego zestawienia pokazującego liczbę zapisanych osób, wolnych miejsc, list rezerwowych i stolików wymagających uwagi organizatora.

### 8.7. Statystyki frekwencji

Dodanie podstawowych statystyk dotyczących wydarzeń, np. liczby uczestników, liczby stolików, popularności gier i częstotliwości rezygnacji.

### 8.8. Historia zmian wykonywanych przez organizatorów

Rejestrowanie istotnych operacji administracyjnych, takich jak usuwanie uczestników, zmiany limitów, edycje wydarzeń czy anulowanie stolików. Pozwoli to ustalić, kto i kiedy wykonał daną operację.

### 8.9. Usprawnienie zarządzania katalogiem gier

Rozbudowa narzędzi administracyjnych do dodawania, edycji, usuwania i aktualizowania pozycji w katalogu gier.

## 9. Bezpieczeństwo i ochrona danych

**Cel:** zabezpieczenie aplikacji, kont użytkowników i informacji o uczestnikach przed nieautoryzowanym dostępem i niepożądanymi operacjami.

### 9.1. Audyt mechanizmu autoryzacji

Sprawdzenie, w jaki sposób aplikacja rozpoznaje użytkowników i kontroluje dostęp do poszczególnych funkcji. Należy wykryć miejsca, w których można wykonać operację bez odpowiedniego uwierzytelnienia.

### 9.2. Weryfikacja uprawnień do poszczególnych operacji

Sprawdzenie, czy użytkownik może modyfikować wyłącznie dane, do których ma dostęp. Dotyczy to m.in. edycji profili, zapisów, rezygnacji i operacji organizatora.

### 9.3. Ochrona danych osobowych uczestników

Przegląd przechowywanych danych i ograniczenie ich udostępniania do niezbędnego minimum. Należy określić, które dane są widoczne dla innych uczestników, organizatorów i administratorów.

### 9.4. Weryfikacja zabezpieczeń formularzy

Sprawdzenie ochrony przed nieprawidłowymi żądaniami, fałszowaniem formularzy i manipulowaniem przesyłanymi danymi. Należy zweryfikować poprawność stosowania mechanizmów CSRF i walidacji wejścia.

### 9.5. Ochrona przed nieautoryzowanymi zmianami zapisów

Zabezpieczenie operacji zapisu, rezygnacji i zarządzania miejscami przed wykonywaniem ich w imieniu innych osób bez odpowiednich uprawnień.

### 9.6. Bezpieczne zarządzanie sesjami

Weryfikacja sposobu przechowywania identyfikatorów sesji, czasu ich ważności i zabezpieczeń ciasteczek. Należy również zadbać o bezpieczne kończenie sesji.

### 9.7. Konfiguracja HTTPS i bezpiecznych cookies

Wdrożenie wymuszania szyfrowanego połączenia HTTPS oraz odpowiednich flag zabezpieczających cookies, takich jak Secure, HttpOnly i SameSite.

### 9.8. Ograniczenie dostępu do danych administracyjnych

Sprawdzenie, czy panel administracyjny i jego funkcje są dostępne wyłącznie dla uprawnionych osób. Należy zweryfikować również ochronę operacji wykonywanych przez Django Admin.

### 9.9. Weryfikacja konfiguracji produkcyjnej

Przegląd ustawień aplikacji przed wdrożeniem, w tym SECRET_KEY, DEBUG, ALLOWED_HOSTS, konfiguracji bazy danych i przechowywania danych wrażliwych w zmiennych środowiskowych.

## 10. Wydajność i infrastruktura

**Cel:** przygotowanie aplikacji do obsługi większej liczby użytkowników i wydarzeń oraz zapewnienie stabilnego działania.

### 10.1. Analiza wydajności zapytań do bazy danych

Sprawdzenie, które widoki i operacje wykonują najwięcej zapytań. Należy znaleźć niepotrzebne odczyty, powtarzające się zapytania i miejsca powodujące spowolnienia.

### 10.2. Optymalizacja zapytań Django ORM

Wykorzystanie odpowiednich mechanizmów ORM, takich jak select_related i prefetch_related, aby ograniczyć liczbę zapytań do bazy danych i przyspieszyć wyświetlanie danych.

### 10.3. Wdrożenie PostgreSQL

Przygotowanie migracji z SQLite do PostgreSQL. Należy sprawdzić zgodność modeli, migracji i operacji bazodanowych, a także poprawność mechanizmów współbieżności.

### 10.4. Optymalizacja cache

Przegląd danych, które mogą być przechowywane w pamięci podręcznej, np. informacji o grach z BGG czy danych katalogowych. Należy określić czas ważności cache i zasady jego odświeżania.

### 10.5. Optymalizacja pobierania danych z BGG

Ograniczenie niepotrzebnych zapytań do zewnętrznego API. Należy wykorzystać cache, obsługę błędów, limity zapytań i ewentualne aktualizacje wykonywane w tle.

### 10.6. Przygotowanie konfiguracji produkcyjnej

Oddzielenie ustawień lokalnych od produkcyjnych. Należy przygotować odpowiednią konfigurację bazy danych, plików statycznych, mediów, logowania i zmiennych środowiskowych.

### 10.7. Automatyczne kopie zapasowe

Przygotowanie regularnego wykonywania kopii zapasowych bazy danych i istotnych plików. Należy określić częstotliwość tworzenia kopii i okres ich przechowywania.

### 10.8. Monitoring działania aplikacji

Dodanie mechanizmów pozwalających sprawdzać, czy aplikacja działa prawidłowo. Monitoring powinien umożliwiać wykrywanie niedostępności, problemów z bazą danych i błędów zewnętrznych integracji.

### 10.9. Logowanie błędów i wyjątków

Ujednolicenie logowania błędów w aplikacji. Należy zadbać o możliwość późniejszego ustalenia przyczyny problemu bez konieczności odtwarzania go ręcznie.

### 10.10. Przygotowanie środowisk development i production

Rozdzielenie środowiska programistycznego od produkcyjnego. Każde powinno mieć własną konfigurację, bazę danych i odpowiednie ustawienia bezpieczeństwa.

## 11. Testy i jakość kodu

**Cel:** zwiększenie pewności, że kolejne zmiany nie powodują regresji i że najważniejsze funkcje działają zgodnie z założeniami.

### 11.1. Rozbudowa testów jednostkowych

Dodanie testów sprawdzających pojedyncze metody, funkcje i reguły biznesowe. Szczególną uwagę należy zwrócić na zapisy, rezerwacje, limity miejsc i listy rezerwowe.

### 11.2. Testy integracyjne

Sprawdzenie współpracy różnych elementów aplikacji, np. modeli, widoków, formularzy, bazy danych i integracji z BGG.

### 11.3. Testy całych procesów użytkownika

Przygotowanie testów odtwarzających rzeczywiste działania uczestników. Przykładowo: wejście na wydarzenie, wybranie stolika, zapisanie się, rezygnacja i ponowne zapisanie.

### 11.4. Testy współbieżności zapisów

Sprawdzenie, jak aplikacja zachowuje się, gdy kilka osób jednocześnie próbuje wykonać operacje na tym samym stoliku. Celem jest wyeliminowanie przekroczenia limitów i niespójności danych.

### 11.5. Testy list rezerwowych

Przygotowanie scenariuszy sprawdzających automatyczne awansowanie uczestników, kolejność listy i zachowanie systemu przy zmianach liczby miejsc.

### 11.6. Testy uprawnień i bezpieczeństwa

Sprawdzenie, czy użytkownicy nie mogą wykonywać operacji zarezerwowanych dla innych ról. Należy również testować próby modyfikowania danych innych uczestników.

### 11.7. Testy formularzy i walidacji

Sprawdzenie poprawności działania formularzy przy danych prawidłowych, niekompletnych i nieprawidłowych. Należy uwzględnić również przypadki graniczne.

### 11.8. Automatyczne uruchamianie testów po zmianach w kodzie

Przygotowanie procesu CI, który uruchomi testy automatycznie po wysłaniu zmian do repozytorium. Pozwoli to wykrywać problemy przed połączeniem zmian z główną gałęzią.

### 11.9. Uporządkowanie struktury kodu

Przegląd plików i modułów aplikacji w celu poprawienia czytelności i podziału odpowiedzialności. Należy ograniczyć nadmiernie rozbudowane widoki i przenosić powtarzalną logikę do odpowiednich warstw.

### 11.10. Eliminacja powtarzającej się logiki

Wyszukanie miejsc, w których te same reguły lub operacje są implementowane kilka razy. Należy przygotować wspólne mechanizmy, aby poprawki nie wymagały zmieniania wielu niezależnych fragmentów kodu.

## 12. Wdrożenie i utrzymanie aplikacji

**Cel:** przygotowanie procesu publikowania nowych wersji oraz zapewnienie możliwości utrzymywania aplikacji przez dłuższy czas.

### 12.1. Przygotowanie docelowego serwera

Wybór i przygotowanie serwera, na którym aplikacja będzie działać produkcyjnie. Należy określić wymagania dotyczące systemu operacyjnego, pamięci, procesora i przestrzeni dyskowej.

### 12.2. Konfiguracja domeny i certyfikatu SSL

Skonfigurowanie domeny kierującej do aplikacji oraz certyfikatu umożliwiającego korzystanie z HTTPS.

### 12.3. Konfiguracja serwera aplikacyjnego

Przygotowanie środowiska uruchomieniowego Django, np. z wykorzystaniem Gunicorn. Należy zadbać o prawidłowe uruchamianie procesów i ich automatyczne wznawianie po awarii.

### 12.4. Konfiguracja serwera WWW

Przygotowanie serwera pośredniczącego, np. Nginx, który będzie obsługiwał ruch HTTP/HTTPS, pliki statyczne i przekazywanie żądań do aplikacji.

### 12.5. Automatyzacja procesu wdrażania

Przygotowanie procedury, która umożliwi publikowanie nowych wersji aplikacji w powtarzalny sposób. Powinna uwzględniać aktualizację kodu, instalację zależności, migracje bazy danych i ponowne uruchomienie aplikacji.

### 12.6. Procedura aktualizacji aplikacji

Opisanie kroków potrzebnych do bezpiecznego wdrażania nowych wersji. Należy uwzględnić kopię zapasową przed zmianami, migracje oraz możliwość wycofania aktualizacji.

### 12.7. Procedura przywracania kopii zapasowej

Przygotowanie instrukcji odtwarzania aplikacji po awarii lub utracie danych. Sama kopia zapasowa nie wystarczy – trzeba również regularnie sprawdzać, czy można ją poprawnie przywrócić.

### 12.8. Dokumentacja techniczna wdrożenia

Przygotowanie dokumentacji zawierającej informacje o konfiguracji serwera, uruchamianiu aplikacji, zmiennych środowiskowych, bazie danych i procesie aktualizacji.

### 12.9. Monitoring dostępności aplikacji

Dodanie mechanizmu regularnie sprawdzającego dostępność strony i informującego o problemach. Dzięki temu organizatorzy będą mogli szybko zareagować na awarię.

## 13. Proponowana kolejność realizacji

Powyższe obszary są tematycznym podziałem prac. Poniżej znajduje się proponowana kolejność ich realizacji.

### Etap 1 – Stabilizacja istniejącej aplikacji

- Obszar 1: Stabilizacja i poprawa logiki biznesowej.
- Obszar 9: Bezpieczeństwo i ochrona danych.
- Obszar 11: Testy i jakość kodu.

**Cel etapu:** upewnienie się, że istniejące funkcje są poprawne, bezpieczne i odpowiednio przetestowane.

### Etap 2 – Przygotowanie fundamentów użytkowników i organizacji

- Obszar 2: Rozwój systemu użytkowników i uczestników.
- Obszar 3: Rozwój zarządzania wydarzeniami.
- Obszar 8: Panel organizatora i administracja.

**Cel etapu:** uporządkowanie zarządzania użytkownikami, wydarzeniami i pracą organizatorów.

### Etap 3 – Rozwój funkcjonalności aplikacji

- Obszar 4: Rozwój systemu stolików i zapisów.
- Obszar 5: Rozwój katalogu gier i integracji BGG.
- Obszar 7: Powiadomienia i komunikacja.

**Cel etapu:** rozwijanie funkcjonalności, które bezpośrednio zwiększają użyteczność aplikacji dla uczestników i organizatorów.

### Etap 4 – Poprawa wygody użytkowania

- Obszar 6: Rozwój interfejsu użytkownika (UX/UI).

**Cel etapu:** zapewnienie wygodnego korzystania z aplikacji na komputerach i urządzeniach mobilnych.

### Etap 5 – Przygotowanie i utrzymanie środowiska produkcyjnego

- Obszar 10: Wydajność i infrastruktura.
- Obszar 12: Wdrożenie i utrzymanie aplikacji.

**Cel etapu:** przygotowanie stabilnego środowiska produkcyjnego, automatyzacji wdrożeń, monitoringu i kopii zapasowych.

> **Uwaga:** niektóre zadania infrastrukturalne i bezpieczeństwa powinny być realizowane wcześniej, jeżeli aplikacja ma już działać publicznie. Kolejność etapów nie oznacza odkładania podstawowych zabezpieczeń do samego końca.

## 14. Priorytety

| Priorytet | Znaczenie |
| --- | --- |
| P0 – Krytyczny | Zadania konieczne do zapewnienia poprawności i bezpieczeństwa działania aplikacji. |
| P1 – Wysoki | Zadania istotnie poprawiające stabilność, zarządzanie i wygodę użytkowania. |
| P2 – Średni | Rozbudowa funkcjonalności i usprawnienia, które nie blokują podstawowego działania aplikacji. |
| P3 – Niski | Dodatkowe funkcje i pomysły na przyszły rozwój. |

### Proponowany podział priorytetów

#### P0 – Krytyczny

- Poprawność zapisów i rezerwacji.
- Współbieżność operacji.
- Bezpieczeństwo identyfikacji uczestników.
- Kontrola uprawnień.
- Ochrona danych osobowych.
- Podstawowe testy najważniejszych procesów.

#### P1 – Wysoki

- Rozwój panelu organizatora.
- Poprawa zarządzania wydarzeniami.
- Testy integracyjne i automatyczne.
- Responsywność i najważniejsze usprawnienia UX.
- PostgreSQL i przygotowanie infrastruktury produkcyjnej.
- Kopie zapasowe i monitoring.

#### P2 – Średni

- Rozwój katalogu gier.
- Powiadomienia e-mail i wewnętrzne.
- Historia uczestnictwa.
- Statystyki wydarzeń.
- Dodatkowe możliwości zarządzania stolikami.

#### P3 – Niski

- Ulubione gry.
- Dodatkowe filtry i sortowanie.
- Rozbudowane statystyki.
- Dodatkowe usprawnienia wizualne i funkcje opcjonalne.

## 15. Zasady realizacji zadań

- Przed rozpoczęciem zadania należy sprawdzić aktualną implementację i ustalić, co już istnieje.
- Nie należy tworzyć ponownie funkcjonalności, która działa prawidłowo.
- Każda zmiana logiki biznesowej powinna mieć odpowiednie testy.
- Zmiany w bazie danych powinny być realizowane za pomocą migracji Django.
- Operacje dotyczące zapisów i rezerwacji muszą uwzględniać współbieżność.
- Zmiany wpływające na użytkowników powinny być sprawdzane pod kątem bezpieczeństwa.
- Każde zadanie powinno mieć jasno określony oczekiwany rezultat.
- Przed wdrożeniem zmian należy uruchomić odpowiedni zestaw testów.
- Nie należy łączyć wielu niezależnych zmian w jednym zadaniu, jeżeli utrudnia to ich testowanie i późniejsze utrzymanie.
- Po zakończeniu zadania należy zaktualizować dokumentację, jeśli zmienił się sposób działania aplikacji.

## Podsumowanie

Plan rozwoju PnP App obejmuje 12 głównych obszarów funkcjonalnych i technicznych oraz dodatkową część dotyczącą organizacji i priorytetyzacji prac.

Najważniejszym celem jest rozwijanie aplikacji w sposób uporządkowany: najpierw zapewnienie poprawności i bezpieczeństwa istniejących mechanizmów, następnie rozwój funkcjonalności, a później dalsze usprawnienia i automatyzacja.

Dokument powinien być traktowany jako długoterminowa lista zadań projektowych, którą można stopniowo uzupełniać o konkretne zadania programistyczne, kryteria akceptacji i status realizacji.
