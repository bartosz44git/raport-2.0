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

## Faza 3 — sygnały S1/S2/S3

```bash
python -m app.signals   # live: skanuje wszystkie tradeable rynki (4 stacje),
                         # generuje S1/S2(info)/S3 albo jawnie raportuje brak z powodem
pytest                   # + testy jednostkowe na scenariuszach syntetycznych
```

- **Model bazowy** (`src/model/bucket_probability.py`): P(finalne ekstremum
  dnia trafi w bucket rynku), współdzielony przez S1 i S3.
  - **LOCKED**: jeśli metryka jest monotoniczna do końca dnia (bieżące max
    tylko rośnie, min tylko maleje) i obserwacja już rozstrzyga bucket
    `threshold_above`(high)/`threshold_below`(low), P=1.0/0.0 bez potrzeby
    prognozy — deterministyczny fakt fizyczny. Bucket `range`/`exact`
    aktualnie zawierający obserwację NIE jest LOCKED (temperatura może jeszcze
    wyjść poza zakres), więc spada do blendu ensemble.
  - **Nie-LOCKED**: per member finalna wartość = max/min(obserwowane dotąd,
    prognoza tego membera na resztę dnia) — fizycznie spójne połączenie
    obserwacji z prognozą. P per model = odsetek membersów w bucket; P_model
    = równa waga średnia po modelach z danymi. Dobowy profil (opadanie
    prawdopodobieństwa nowego maksimum po ~15–17 lokalnie) wynika z fizyki
    symulacji godzinowej modeli NWP, nie z ręcznie skalibrowanej krzywej
    klimatologicznej (brak danych historycznych per stacja do jej kalibracji).
- **S1 LOCK-IN** (`src/signals/s1_lockin.py`): sygnał gdy `|P_model − cena|`
  po koszcie (proxy: pół spreadu — realna, żywa liczba; pełny cennik opłat
  Polymarket to Faza 4) przekracza próg (`signal_min_net_edge`, domyślnie 3¢).
- **S3 TAIL** (`src/signals/s3_tail.py`): P_model(bucket) < 2% a przeciwny
  ask ≥ 4¢ (symetrycznie) → kupno przecenionej strony, tylko przy płynności
  ≥ `s3_min_liquidity_usd` (domyślnie $500, z danych Gamma).
- **S2 MODEL-RUN** (`src/signals/s2_modelrun.py`): w pełni przetestowana na
  syntetycznych scenariuszach (delta istotna + cena niezmieniona → sygnał;
  delta mała → brak; cena już się poruszyła → brak). Prawdziwy sygnał
  transakcyjny wymaga historii cen SPRZED wykrycia runu, którą utrzymuje
  dopiero ciągła pętla Fazy 5 — na żywych danych z pojedynczego skanu silnik
  (`src/signals/engine.py`) pokazuje deltę P_model względem poprzedniego
  zapisanego fetchu w SQLite jako **informację**, jawnie opisując dlaczego
  nie emituje sygnału transakcyjnego.
- Naprawiono przy okazji: reguła zaokrąglania w parserze nie wychwytywała
  realnej frazy "measures temperatures to whole degrees Fahrenheit" (łapała
  tylko "rounded to the nearest") — teraz `rounding=nearest_integer` jest
  poprawnie wykrywane, co ma bezpośredni wpływ na determinację LOCKED.

**Wynik live scanu (176 rynków, 28.08.2026):** 48 sygnałów S1, 3 sygnały S3,
0 błędów. Realne niezgodności między modelami widoczne wprost w
`per_model_p` (np. GEFS 0.806 vs ECMWF/ICON/GEM 0.0 dla tego samego bucketa)
— system nie ukrywa niepewności modelowej.

## Faza 4 — egzekucja MAKER + risk

```bash
pytest   # price-through fill, brak filla przy dotknięciu, partial fill,
         # wygaśnięcie, fees (zweryfikowane vs oficjalne przykłady docs), PnL, limity riskowe
```

- **Fees** (`src/paper/fees.py`): cennik czytany NA ŻYWO per rynek z CLOB
  `/markets/{condition_id}` (`maker_base_fee`/`taker_base_fee`, bps) —
  potwierdzone live 28.08.2026: **1000 bps na wszystkich próbkowanych
  rynkach temperaturowych** (KLGA/KORD/KLAX/KMIA). Formuła opłaty to
  dosłownie formuła z oficjalnej dokumentacji kontraktu
  (`Polymarket/ctf-exchange`, `docs/Overview.md`, sekcja "Fees"):
  `usdcFee = (base_fee_bps/10000) * min(price, 1-price) * size`. Testy
  jednostkowe odtwarzają dokładnie przykłady liczbowe z tej dokumentacji.
