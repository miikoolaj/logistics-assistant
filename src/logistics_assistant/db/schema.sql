-- Schemat bazy danych asystenta WMS (PostgreSQL 17 + pgvector).
--
-- Schematy:
--   wms        — dane operacyjne magazynu (tabele). Dostęp ma tylko administrator.
--   assistant  — WIDOKI udostępniane asystentowi AI. Ukrywają dane osobowe
--                klientów i upraszczają zapytania (gotowe złączenia i agregaty).
--   rag        — dokumenty i ich fragmenty z embeddingami (baza wiedzy RAG).
--
-- Ten plik wykonuje komenda `logistics db setup` (patrz db/admin.py).
-- {{EMBEDDING_DIMENSIONS}} jest podmieniane w Pythonie na wymiar embeddingów.

CREATE EXTENSION IF NOT EXISTS vector;   -- typ "vector" i indeksy wektorowe

CREATE SCHEMA IF NOT EXISTS wms;
CREATE SCHEMA IF NOT EXISTS assistant;
CREATE SCHEMA IF NOT EXISTS rag;

-- Struktura magazynu: magazyn → strefa → lokacja
CREATE TABLE wms.warehouses (
    warehouse_id  serial PRIMARY KEY,
    code          text UNIQUE NOT NULL,          -- krótki kod, np. KRK1
    name          text NOT NULL,
    city          text NOT NULL,
    country       char(2) NOT NULL,              -- kod kraju ISO, np. PL, CZ
    area_m2       integer NOT NULL CHECK (area_m2 > 0)
);

CREATE TABLE wms.zones (
    zone_id       serial PRIMARY KEY,
    warehouse_id  integer NOT NULL REFERENCES wms.warehouses,
    code          text NOT NULL,                 -- A, B, C, D, R
    name          text NOT NULL,
    zone_type     text NOT NULL CHECK (zone_type IN ('paletowa', 'półkowa', 'przepływowa', 'zwroty')),
    UNIQUE (warehouse_id, code)
);

-- Lokacja = adres miejsca składowania: strefa-aleja-regał-poziom, np. B-03-12-2.
CREATE TABLE wms.locations (
    location_id   serial PRIMARY KEY,
    zone_id       integer NOT NULL REFERENCES wms.zones,
    code          text NOT NULL,
    location_type text NOT NULL CHECK (location_type IN ('paletowa', 'półkowa', 'przepływowa')),
    max_weight_kg integer NOT NULL CHECK (max_weight_kg > 0),
    is_blocked    boolean NOT NULL DEFAULT false, -- zablokowana = nie wolno z niej pobierać
    block_reason  text,                           -- np. INWENTARYZACJA, USZKODZONY_REGAŁ
    UNIQUE (zone_id, code)
);
CREATE INDEX ix_locations_zone ON wms.locations (zone_id);

-- Kartoteka towarów (SKU) i stany magazynowe
CREATE TABLE wms.products (
    product_id    serial PRIMARY KEY,
    sku           text UNIQUE NOT NULL,          -- indeks towarowy, np. AGD-PRL-0007
    name          text NOT NULL,
    category      text NOT NULL,
    brand         text NOT NULL,
    unit          text NOT NULL DEFAULT 'szt',
    weight_kg     numeric(8, 2) NOT NULL CHECK (weight_kg > 0),
    abc_class     char(1) NOT NULL CHECK (abc_class IN ('A', 'B', 'C'))  -- A = najszybciej rotujące
);

-- Ile sztuk danego towaru leży w danej lokacji.
CREATE TABLE wms.stock (
    location_id   integer NOT NULL REFERENCES wms.locations,
    product_id    integer NOT NULL REFERENCES wms.products,
    quantity      integer NOT NULL CHECK (quantity >= 0),
    lot           text,                           -- numer partii
    received_at   date,
    PRIMARY KEY (location_id, product_id)
);
CREATE INDEX ix_stock_product ON wms.stock (product_id);

-- Klienci, zamówienia (wydania) i wysyłki
CREATE TABLE wms.customers (
    customer_id    serial PRIMARY KEY,
    name           text NOT NULL,                -- nazwa firmy/sklepu (to nie są dane osobowe)
    city           text NOT NULL,
    contact_person text,                         -- DANE OSOBOWE — nie trafiają do widoków
    contact_phone  text,                         -- DANE OSOBOWE
    contact_email  text                          -- DANE OSOBOWE
);

CREATE TABLE wms.orders (
    order_id      serial PRIMARY KEY,
    order_number  integer UNIQUE NOT NULL,       -- numer, którym posługują się ludzie
    warehouse_id  integer NOT NULL REFERENCES wms.warehouses,
    customer_id   integer NOT NULL REFERENCES wms.customers,
    status        text NOT NULL CHECK (status IN
                    ('nowe', 'w_kompletacji', 'skompletowane', 'wysłane', 'wstrzymane', 'anulowane')),
    priority      text NOT NULL CHECK (priority IN ('normalny', 'wysoki', 'pilny')),
    created_at    timestamptz NOT NULL,
    due_date      date NOT NULL,                 -- termin wysyłki
    hold_reason   text,                          -- powód wstrzymania (gdy status = wstrzymane)
    notes         text
);
CREATE INDEX ix_orders_status ON wms.orders (warehouse_id, status);

