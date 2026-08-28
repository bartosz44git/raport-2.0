# Polymarket Temperature — PAPER TRADING research system

Cel: zmierzyć na żywych danych, czy trzy mechanizmy dają dodatni EV na
intraday rynkach dziennej temperatury Polymarket (NYC/KLGA, Chicago/KORD,
LA/KLAX, Miami/KMIA):

- **S1 LOCK-IN** — wynik częściowo obserwowalny przed rozstrzygnięciem,
- **S2 MODEL-RUN** — reakcja na nowe runy modeli szybsza niż rynek,
- **S3 TAIL** — sprzedawanie przecenionych ogonów rozkładu.

Wynik "NO EDGE" jest tak samo wartościowy jak "EDGE FOUND".

## Twarde zasady

- **PAPER ONLY.** W kodzie nie ma i nigdy nie będzie modułu realnej egzekucji,
  kluczy prywatnych ani żadnej ścieżki prowadzącej do realnej transakcji.
  Wszystkie wywołania API to publiczne GET-y.
- Zero stubów: kod działa na realnych danych z API albo rzuca wyjątek.
- Wszystkie czasy w UTC; czas lokalny stacji wyłącznie w logice rozstrzygania.
- Snapshoty w SQLite są append-only (immutable).

## Instalacja

```bash
python3.11 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env   # opcjonalnie; defaulty działają
```

## Wymagany dostęp sieciowy (egress)

System wymaga wyjścia HTTPS do:

| Host | Cel |
|---|---|
| `gamma-api.polymarket.com` | discovery rynków (Faza 1) |
| `clob.polymarket.com` | order booki (Faza 1/4) |
| `api.weather.gov` | obserwacje NWS (Faza 2) |
| `aviationweather.gov` | METAR (Faza 2) |
| `api.open-meteo.com`, `ensemble-api.open-meteo.com` | prognozy ensemble (Faza 2) |

W środowisku Claude Code (web) hosty te muszą być dopuszczone w network policy
środowiska — inaczej komendy poniżej zakończą się jawnym błędem sieci
(celowo: brak jakichkolwiek danych zastępczych).

## Faza 1 — discovery + parser reguł

```bash
python -m app.scan --discover   # żywe rynki temperatury z bid/ask → SQLite + tabela
pytest                          # testy parsera reguł
```

Parser (`src/market/rules.py`) wyciąga: stację (ICAO), próg/granice bucketa,
jednostkę, zaokrąglanie, źródło rozstrzygnięcia, datę i okno dnia pomiarowego
w czasie lokalnym stacji. Cokolwiek niejednoznacznego (np. "Chicago" bez
wskazania KMDW/KORD, brak źródła) → `UNPARSEABLE` i wykluczenie z tradingu.

**Odkrycia z żywych danych (2026-08-28), które zmieniły pierwotne założenia:**

- **NYC rozstrzyga się przez LaGuardia (KLGA), nie Central Park (KNYC).**
  Wszystkie 44 żywe rynki NYC jawnie mówią "recorded by NOAA at the
  LaGuardia Airport Station". Rejestr stacji (`src/utils/stations.py`) i
  parser zostały zaktualizowane na KLGA; KNYC zostaje w rejestrze jako
  nieużywana referencja. Decyzja zaakceptowana przez użytkownika.
- **Źródło rozstrzygnięcia to NWS regional hourly timeseries
  (`weather.gov/wrh/timeseries?site=...`), nie NWS CLI report ani METAR** jak
  pierwotnie założono. Dodano trzeci typ `NWS_TIMESERIES` do
  `MarketRules.resolution_source`. Wszystkich 176 aktywnych rynków (28.08.2026)
  używa tego źródła; wtórnym źródłem jest Weather Underground (brak
  publicznego darmowego API — Faza 2 użyje `api.weather.gov` jako
  najbliższego publicznego odpowiednika tego samego feedu NOAA i udokumentuje
  to jako znaną lukę względem wtórnego źródła).