- **Model fill** (`src/paper/fill_model.py`) — KONSERWATYWNY:
  - LIMIT (maker, domyślnie): fill wyłącznie przy **price-through** —
    wymaga PORÓWNANIA dwóch snapshotów booka (`before`→`after`); sam fakt,
    że book aktualnie stoi "za" naszą ceną, nigdy nie wystarcza (inaczej
    kolejne pollowanie tego samego, niezmienionego stanu re-fillowałoby
    zlecenie w nieskończoność — realny bug znaleziony i naprawiony podczas
    pisania testów). Rozmiar filla ograniczony widoczną głębokością starego
    najlepszego poziomu w `book_before` (standardowe założenie: cena nie
    przeskakuje poziomu bez skonsumowania jego pełnego rozmiaru).
  - MARKET (tylko S1 przy LOCKED — "liczy się pewność, nie cena"):
    przechodzi przez poziomy booka od najlepszej ceny w głąb, aż do
    wypełnienia zlecenia lub wyczerpania booka.
  - Niewypełnione zlecenia wygasają wraz z końcem rynku
    (`market_end_utc`).
- **Risk** (`src/risk/risk_manager.py`): bankroll $100; S2/S3 i S1-nie-LOCKED
  → ułamkowy Kelly 0.25 (bo to są estymaty prawdopodobieństwa, obarczone
  błędem modelu), capped 5%/$5; **S1-LOCKED → płaski cap 10%/$10, NIE
  Kelly** — uzasadnienie w kodzie: LOCKED to fakt deterministyczny
  (ustalony przez monotoniczność obserwacji), nie estymata, więc nie ma
  błędu modelu do którego trzeba by skalować Kelly w dół; jedyne ryzyko to
  egzekucja/płynność, co uzasadnia wyższy limit. Max exposure 30%, max
  daily loss 10% (reset przy zmianie dnia), kill-switch drawdown 25%
  (halt **trwały**, nie resetuje się z dniem — przetestowane osobno).
  Zakaz martingale: `size_position()` jest czystą funkcją
  (mechanizm, locked, p_model, cena) — nigdy nie czyta historii
  transakcji; strata może tylko pośrednio zmniejszyć następny rozmiar
  (przez zużycie limitu exposure/daily-loss), nigdy go zwiększyć.
- **Live demo**: pobrano żywy order book realnego rynku (Chicago
  90-91°F), żywy cennik opłat (1000 bps), zsymulowano LIMIT (maker) na
  `best_bid` — po 6s bez ruchu rynku zlecenie poprawnie pozostało `OPEN`
  (zero false-fill), oraz MARKET order przeszedł przez realne poziomy
  booka (fill=10, avg_price=0.004064, fee=0.0041 — zgodne 1:1 z
  niezależnym przeliczeniem `compute_fee_usdc`).

## Faza 5 — pętla event-driven + walidacja forward + raport

```bash
python -m app.loop --cycles 3 --max-markets 20 --sleep-s 30   # live event loop
python -m app.report                                          # raport per mechanizm
pytest                                                          # + testy harmonogramu i walidacji
```

- **Pętla** (`src/monitoring/loop.py`, `schedule.py`) — NIE stały interwał,
  trzy niezależnie taktowane podsystemy w jednym cyklu:
  - obserwacje: 60s gdy stacja jest w oknie 10:00–20:00 czasu lokalnego,
    inaczej 600s (`monitoring/schedule.py::observation_interval_s`);
  - runy modeli: sprawdzane co 60s; wykrycie nowego runu **natychmiast**
    w tym samym cyklu generuje realny sygnał S2 (fetch booka → cena
    "przed" = cena w chwili detekcji, cena "po" porównywana w kolejnych
    cyklach) — end-to-end reakcja rzędu sekund, dobrze pod limitem 2 min;
  - order book: odświeżany dla każdego rynku przed jego decyzją S1/S3 w
    danym cyklu + co 300s dla otwartych pozycji.
  Każda ewaluacja (rynek × mechanizm) zapisuje immutable wiersz w
  `decision_snapshots` PRZED możliwością rozstrzygnięcia rynku — zero
  look-ahead z konstrukcji, nie z późniejszej weryfikacji.
