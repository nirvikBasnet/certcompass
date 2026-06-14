"""Foundry IQ — grounded, permission-aware retrieval with citations.

Local implementation of the Foundry IQ *pattern*: a knowledge base built from the
synthetic documents in data/knowledge, with agentic retrieval that returns chunks plus
citations. A lightweight TF-style keyword scorer is used so the demo runs with zero
external dependencies; the same interface (retrieve -> cited chunks) maps directly onto
a real Foundry IQ knowledge base / Azure AI Search index when an endpoint is configured.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from ..config import KNOWLEDGE_DIR

_WORD = re.compile(r"[a-z0-9\-]+")


def _tokenize(text: str) -> list[str]:
    return _WORD.findall(text.lower())


@dataclass
class Citation:
    source: str  # document filename
    heading: str  # nearest markdown heading
    snippet: str  # the grounded text

    def render(self) -> str:
        return f"[{self.source}#{self.heading}] {self.snippet}"


@dataclass
class Chunk:
    source: str
    heading: str
    text: str
    tokens: list[str] = field(default_factory=list)


class FoundryIQ:
    """A tiny grounded knowledge base over the synthetic markdown documents."""

    def __init__(self, knowledge_dir: Path | None = None):
        self.knowledge_dir = knowledge_dir or KNOWLEDGE_DIR
        self.chunks: list[Chunk] = []
        self._load()

    def _load(self) -> None:
        for md in sorted(self.knowledge_dir.glob("*.md")):
            heading = md.stem
            buffer: list[str] = []

            def flush(h: str, lines: list[str]) -> None:
                body = " ".join(l.strip() for l in lines if l.strip())
                body = body.replace("> SYNTHETIC", "").strip()
                if body:
                    self.chunks.append(
                        Chunk(md.name, h, body, _tokenize(h + " " + body))
                    )

            for line in md.read_text(encoding="utf-8").splitlines():
                m = re.match(r"^#{1,6}\s+(.*)", line)
                if m:
                    flush(heading, buffer)
                    heading = m.group(1).strip()
                    buffer = []
                else:
                    buffer.append(line)
            flush(heading, buffer)

    def retrieve(self, query: str, k: int = 3) -> list[Citation]:
        """Return up to k grounded citations most relevant to the query."""
        q = set(_tokenize(query))
        if not q:
            return []
        scored: list[tuple[float, Chunk]] = []
        for ch in self.chunks:
            overlap = sum(1 for t in ch.tokens if t in q)
            if overlap:
                score = overlap / (len(ch.tokens) ** 0.5)
                scored.append((score, ch))
        scored.sort(key=lambda x: x[0], reverse=True)
        out: list[Citation] = []
        for _, ch in scored[:k]:
            snippet = ch.text if len(ch.text) <= 240 else ch.text[:237] + "..."
            out.append(Citation(ch.source, ch.heading, snippet))
        return out

    def grounded_answer(self, query: str, k: int = 3) -> tuple[str, list[Citation]]:
        """Return a short grounded answer string plus its citations."""
        cites = self.retrieve(query, k=k)
        if not cites:
            return ("No grounded source found for this query.", [])
        answer = " ".join(c.snippet for c in cites[:2])
        return answer, cites


def build_foundry_iq(settings=None):
    """Return the real Foundry IQ knowledge-base client when an Azure AI Search endpoint +
    knowledge base are configured, else the local retriever. The real client itself falls back
    to local on any runtime failure, so callers always get a working grounder."""
    local = FoundryIQ()
    # When the deterministic mock backend is explicitly forced (evals / fully-offline demo),
    # use local grounding too — no live knowledge-base call, so runs stay reproducible.
    if os.getenv("LEARN_AGENT_USE_MOCK", "0") in ("1", "true", "True"):
        return local
    endpoint = getattr(settings, "foundry_search_endpoint", "") if settings else ""
    kb = getattr(settings, "foundry_knowledge_base", "") if settings else ""
    if endpoint and kb:
        from .foundry_remote import RemoteFoundryIQ
        return RemoteFoundryIQ(
            endpoint=endpoint,
            knowledge_base=kb,
            knowledge_source=getattr(settings, "foundry_knowledge_source", ""),
            api_key=getattr(settings, "foundry_search_key", ""),
            source_kind=getattr(settings, "foundry_knowledge_source_kind", ""),
            local_fallback=local,
        )
    return local