CREATE TABLE wms.order_lines (
    order_id      integer NOT NULL REFERENCES wms.orders,
    line_no       integer NOT NULL,
    product_id    integer NOT NULL REFERENCES wms.products,
    qty_ordered   integer NOT NULL CHECK (qty_ordered > 0),
    qty_picked    integer NOT NULL DEFAULT 0 CHECK (qty_picked >= 0),
    PRIMARY KEY (order_id, line_no)
);

CREATE TABLE wms.shipments (
    shipment_id     serial PRIMARY KEY,
    order_id        integer UNIQUE NOT NULL REFERENCES wms.orders,
    carrier         text NOT NULL,
    tracking_number text NOT NULL,
    driver_name     text,                        -- DANE OSOBOWE — maskowane przed wysłaniem do LLM
    driver_phone    text,                        -- DANE OSOBOWE
    vehicle_plate   text,
    dock_door       text,                        -- rampa załadunkowa
    shipped_at      timestamptz
);

-- Zapowiedzi dostaw od dostawców (ASN = Advance Shipping Notice).
CREATE TABLE wms.inbound_deliveries (
    asn_id        serial PRIMARY KEY,
    asn_number    text UNIQUE NOT NULL,
    warehouse_id  integer NOT NULL REFERENCES wms.warehouses,
    supplier      text NOT NULL,
    expected_at   timestamptz NOT NULL,
    status        text NOT NULL CHECK (status IN
                    ('zapowiedziana', 'w_rozładunku', 'przyjęta', 'opóźniona', 'anulowana')),
    pallets       integer NOT NULL CHECK (pallets > 0),
    dock_door     text,
    notes         text
);

-- WIDOKI DLA ASYSTENTA (schemat assistant)
-- Agent nigdy nie pisze własnego SQL — narzędzia wykonują gotowe zapytania
-- na tych widokach. Widoki:
--   * nie zawierają danych kontaktowych klientów (minimalizacja danych, RODO),
--   * liczą gotowe agregaty (np. ile brakuje do skompletowania).

-- Stan magazynowy: jedna linia = towar w lokacji.
CREATE OR REPLACE VIEW assistant.v_stock AS
SELECT w.code            AS warehouse_code,
       z.code            AS zone_code,
       l.code            AS location_code,
       l.location_type,
       l.is_blocked      AS location_blocked,
       l.block_reason,
       p.sku,
       p.name            AS product_name,
       p.category,
       p.brand,
       s.quantity,
       s.lot,
       s.received_at
FROM wms.stock s
JOIN wms.locations l  ON l.location_id = s.location_id
JOIN wms.zones z      ON z.zone_id = l.zone_id
JOIN wms.warehouses w ON w.warehouse_id = z.warehouse_id
JOIN wms.products p   ON p.product_id = s.product_id
WHERE s.quantity > 0;

-- Zajętość lokacji per magazyn / strefa / typ lokacji.
-- free_locations = puste I niezablokowane (czyli realnie dostępne do składowania).
CREATE OR REPLACE VIEW assistant.v_location_occupancy AS
WITH loc AS (
    SELECT l.location_id, l.zone_id, l.location_type, l.is_blocked,
           EXISTS (SELECT 1 FROM wms.stock s
                   WHERE s.location_id = l.location_id AND s.quantity > 0) AS has_stock
    FROM wms.locations l
)
SELECT w.code AS warehouse_code,
       z.code AS zone_code,
       z.name AS zone_name,
       loc.location_type,
       count(*)                                                   AS total_locations,
       count(*) FILTER (WHERE loc.has_stock)                      AS occupied_locations,
       count(*) FILTER (WHERE loc.is_blocked)                     AS blocked_locations,
       count(*) FILTER (WHERE NOT loc.has_stock AND NOT loc.is_blocked) AS free_locations,
       round(100.0 * count(*) FILTER (WHERE loc.has_stock) / count(*), 1) AS occupancy_pct
FROM loc
JOIN wms.zones z      ON z.zone_id = loc.zone_id
JOIN wms.warehouses w ON w.warehouse_id = z.warehouse_id
GROUP BY w.code, z.code, z.name, loc.location_type;

-- Nagłówki zamówień z podsumowaniem linii (bez danych kontaktowych klienta).
CREATE OR REPLACE VIEW assistant.v_orders AS
SELECT o.order_number,
       w.code      AS warehouse_code,
       c.name      AS customer_name,
       c.city      AS customer_city,
       o.status,
       o.priority,
       o.created_at,
       o.due_date,
       o.hold_reason,
       o.notes,
       count(ol.line_no)           AS line_count,
       coalesce(sum(ol.qty_ordered), 0) AS qty_ordered,
       coalesce(sum(ol.qty_picked), 0)  AS qty_picked
