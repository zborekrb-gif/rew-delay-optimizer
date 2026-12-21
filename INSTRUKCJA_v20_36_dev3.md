# REWDO 20.36-dev3 · Plan sesji

Wersja testowa etapu 2C. Bazą jest zatwierdzona 20.36-dev2. Zachowano schemat projektu oraz zasady oceny pomiarów. Instrukcja obsługi RAW i A/B znajduje się w INSTRUKCJA_v20_36_dev2.md. Zwykłą kontrolę MLP i 3POS opisuje INSTRUKCJA_v20_36_dev1.md.

## Windows

1. Rozpakuj ZIP do nowego folderu. Uruchom START_REWDO.bat. Wymagany jest Python z Tk, zalecana wersja 3.12. Przy pierwszym uruchomieniu skrypt może pobrać zależności do profilu użytkownika.
2. Do prób otwórz kopię projektu, następnie **Pomiary → Plan sesji**. Użyj archiwów lub otwartej sesji w wersji REW z API. Asystent nie uruchamia pomiarów ani nie zmienia ustawień sprzętu.
3. Dla planu z dev1 lub dev2 program proponuje utworzenie kopii. Zachowaj stare źródła i migawki. Przy nowej ścieżce projektu sprawdź, czy chcesz powiązać kopię planu z tym plikiem. Wskazania z REW bez zapisu wybierz ponownie. Przerwaną operację dokończ w wersji, w której ją rozpoczęto.

## Co zmienia dev3

- Przy długich ścieżkach Windows aplikacja korzysta z rozszerzonego zapisu ścieżki. Może być widoczny prefiks `\\?\`. Program zapisuje plik tymczasowy w tym samym katalogu, a poprzedni plik zastępuje dopiero po zapisie i synchronizacji danych. Nie zmienia ustawień systemu. Nadal obowiązują uprawnienia, ograniczenia pojedynczej nazwy oraz możliwości zewnętrznych aplikacji i okien wyboru pliku.
- Gdy biblioteka Tcl/Tk chwilowo nie daje się wczytać, aplikacja ponawia inicjalizację przed otwarciem projektu. Po trzech nieudanych próbach zgłasza błąd. W razie trwałego problemu sprawdź instalację Pythona z Tcl/Tk. Do diagnostyki służą opcje `--startup-diagnostic` oraz `--smoke-test` programu REWDO_GUI_SINGLE_BOOT.py.
- W zakładce porównania A/B można przewijać zawartość, gdy brakuje miejsca. Wykres zachowuje wysokość również przy skali 150%.
- Plany, preferencje i sesje monitora dev3 znajdują się w osobnym profilu `%LOCALAPPDATA%\REWDO\20_36_dev3`. Skrót „Folder planu” prowadzi do katalogu bieżącego planu. Kopia samego projektu nie zawiera migawek.

## Powrót do dev2

Zamknij dev3. Uruchom poprzednią paczkę z zachowaną kopią projektu i źródeł. Nie nadpisuj katalogu dev2 ani plików pomiarowych. Przy powrocie pamiętaj o ograniczeniach długości ścieżek we wcześniejszej wersji.
