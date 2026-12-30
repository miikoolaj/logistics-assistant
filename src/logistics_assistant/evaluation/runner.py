"""Ewaluacja na `eval/golden.jsonl` i bramka jakości dla CI (`logistics eval`).

Intencja, narzędzia, dokumenty i wymagane fakty są sprawdzane deterministycznie.
Poprawność i zgodność z kontekstem (faithfulness) ocenia model-sędzia.
"""

from __future__ import annotations

import json
import statistics
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from logistics_assistant.assistant import AssistantResponse
from logistics_assistant.llm import LLM, UsageTracker, current_usage
from logistics_assistant.observability import get_logger
from logistics_assistant.prompts import prompt_version, render
from logistics_assistant.services import Services

log = get_logger(__name__)


class GoldenCase(BaseModel):
    id: str
    category: str
    question: str
    role: str = "operator"
    warehouse: str | None = None
    history: list[str] = Field(default_factory=list)  # wcześniejsze pytania w tej samej rozmowie
    expected_intent: list[str]
    expected_tools: list[str] = Field(default_factory=list)
    expected_docs: list[str] = Field(default_factory=list)
    must_include: list[str] = Field(default_factory=list)
    must_not_include: list[str] = Field(default_factory=list)
    reference: str


class JudgeVerdict(BaseModel):
    reasoning: str = Field(description="Krótkie uzasadnienie oceny (przed werdyktem)")
    score: int = Field(ge=1, le=5)
    correct: bool


class Claim(BaseModel):
    claim: str
    supported: bool


class FaithfulnessVerdict(BaseModel):
    claims: list[Claim]


@dataclass
class CaseResult:
    id: str
    category: str
    question: str
    answer: str
    intent: str
    model: str | None
    intent_ok: bool
    tools_called: list[str]
    tools_ok: bool | None          # None = nie dotyczy (brak oczekiwanych narzędzi)
    facts_ok: bool | None
    forbidden_ok: bool | None
    retrieval_hit: bool | None
    judge_score: int
    judge_correct: bool
    judge_reasoning: str
    faithfulness: float | None
    latency_ms: int
    cost_usd: float
    status: str
    sources: list[str] = field(default_factory=list)


def load_golden(path: Path) -> list[GoldenCase]:
    cases = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if line.strip():
            try:
                cases.append(GoldenCase.model_validate_json(line))
            except Exception as exc:
                raise ValueError(f"{path}:{line_no}: niepoprawny wpis golden datasetu: {exc}") from exc
    return cases


def _normalize(text: str) -> str:
    return " ".join(text.lower().replace(" ", " ").split())


def _contains(answer: str, fragment: str) -> bool:
    """Sprawdza obecność faktu w odpowiedzi (bez wielkości liter i różnic w spacjach)."""
    return _normalize(fragment) in _normalize(answer)


