# Architektura

## Części systemu

```mermaid
flowchart LR
    U[Użytkownik<br/>przeglądarka / terminal] -->|POST /v1/chat| API[REST API<br/>FastAPI]
    C[Klient MCP<br/>np. Claude Code] -->|MCP| MCP[Serwer MCP]
    API --> A[Asystent<br/>orkiestrator]
    A --> R[Router<br/>gpt-5.6-luna]
    A --> AG[Agent z narzędziami<br/>luna / terra]
    A --> RAG[RAG: hybrid search<br/>+ reranker + odpowiedź]
    A <--> RD[(Redis<br/>historia, cache)]
    AG --> T[Narzędzia<br/>tools.py]
    MCP --> T
    T --> DB[(PostgreSQL<br/>widoki assistant.*<br/>konto read-only)]
    T --> RAG
    RAG --> V[(pgvector<br/>rag.chunks)]
    API -->|POST /v1/jobs| MQ[[RabbitMQ]]
    MQ --> W[Worker]
    W --> ING[Indeksowanie<br/>dokumentów]
    ING --> V
    W --> RD
```

| Część | Plik | Rola |
|---|---|---|
| REST API | `src/logistics_assistant/api/app.py` | wejście HTTP, walidacja, czat w przeglądarce, `/health`, `/metrics` |
| Asystent (orkiestrator) | `src/logistics_assistant/assistant.py` | prowadzi pytanie przez router → RAG albo agent → historia |
| Router | `src/logistics_assistant/agent/router.py` | tani model klasyfikuje pytanie i wybiera ścieżkę |
| Agent | `src/logistics_assistant/agent/agent.py` | pętla "model ↔ narzędzia" z limitem kroków |
| Narzędzia | `src/logistics_assistant/agent/tools.py` | walidowane funkcje: stany, zamówienia, dostawy, dokumentacja |
| Repozytorium | `src/logistics_assistant/db/repository.py` | jedyne miejsce z SQL-em (gotowe, sparametryzowane zapytania) |
| RAG | `src/logistics_assistant/rag/` | chunking, embeddingi, pgvector, BM25, RRF, reranker, odpowiedź |
| Cache i historia | `cache.py`, `history.py` | Redis: pamięć rozmowy i cache semantyczny |
| Serwer MCP | `src/logistics_assistant/mcp_server.py` | te same narzędzia dla dowolnego klienta MCP |
| Zadania w tle | `src/logistics_assistant/jobs/` | RabbitMQ + worker + statusy w Redisie |
| Ewaluacja | `src/logistics_assistant/evaluation/runner.py` | golden dataset, LLM-as-a-judge, bramka jakości |
| Obserwowalność | `src/logistics_assistant/observability.py` | logi JSON, ślady OpenTelemetry, metryki Prometheus |
| Składanie całości | `src/logistics_assistant/services.py` | tworzy wszystkie obiekty i łączy je ze sobą |

## Droga jednego pytania

Przykład: kierownik zmiany pyta **"Dlaczego zamówienie 4471 nie zostało skompletowane?"**.

```mermaid
sequenceDiagram
    autonumber
    participant U as Użytkownik
    participant API as API
    participant AS as Asystent
    participant R as Router (luna)
    participant AG as Agent (terra)
    participant T as Narzędzia
    participant DB as PostgreSQL
    U->>API: POST /v1/chat {"message": "..."}
    API->>AS: ask(pytanie, sesja, rola)
    AS->>AS: historia rozmowy z Redisa
    AS->>R: sklasyfikuj (structured output)
    R-->>AS: intent=data, complexity=complex
    AS->>AG: uruchom agenta (model terra, bo "complex")
    AG->>T: get_order_status(4471)
    T->>T: walidacja argumentów (Pydantic)
    T->>DB: SELECT … FROM assistant.v_orders / v_order_lines
    DB-->>T: wstrzymane, brak 8 szt., lokacja B-03-12-2 zablokowana
    T-->>AG: wynik (dane osobowe zamaskowane)
    AG->>T: search_procedures("co zrobić przy braku towaru…")
    T-->>AG: fragmenty SOP-03
    AG-->>AS: odpowiedź + źródła (structured output)
    AS->>AS: zapis historii, metryki, logi z trace_id
    AS-->>API: odpowiedź + intencja, model, koszt, czas, trace_id
    API-->>U: JSON
```

