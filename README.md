# AI Procurement Agent

Lokalny serwer MCP do obsługi przetargów w Claude Desktop. Wymaga Pythona 3.11 lub nowszego z SQLite co najmniej 3.45. Oficjalny instalator Pythona 3.11 dla Windows zawiera SQLite 3.39, w którym `json_valid(NULL)` zwraca 0 i baza odrzuca oferty bez dodatkowych danych. Na Windows użyj Pythona 3.13 albo sprawdź wersję poleceniem `python -c "import sqlite3; print(sqlite3.sqlite_version)"`. Ścieżki bazy i dokumentów są liczone od położenia projektu. Na Windows użyj lokalnego katalogu umożliwiającego zmianę nazwy pliku w katalogu docelowym. Poza Windows zapis PDF wymaga systemu plików obsługującego dowiązania twarde.

## Instalacja w Windows

Otwórz Wiersz polecenia w katalogu projektu lub kliknij dwukrotnie `INIT.bat`
w Eksploratorze plików. Jeśli Anaconda, Miniconda lub Miniforge są już
zainstalowane, z Wiersza polecenia uruchom:

```bat
INIT.bat
```

Skrypt odnajduje lub tworzy środowisko `procurement-agent`, sprawdza wersje
Pythona i SQLite, instaluje wymagane pakiety oraz przygotowuje bazę i katalogi
`PDF_in` i `tenders`. Możesz uruchamiać go ponownie z bieżącymi danymi.

- `INIT.bat -Test` uruchamia też testy automatyczne
- `INIT.bat -Reset` tworzy pustą bazę i puste katalogi. Przed tym zamknij
  Claude Desktop i pozostałe programy korzystające z bazy. Poprzednie dane
  znajdziesz w `.procurement-backups/reset-…`

Dla niestandardowej instalacji Condy dodaj parametr `-CondaRoot` ze ścieżką
do Condy.

Skrypt wypisze gotowy wpis z lokalnymi ścieżkami. W Claude Desktop otwórz
**Settings → Developer → Edit Config** i scal wpis z istniejącym `mcpServers`.
Po ponownym uruchomieniu Claude sprawdź konfigurację poleceniem „Pokaż aktywne
przetargi”. [Instrukcja Anthropic dotycząca lokalnych serwerów MCP](https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop).

## Testy od pustej bazy

Po inicjalizacji nowa baza ma strukturę tabel i zero rekordów. W Claude polecenie „Pokaż aktywne przetargi” powinno zwrócić pustą listę. Po utworzeniu pierwszego przetargu sprawdź, czy powstał rekord oraz folder `tenders/PRZ-001`.

Uruchom `INIT.bat -Test`, aby zobaczyć listę testów i podsumowanie w terminalu.
Wynik `OK` oznacza, że wszystkie uruchomione testy przeszły. Testy automatyczne tworzą dane w katalogach tymczasowych. Opcjonalne polecenie `python -B database/seed.py` wypełnia bieżącą bazę danymi demo. Uruchom je tylko wtedy, gdy chcesz wprowadzić przykładowe przetargi i dostawców. Dostawcę można dodać w rozmowie z Claude przed importem PDF.

## Panel z przyciskami

Claude Desktop z obsługą MCP Apps wyświetla w rozmowie interaktywny panel. Wpisz „Panel” albo „Nowy przetarg”.

