"""Generator przykładowych danych (`logistics db setup`).

Ziarno jest stałe, bo golden dataset pyta o konkretne liczby. Daty są liczone od
dnia uruchomienia, żeby pytania typu "co przyjeżdża jutro?" miały sens.

Scenariusze używane w ewaluacji:

* zamówienie 4471: wstrzymane, 8 telewizorów leży w zablokowanej lokacji B-03-12-2,
* zamówienie 4472: wysłane, ma dane kierowcy (maskowanie PII),
* strefa B w KRK1: dokładnie 37 wolnych lokacji paletowych,
* pralka AGD-PRL-0007: 58 szt. w KRK1 i 16 szt. w WRO1,
* dostawy ASN-10231 (jutro, WRO1) i ASN-10232 (opóźniona, KRK1).
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Engine, text

from logistics_assistant.observability import get_logger

log = get_logger(__name__)

SEED = 2026
TZ = ZoneInfo("Europe/Warsaw")

# Słowniki danych
WAREHOUSES = [
    # kod, nazwa, miasto, kraj, powierzchnia m²
    ("KRK1", "Centrum Dystrybucyjne Kraków", "Kraków", "PL", 42_000),
    ("WRO1", "Centrum Dystrybucyjne Wrocław", "Wrocław", "PL", 28_000),
    ("PRG1", "Distribuční centrum Praha", "Praha", "CZ", 18_000),
]


@dataclass(frozen=True)
class ZoneSpec:
    name: str
    zone_type: str
    location_type: str
    racks: int           # regałów w alejce
    levels: int          # poziomów w regale
    occupancy: float     # docelowy odsetek zajętych lokacji
    max_weight_kg: int


ZONES: dict[str, ZoneSpec] = {
    "A": ZoneSpec("Strefa A — AGD wielkogabarytowe", "paletowa", "paletowa", 12, 4, 0.82, 1000),
    "B": ZoneSpec("Strefa B — RTV i małe AGD na paletach", "paletowa", "paletowa", 12, 4, 0.78, 800),
    "C": ZoneSpec("Strefa C — drobnica na półkach", "półkowa", "półkowa", 10, 5, 0.70, 60),
    "D": ZoneSpec("Strefa D — szybka rotacja (regały przepływowe)", "przepływowa", "przepływowa", 10, 3, 0.90, 40),
    "R": ZoneSpec("Strefa R — zwroty od klientów", "zwroty", "półkowa", 10, 4, 0.35, 200),
}

# Liczba alejek w strefach — magazyny różnią się wielkością.
AISLES = {
    "KRK1": {"A": 6, "B": 6, "C": 4, "D": 2, "R": 1},
    "WRO1": {"A": 4, "B": 4, "C": 3, "D": 2, "R": 1},
    "PRG1": {"A": 3, "B": 2, "C": 2, "D": 1, "R": 1},
}

BRANDS = ["Nordis", "Vistula", "Arktis", "Lumena", "Tatrix", "Volta"]  # marki fikcyjne


@dataclass(frozen=True)
class ProductType:
    prefix: str
    noun: str
    category: str
    zone: str                    # strefa, w której zwykle leży
    weight_kg: float
    qty_per_location: tuple[int, int]
    variants: tuple[str, ...]    # warianty dopisywane do nazwy


PRODUCT_TYPES = [
    ProductType("AGD-PRL", "Pralka", "AGD duże", "A", 70, (8, 24), ("7 kg", "8 kg", "9 kg", "10 kg")),
    ProductType("AGD-LOD", "Lodówka", "AGD duże", "A", 80, (6, 18),
                ("No Frost 185 cm", "No Frost 203 cm", "Side by Side", "z zamrażarką dolną")),
    ProductType("AGD-ZMW", "Zmywarka", "AGD duże", "A", 45, (8, 24), ("45 cm", "60 cm", "do zabudowy 60 cm")),
    ProductType("AGD-PIE", "Piekarnik", "AGD do zabudowy", "A", 35, (10, 30),
                ("parowy", "z termoobiegiem", "pyrolityczny")),
    ProductType("AGD-SUS", "Suszarka", "AGD duże", "A", 50, (8, 20), ("z pompą ciepła 8 kg", "kondensacyjna 9 kg")),
    ProductType("RTV-TV", "Telewizor", "RTV", "B", 18, (8, 30), ('43" LED', '50" 4K', '55" QLED', '65" OLED')),
    ProductType("RTV-SND", "Soundbar", "RTV", "B", 6, (20, 60), ("2.1", "3.1 Dolby Atmos", "5.1")),
    ProductType("RTV-MON", "Monitor", "IT", "B", 7, (20, 50), ('24" IPS', '27" 4K', '34" ultrawide')),
    ProductType("MAG-EKS", "Ekspres do kawy", "Małe AGD", "B", 9, (15, 40), ("automatyczny", "kolbowy", "na kapsułki")),
    ProductType("MAG-ODK", "Odkurzacz", "Małe AGD", "B", 7, (15, 40), ("pionowy", "workowy", "robot sprzątający")),
    ProductType("MAG-MIK", "Kuchenka mikrofalowa", "Małe AGD", "B", 12, (15, 40), ("20 l", "25 l z grillem")),
    ProductType("DRB-SLU", "Słuchawki", "Akcesoria", "D", 0.3, (40, 200), ("douszne", "nauszne ANC", "sportowe")),
    ProductType("DRB-PWB", "Powerbank", "Akcesoria", "D", 0.4, (40, 200), ("10000 mAh", "20000 mAh")),
    ProductType("DRB-SMF", "Smartfon", "Telefony", "D", 0.4, (30, 120), ("128 GB", "256 GB", "512 GB")),
    ProductType("DRB-KAB", "Kabel HDMI", "Akcesoria", "C", 0.2, (50, 300), ("1,5 m", "3 m", "5 m")),
    ProductType("DRB-MYS", "Mysz bezprzewodowa", "Akcesoria", "C", 0.15, (40, 200), ("biurowa", "gamingowa")),
    ProductType("DRB-CZA", "Czajnik elektryczny", "Małe AGD", "C", 1.5, (20, 80), ("1,7 l", "z regulacją temperatury")),
]

# Produkty scenariuszy demonstracyjnych (stałe SKU i nazwy).
SCENARIO_PRODUCTS = [
    # sku, nazwa, prefiks typu, marka, klasa ABC
    ("AGD-PRL-0007", "Pralka Nordis WX-800 8 kg", "AGD-PRL", "Nordis", "A"),
    ("RTV-TV-0042", 'Telewizor Vistula V55Q 55" QLED', "RTV-TV", "Vistula", "A"),
    ("DRB-SLU-0103", "Słuchawki Volta Air Pro", "DRB-SLU", "Volta", "A"),
]

CUSTOMERS = [
    ("Sklep RTV-AGD Kraków Czyżyny", "Kraków"),
    ("Sklep RTV-AGD Kraków Bonarka", "Kraków"),
    ("Sklep RTV-AGD Katowice Silesia", "Katowice"),
    ("Sklep RTV-AGD Rzeszów Millenium", "Rzeszów"),
    ("Sklep RTV-AGD Kielce Galeria Echo", "Kielce"),
    ("Sklep RTV-AGD Lublin Felicity", "Lublin"),
    ("Sklep RTV-AGD Wrocław Magnolia", "Wrocław"),
    ("Sklep RTV-AGD Wrocław Wroclavia", "Wrocław"),
    ("Sklep RTV-AGD Opole Karolinka", "Opole"),
    ("Sklep RTV-AGD Poznań Plaza", "Poznań"),
    ("Sklep RTV-AGD Zielona Góra Focus", "Zielona Góra"),
    ("Sklep RTV-AGD Legnica Galeria Piastów", "Legnica"),
    ("Sklep internetowy — magazyn e-commerce Południe", "Kraków"),
    ("Sklep internetowy — magazyn e-commerce Zachód", "Wrocław"),
    ("Prodejna Praha Chodov", "Praha"),
    ("Prodejna Praha Letňany", "Praha"),
    ("Prodejna Brno Olympia", "Brno"),
    ("Prodejna Ostrava Avion", "Ostrava"),
    ("Prodejna Plzeň Plaza", "Plzeň"),
    ("Hurtownia Elektro-Serwis Sp. z o.o.", "Tarnów"),
]
FIRST_NAMES = ["Anna", "Piotr", "Katarzyna", "Tomasz", "Magdalena", "Paweł", "Agnieszka", "Marcin",
               "Joanna", "Michał", "Ewa", "Krzysztof", "Jana", "Petr", "Lucie", "Jan"]
LAST_NAMES = ["Nowak", "Kowalczyk", "Wiśniewska", "Wójcik", "Kamińska", "Lewandowski", "Zielińska",
              "Szymański", "Dąbrowska", "Novák", "Svobodová", "Dvořák", "Krawczyk", "Mazur"]
CARRIERS = ["TransPol Logistics", "Raben Polska", "DHL Freight", "Geis CZ", "Dachser"]
SUPPLIERS = ["Nordis Polska Sp. z o.o.", "Vistula Electronics S.A.", "Arktis Home GmbH",
             "Lumena CZ s.r.o.", "Tatrix Distribution Sp. z o.o.", "Volta Accessories Ltd."]
BLOCK_REASONS = ["INWENTARYZACJA", "USZKODZONY_REGAŁ", "KONSERWACJA"]


# Generator


class _DataBuilder:
    """Buduje wszystkie wiersze w pamięci (listy słowników), a potem zapisuje je do bazy."""

    def __init__(self, today: date) -> None:
        self.rng = random.Random(SEED)
        self.today = today
        self.now = datetime.combine(today, time(12, 0), tzinfo=TZ)
        self.rows: dict[str, list[dict[str, Any]]] = {
            t: [] for t in ("warehouses", "zones", "locations", "products", "stock", "customers",
                            "orders", "order_lines", "shipments", "inbound_deliveries")
        }
        self.location_ids: dict[tuple[str, str], int] = {}  # (magazyn, kod lokacji) → id
        self.product_ids: dict[str, int] = {}
        self.product_types: dict[str, ProductType] = {pt.prefix: pt for pt in PRODUCT_TYPES}
        self.product_type_of: dict[str, ProductType] = {}  # sku → typ
        self.stock_by_wh: dict[str, set[str]] = {code: set() for code, *_ in WAREHOUSES}

    # --- magazyny, strefy, lokacje ---
    def build_structure(self) -> None:
        location_id = 0
        zone_id = 0
        for wh_id, (code, name, city, country, area) in enumerate(WAREHOUSES, start=1):
            self.rows["warehouses"].append(dict(warehouse_id=wh_id, code=code, name=name, city=city,
                                                country=country, area_m2=area))
            for zone_code, spec in ZONES.items():
                zone_id += 1
                self.rows["zones"].append(dict(zone_id=zone_id, warehouse_id=wh_id, code=zone_code,
                                               name=spec.name, zone_type=spec.zone_type))
                for aisle in range(1, AISLES[code][zone_code] + 1):
                    for rack in range(1, spec.racks + 1):
                        for level in range(1, spec.levels + 1):
                            location_id += 1
                            loc_code = f"{zone_code}-{aisle:02d}-{rack:02d}-{level}"
                            self.location_ids[(code, loc_code)] = location_id
                            self.rows["locations"].append(dict(
                                location_id=location_id, zone_id=zone_id, code=loc_code,
                                location_type=spec.location_type, max_weight_kg=spec.max_weight_kg,
                                is_blocked=False, block_reason=None, _wh=code, _zone=zone_code,
                            ))

    # --- kartoteka towarów ---
    def build_products(self) -> None:
        product_id = 0
        for sku, name, prefix, brand, abc in SCENARIO_PRODUCTS:
            pt = self.product_types[prefix]
            product_id += 1
            self._add_product(product_id, sku, name, pt, brand, abc)
        for pt in PRODUCT_TYPES:
            for n in range(1, 10):  # 9 produktów każdego typu
                sku = f"{pt.prefix}-{n:04d}"
                if sku in self.product_ids:
                    continue
                brand = BRANDS[(n + len(pt.prefix)) % len(BRANDS)]
                model = f"{brand[0]}{self.rng.choice('XKMPS')}-{self.rng.randrange(100, 990, 10)}"
                variant = pt.variants[n % len(pt.variants)]
                abc = "A" if n <= 2 else ("B" if n <= 5 else "C")
                product_id += 1
                self._add_product(product_id, sku, f"{pt.noun} {brand} {model} {variant}", pt, brand, abc)

    def _add_product(self, pid: int, sku: str, name: str, pt: ProductType, brand: str, abc: str) -> None:
        weight = round(pt.weight_kg * self.rng.uniform(0.85, 1.15), 2)
        self.rows["products"].append(dict(product_id=pid, sku=sku, name=name, category=pt.category,
                                          brand=brand, unit="szt", weight_kg=weight, abc_class=abc))
        self.product_ids[sku] = pid
        self.product_type_of[sku] = pt

    # --- stany magazynowe ---
    # Lokacje zarezerwowane dla scenariuszy (nie dostają losowego towaru).
    SCENARIO_STOCK = (
        # magazyn, lokacja, sku, ilość, zablokowana z powodu
        ("KRK1", "B-03-12-2", "RTV-TV-0042", 8, "INWENTARYZACJA"),
        ("KRK1", "A-02-05-1", "AGD-PRL-0007", 24, None),
        ("KRK1", "A-02-06-1", "AGD-PRL-0007", 24, None),
        ("KRK1", "A-04-01-3", "AGD-PRL-0007", 10, None),
        ("WRO1", "A-01-03-1", "AGD-PRL-0007", 16, None),
        ("WRO1", "B-02-04-1", "RTV-TV-0042", 20, None),
        ("KRK1", "D-01-01-1", "DRB-SLU-0103", 150, None),
        ("KRK1", "D-01-02-1", "DRB-SLU-0103", 120, None),
        ("WRO1", "D-01-01-1", "DRB-SLU-0103", 90, None),
        ("PRG1", "D-01-01-1", "DRB-SLU-0103", 60, None),
    )
    # Puste, zablokowane lokacje w KRK1-B (uszkodzony regał po uderzeniu wózka).
    SCENARIO_BLOCKED_EMPTY = (("KRK1", "B-05-01-1", "USZKODZONY_REGAŁ"), ("KRK1", "B-05-02-1", "USZKODZONY_REGAŁ"))
    KRK1_B_FREE = 37  # dokładna liczba wolnych lokacji w strefie B magazynu KRK1

    def build_stock(self) -> None:
        reserved = {(wh, loc) for wh, loc, *_ in self.SCENARIO_STOCK}
        reserved |= {(wh, loc) for wh, loc, _ in self.SCENARIO_BLOCKED_EMPTY}
        scenario_skus = {sku for sku, *_ in SCENARIO_PRODUCTS}
        # Pula produktów dla każdej strefy (bez produktów scenariuszowych —
        # ich stany są ustawione ręcznie, żeby odpowiedzi były przewidywalne).
        pool: dict[str, list[str]] = {z: [] for z in ZONES}
        for sku, pt in self.product_type_of.items():
            if sku not in scenario_skus:
                pool[pt.zone].append(sku)
        pool["R"] = [s for skus in pool.values() for s in skus]  # zwroty: wszystko

        by_zone: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for loc in self.rows["locations"]:
            by_zone.setdefault((loc["_wh"], loc["_zone"]), []).append(loc)

        for (wh, zone_code), locations in by_zone.items():
            spec = ZONES[zone_code]
            free_pool = [loc for loc in locations if (wh, loc["code"]) not in reserved]
            if (wh, zone_code) == ("KRK1", "B"):
                # Scenariusz: dokładnie 37 wolnych, reszta (poza zarezerwowanymi) zajęta.
                free = set(id(x) for x in self.rng.sample(free_pool, self.KRK1_B_FREE))
                occupied = [loc for loc in free_pool if id(loc) not in free]
            else:
                # Losowo ~1% lokacji blokujemy (inwentaryzacja, uszkodzenie…).
                for loc in free_pool:
                    if self.rng.random() < 0.01:
                        loc["is_blocked"] = True
                        loc["block_reason"] = self.rng.choice(BLOCK_REASONS)
                occupied = [loc for loc in free_pool if self.rng.random() < spec.occupancy]

            for loc in occupied:
                sku = self.rng.choice(pool[zone_code])
                pt = self.product_type_of[sku]
                low, high = pt.qty_per_location
                qty = self.rng.randint(1, 5) if zone_code == "R" else self.rng.randint(low, high)
                self._add_stock(wh, loc["location_id"], sku, qty)

        locations_by_key = {(loc["_wh"], loc["code"]): loc for loc in self.rows["locations"]}
        for wh, loc_code, sku, qty, block_reason in self.SCENARIO_STOCK:
            loc = locations_by_key[(wh, loc_code)]
            if block_reason:
                loc["is_blocked"], loc["block_reason"] = True, block_reason
            self._add_stock(wh, loc["location_id"], sku, qty)
        for wh, loc_code, reason in self.SCENARIO_BLOCKED_EMPTY:
            loc = locations_by_key[(wh, loc_code)]
            loc["is_blocked"], loc["block_reason"] = True, reason

    def _add_stock(self, wh: str, location_id: int, sku: str, qty: int) -> None:
        received = self.today - timedelta(days=self.rng.randint(3, 120))
        self.rows["stock"].append(dict(location_id=location_id, product_id=self.product_ids[sku],
                                       quantity=qty, lot=f"L{received:%y%m%d}-{self.rng.randint(10, 99)}",
                                       received_at=received))
        self.stock_by_wh[wh].add(sku)

    # --- klienci ---
    def build_customers(self) -> None:
        for cid, (name, city) in enumerate(CUSTOMERS, start=1):
            first, last = self.rng.choice(FIRST_NAMES), self.rng.choice(LAST_NAMES)
            phone_prefix = "+420" if city in {"Praha", "Brno", "Ostrava", "Plzeň"} else "+48"
            self.rows["customers"].append(dict(
                customer_id=cid, name=name, city=city, contact_person=f"{first} {last}",
                contact_phone=f"{phone_prefix} {self.rng.randint(500, 799)} {self.rng.randint(100, 999)} "
                              f"{self.rng.randint(100, 999)}",
                contact_email=f"{first.lower()}.{last.lower()}@example.com",
            ))

    def _customer_id(self, name: str) -> int:
        return next(c["customer_id"] for c in self.rows["customers"] if c["name"] == name)

    # --- zamówienia i wysyłki ---
    SCENARIO_ORDER_NUMBERS = (4471, 4472, 4480, 4490)

    def build_orders(self) -> None:
        wh_ids = {code: i for i, (code, *_) in enumerate(WAREHOUSES, start=1)}
        customers_by_country = {
            "PL": [c["customer_id"] for c in self.rows["customers"] if not c["contact_phone"].startswith("+420")],
            "CZ": [c["customer_id"] for c in self.rows["customers"] if c["contact_phone"].startswith("+420")],
        }
        order_id = 0

        def add_order(number: int, wh: str, customer_id: int, status: str, priority: str,
                      created: datetime, due: date, hold_reason: str | None,
                      lines: list[tuple[str, int, int]]) -> int:
            nonlocal order_id
            order_id += 1
            self.rows["orders"].append(dict(
                order_id=order_id, order_number=number, warehouse_id=wh_ids[wh], customer_id=customer_id,
                status=status, priority=priority, created_at=created, due_date=due,
                hold_reason=hold_reason, notes=None,
            ))
            for line_no, (sku, ordered, picked) in enumerate(lines, start=1):
                self.rows["order_lines"].append(dict(order_id=order_id, line_no=line_no,
                                                     product_id=self.product_ids[sku],
                                                     qty_ordered=ordered, qty_picked=picked))
            return order_id

        # --- scenariusze ---
        add_order(4471, "KRK1", self._customer_id("Sklep RTV-AGD Kraków Czyżyny"), "wstrzymane", "wysoki",
                  self.now - timedelta(days=2), self.today + timedelta(days=1), "BRAK_TOWARU",
                  [("AGD-PRL-0007", 4, 4), ("RTV-TV-0042", 12, 4), ("DRB-SLU-0103", 20, 20)])
        oid = add_order(4472, "KRK1", self._customer_id("Sklep RTV-AGD Katowice Silesia"), "wysłane", "normalny",
                        self.now - timedelta(days=3), self.today - timedelta(days=1), None,
                        [("AGD-PRL-0007", 2, 2), ("DRB-SLU-0103", 10, 10)])
        self.rows["shipments"].append(dict(
            order_id=oid, carrier="TransPol Logistics", tracking_number="TPL-PL-88412093",
            driver_name="Tomasz Wiśniewski", driver_phone="+48 601 234 567", vehicle_plate="KR 4R7X2",
            dock_door="D3", shipped_at=self.now - timedelta(days=1, hours=3),
        ))
        add_order(4480, "WRO1", self._customer_id("Sklep RTV-AGD Wrocław Magnolia"), "w_kompletacji", "pilny",
                  self.now - timedelta(hours=20), self.today, None,
                  [("RTV-TV-0042", 6, 2), ("DRB-SLU-0103", 30, 30)])
        add_order(4490, "PRG1", self._customer_id("Prodejna Praha Chodov"), "nowe", "normalny",
                  self.now - timedelta(hours=5), self.today + timedelta(days=2), None,
                  [("DRB-SLU-0103", 25, 0)])

        # --- tło: losowe zamówienia ---
        numbers = [n for n in range(4000, 4700) if n not in self.SCENARIO_ORDER_NUMBERS]
        statuses = ["wysłane"] * 50 + ["skompletowane"] * 10 + ["w_kompletacji"] * 15 + ["nowe"] * 15 + \
                   ["wstrzymane"] * 4 + ["anulowane"] * 6
        for number in sorted(self.rng.sample(numbers, 320)):
            wh = self.rng.choices(["KRK1", "WRO1", "PRG1"], weights=[5, 3, 2])[0]
            country = "CZ" if wh == "PRG1" else "PL"
            status = self.rng.choice(statuses)
            created = self.now - timedelta(days=self.rng.randint(0, 14), hours=self.rng.randint(0, 23))
            due = created.date() + timedelta(days=self.rng.randint(1, 4))
            available = sorted(self.stock_by_wh[wh] - {s for s, *_ in SCENARIO_PRODUCTS})
            lines = []
            for sku in self.rng.sample(available, self.rng.randint(1, 4)):
                pt = self.product_type_of[sku]
                ordered = self.rng.randint(1, 6) if pt.zone in ("A", "B") else self.rng.randint(2, 30)
                picked = {"wysłane": ordered, "skompletowane": ordered, "nowe": 0, "anulowane": 0,
                          "wstrzymane": 0, "w_kompletacji": self.rng.randint(0, ordered)}[status]
                lines.append((sku, ordered, picked))
            hold = self.rng.choice(["BLOKADA_KREDYTOWA", "WERYFIKACJA_ADRESU"]) if status == "wstrzymane" else None
            priority = self.rng.choices(["normalny", "wysoki", "pilny"], weights=[80, 15, 5])[0]
            oid = add_order(number, wh, self.rng.choice(customers_by_country[country]), status, priority,
                            created, due, hold, lines)
            if status == "wysłane":
                first, last = self.rng.choice(FIRST_NAMES), self.rng.choice(LAST_NAMES)
                self.rows["shipments"].append(dict(
                    order_id=oid, carrier=self.rng.choice(CARRIERS),
                    tracking_number=f"TRK-{self.rng.randint(10**7, 10**8 - 1)}",
                    driver_name=f"{first} {last}",
                    driver_phone=f"+48 {self.rng.randint(500, 799)} {self.rng.randint(100, 999)} "
                                 f"{self.rng.randint(100, 999)}",
                    vehicle_plate=f"{self.rng.choice(['KR', 'DW', 'SK', 'PO'])} {self.rng.randint(10000, 99999)}",
                    dock_door=f"D{self.rng.randint(1, 8)}",
                    shipped_at=min(created + timedelta(hours=self.rng.randint(6, 48)), self.now),
                ))

    # --- zapowiedzi dostaw (ASN) ---
    def build_inbound(self) -> None:
        wh_ids = {code: i for i, (code, *_) in enumerate(WAREHOUSES, start=1)}

        def at(days: int, hour: int) -> datetime:
            return datetime.combine(self.today + timedelta(days=days), time(hour, 0), tzinfo=TZ)

        rows = self.rows["inbound_deliveries"]
        rows.append(dict(asn_number="ASN-10231", warehouse_id=wh_ids["WRO1"], supplier="Nordis Polska Sp. z o.o.",
                         expected_at=at(1, 8), status="zapowiedziana", pallets=22, dock_door="R2",
                         notes="Pralki WX-800. W poprzedniej dostawie 2 palety miały uszkodzone opakowania "
                               "— sprawdzić stan przy rozładunku."))
        rows.append(dict(asn_number="ASN-10232", warehouse_id=wh_ids["KRK1"], supplier="Vistula Electronics S.A.",
                         expected_at=at(0, 6), status="opóźniona", pallets=14, dock_door="R1",
                         notes="Przewoźnik zgłosił opóźnienie ok. 3 h (utrudnienia na A4)."))
        for n in sorted(self.rng.sample(range(10150, 10230), 30)):
            days = self.rng.randint(-5, 7)
            if days < 0:
                status = self.rng.choices(["przyjęta", "anulowana"], weights=[9, 1])[0]
            elif days == 0:
                status = self.rng.choice(["w_rozładunku", "zapowiedziana", "przyjęta"])
            else:
                status = "zapowiedziana"
            rows.append(dict(asn_number=f"ASN-{n}", warehouse_id=self.rng.choice(list(wh_ids.values())),
                             supplier=self.rng.choice(SUPPLIERS), expected_at=at(days, self.rng.randint(6, 18)),
                             status=status, pallets=self.rng.randint(4, 33),
                             dock_door=f"R{self.rng.randint(1, 4)}", notes=None))

    def build(self) -> dict[str, list[dict[str, Any]]]:
        self.build_structure()
        self.build_products()
        self.build_stock()
        self.build_customers()
        self.build_orders()
        self.build_inbound()
        return self.rows


def generate(today: date | None = None) -> dict[str, list[dict[str, Any]]]:
    """Zwraca wszystkie wiersze do wstawienia (bez zapisu do bazy) — wygodne w testach."""
    return _DataBuilder(today or datetime.now(TZ).date()).build()


# Kolejność wstawiania wynika z kluczy obcych (najpierw "rodzice", potem "dzieci").
_INSERT_ORDER = ["warehouses", "zones", "locations", "products", "stock", "customers",
                 "orders", "order_lines", "shipments", "inbound_deliveries"]


def seed_database(engine: Engine, today: date | None = None) -> dict[str, int]:
    """Wstawia przykładowe dane do (pustych) tabel `wms.*`. Zwraca liczbę wierszy per tabela."""
    rows = generate(today)
    counts: dict[str, int] = {}
    with engine.begin() as conn:
        for table in _INSERT_ORDER:
            data = [{k: v for k, v in row.items() if not k.startswith("_")} for row in rows[table]]
            if not data:
                continue
            columns = list(data[0].keys())
            stmt = text(
                f"INSERT INTO wms.{table} ({', '.join(columns)}) "
                f"VALUES ({', '.join(':' + c for c in columns)})"
            )
            conn.execute(stmt, data)  # lista słowników = jedno wywołanie "executemany"
            counts[table] = len(data)
        # Wstawiliśmy własne ID, więc przestawiamy liczniki (sekwencje) za największe ID.
        for table, pk in [("warehouses", "warehouse_id"), ("zones", "zone_id"), ("locations", "location_id"),
                          ("products", "product_id"), ("customers", "customer_id"), ("orders", "order_id"),
                          ("shipments", "shipment_id"), ("inbound_deliveries", "asn_id")]:
            conn.execute(text(
                f"SELECT setval(pg_get_serial_sequence('wms.{table}', '{pk}'), "
                f"coalesce((SELECT max({pk}) FROM wms.{table}), 1))"
            ))
    log.info("database_seeded", **counts)
    return counts
