# Baza danych

## Co jest w bazie

Przykładowe dane udają sieć sklepów RTV/AGD z trzema centrami dystrybucyjnymi:

| Magazyn | Miasto | Lokacje | Uwagi |
|---|---|---|---|
| KRK1 | Kraków | 876 | największy, większość scenariuszy demonstracyjnych |
| WRO1 | Wrocław | 634 | ma zapas telewizorów, których brakuje w KRK1 |
| PRG1 | Praga | 410 | klienci czescy |

Łącznie: ~1,9 tys. lokacji, 155 towarów (SKU), ~1,5 tys. stanów, 324 zamówienia,
813 linii zamówień, 167 wysyłek i 32 zapowiedzi dostaw. Dane generuje
`src/logistics_assistant/db/seed.py` — **deterministycznie** (stałe ziarno losowania),
więc każdy dostaje te same liczby, a golden dataset może o nie pytać.

## Model danych

```mermaid
erDiagram
    warehouses ||--o{ zones : "ma"
    zones ||--o{ locations : "ma"
    locations ||--o{ stock : "przechowuje"
    products ||--o{ stock : "leży w"
    warehouses ||--o{ orders : "realizuje"
    customers ||--o{ orders : "składa"
    orders ||--o{ order_lines : "zawiera"
    products ||--o{ order_lines : "dotyczy"
    orders ||--o| shipments : "wysłane jako"
    warehouses ||--o{ inbound_deliveries : "przyjmuje (ASN)"
```

* **Lokacja** ma kod `STREFA-ALEJKA-REGAŁ-POZIOM`, np. `B-03-12-2`, i może być
  **zablokowana** (`is_blocked`) z powodem: `INWENTARYZACJA`, `USZKODZONY_REGAŁ`, `KONSERWACJA`.
* **Strefy**: A — AGD wielkogabarytowe, B — RTV i małe AGD (palety), C — drobnica
  (półki), D — szybka rotacja (regały przepływowe), R — zwroty.
* **Zamówienie** ma status (`nowe → w_kompletacji → skompletowane → wysłane`, plus
  `wstrzymane` z powodem i `anulowane`) oraz priorytet.

## Trzy schematy i zasada najmniejszych uprawnień

```
wms.*        tabele operacyjne (pełne dane, także osobowe)   ← tylko administrator
assistant.*  WIDOKI dla AI (bez danych kontaktowych)         ← rola wms_readonly: SELECT
rag.*        dokumenty i fragmenty z embeddingami            ← admin zapisuje, wms_readonly czyta
```

Asystent łączy się kontem **`wms_readonly`**, które (patrz `db/admin.py`):

* widzi tylko widoki `assistant.*` i tabele `rag.*` — **nie** widzi tabel `wms.*`,
* ma ustawione `default_transaction_read_only = on` — każda próba zapisu kończy się błędem,
* ma `statement_timeout = 5s` — ciężkie zapytanie nie "zawiesi" bazy.

Sprawdzone testami (`tests/integration/test_database.py`):

```
SELECT * FROM wms.customers            → permission denied for schema wms
DELETE FROM rag.chunks                 → cannot execute DELETE in a read-only transaction
CREATE TABLE assistant.hack (id int)   → cannot execute CREATE TABLE in a read-only transaction
SELECT pg_sleep(7)                     → canceling statement due to statement timeout
```

## Widoki

| Widok | Co zwraca | Używa go narzędzie |
|---|---|---|
| `v_warehouses` | lista magazynów | `list_warehouses` |
| `v_products` | kartoteka SKU | `search_products`, zasób MCP `wms://products/{sku}` |
| `v_stock` | towar w lokacji (z informacją o blokadzie) | `get_stock_level` |
| `v_location_occupancy` | zajętość per magazyn/strefa: wszystkie, zajęte, zablokowane, wolne | `get_location_occupancy` |
| `v_orders` | nagłówki zamówień z sumami linii (bez danych kontaktowych!) | `get_order_status`, `find_orders` |
| `v_order_lines` | linie z analizą braków: ile brakuje, ile dostępne, ile w zablokowanych lokacjach i w których | `get_order_status` |
| `v_shipments` | wysyłki (z danymi kierowcy — maskowane w kodzie) | `get_order_status` |
| `v_inbound` | zapowiedzi dostaw (ASN) | `get_inbound_deliveries` |

`v_order_lines` używa `LEFT JOIN LATERAL`, czyli
podzapytania liczonego **dla każdej linii osobno**: sumuje stan towaru tej linii
w magazynie tego zamówienia, z podziałem na lokacje dostępne i zablokowane.
Dzięki temu agent dostaje gotową odpowiedź na pytanie "dlaczego nie skompletowano"
zamiast surowych danych do samodzielnego łączenia (mniej tokenów, mniej pomyłek).

## Scenariusze demonstracyjne

Wstawione ręcznie w `seed.py` (reszta danych jest losowa, ale stała):

| Pytanie | Oczekiwana odpowiedź |
|---|---|
| Dlaczego zamówienie 4471 nie zostało skompletowane? | brakuje 8 szt. TV RTV-TV-0042; cały zapas w KRK1 leży w lokacji B-03-12-2 zablokowanej na inwentaryzację |
| Ile wolnych lokacji paletowych ma strefa B w KRK1? | 37 (3 zablokowane) |
| Ile mamy pralek Nordis WX-800? | KRK1: 58 szt. (3 lokacje), WRO1: 16 szt. |
| Którym przewoźnikiem wyjechało zamówienie 4472? | TransPol Logistics, rampa D3 (kierowca zamaskowany: "T. W.") |
| Jakie dostawy są jutro w WRO1? | ASN-10231 od Nordis, 22 palety, 8:00, rampa R2 |
| Która dostawa do KRK1 jest opóźniona? | ASN-10232 (Vistula Electronics), ok. 3 h, utrudnienia na A4 |
| Ile zamówień jest wstrzymanych w KRK1? | 14: 10 blokada kredytowa, 3 weryfikacja adresu, 1 brak towaru |

## Dlaczego nie ORM

Używamy SQLAlchemy tylko jako silnika połączeń (`create_engine`, pula połączeń)
i `text()` z parametrami. Przy zapytaniach analitycznych (agregaty, `FILTER`,
`LATERAL`, pgvector) czysty SQL jest czytelniejszy niż ORM, a parametry
(`:order_number`) i tak chronią przed SQL injection. W systemie z dużą liczbą
operacji zapisu (CRUD) ORM i migracje (Alembic) miałyby więcej sensu.
