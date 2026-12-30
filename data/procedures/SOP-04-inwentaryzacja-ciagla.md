---
doc_id: SOP-04
title: Inwentaryzacja ciągła i blokada lokacji
doc_type: SOP
warehouse: ALL
access_level: public
updated: 2026-05-30
---
# Inwentaryzacja ciągła i blokada lokacji

## Na czym polega inwentaryzacja ciągła
Zamiast jednej dużej inwentaryzacji raz w roku magazyny liczą codziennie niewielką część lokacji. Każda lokacja jest liczona co najmniej raz na kwartał, lokacje z towarem klasy A — raz w miesiącu. Listę lokacji do policzenia generuje WMS na początku każdej zmiany.

## Blokada lokacji na czas liczenia
Na czas liczenia lokacja jest automatycznie blokowana z powodem INWENTARYZACJA. W zablokowanej lokacji nie można pobierać ani odkładać towaru — skaner zgłosi błąd E-214.
Maksymalny czas blokady inwentaryzacyjnej wynosi 4 godziny. Jeżeli liczenie nie zostanie zakończone w tym czasie, WMS wysyła eskalację do koordynatora inwentaryzacji.

## Przebieg liczenia
1. Liczący skanuje lokację i liczy towar "na ślepo" — terminal nie pokazuje ilości systemowej.
2. Wynik jest porównywany z ilością w systemie.
3. Jeśli różnica przekracza 2% lub 5 sztuk, lokacja jest liczona ponownie przez inną osobę.
4. Wynik zatwierdza koordynator inwentaryzacji. Po zatwierdzeniu blokada zdejmowana jest automatycznie, a stan systemowy korygowany.

## Ręczne zdjęcie blokady
Blokadę INWENTARYZACJA może zdjąć ręcznie kierownik zmiany lub koordynator inwentaryzacji, np. gdy towar jest pilnie potrzebny do zamówienia o wysokim priorytecie. Wymaga to podania powodu w WMS (instrukcja INS-02). Lokacja odblokowana ręcznie wraca na listę do policzenia w ciągu 24 godzin.

## Odpowiedzialności
Koordynator inwentaryzacji planuje liczenia i zatwierdza wyniki. Kierownik zmiany zapewnia ludzi do liczenia i pilnuje, aby blokady nie wstrzymywały pilnych zamówień.
