"""Wczytywanie dokumentów i podział na fragmenty.

Fragment nie przekracza granicy sekcji Markdown, ma limit w tokenach i zakładkę
z ostatnich zdań poprzedniego. Na początku dostaje tytuł dokumentu i sekcji, bo
zdanie "Maksymalny czas wynosi 4 godziny" bez nich nic nie znaczy.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import tiktoken
import yaml

# Kodowanie tokenizera używane przez modele GPT-4o/GPT-5 (o200k_base).
_ENCODING_NAME = "o200k_base"


@lru_cache
def _encoding() -> tiktoken.Encoding:
    return tiktoken.get_encoding(_ENCODING_NAME)


def count_tokens(text: str) -> int:
    return len(_encoding().encode(text))


@dataclass
class SourceDocument:
    """Dokument źródłowy z metadanymi (z nagłówka YAML pliku .md)."""

    doc_id: str
    title: str
    doc_type: str
    warehouse: str          # "ALL" albo kod magazynu, którego dotyczy dokument
    access_level: str       # "public" (każdy) albo "internal" (tylko kierownicy)
    source_path: str
    body: str
    content_hash: str = field(init=False)

    def __post_init__(self) -> None:
        # Skrót SHA-256 treści i metadanych: jeśli się nie zmienił, nie liczymy
        # embeddingów ponownie (reindeksacja przyrostowa).
        payload = f"{self.title}|{self.doc_type}|{self.warehouse}|{self.access_level}|{self.body}"
        self.content_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass
class Chunk:
    doc_id: str
    chunk_index: int
    section: str
    content: str            # tekst z nagłówkiem kontekstowym (to embedujemy i pokazujemy modelowi)
    token_count: int


_FRONT_MATTER = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)


def load_document(path: Path) -> SourceDocument:
    """Wczytuje plik Markdown z nagłówkiem YAML (front matter) między liniami ---."""
    raw = path.read_text(encoding="utf-8")
    match = _FRONT_MATTER.match(raw)
    if not match:
        raise ValueError(f"{path}: brak nagłówka YAML (--- ... ---) z metadanymi dokumentu")
    meta = yaml.safe_load(match.group(1)) or {}
    missing = {"doc_id", "title", "doc_type"} - meta.keys()
    if missing:
        raise ValueError(f"{path}: brak pól w nagłówku: {sorted(missing)}")
    access = meta.get("access_level", "public")
    if access not in ("public", "internal"):
        raise ValueError(f"{path}: access_level musi być 'public' albo 'internal'")
    return SourceDocument(
        doc_id=str(meta["doc_id"]),
        title=str(meta["title"]),
        doc_type=str(meta["doc_type"]),
        warehouse=str(meta.get("warehouse", "ALL")),
        access_level=access,
        source_path=path.name,
        body=raw[match.end():].strip(),
    )


def load_documents(directory: Path) -> list[SourceDocument]:
    docs = [load_document(p) for p in sorted(directory.glob("*.md"))]
    ids = [d.doc_id for d in docs]
    duplicates = {i for i in ids if ids.count(i) > 1}
    if duplicates:
        raise ValueError(f"Powtórzone doc_id: {sorted(duplicates)}")
    return docs


# --- dzielenie na sekcje i zdania ---

_HEADING = re.compile(r"^(#{1,4})\s+(.*)$")
# Koniec zdania: . ! ? po którym jest spacja i wielka litera/cyfra/cudzysłów.
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-ZĄĆĘŁŃÓŚŹŻ0-9„\"(])")


def split_sections(body: str) -> list[tuple[str, str]]:
    """Zwraca listę (ścieżka nagłówków, tekst sekcji), np. ('Blokada lokacji > Czas trwania', '...')."""
    sections: list[tuple[str, str]] = []
    path: list[str] = []
    buffer: list[str] = []

    def flush() -> None:
        text = "\n".join(buffer).strip()
        if text:
            sections.append((" > ".join(path), text))
        buffer.clear()

    for line in body.splitlines():
        heading = _HEADING.match(line)
        if heading:
            flush()
            level = len(heading.group(1))
            # Nagłówek poziomu 1 to zwykle tytuł dokumentu — nie dublujemy go w ścieżce.
            path = path[: max(level - 2, 0)]
            if level > 1:
                path.append(heading.group(2).strip())
        else:
            buffer.append(line)
    flush()
    return sections


# Jednostka podziału: (zdanie, czy zaczyna nową linię). Zapamiętujemy, gdzie były
# nowe linie (akapity, elementy list, wiersze tabel), żeby po złożeniu fragmentu
# zachować oryginalny układ tekstu.
Unit = tuple[str, bool]


def _split_units(text: str) -> list[Unit]:
    units: list[Unit] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        sentences = [s.strip() for s in _SENTENCE_SPLIT.split(line) if s.strip()]
        units.extend((sentence, i == 0) for i, sentence in enumerate(sentences))
    return units


def _split_long(sentence: str, max_tokens: int) -> list[str]:
    """Awaryjnie tnie bardzo długie "zdanie" (np. tabelę bez kropek) po tokenach."""
    enc = _encoding()
    tokens = enc.encode(sentence)
    return [enc.decode(tokens[i : i + max_tokens]) for i in range(0, len(tokens), max_tokens)]


def chunk_document(doc: SourceDocument, chunk_size: int = 350, overlap: int = 60) -> list[Chunk]:
    """Dzieli dokument na fragmenty (patrz opis modułu)."""
    if overlap >= chunk_size:
        raise ValueError("overlap musi być mniejszy niż chunk_size")
    chunks: list[Chunk] = []
    for section, text in split_sections(doc.body):
        header = f"Dokument: {doc.title} [{doc.doc_id}]" + (f"\nSekcja: {section}" if section else "")
        budget = chunk_size - count_tokens(header) - 2  # miejsce na tekst po odjęciu nagłówka
        units: list[Unit] = []
        for sentence, new_line in _split_units(text):
            if count_tokens(sentence) > budget:
                parts = _split_long(sentence, budget)
                units.extend((part, new_line and i == 0) for i, part in enumerate(parts))
            else:
                units.append((sentence, new_line))

        current: list[Unit] = []
        current_tokens = 0
        for unit in units:
            n = count_tokens(unit[0]) + 1
            if current and current_tokens + n > budget:
                chunks.append(_make_chunk(doc, len(chunks), section, header, current))
                # Zakładka: przenosimy ostatnie zdania, dopóki mieszczą się w `overlap` tokenów.
                carry: list[Unit] = []
                carry_tokens = 0
                for prev in reversed(current):
                    t = count_tokens(prev[0]) + 1
                    if carry_tokens + t > overlap:
                        break
                    carry.insert(0, prev)
                    carry_tokens += t
                current, current_tokens = carry, carry_tokens
            current.append(unit)
            current_tokens += n
        if current:
            chunks.append(_make_chunk(doc, len(chunks), section, header, current))
    return chunks


def _make_chunk(doc: SourceDocument, index: int, section: str, header: str, units: list[Unit]) -> Chunk:
    text = ""
    for i, (sentence, new_line) in enumerate(units):
        text += ("" if i == 0 else "\n" if new_line else " ") + sentence
    content = header + "\n\n" + text
    return Chunk(doc_id=doc.doc_id, chunk_index=index, section=section, content=content,
                 token_count=count_tokens(content))
