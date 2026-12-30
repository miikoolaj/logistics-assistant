---
doc_id: SOP-03
title: Brak towaru podczas kompletacji (short pick)
doc_type: SOP
warehouse: ALL
access_level: public
updated: 2026-07-21
---
# Brak towaru podczas kompletacji (short pick)

## Kiedy stosować
Procedurę stosuje się, gdy operator nie może pobrać pełnej ilości z lokacji wskazanej w zadaniu: lokacja jest pusta, ilość jest mniejsza niż w systemie albo lokacja jest zablokowana (np. trwa inwentaryzacja).

## Postępowanie operatora
1. W terminalu wybierz funkcję "Brak towaru" (klawisz F6) i wpisz ilość faktycznie pobraną.
2. System automatycznie szuka alternatywnej lokacji z dostępnym towarem w tym samym magazynie. Jeśli ją znajdzie — wyświetli nowe zadanie pobrania.
3. Jeśli lokacja alternatywna nie istnieje, zadanie zostaje zamknięte częściowo, a zamówienie przechodzi w status "wstrzymane" z powodem BRAK_TOWARU.
4. Nie obchodź blokady lokacji i nie pobieraj towaru z lokacji zablokowanej — nawet jeśli fizycznie widzisz w niej towar.

## Decyzja kierownika zmiany
Kierownik zmiany otrzymuje powiadomienie o każdym zamówieniu wstrzymanym z powodu BRAK_TOWARU. Decyzję podejmuje w ciągu 30 minut, a dla zamówień o priorytecie wysokim lub pilnym — w ciągu 15 minut. Możliwe decyzje:
1. Poczekać na zdjęcie blokady lokacji — gdy brakujący towar leży w lokacji zablokowanej na czas inwentaryzacji, a termin wysyłki na to pozwala (blokada inwentaryzacyjna trwa maksymalnie 4 godziny, patrz SOP-04).
2. Zlecić przyspieszone liczenie (inwentaryzację doraźną) zablokowanej lokacji przez koordynatora inwentaryzacji, aby szybciej zdjąć blokadę.
3. Zlecić przesunięcie międzymagazynowe (MM) z innego magazynu, który ma towar (SOP-05).
4. Wysłać zamówienie częściowo — wyłącznie po uzyskaniu zgody klienta przez dział obsługi klienta.

## Po rozwiązaniu problemu
Gdy towar jest znów dostępny, kierownik zmiany przywraca zamówienie do kompletacji (status "w_kompletacji"), a system generuje zadanie na brakującą ilość. Każdy przypadek BRAK_TOWARU, w którym system pokazywał towar, a lokacja była pusta, należy zgłosić do weryfikacji stanów (inwentaryzacja doraźna lokacji).
