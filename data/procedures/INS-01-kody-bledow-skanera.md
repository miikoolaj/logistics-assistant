---
doc_id: INS-01
title: Kody błędów terminala (skanera) WMS
doc_type: instrukcja
warehouse: ALL
access_level: public
updated: 2026-09-01
---
# Kody błędów terminala (skanera) WMS

## Jak czytać kody
Kod błędu wyświetla się na czerwonym pasku terminala w formacie E-NNN. Pierwsza cyfra oznacza grupę: 1 — komunikacja i odczyt, 2 — lokacje, 3 — ilości, 4 — nośność i wymiary, 5 — sesja użytkownika.

## E-101 — Nieznany kod kreskowy
Zeskanowany kod nie istnieje w kartotece towarów. Sprawdź, czy skanujesz właściwą etykietę (kod EAN towaru, a nie numer seryjny). Jeśli etykieta jest uszkodzona, wpisz kod ręcznie (klawisz F2). Towar spoza kartoteki odstaw do kwarantanny (SOP-11).

## E-118 — Brak połączenia z serwerem WMS
Terminal stracił połączenie Wi-Fi. Przejdź w miejsce z lepszym zasięgiem (np. do głównej alejki). Dane zeskanowane offline zostaną wysłane automatycznie po odzyskaniu połączenia. Jeśli błąd trwa dłużej niż 10 minut, zgłoś go do helpdesku IT.

## E-214 — Lokacja zablokowana
Próbujesz pobrać lub odłożyć towar w lokacji, która ma blokadę w WMS (np. INWENTARYZACJA, USZKODZONY_REGAŁ, KONSERWACJA).
Co zrobić:
1. Nie obchodź blokady i nie pobieraj towaru "na rękę".
2. Naciśnij F4 ("Inna lokacja") — terminal zaproponuje lokację alternatywną z tym samym towarem, jeśli taka istnieje.
3. Jeśli lokacji alternatywnej nie ma, zgłoś brak towaru (F6) zgodnie z SOP-03 i poinformuj kierownika zmiany.
Uwaga: po aktualizacji oprogramowania terminali do wersji 4.2.1 zdarzało się, że E-214 pojawiał się dla lokacji już odblokowanych — patrz zgłoszenie JIRA-1234.

## E-305 — Niezgodność ilości
Wpisana ilość jest większa niż ilość w zadaniu lub w lokacji. Policz towar ponownie. Jeśli w lokacji jest więcej towaru niż w systemie, zgłoś to koordynatorowi inwentaryzacji (SOP-04).

## E-412 — Przekroczona nośność lokacji
Waga odkładanej palety przekracza dopuszczalne obciążenie lokacji. Wybierz inną lokację (F4) lub poproś kierownika zmiany o decyzję. Nigdy nie odkładaj palety mimo komunikatu E-412.

## E-509 — Sesja wygasła
Sesja wygasa po 15 minutach bezczynności. Zaloguj się ponownie — rozpoczęte zadanie zostanie przywrócone.