Kolejne kroki:

1. **API** sprawdza dane wejściowe (pusty tekst, nieznana rola → błąd 422) i otwiera
   *span* śladu — od teraz wszystko ma wspólny `trace_id`.
2. **Asystent** pobiera ostatnie wiadomości rozmowy (żeby rozumieć pytania typu
   "a w WRO1?").
3. **Router** (najtańszy model) zwraca JSON: intencję, złożoność i pytanie
   przepisane na samodzielne. Kosztuje ułamek centa i trwa ~1 s.
4. W zależności od intencji:
   * `smalltalk` / `out_of_scope` → odpowiedź od routera, koniec (najtaniej),
   * `procedure` → RAG: cache semantyczny → wyszukiwanie hybrydowe → reranker → odpowiedź ze źródłami,
   * `data` → agent. Złożoność decyduje o modelu: `simple` → `gpt-5.6-luna`, `complex` → `gpt-5.6-terra`.
5. **Agent** woła narzędzia, aż zbierze dane (maks. 5 rund), i zwraca odpowiedź
   w ustalonym formacie (`answer`, `sources`).
6. **Asystent** zapisuje rozmowę, aktualizuje metryki i zwraca odpowiedź
   z danymi diagnostycznymi (intencja, model, narzędzia, tokeny, koszt, czas).

## Decyzje projektowe

| Decyzja | Dlaczego | Alternatywa i koszt alternatywy |
|---|---|---|
| **Model nie pisze SQL** — tylko gotowe narzędzia | bezpieczeństwo (brak SQL injection, brak dostępu do danych osobowych), przewidywalność, testowalność | text-to-SQL: elastyczniejsze, ale trudne do zabezpieczenia i oceny |
| **Router przed agentem** | 1/3 pytań to procedury lub small talk — nie potrzebują agenta; tani model obsługuje klasyfikację | jeden duży agent do wszystkiego: prościej, ale drożej i wolniej |
| **Model routing** (luna/terra) | proste pytania (1 narzędzie) obsługuje model ~10× tańszy | zawsze mocny model: lepsza jakość brzegowych przypadków, wyższy koszt |
| **PostgreSQL + pgvector** zamiast osobnej bazy wektorowej | jedna baza, transakcje, filtry SQL na metadanych, znane narzędzia | Qdrant/Weaviate/Pinecone: lepsze przy milionach wektorów, ale kolejny system do utrzymania |
| **Hybrid search** (wektory + BM25) | wektory łapią parafrazy, BM25 kody ("E-214") | tylko wektory: gubi kody i numery (pomiar w [rag.md](rag.md)) |
| **Reranker jako LLM** | brak GPU i PyTorcha, jedna linijka zmiany na cross-encoder | lokalny cross-encoder: szybszy i tańszy przy dużym ruchu, ale wymaga modelu i zasobów |
| **Kod synchroniczny** (bez `async`) | prostszy kod; FastAPI i tak uruchamia `def` w puli wątków | `async`: lepsza skalowalność przy tysiącach równoległych połączeń |
| **Chat Completions API** | stabilne, dobrze znane; structured output + narzędzia w jednym wywołaniu | Responses API: nowsze, wbudowane narzędzia, stan po stronie OpenAI |
| **Prompty w plikach Jinja2 z wersją** | historia zmian w gicie, wersja w logach i raportach ewaluacji | prompty w kodzie: trudniej śledzić, co się zmieniło |

## Co działa bez czego (odporność)

* **Redis niedostępny** → historia i cache działają w pamięci procesu (ostrzeżenie w logach).
* **Reranker zawiedzie** → zostaje kolejność z RRF (odpowiedź nadal powstaje).
* **API OpenAI niedostępne** → użytkownik dostaje komunikat "Usługa AI jest chwilowo niedostępna"
  z `trace_id`, a SDK wcześniej samo ponawia żądania (3 razy z rosnącym opóźnieniem).
* **RabbitMQ niedostępny** → `POST /v1/jobs` zwraca 503; czat działa dalej.
* **Baza niedostępna** → `/ready` zwraca 503, więc Kubernetes/load balancer przestaje kierować ruch.
