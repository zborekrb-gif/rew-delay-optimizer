# REWDO 20.36-dev4 · GUI-A

## Uruchomienie na Windows

Rozpakuj cały ZIP w osobnym folderze. Zachowaj katalog wersji 20.36-dev3. Uruchom **START_REWDO.bat**. Paczka zawiera kod źródłowy, wymaga Pythona z Tcl/Tk, najlepiej w wersji 3.12. Pierwsze uruchomienie tworzy środowisko w `%LOCALAPPDATA%\REWDO\runtime_20_36_dev4` i może wymagać pobrania zależności.

Używaj kopii projektu i archiwów pomiarowych. Program zapisuje projekt automatycznie. Otwórz kopię przez **Projekt → Otwórz**. Sprawdź, czy ścieżki źródeł wskazują właściwe kopie. Pliki źródłowe pozostają w ich folderach. W tej próbie korzystaj wyłącznie z istniejących danych. Nie uruchamiaj pomiarów, nie zmieniaj sesji REW ani ustawień SHD Studio.

## Co sprawdzić

- **Pomiary** — wybierz „Wczytaj plik” albo otwórz „Plan sesji”. Do przejrzenia zapisanych plików MDAT nie trzeba uruchamiać REW. „Odczytaj z REW” dotyczy już otwartej sesji.
- **Dobór ustawień** — sprawdź, czy wskazówka odpowiada stanowi danych. Przy niezgodności odniesienia sprawdź wskazaną stronę i źródło. Nie potwierdzaj ustawień, których nie sprawdziłeś.
- **Porównanie i odsłuch** — można tu przejść od razu. Wybierz ustawienia A i B i etap pomiaru. Zmiana wyboru usuwa wynik poprzedniej pary z ekranu. Własną ocenę zapisuj wyłącznie po odsłuchu.
- **Szczegóły** wyjaśniają powód. **Diagnostyka** pokazuje liczby i dane techniczne. **Zapisz podsumowanie** tworzy plik Markdown dla bieżącego zadania. Użyj osobnej nazwy pliku. Pomoc otworzysz klawiszem F1, a projekt zapiszesz skrótem Ctrl+S.

GUI-A obejmuje wspólny wygląd, prowadzenie i prezentację wyniku. Niektóre formularze i narzędzia pomocnicze zachowują poprzedni układ. „Wstrzymano” lub „brak danych” oznacza, że nie ma podstaw do pozytywnej oceny. Nie przenoś wyników testów do urządzenia.

## Powrót do bazy

Zamknij dev4. Uruchom **START_REWDO.bat** w zachowanym folderze dev3 i otwórz zachowaną kopię projektu sprzed testu. Dane profilu dev4 są w osobnym katalogu `%LOCALAPPDATA%\REWDO\20_36_dev4`. Nie przenoś go do profilu dev3. Plan znaleziony w poprzednim profilu po zapisaniu w dev4 ma własną kopię.

Plik `SHA256SUMS.txt` zawiera sumy kontrolne plików paczki. `BUILD_IDENTITY.json` wskazuje bazę i sumy modułów. Wcześniejsze instrukcje i raporty dotyczą wersji podanych w ich nazwach.
