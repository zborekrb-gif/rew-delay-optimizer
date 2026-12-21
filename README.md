# REW Delay Optimizer (REWDO)

Aplikacja Python/Tkinter do pracy z pomiarami REW, integracji kolumn z subwooferami oraz porównań przed i po Dirac Live. Wersja testowa **20.36-dev5** wprowadza [nowy widok pomiarów, monitora i planu sesji](INSTRUKCJA_v20_36_dev5.md). Zachowuje obsługę [Planu sesji](INSTRUKCJA_v20_36_dev3.md) w zakładce Pomiary.

Projekt jest w trakcie porządkowania. Zachowuje wcześniejsze moduły DSP; aktualne GUI nie udostępnia jeszcze wszystkich historycznych możliwości. Wynik pomiaru, symulacja i wybór odsłuchowy mają odrębne znaczenie.

## Uruchomienie

Rozpakuj lub sklonuj całe repozytorium. Na Windows uruchom `START_REWDO.bat`; wymagany jest Python z Tcl/Tk. Skrypt tworzy środowisko w profilu użytkownika i instaluje zależności przy pierwszym uruchomieniu.

Ręcznie:

```sh
python -m pip install -r requirements-runtime.txt
python REWDO_GUI_SINGLE_BOOT.py
```

Na Linuksie Tcl/Tk musi być dostępny w użytej instalacji Pythona.

Wybierz **Pomiary → Odczytaj z REW → Włącz monitorowanie**. Szczegóły znajdziesz w [instrukcji monitora](INSTRUKCJA_v20_35_dev2.md).

## Przebieg pracy

1. Wczytaj pomiary z MDAT albo lokalnego API REW.
2. Opisz, co grało w każdym pomiarze, które ustawienie sprawdzano i gdzie stał mikrofon. Wskaż, czy pomiar wykonano bez zwrotnicy DSP, przed Dirac czy po Dirac.
3. Sprawdź dane i poziomy przed projektowaniem zwrotnicy.
4. Porównaj A/B. W `Porównanie i odsłuch → Po Dirac → Pełne porównanie…` dostępne są metryki po Dirac, kontrola sumy stereo i opcjonalna analiza czasu.
5. Przeczytaj `Co zrobić teraz`, wykonaj potrzebny pomiar i zapisz własny wybór odsłuchowy.

Pełna analiza czasu wymaga impulsów API i powtórzeń odniesienia. Brak danych nie jest pozytywną oceną. Jedna pozycja mikrofonu nie potwierdza odporności przestrzennej, a metryki nie mierzą naturalności wokalu ani jakości brzmienia.

[Historia importu i zakres danych](docs/MIGRATION.md) oraz [plan rozwoju](docs/ROADMAP.md) opisują szerszy kontekst projektu.

## Testy i budowa Windows

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q tests
```

Testy okien wymagają ekranu Tk. Próby archiwalne wymagają wskazania kopii 90 BW48 przez `REWDO_PRIVATE_LEGACY_MDAT` i pełnego S4MAX przez `REWDO_S4MAX_MDAT`. Bez nich odpowiednie testy zostaną pominięte. Pozostałe dane testowe są syntetyczne. Publiczny model kalibracji jest pusty i wyłączony; test dwóch stanów jednej topologii korzysta z jawnego syntetycznego przykładu.

Budowa na Windows: `BUILD_GUI_ONEDIR_EXE.bat`. Tworzy nowy katalog wynikowy. Import repozytorium nie oznacza odbioru EXE Windows, pomiaru sprzętowego ani odsłuchu. Na tej gałęzi wykonanie GitHub Actions ograniczono do jednorazowej budowy dev5. Rozpakuj cały ZIP z programem i otwórz REWDO_GUI.exe.

## Dane i status

Pomiary, projekty odsłuchowe, rzeczywiste profile referencji i wyuczone kalibracje pozostają lokalne. Repozytorium zawiera kod i syntetyczne przykłady. Historyczne reguły lub nazwy w starszych silnikach wymagają audytu; nie są uniwersalnymi rekomendacjami nastaw sprzętu.

**Licencja: do ustalenia przez właściciela projektu.** Plik LICENSE nie został jeszcze dodany.