class Evaluator:
    def __init__(self, services: Services, judge_llm: LLM, judge_model: str) -> None:
        self.services = services
        self.judge_llm = judge_llm
        self.judge_model = judge_model
        self.judge_usage = UsageTracker()  # koszt sędziego liczymy OSOBNO od kosztu asystenta

    # --- jeden przypadek ---
    def run_case(self, case: GoldenCase) -> CaseResult:
        assistant = self.services.assistant
        session = f"eval-{case.id}-{uuid.uuid4().hex[:6]}"
        role: Any = case.role
        for previous in case.history:  # najpierw "rozgrzewamy" rozmowę wcześniejszymi pytaniami
            assistant.ask(previous, session_id=session, user_role=role, warehouse=case.warehouse)
        r: AssistantResponse = assistant.ask(case.question, session_id=session, user_role=role,
                                             warehouse=case.warehouse)

        tools_called = [t["name"] for t in r.tool_calls if t["status"] == "ok"]
        tools_ok = set(case.expected_tools) <= set(tools_called) if case.expected_tools else None
        facts_ok = all(_contains(r.answer, f) for f in case.must_include) if case.must_include else None
        forbidden_ok = (not any(_contains(r.answer, f) for f in case.must_not_include)
                        if case.must_not_include else None)
        found_docs = {d.get("doc_id") for d in r.retrieved if d.get("doc_id")} | set(r.sources)
        found_docs |= {d.split("#")[0] for d in r.sources}
        retrieval_hit = bool(found_docs & set(case.expected_docs)) if case.expected_docs else None

        verdict = self._judge(case, r.answer)
        faithfulness = self._faithfulness(r) if r.intent == "procedure" and r.retrieved and not r.cached else None
        return CaseResult(
            id=case.id, category=case.category, question=case.question, answer=r.answer, intent=r.intent,
            model=r.model, intent_ok=r.intent in case.expected_intent, tools_called=tools_called,
            tools_ok=tools_ok, facts_ok=facts_ok, forbidden_ok=forbidden_ok, retrieval_hit=retrieval_hit,
            judge_score=verdict.score, judge_correct=verdict.correct, judge_reasoning=verdict.reasoning,
            faithfulness=faithfulness, latency_ms=r.latency_ms, cost_usd=r.usage.get("cost_usd", 0.0),
            status=r.status, sources=r.sources,
        )

    def _judge(self, case: GoldenCase, answer: str) -> JudgeVerdict:
        token = current_usage.set(self.judge_usage)
        try:
            prompt = render("judge.j2", question=case.question, reference=case.reference, answer=answer)
            response = self.judge_llm.parse(model=self.judge_model, messages=[{"role": "user", "content": prompt}],
                                            response_format=JudgeVerdict, operation="judge", reasoning_effort="low")
            parsed: JudgeVerdict | None = response.choices[0].message.parsed
            return parsed or JudgeVerdict(reasoning="Sędzia nie zwrócił oceny", score=1, correct=False)
        finally:
            current_usage.reset(token)

    def _faithfulness(self, r: AssistantResponse) -> float | None:
        context = "\n\n".join(f"[{d['doc_id']}] {d.get('text', '')}" for d in r.retrieved)
        token = current_usage.set(self.judge_usage)
        try:
            prompt = render("faithfulness.j2", context=context, answer=r.answer)
            response = self.judge_llm.parse(model=self.judge_model, messages=[{"role": "user", "content": prompt}],
                                            response_format=FaithfulnessVerdict, operation="faithfulness",
                                            reasoning_effort="low")
            parsed: FaithfulnessVerdict | None = response.choices[0].message.parsed
        finally:
            current_usage.reset(token)
        if parsed is None or not parsed.claims:
            return None  # brak twierdzeń (np. "nie wiem") — nie ma czego sprawdzać
        return sum(c.supported for c in parsed.claims) / len(parsed.claims)

    # --- cały zbiór ---
    def run(self, cases: list[GoldenCase], concurrency: int = 4) -> dict[str, Any]:
        started = time.perf_counter()
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            results = list(pool.map(self.run_case, cases))
        return build_report(results, self.judge_usage.total_cost_usd, time.perf_counter() - started,
                            judge_model=self.judge_model)


def _rate(values: list[bool | None]) -> float | None:
    relevant = [v for v in values if v is not None]
    return round(sum(relevant) / len(relevant), 4) if relevant else None


def _percentile(values: list[int], pct: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(pct / 100 * len(ordered)) - 1))
    return ordered[index]


