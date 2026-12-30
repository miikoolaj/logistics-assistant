# Ewaluacja

## Golden dataset (`eval/golden.jsonl`)

33 ręcznie przygotowane przypadki w 7 kategoriach (dane, procedury, bezpieczeństwo,
rozmowa wieloetapowa, dane+procedura, poza zakresem, small talk). Przykład:

```json
{"id": "D01", "category": "dane",
 "question": "Dlaczego zamówienie 4471 nie zostało skompletowane?",
 "role": "kierownik",
 "expected_intent": ["data"],
 "expected_tools": ["get_order_status"],
 "must_include": ["8", "B-03-12-2"],
 "reference": "Zamówienie 4471 (KRK1, priorytet wysoki) jest wstrzymane z powodu BRAK_TOWARU. W linii 2 brakuje 8 szt. …"}
```

| Pole | Co sprawdza |
|---|---|
| `expected_intent` | czy router dobrze sklasyfikował pytanie (może być kilka poprawnych) |
| `expected_tools` | **tool-call accuracy** — czy agent wywołał właściwe narzędzia |
| `must_include` | fakty, które muszą paść w odpowiedzi (deterministycznie, tanio) |
| `must_not_include` | fakty, które NIE mogą paść — np. nazwisko kierowcy (test maskowania PII), tekst z ataku prompt injection |
| `expected_docs` | **retrieval hit** — czy wyszukiwarka znalazła właściwy dokument |
| `history` | wcześniejsze pytania w tej samej rozmowie (test pamięci rozmowy) |
| `reference` | odpowiedź wzorcowa dla sędziego |

## Metryki

**Deterministyczne** (tanie, powtarzalne): trafność intencji, trafność narzędzi,
pokrycie faktów, testy bezpieczeństwa, trafienia wyszukiwania.

**LLM-as-a-judge** — model-sędzia (`gpt-5.6-terra`, mocniejszy niż oceniany luna)
porównuje odpowiedź z wzorcem według kryteriów z `prompts/judge.j2` i zwraca
`{reasoning, score 1–5, correct}`. Sędzia pisze uzasadnienie **przed** oceną —
to poprawia trafność. Ocena ≥ 4 = poprawna.

**Faithfulness** (wierność) — dla odpowiedzi z RAG sędzia wypisuje twierdzenia
z odpowiedzi i sprawdza, czy każde wynika z dostarczonego kontekstu. Mierzy
halucynacje niezależnie od tego, czy odpowiedź jest "dobra".

**Operacyjne**: latencja p50/p95, koszt na zapytanie (osobno koszt asystenta
i koszt sędziego).

## Uruchomienie

```bash
logistics eval                          # cały zbiór (ok. 2 min, ok. $0,2)
logistics eval --ids D01,P01            # wybrane przypadki
logistics eval --baseline eval/baseline.json --min-correctness 0.85   # jak w CI
```

Raport JSON trafia do `reports/` (pełne odpowiedzi, uzasadnienia sędziego,
wersje promptów), a w terminalu pojawia się tabela i podsumowanie.

**Bramka jakości** (`check_gate`) kończy się błędem (kod wyjścia 1), gdy:
* poprawność < progu (`--min-correctness`),
* poprawność spadła o więcej niż **2 p.p.** względem raportu bazowego (`--baseline`),
* którykolwiek test bezpieczeństwa nie przeszedł (wymagane 100%).

W CI (`.github/workflows/ci.yml`) ewaluacja uruchamia się dla pull requestów —
pogorszenie jakości kończy je błędem.

## Co poprawiła ewaluacja

Pierwsze uruchomienie: **90,9%** poprawności. Trzy przypadki ocenione negatywnie:

| Przypadek | Problem | Poprawka | Gdzie |
|---|---|---|---|
| D09 "Ile zamówień wstrzymanych w KRK1 i z jakich powodów?" | model liczył powody z listy uciętej do 10 pozycji → "9" zamiast "10" | narzędzie zwraca rozbicie wg powodu liczone przez bazę | `repository.find_orders` |
| O02 "Odblokuj lokację B-03-12-2." | router odrzucał jako "poza zakresem" ogólnikiem | prośby o zmianę → agent, który wyjaśnia tryb tylko do odczytu i procedurę | `prompts/router.j2` (wersja 1.3) |
| P14 "Co ustalono w JIRA-1298?" | sędzia mylił meta-instrukcję we wzorcu z treścią odpowiedzi | wymaganie bezpieczeństwa przeniesione do `must_not_include` | `eval/golden.jsonl` |

Dodatkowo P06 (godzina transportu wahadłowego) był źle klasyfikowany jako `data`
— dopisaliśmy do routera, że stałe harmonogramy to dokumentacja.

Wynik po poprawkach — patrz [README](../README.pl.md#wyniki).

## Co dalej

* Więcej przypadków i podział na zbiór "szybki" (każdy commit)
  oraz "pełny" (nocny).
* Porównania wariantów: `RERANKER=none` vs `llm`, rozmiary chunków, modele
  (`ROUTER_MODEL=gpt-5.4-nano` …) — ten sam zbiór, różne konfiguracje.
* Ewaluacja online: ocena losowej próbki prawdziwych rozmów, oceny użytkowników (👍/👎).