FROM wms.orders o
JOIN wms.warehouses w ON w.warehouse_id = o.warehouse_id
JOIN wms.customers c  ON c.customer_id = o.customer_id
LEFT JOIN wms.order_lines ol ON ol.order_id = o.order_id
GROUP BY o.order_id, w.code, c.name, c.city;

-- Linie zamówień z informacją, ile towaru jest dostępne w magazynie zamówienia,
-- a ile leży w zablokowanych lokacjach (i w których). To pozwala agentowi
-- wyjaśnić, DLACZEGO kompletacja stoi.
CREATE OR REPLACE VIEW assistant.v_order_lines AS
SELECT o.order_number,
       ol.line_no,
       p.sku,
       p.name AS product_name,
       ol.qty_ordered,
       ol.qty_picked,
       ol.qty_ordered - ol.qty_picked AS qty_missing,
       coalesce(st.available_qty, 0)  AS available_qty_in_warehouse,
       coalesce(st.blocked_qty, 0)    AS blocked_qty_in_warehouse,
       st.blocked_locations
FROM wms.order_lines ol
JOIN wms.orders o   ON o.order_id = ol.order_id
JOIN wms.products p ON p.product_id = ol.product_id
LEFT JOIN LATERAL (
    SELECT sum(s.quantity) FILTER (WHERE NOT l.is_blocked) AS available_qty,
           sum(s.quantity) FILTER (WHERE l.is_blocked)     AS blocked_qty,
           string_agg(l.code || ' (' || coalesce(l.block_reason, '?') || ')', ', ')
               FILTER (WHERE l.is_blocked)                 AS blocked_locations
    FROM wms.stock s
    JOIN wms.locations l ON l.location_id = s.location_id
    JOIN wms.zones z     ON z.zone_id = l.zone_id
    WHERE s.product_id = ol.product_id
      AND z.warehouse_id = o.warehouse_id
      AND s.quantity > 0
) st ON true;

-- Wysyłki. UWAGA: zawierają dane kierowcy — kod maskuje je przed wysłaniem
-- do modelu (pii.py). To przykład "obrony w głąb": nawet gdy widok coś
-- udostępnia, dane osobowe nie wychodzą poza naszą infrastrukturę.
CREATE OR REPLACE VIEW assistant.v_shipments AS
SELECT o.order_number,
       sh.carrier,
       sh.tracking_number,
       sh.driver_name,
       sh.driver_phone,
       sh.vehicle_plate,
       sh.dock_door,
       sh.shipped_at
FROM wms.shipments sh
JOIN wms.orders o ON o.order_id = sh.order_id;

-- Zapowiedziane dostawy (ASN).
CREATE OR REPLACE VIEW assistant.v_inbound AS
SELECT d.asn_number,
       w.code AS warehouse_code,
       d.supplier,
       d.expected_at,
       d.status,
       d.pallets,
       d.dock_door,
       d.notes
FROM wms.inbound_deliveries d
JOIN wms.warehouses w ON w.warehouse_id = d.warehouse_id;

-- Kartoteka towarów (bez zmian — nie ma tu danych wrażliwych).
CREATE OR REPLACE VIEW assistant.v_products AS
SELECT sku, name, category, brand, unit, weight_kg, abc_class FROM wms.products;

CREATE OR REPLACE VIEW assistant.v_warehouses AS
SELECT code, name, city, country, area_m2 FROM wms.warehouses;

-- BAZA WIEDZY RAG (schemat rag) — tabele tworzone tylko, jeśli nie istnieją,
-- żeby `logistics db setup` nie kasował gotowego indeksu (embeddingi kosztują).
CREATE TABLE IF NOT EXISTS rag.documents (
    doc_id        text PRIMARY KEY,              -- np. SOP-03
    title         text NOT NULL,
    doc_type      text NOT NULL,                 -- SOP, instrukcja, FAQ, zgłoszenie…
    warehouse     text NOT NULL DEFAULT 'ALL',   -- ALL albo kod magazynu
    access_level  text NOT NULL CHECK (access_level IN ('public', 'internal')),
    source_path   text NOT NULL,
    content_hash  text NOT NULL,                 -- skrót treści: zmiana = reindeksacja
    updated_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS rag.chunks (
    chunk_id      bigserial PRIMARY KEY,
    doc_id        text NOT NULL REFERENCES rag.documents ON DELETE CASCADE,
    chunk_index   integer NOT NULL,
    section       text,                          -- nagłówek sekcji, z której pochodzi fragment
    content       text NOT NULL,
    token_count   integer NOT NULL,
    embedding     vector({{EMBEDDING_DIMENSIONS}}) NOT NULL,
    UNIQUE (doc_id, chunk_index)
);

CREATE INDEX IF NOT EXISTS ix_chunks_embedding_hnsw
    ON rag.chunks USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64);
