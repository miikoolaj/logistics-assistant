from pathlib import Path

import pytest

from logistics_assistant.config import PROJECT_ROOT
from logistics_assistant.rag.chunking import (
    SourceDocument,
    chunk_document,
    count_tokens,
    load_document,
    load_documents,
    split_sections,
)

DOC = """---
doc_id: TEST-01
title: Dokument testowy
doc_type: SOP
access_level: internal
warehouse: WRO1
---
# Dokument testowy

## Pierwsza sekcja
Pierwsze zdanie. Drugie zdanie.

## Druga sekcja
### Podsekcja
- punkt pierwszy
- punkt drugi
"""


def _write(tmp_path: Path, text: str = DOC) -> Path:
    path = tmp_path / "test.md"
    path.write_text(text, encoding="utf-8")
    return path


def test_load_document_reads_front_matter(tmp_path: Path) -> None:
    doc = load_document(_write(tmp_path))
    assert (doc.doc_id, doc.title, doc.access_level, doc.warehouse) == ("TEST-01", "Dokument testowy", "internal",
                                                                         "WRO1")
    assert doc.body.startswith("# Dokument testowy")


def test_missing_front_matter_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="nagłówka YAML"):
        load_document(_write(tmp_path, "# Bez metadanych"))


def test_content_hash_changes_with_content() -> None:
    a = SourceDocument("D", "T", "SOP", "ALL", "public", "x.md", "treść A")
    b = SourceDocument("D", "T", "SOP", "ALL", "public", "x.md", "treść B")
    assert a.content_hash != b.content_hash


def test_split_sections_builds_heading_path() -> None:
    sections = split_sections(load_document_body())
    assert [s for s, _ in sections] == ["Pierwsza sekcja", "Druga sekcja > Podsekcja"]


def load_document_body() -> str:
    return DOC.split("---\n", 2)[2]


def test_chunks_have_context_header_and_respect_size(tmp_path: Path) -> None:
    doc = load_document(_write(tmp_path))
    chunks = chunk_document(doc, chunk_size=350, overlap=60)
    assert len(chunks) == 2
    assert chunks[0].content.startswith("Dokument: Dokument testowy [TEST-01]\nSekcja: Pierwsza sekcja")
    assert "Pierwsze zdanie. Drugie zdanie." in chunks[0].content  # zdania akapitu łączone spacją
    assert "- punkt pierwszy\n- punkt drugi" in chunks[1].content   # elementy listy w osobnych liniach


def test_long_section_is_split_with_overlap() -> None:
    sentences = " ".join(f"To jest zdanie numer {i} o kompletacji towaru w magazynie." for i in range(60))
    doc = SourceDocument("LONG", "Długi", "SOP", "ALL", "public", "x.md", f"## Sekcja\n{sentences}")
    chunks = chunk_document(doc, chunk_size=120, overlap=30)
    assert len(chunks) > 3
    assert all(c.token_count <= 120 for c in chunks)
    # Zakładka: ostatnie zdanie fragmentu N pojawia się na początku fragmentu N+1.
    last_sentence = chunks[0].content.split("\n\n", 1)[1].split(". ")[-1]
    assert last_sentence.rstrip(".") in chunks[1].content


def test_overlap_must_be_smaller_than_chunk() -> None:
    doc = SourceDocument("X", "X", "SOP", "ALL", "public", "x.md", "tekst")
    with pytest.raises(ValueError):
        chunk_document(doc, chunk_size=50, overlap=50)


def test_real_knowledge_base_loads_and_chunks() -> None:
    docs = load_documents(PROJECT_ROOT / "data" / "procedures")
    assert len(docs) >= 20
    assert len({d.doc_id for d in docs}) == len(docs)
    for doc in docs:
        for chunk in chunk_document(doc):
            assert count_tokens(chunk.content) <= 350