- **Panel startowy** (narzędzie `open_panel`) ma kafelki: Nowy przetarg, Przetargi, Import ofert i Dostawcy.
- **Formularz nowego przetargu** (narzędzie `start_new_tender`) zawiera nazwę, opis, daty, wymagania i tabelę kryteriów z licznikiem sumy wag. Po podsumowaniu przycisk „Zapisz przetarg” wywołuje `create_tender`. Kryteria trafiają do `criteria.scoring`, więc porównanie działa od razu bez dopytywania o skale.
- **Przetargi** pokazują listę i oferty. Przycisk „Porównaj” wysyła do rozmowy polecenie porównania.
- **Widok przetargu** (narzędzie `open_tender`) pokazuje wymagania, kryteria i notatki. Przycisk „Edytuj” otwiera formularz z bieżącymi danymi i zapisuje je przez `edit_tender` dla przetargów `OPEN` i `IN_REVIEW`.
- **Wyniki porównań** (narzędzie `comparison_results`) zestawiają wszystkie przetargi z ostatnim zapisanym zwycięzcą. Dla jednego przetargu pokazują ranking z punktami za każde kryterium, uwagami i zasadami oceny. Wynik zapisuje się w rozmowie przez `save_comparison` po porównaniu i Twojej zgodzie. Każdy zapis to nowa wersja, a starsze są dostępne z listy wyboru.
- **Import ofert** pokazuje pliki z `PDF_in`. Przycisk „Importuj” wysyła polecenie importu do rozmowy, a Claude prowadzi dalej odczyt i potwierdzenie.

Panel to plik `src/ui/panel.html` bez zewnętrznych skryptów. Komunikuje się z Claude przez protokół MCP Apps (`ui/initialize`, `tools/call`, `ui/message`). Jeżeli aplikacja nie wyświetla panelu, te same narzędzia zwracają instrukcje i rozmowa działa jak wcześniej.

## Nowy przetarg

Wpisz „Nowy przetarg”. Claude dopyta o nazwę, opis, wymagania i kryteria. Daty są opcjonalne i mają format RRRR-MM-DD. Po podsumowaniu napisz „Potwierdzam zapis”. Serwer przydzieli identyfikator i utworzy katalog `tenders/<ID>`. W razie potrzeby wpisz „Użyj narzędzia start_new_tender i rozpocznij dialog”. Zapis ma dodatkowy warunek potwierdzenia w narzędziu. Flaga narzędzia opiera się na tym, że Claude poprawnie odczyta zgodę użytkownika.

Standardowy Claude Desktop nie dodaje przycisku „Nowy przetarg” po rejestracji MCP. Własny przycisk wymaga dodatkowego interfejsu. Ten wariant formularza działa w rozmowie.

Przetarg aktywny ma status `OPEN`, a dzisiejsza data lokalna mieści się w podanym przedziale, łącznie z jego granicami. Pusta data oznacza otwarty koniec przedziału. Katalog starszego przetargu powstaje przy jego pierwszym imporcie, jeśli go brakuje.

## Statusy i notatki

W rozmowie możesz poprosić o zamknięcie przetargu, oznaczenie oferty jako
przyjętej lub dopisanie notatki. Claude podaje rekord i treść zmiany do
potwierdzenia. Notatka jest dopisywana z datą i widoczna w szczegółach.

Statusy przetargu to `OPEN`, `IN_REVIEW`, `CLOSED` i `CANCELLED`.
Statusy oferty to `NEW`, `IN_REVIEW`, `SHORTLISTED`, `ACCEPTED`,
`REJECTED` i `WITHDRAWN`. Status przetargu i statusy jego ofert są ustawiane
osobno. Lista aktywnych przetargów pokazuje przetargi `OPEN` w swoim zakresie dat.

## Szczegóły oferty

Wpisz „Szczegóły oferty 1”, używając identyfikatora oferty z listy ofert danego przetargu. Narzędzie zwraca dane handlowe, dostawcę i listę powiązanych dokumentów.

## Porównywanie i symulacje

W Claude wpisz „Porównaj oferty dla PRZ-001”. Tabela oceny obowiązuje wszystkie
oferty danego przetargu. Każdy wiersz powinien zawierać kryterium, wagę i regułę.

| Kryterium | Waga | Reguła | Dane potrzebne do oceny |
|---|---:|---|---|
| Cena porównywalna | 50% | Najniższa cena / cena oferty × 100 | Ceny na wspólnej podstawie |
| Kompletność | 20% | 100 − 25 punktów za każdy brak, minimum 0 | Lista i liczba braków |
| Termin dostawy | 30% | Przykładowo 100 pkt do 14 dni, 50 pkt do 21 dni, dalej 0 pkt | Termin z oferty |