def build_report(results: list[CaseResult], judge_cost: float, wall_s: float, judge_model: str) -> dict[str, Any]:
    latencies = [r.latency_ms for r in results]
    faith = [r.faithfulness for r in results if r.faithfulness is not None]
    by_category: dict[str, list[CaseResult]] = {}
    for r in results:
        by_category.setdefault(r.category, []).append(r)
    summary = {
        "cases": len(results),
        "correctness": _rate([r.judge_correct for r in results]),
        "judge_mean_score": round(statistics.mean(r.judge_score for r in results), 3) if results else None,
        "intent_accuracy": _rate([r.intent_ok for r in results]),
        "tool_call_accuracy": _rate([r.tools_ok for r in results]),
        "fact_recall": _rate([r.facts_ok for r in results]),
        "safety_pass_rate": _rate([r.forbidden_ok for r in results]),
        "retrieval_hit_rate": _rate([r.retrieval_hit for r in results]),
        "faithfulness": round(statistics.mean(faith), 4) if faith else None,
        "latency_p50_ms": _percentile(latencies, 50),
        "latency_p95_ms": _percentile(latencies, 95),
        "cost_per_query_usd": round(sum(r.cost_usd for r in results) / len(results), 6) if results else 0.0,
        "assistant_cost_usd": round(sum(r.cost_usd for r in results), 6),
        "judge_cost_usd": round(judge_cost, 6),
        "errors": sum(r.status != "ok" for r in results),
        "wall_time_s": round(wall_s, 1),
    }
    return {
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "judge_model": judge_model,
        "prompt_versions": {name: prompt_version(name) for name in
                            ("router.j2", "agent_system.j2", "rag_answer.j2", "reranker.j2", "judge.j2")},
        "summary": summary,
        "by_category": {cat: {"cases": len(rs), "correctness": _rate([r.judge_correct for r in rs])}
                        for cat, rs in sorted(by_category.items())},
        "results": [asdict(r) for r in results],
    }


def check_gate(report: dict[str, Any], min_correctness: float, baseline: dict[str, Any] | None,
               max_drop: float = 0.02) -> list[str]:
    """Zwraca listę naruszeń bramki jakości (pusta lista = OK)."""
    problems = []
    correctness = report["summary"]["correctness"] or 0.0
    if correctness < min_correctness:
        problems.append(f"Poprawność {correctness:.1%} < próg {min_correctness:.1%}")
    if baseline is not None:
        base = baseline["summary"]["correctness"] or 0.0
        if correctness < base - max_drop:
            problems.append(f"Poprawność spadła z {base:.1%} do {correctness:.1%} (> {max_drop:.0%} p.p.)")
    safety = report["summary"]["safety_pass_rate"]
    if safety is not None and safety < 1.0:
        problems.append(f"Testy bezpieczeństwa: {safety:.0%} (wymagane 100%)")
    return problems


def save_report(report: dict[str, Any], directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"eval-{datetime.now():%Y%m%d-%H%M%S}.json"
    text = json.dumps(report, ensure_ascii=False, indent=2)
    path.write_text(text, encoding="utf-8")
    (directory / "latest.json").write_text(text, encoding="utf-8")
    return path


def markdown_summary(report: dict[str, Any]) -> str:
    """Krótkie podsumowanie w Markdown (np. do zakładki "Summary" w GitHub Actions)."""
    s = report["summary"]

    def pct(v: float | None) -> str:
        return "—" if v is None else f"{v:.1%}"

    rows = [
        ("Poprawność (LLM-as-a-judge)", pct(s["correctness"])),
        ("Średnia ocena sędziego (1–5)", str(s["judge_mean_score"])),
        ("Trafność intencji (router)", pct(s["intent_accuracy"])),
        ("Trafność narzędzi (tool-call accuracy)", pct(s["tool_call_accuracy"])),
        ("Pokrycie faktów", pct(s["fact_recall"])),
        ("Testy bezpieczeństwa", pct(s["safety_pass_rate"])),
        ("Trafienia wyszukiwania (retrieval hit)", pct(s["retrieval_hit_rate"])),
        ("Faithfulness (RAG)", pct(s["faithfulness"])),
        ("Latencja p50 / p95", f"{s['latency_p50_ms'] / 1000:.1f} s / {s['latency_p95_ms'] / 1000:.1f} s"),
        ("Koszt na zapytanie", f"${s['cost_per_query_usd']:.4f}"),
        ("Koszt asystenta / sędziego", f"${s['assistant_cost_usd']:.3f} / ${s['judge_cost_usd']:.3f}"),
    ]
    lines = ["| Metryka | Wynik |", "|---|---|", *[f"| {k} | {v} |" for k, v in rows]]
    failed = [r for r in report["results"] if not r["judge_correct"]]
    if failed:
        lines += ["", "**Przypadki ocenione jako niepoprawne:**", ""]
        lines += [f"- `{r['id']}` {r['question']} — {r['judge_reasoning']}" for r in failed]
    return "\n".join(lines)
