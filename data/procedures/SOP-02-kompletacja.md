---
doc_id: SOP-02
title: Kompletacja zamówień (picking)
doc_type: SOP
warehouse: ALL
access_level: public
updated: 2026-06-02
---
# Kompletacja zamówień (picking)

## Cel i zakres
Procedura opisuje zbieranie towaru z lokacji do zamówień klientów (sklepów i e-commerce). Kompletacja zaczyna się, gdy zamówienie ma status "nowe" i zostanie przydzielone do fali kompletacyjnej.

## Kolejność realizacji
Zamówienia realizowane są według priorytetu: pilny, potem wysoki, potem normalny. W ramach tego samego priorytetu decyduje termin wysyłki (due date), a następnie kolejność wpłynięcia.
Godzina odcięcia (cut-off) dla wysyłek następnego dnia to 15:00. Zamówienia przyjęte po 15:00 są planowane na kolejny dzień roboczy, chyba że mają priorytet pilny.

## Przebieg kompletacji
1. Zaloguj się do terminala i pobierz zadanie z listy. Status zamówienia zmienia się na "w_kompletacji".
2. Idź do wskazanej lokacji. Ścieżka kompletacji jest wyznaczona przez WMS (trasa wężowa przez alejki).
3. Zeskanuj etykietę lokacji, potem kod towaru, potem wpisz pobraną ilość.
4. Pobieraj partie zgodnie z zasadą FIFO — najpierw najstarsza partia (system wskazuje lokację z najstarszą datą przyjęcia).
5. Po zebraniu wszystkich linii zamknij zadanie; zamówienie otrzymuje status "skompletowane" i trafia do strefy konsolidacji przed wysyłką.

## Błędy i wyjątki
Jeśli skaner zgłasza błąd, sprawdź jego kod w instrukcji INS-01 (np. E-214 oznacza próbę pobrania z zablokowanej lokacji).
Jeśli w lokacji nie ma towaru lub jest go za mało, postępuj zgodnie z SOP-03 (brak towaru). Nigdy nie pobieraj towaru z lokacji spoza zadania bez potwierdzenia w terminalu — powoduje to rozbieżności stanów.

## Normy wydajności
Docelowa wydajność: 120 pobrań na godzinę w strefach C i D (drobnica) oraz 25 pobrań paletowych na godzinę w strefach A i B. Dokładność kompletacji (pick accuracy) nie może spaść poniżej 99,5%.