- **Realny bug znaleziony i naprawiony podczas pierwszego live runu**:
  silnik nie sprawdzał, czy dla danego (rynek, mechanizm) już istnieje
  otwarte/wypełnione zlecenie, więc przy każdym cyklu ponownie wchodził w
  tę samą pozycję dopóki sygnał trwał (5 sygnałów × kolejne cykle = 25
  duplikatów w pierwszym teście). Naprawione (`database.db::has_existing_order`,
  wywoływane przed `decide_order`); status `EXPIRED`/`CANCELLED` poprawnie
  NIE blokuje ponownego wejścia. 6 nowych testów regresyjnych.
- **Drugi realny bug**: `strategy/decision.py` przekazywało do Kelly'ego
  `signal.p_model` (zawsze P(YES)) sparowane z ceną strony NO przy
  `BUY_NO` — dawało niemal zawsze ujemny "edge" i zerowy rozmiar mimo
  realnego dodatniego `edge_net` w sygnale. Naprawione: dla `BUY_NO` do
  Kelly'ego idzie `1 - p_model`.
- **Walidacja forward** (`src/monitoring/validation.py`): dopasowuje
  `decision_snapshots` do realnych rozstrzygnięć pobranych live z Gamma
  (`outcomePrices` rozstrzygniętego rynku = `["1","0"]`/`["0","1"]` —
  potwierdzone na 174 prawdziwych rozstrzygniętych rynkach temperaturowych,
  m.in. z 27.08.2026). Liczy Brier score, kalibrację (biny), realized edge
  z bootstrapowym 95% CI (2000 resampli), PnL i drawdown z tabeli
  `settlements`. Cała matematyka zweryfikowana testami na syntetycznych
  danych o znanych właściwościach (Brier=0 dla idealnych predykcji,
  Brier=0.25 dla P=0.5, CI wykluczające 0 dla silnej realnej przewagi, CI
  obejmujące 0 dla fair-coin).
- **Raport** (`python -m app.report`) — per mechanizm S1/S2/S3 osobno;
  `n<30` dopasowanych rozstrzygniętych snapshotów → **"INSUFFICIENT DATA"**
  zamiast fabrykowanej liczby. Histogram opóźnień reakcji ceny na runy dla
  S2. Sekcja sanity-check (realizm fill modelu, płynność, zgodność reguł
  rozstrzygania, leakage) z werdyktem każdego punktu z osobna.
- **Live run (3 cykle, 28.08.2026)**: rzeczywiste odstępy czasowe między
  cyklami (~65s), 10 rynków/cykl, 60 immutable decision snapshots, 6
  unikalnych zleceń paper (bez duplikatów po naprawie), 0 rozstrzygniętych
  pozycji jeszcze (rynki na dziś/jutro — fizycznie nie mogą się rozstrzygnąć
  w oknie testu). `python -m app.report` na żywo: pobrał 1672 prawdziwe
  rozstrzygnięte wyniki z Gamma, poprawnie dopasował 0 do naszych snapshotów
  (uczciwe — jeszcze nic się nie rozstrzygnęło) i zwrócił **INSUFFICIENT
  DATA** dla wszystkich trzech mechanizmów, zgodnie z regułą n<30. Jeden
  przejściowy `ConnectTimeout` do Open-Meteo przez proxy podczas pierwszej
  próby — kod poprawnie się wysypał zamiast użyć nieaktualnych danych;
  powtórzenie przeszło czysto.
- **Znana luka** (zgłoszona w sanity-checks raportu): wtórne źródło
  rozstrzygnięcia realnych rynków (Weather Underground) nie jest odpytywane
  — używamy `api.weather.gov` jako najbliższego publicznego odpowiednika
  głównego źródła NOAA.

## Struktura

```
src/
  app/         # CLI: scan, fixtures, status, signals, loop, report
  market/      # Gamma/CLOB klienci, discovery, parser reguł, zaokrąglanie, rozstrzygnięcia
  weather/     # NWS/METAR obserwacje, bieżące ekstremum, Open-Meteo ensemble, detekcja runów
  model/       # P(finalne ekstremum dnia w buckecie | obserwacje, ensemble)
  signals/     # S1/S2/S3, wspólne typy sygnału, silnik orkiestrujący live scan
  strategy/    # decision.py: Signal -> order type (LIMIT/MARKET) + rozmiar (risk-sized)
  risk/        # risk_manager.py: Kelly/flat sizing, exposure/daily-loss/kill-switch
  paper/       # fees.py, fill_model.py, exchange.py -- symulowana giełda, PAPER ONLY
  database/    # SQLite, snapshoty append-only
  monitoring/  # schedule.py, loop.py (event-driven), validation.py (forward validation)
  utils/       # konfiguracja, rejestr stacji
tests/
```