- Wykryty i naprawiony bug: zdanie instruktażowe UI ("toggle between
  Fahrenheit and Celsius") fałszywie oznaczało jednostkę jako niejednoznaczną
  mimo jawnego zdania rozstrzygającego ("measures temperatures to whole
  degrees Fahrenheit"). Parser teraz priorytetyzuje to drugie.

### Fixtures parsera

`tests/fixtures/descriptions.json` — pole `provenance` mówi, czy fixtures są
LIVE czy PROVISIONAL. Aktualny stan: **LIVE**, 176 rzeczywistych rynków z
Gamma (28.08.2026), z czego 8 zróżnicowanych przypadków (różne stacje,
metryki high/low, typy bucketów) ma wypełnione pole `expected` i jest
asercjonowanych w `tests/test_rules_parser.py`; pozostałe to surowe snapshoty
do wglądu/przyszłej rozbudowy. Odświeżenie z żywego API:

```bash
python -m app.fixtures --refresh
```

## Faza 2 — obserwacje + prognozy

```bash
python -m app.status   # dla KLGA/KORD/KLAX/KMIA: live obserwacje NWS+METAR,
                        # bieżące max/min dnia, ensemble (membery+kwantyle)
pytest                  # testy parsera + logiki pogodowej
```

- **Obserwacje** (`src/weather/nws.py`, `metar.py`, `current_extreme.py`):
  NWS `api.weather.gov/stations/{id}/observations` + METAR
  `aviationweather.gov`. Temperatura przechowywana w °C z pełną precyzją
  (METAR T-group daje precyzję 0.1°C, np. `T02220206` → 22.2°C — API
  aviationweather.gov dekoduje to za nas, więc nie parsujemy `rawOb` ręcznie).
  Każda obserwacja zapisywana jako immutable wiersz z `obs_timestamp_utc` i
  `fetched_at_utc`. `compute_running_extreme` liczy bieżące max/min dnia w
  oknie czasowym stacji-lokalnym z reguł rynku.
- **Prognozy** (`src/weather/ensemble.py`, `ensemble_extreme.py`): Open-Meteo
  ensemble (ECMWF 51, GFS/GEFS 31, ICON 41, GEM 21 memberów — potwierdzone
  live) dla współrzędnych stacji. Zapisywane wszystkie membery per godzina.
  `compute_member_daily_extremes` + `quantiles_c` liczą rozkład
  (p10/p25/p50/p75/p90) prognozowanego ekstremum dnia per model.
- **Detekcja runów** (`src/weather/model_runs.py`): Open-Meteo **nie
  udostępnia** timestampu inicjalizacji runu w żadnym polu odpowiedzi ani w
  nagłówkach HTTP (zweryfikowane bezpośrednio na obu endpointach — dokumentacja
  open-meteo.com jest poza allowlistą sieci tego środowiska). Runy wykrywane
  są przez fingerprint (SHA-256 zbioru `member|valid_time|temperatura`) per
  model; zmiana fingerprinta między pollami = nowy run, zapisywany jako
  immutable `model_run_events` ze znacznikiem czasu **detekcji** (nie
  prawdziwego czasu inicjalizacji runu — ten nie istnieje w publicznym API).

## Struktura

```
src/
  app/         # CLI: scan (Faza 1), fixtures, status (Faza 2); później: report
  market/      # Gamma/CLOB klienci, discovery, parser reguł
  weather/     # NWS/METAR obserwacje, bieżące ekstremum, Open-Meteo ensemble, detekcja runów
  signals/     # Faza 3: S1/S2/S3
  model/       # Faza 3: P(max reszty dnia ≥ X | ...)
  strategy/    # Faza 4
  risk/        # Faza 4: limity, kill-switch
  paper/       # Faza 4: symulowana giełda (maker, price-through fill)
  database/    # SQLite, snapshoty append-only
  monitoring/  # Faza 5
  utils/       # konfiguracja, rejestr stacji
tests/
```
