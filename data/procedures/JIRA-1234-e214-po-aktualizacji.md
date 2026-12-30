---
doc_id: JIRA-1234
title: "Zgłoszenie JIRA-1234: E-214 dla odblokowanych lokacji po aktualizacji terminali"
doc_type: zgłoszenie
warehouse: ALL
access_level: public
updated: 2026-08-28
---
# Zgłoszenie JIRA-1234: E-214 dla odblokowanych lokacji po aktualizacji terminali

## Opis problemu
Po aktualizacji oprogramowania terminali do wersji 4.2.1 operatorzy w KRK1 i WRO1 zgłaszali błąd E-214 (lokacja zablokowana) przy próbie pobrania z lokacji, które w WMS nie miały już blokady. Problem dotyczył głównie lokacji odblokowanych ręcznie w ciągu ostatnich 30 minut.

## Przyczyna
Terminal w wersji 4.2.1 przechowywał lokalną listę blokad i odświeżał ją co 30 minut zamiast natychmiast po zmianie w WMS.

## Obejście (do czasu aktualizacji)
1. W terminalu wejdź w Ustawienia → Synchronizuj blokady (albo uruchom terminal ponownie).
2. Ponownie zeskanuj lokację.
3. Jeśli błąd nadal występuje, sprawdź w WMS, czy lokacja naprawdę nie ma blokady (INS-02).

## Rozwiązanie
Błąd usunięto w wersji 4.2.2 oprogramowania terminali, wdrożonej we wszystkich magazynach 28.08.2026. Terminale w wersji 4.2.2 synchronizują blokady natychmiast. Status zgłoszenia: rozwiązane.
