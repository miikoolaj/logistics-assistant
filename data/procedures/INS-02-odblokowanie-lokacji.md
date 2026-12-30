---
doc_id: INS-02
title: Instrukcja WMS — blokowanie i odblokowanie lokacji
doc_type: instrukcja
warehouse: ALL
access_level: public
updated: 2026-05-30
---
# Instrukcja WMS — blokowanie i odblokowanie lokacji

## Uprawnienia
| Powód blokady | Kto może zablokować | Kto może odblokować |
|---|---|---|
| INWENTARYZACJA | system (automatycznie), koordynator inwentaryzacji | system po zatwierdzeniu liczenia, koordynator inwentaryzacji, kierownik zmiany |
| USZKODZONY_REGAŁ | kierownik zmiany, dział techniczny | wyłącznie dział techniczny |
| KONSERWACJA | dział techniczny | dział techniczny |

## Jak zablokować lokację
1. W WMS wybierz menu Lokacje → Blokady → Nowa blokada.
2. Zeskanuj lub wpisz kod lokacji (np. B-05-01-1). Możesz zaznaczyć cały pion regału.
3. Wybierz powód blokady i wpisz komentarz.
4. Zatwierdź. Wszystkie otwarte zadania w tej lokacji zostaną wstrzymane.

## Jak zdjąć blokadę
1. Menu Lokacje → Blokady → wyszukaj lokację.
2. Wybierz "Zdejmij blokadę" i wpisz powód (pole obowiązkowe, minimum 10 znaków).
3. Zatwierdź. Wstrzymane zadania kompletacji wracają do kolejki, a zamówienia wstrzymane z powodu BRAK_TOWARU, których towar leży w tej lokacji, zostają oznaczone do ponownej decyzji kierownika zmiany.

## Historia blokad
Każda blokada i jej zdjęcie są zapisywane w historii lokacji (kto, kiedy, powód). Raport "Blokady trwające ponad 4 godziny" jest dostępny w menu Raporty → Lokacje.
