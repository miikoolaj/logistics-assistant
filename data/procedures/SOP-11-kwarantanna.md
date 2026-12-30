---
doc_id: SOP-11
title: Kwarantanna i towar niezgodny
doc_type: SOP
warehouse: ALL
access_level: public
updated: 2026-02-23
---
# Kwarantanna i towar niezgodny

## Co trafia do kwarantanny
Do strefy kwarantanny trafia towar, którego nie wolno wydać do klienta do czasu wyjaśnienia: uszkodzony w transporcie lub magazynie, z niezgodną etykietą, z dostawy z rozbieżnościami oraz zwroty bez numeru RMA.

## Zasady
- Towar w kwarantannie ma w WMS status "zablokowany jakościowo" i nie jest dostępny do kompletacji.
- Każda paleta w kwarantannie ma kartkę z datą przyjęcia, powodem i numerem protokołu.
- Decyzję o dalszym losie towaru (zwolnienie, zwrot do dostawcy, przecena, utylizacja) podejmuje dział jakości w ciągu 5 dni roboczych.

## Zwolnienie z kwarantanny
Towar zwalnia dział jakości w WMS. Po zwolnieniu system generuje zadanie odłożenia do lokacji docelowej zgodnie z zasadami slottingu (SOP-09).