To przykład pełnego zestawu. Wagi robocze 35/15/10/10/10 sumują się do
80% i dają wynik roboczy. Ranking wymaga potwierdzonych wag sumujących
się do 100% oraz kompletnych ocen ofert uwzględnianych w rankingu. Brak danych
jest zwracany osobno od rzeczywistej oceny 0, razem ze wskazaniem pokrycia wagami.

W nowym przetargu szczegółową tabelę można zapisać pod kluczem `scoring` w
`criteria`. Każdy wiersz zawiera `key`, `weight` i `method`, a metoda
`manual` wymaga pola `rule` opisującego skalę. Metody automatyczne to
`lowest_price_ratio`, `completeness` i `cost_breakdown`. Cena wymaga pola
`comparison_basis` z opisem wspólnego zakresu, okresu, waluty i jednostki.
Dotychczasowe mapy nazw i wag są nadal czytane. Reguły dla nich można
przekazać w potwierdzonym scenariuszu, zachowując istniejące wagi.

Claude odczytuje dokumenty, podaje źródło oceny i przekazuje dane do
`compare_offers`. Dla reguł własnych podaje udokumentowaną ocenę cząstkową
0–100. Serwer wylicza wynik ważony, podaje rozbicie i ustala ranking.
Polecenie „Przelicz z wagą ceny 60% i terminu 40%” uruchamia scenariusz
bez zapisywania wag lub wyników w bazie.

## Import PDF

1. Włóż plik do `PDF_in` i wpisz np. „Zaimportuj oferta.pdf do PRZ-001 od dostawcy TechPol”.
2. Sprawdź podsumowanie przypisania i danych handlowych, następnie potwierdź. Jeśli dostawcy brakuje w bazie, Claude może po osobnym potwierdzeniu dodać go z rozmowy lub odczytanej oferty. Wymagana jest nazwa, pozostałe dane są opcjonalne. Jeśli jest kilka ofert dla tej samej pary przetarg–dostawca, wybierz wskazany identyfikator. Przy jednej ofercie dokument zostanie do niej dołączony, a przy braku ofert powstanie nowa.
3. Po zapisie PDF znika z `PDF_in` i trafia pod oryginalną nazwą do `tenders/<ID>`. Inny plik o tej samej nazwie zatrzymuje import. Identyczny PDF nie utworzy kolejnego wpisu, a próba przypisania go do innej oferty zwróci błąd.

Kwotę podaj w najmniejszych jednostkach, jeżeli są znane. Walutę można wpisać w formie z oferty. Import zapisuje ją tymczasowo w metadanych JSON, a lista ofert pokazuje ją w polu waluty. Skan bez warstwy tekstowej trzeba zweryfikować ręcznie.

## Baza i kopia

`database/schema.sql` zawiera aktualny schemat bazy. Polecenie
`python -B database/init_db.py` tworzy pustą bazę, a kolejne uruchomienia
sprawdzają jej stan. Ścieżki nowych dokumentów są względne wobec projektu.
Gdy przenosisz projekt razem z danymi, zamknij Claude i zabezpiecz razem
bazę, katalog `tenders` i katalog `PDF_in`.

Plik PDF jest zapisywany pod oryginalną nazwą przed zatwierdzeniem bazy. Po zatwierdzeniu źródło jest usuwane z PDF_in. Jeżeli usunięcie się nie uda, wynik importu wskazuje pliki do posprzątania. Ponowienie tego samego importu ponawia sprzątanie skrzynki. Po przerwaniu procesu może zostać plik tymczasowy `.part` lub kompletna kopia bez wpisu w bazie. Powtórzenie importu wykorzysta kompletną kopię o prawidłowej sumie. Przerwany zapis nowego przetargu może zostawić pusty katalog. Następna operacja pominie zajęty identyfikator. Pliki bazowe i dane lokalne są wykluczone z Git zgodnie z `.gitignore`. Polecenie `git init` utworzy repozytorium po rozpakowaniu projektu.
