# Logistics Assistant

[English version](README.md)

Asystent AI dla kierowników zmiany w magazynie. Odpowiada na pytania o dane (stany, lokacje, zamówienia, dostawy) i o procedury, podaje źródła i ma dostęp tylko do odczytu.

Pytania o dane trafiają do agenta z narzędziami SQL, a pytania o procedury do RAG z wyszukiwaniem hybrydowym. Jakość mierzy stały zestaw 33 pytań. Dane, firmy i osoby są fikcyjne.

Decyzje projektowe i ograniczenia opisuje [README po angielsku](README.md).

## Uruchomienie

Potrzebne: Docker, Python 3.12 lub nowszy i klucz API OpenAI.

```bash
python3 -m venv .venv
.venv/bin/pip install -c requirements.lock -e ".[dev]"

cp .env.example .env            # wpisz OPENAI_API_KEY
docker compose up -d --wait
.venv/bin/logistics setup       # dane i indeks dokumentów, poniżej $0,001
.venv/bin/logistics api         # http://localhost:8000
```

Przykładowe pytania:

- Dlaczego zamówienie 4471 nie zostało skompletowane?
- Ile wolnych lokacji paletowych ma strefa B w KRK1?
- Co oznacza błąd E-214 na skanerze?
- Ile nadgodzin można zlecić w Black Friday? (jako operator, potem jako kierownik)
- Odblokuj lokację B-03-12-2.

## Wyniki

Zapisana ewaluacja z 8 października 2026 ([`eval/baseline.json`](eval/baseline.json)):

| Metryka | Wynik |
|---|---|
| Poprawne odpowiedzi | 32 z 33 (97,0%) |
| Twierdzenia poparte kontekstem | średnio 92,9% (14 odpowiedzi) |
| Czas odpowiedzi, mediana / 95. percentyl | 4,8 s / 6,3 s |
| Szacowany koszt pytania | $0,0018 |

Na tych samych pytaniach system był poprawiany, więc nie jest to niezależny zbiór testowy.

## Dokumentacja

- [Architektura](docs/architektura.md)
- [Baza danych](docs/baza-danych.md)
- [RAG](docs/rag.md)
- [Ewaluacja](docs/ewaluacja.md)
- [Bezpieczeństwo](docs/bezpieczenstwo.md)
