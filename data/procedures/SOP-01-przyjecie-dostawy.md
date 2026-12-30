---
doc_id: SOP-01
title: Przyjęcie dostawy (PZ) i weryfikacja ASN
doc_type: SOP
warehouse: ALL
access_level: public
updated: 2026-04-14
---
# Przyjęcie dostawy (PZ) i weryfikacja ASN

## Cel i zakres
Procedura opisuje przyjęcie towaru od dostawcy na magazyn: od podstawienia pojazdu pod rampę rozładunkową do odłożenia towaru w lokacji (dokument PZ — przyjęcie zewnętrzne). Dotyczy wszystkich magazynów sieci.

## Przed przyjazdem dostawy
Każda dostawa musi być zapowiedziana przez dostawcę komunikatem ASN (Advance Shipping Notice) co najmniej 24 godziny przed przyjazdem. ASN zawiera numer zapowiedzi (np. ASN-10231), dostawcę, planowaną godzinę, liczbę palet i przydzieloną rampę.
Dostawa bez ASN może zostać przyjęta wyłącznie za zgodą kierownika zmiany. W takim przypadku magazynier zakłada ASN ręcznie w WMS z adnotacją "BEZ AWIZACJI".
Jeśli dostawca zgłosi opóźnienie, kierownik zmiany zmienia status ASN na "opóźniona" i w razie potrzeby przesuwa rampę.

## Rozładunek i kontrola
1. Zeskanuj numer ASN w terminalu przy rampie — status zmieni się na "w_rozładunku".
2. Policz palety i porównaj z ASN. Rozbieżność w liczbie palet zapisz w protokole rozbieżności (formularz PR-01) i na liście przewozowym CMR.
3. Wykonaj kontrolę wizualną każdej palety: stan folii, narożników, opakowań zbiorczych.
4. Uszkodzone opakowanie: zrób co najmniej 2 zdjęcia, dodaj adnotację na CMR przed podpisaniem i odłóż paletę do strefy kwarantanny (patrz SOP-11). Nie przyjmuj uszkodzonego towaru na stan dostępny.
5. Zeskanuj etykietę SSCC każdej palety. Paleta bez etykiety SSCC otrzymuje etykietę zastępczą (INS-04).

## Odłożenie towaru (put-away)
Po zatwierdzeniu PZ system generuje zadania odłożenia. Lokację docelową proponuje WMS na podstawie klasy ABC towaru i zasad slottingu (SOP-09). Operator skanuje lokację, a następnie paletę — dopiero wtedy towar jest dostępny do kompletacji.

## Czas realizacji
Docelowy czas dock-to-stock (od rozładunku do dostępności towaru w lokacji) wynosi 4 godziny. Dla towarów klasy A — 2 godziny. Przekroczenie celu kierownik zmiany odnotowuje w raporcie zmianowym.
