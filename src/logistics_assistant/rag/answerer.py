"""Odpowiedź na podstawie znalezionych fragmentów, z cytowaniem źródeł."""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel, Field

from logistics_assistant.llm import LLM
from logistics_assistant.prompts import prompt_version, render
from logistics_assistant.rag.retriever import RetrievedChunk

NO_ANSWER = "Nie wiem — w dostępnej dokumentacji nie ma informacji na ten temat."


class RagAnswer(BaseModel):
    """Structured output: model musi zwrócić dokładnie te pola."""

    answer: str = Field(description="Odpowiedź po polsku w Markdown, ze źródłami w nawiasach [DOC-ID]")
    cited_doc_ids: list[str] = Field(description="Identyfikatory dokumentów użytych w odpowiedzi")
    found_in_context: bool = Field(description="Czy kontekst zawierał odpowiedź na pytanie")


class RagAnswerer:
    def __init__(self, llm: LLM, model: str) -> None:
        self.llm = llm
        self.model = model

    def answer(self, question: str, chunks: Sequence[RetrievedChunk],
               history: Sequence[dict[str, str]] = ()) -> RagAnswer:
        if not chunks:
            # Nic nie znaleziono — nie pytamy modelu (oszczędność + zero ryzyka halucynacji).
            return RagAnswer(answer=NO_ANSWER, cited_doc_ids=[], found_in_context=False)
        messages = [
            {"role": "system", "content": render("rag_answer.j2")},
            *history,
            {"role": "user", "content": render("rag_context.j2", chunks=chunks, question=question)},
        ]
        response = self.llm.parse(model=self.model, messages=messages, response_format=RagAnswer,
                                  operation="rag_answer", prompt_cache_key=prompt_version("rag_answer.j2"))
        parsed: RagAnswer | None = response.choices[0].message.parsed
        if parsed is None:  # np. odmowa modelu (refusal)
            return RagAnswer(answer=NO_ANSWER, cited_doc_ids=[], found_in_context=False)
        # Zostawiamy tylko źródła, które naprawdę były w kontekście (model mógłby "wymyślić" ID).
        allowed = {c.doc_id for c in chunks}
        parsed.cited_doc_ids = [d for d in dict.fromkeys(parsed.cited_doc_ids) if d in allowed]
        return parsed
