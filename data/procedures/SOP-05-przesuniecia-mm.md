---
doc_id: SOP-05
title: Przesunięcia międzymagazynowe (MM)
doc_type: SOP
warehouse: ALL
access_level: public
updated: 2026-03-18
---
# Przesunięcia międzymagazynowe (MM)

## Kiedy stosować
Przesunięcie międzymagazynowe (dokument MM) stosuje się, gdy towar jest potrzebny w innym magazynie sieci, na przykład gdy brakuje go do realizacji zamówienia (SOP-03) albo przed szczytem sezonowym, aby wyrównać zapasy.

## Kto zleca
Zlecenie MM tworzy kierownik zmiany magazynu POTRZEBUJĄCEGO towaru (odbiorcy). Kierownik zmiany magazynu wysyłającego potwierdza zlecenie w WMS w ciągu 2 godzin. Bez potwierdzenia zlecenie nie trafia do kompletacji.

## Transport między magazynami
Między KRK1 i WRO1 kursuje transport wahadłowy codziennie od poniedziałku do soboty: wyjazd o 14:00, dostawa następnego dnia o 6:00. Zlecenia MM potwierdzone do 12:00 jadą tego samego dnia.
Transport do i z PRG1 odbywa się we wtorki i piątki (wyjazd 10:00, dostawa następnego dnia o 8:00) i wymaga dokumentów w języku czeskim (patrz PRG1-01).
Minimalna wielkość przesunięcia to 1 paleta. Pojedyncze sztuki dołącza się do najbliższego transportu wahadłowego.

## Dokumenty
Magazyn wysyłający wystawia dokument MM-W (wydanie), a magazyn odbierający po przyjęciu — MM-P (przyjęcie). Dopóki towar jest w drodze, ma w WMS status "w tranzycie" i nie jest dostępny do kompletacji w żadnym magazynie.

## Kontrola po przyjęciu
Przyjęcie MM odbywa się jak zwykła dostawa (SOP-01), ale bez ASN — numer MM pełni rolę zapowiedzi. Rozbieżności w MM zgłasza się w Jirze w projekcie WMS z etykietą "MM-rozbieznosc".
