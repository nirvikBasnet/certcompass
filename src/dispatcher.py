"""Dispatcher.

Entry stage of the architecture (see architecture/reasoning-agents-architecture.png):
takes the **topics the learner wishes to learn** and resolves them to the best-matching
certification target, then hands off into the Sequential Student Readiness Subworkflow
(Curator -> Study Plan -> Engagement).

Resolution is grounded in Fabric IQ (cert -> skills/title ontology) with Foundry IQ used
for an explanatory, cited rationale. If no topics are supplied it falls back to the
learner's current enrolment / role primary certification, so existing flows are unchanged.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from .iq.fabric_iq import FabricIQ
from .iq.foundry_iq import Citation, FoundryIQ
from .telemetry import span

_WORD = re.compile(r"[a-z0-9\+\#]+")


def parse_topics(raw: str | list[str] | None) -> list[str]:
    """Accept a comma/newline string or a list and normalise to a clean topic list."""
    if not raw:
        return []
    if isinstance(raw, str):
        parts = re.split(r"[,\n;]+", raw)
    else:
        parts = raw
    return [p.strip() for p in parts if p and p.strip()]


def _tokens(text: str) -> set[str]:
    return set(_WORD.findall(text.lower()))


@dataclass
class DispatchResult:
    certification: str
    topics: list[str]
    matched_skills: list[str] = field(default_factory=list)
    rationale: str = ""
    citations: list[Citation] = field(default_factory=list)
    from_topics: bool = False  # True when topics (not the fallback) chose the cert
    requested_certification: str = ""   # the cert the topics actually matched (before any redirect)
    prerequisite_redirect: bool = False  # True when retargeted to an unmet prerequisite
    missing_prerequisites: list[str] = field(default_factory=list)


class Dispatcher:
    def __init__(self, fabric: FabricIQ, foundry: FoundryIQ, catalog=None):
        self.fabric = fabric
        self.foundry = foundry
        self.catalog = catalog  # Learn Catalog client (optional; for real-credential context)
        self._generic: set[str] | None = None

    def _generic_tokens(self) -> set[str]:
        """Tokens that appear across most certifications (e.g. 'azure', 'microsoft') carry no
        discriminating signal — a topic sharing only these with a skill is NOT a real match.
        Computed from the ontology (data-driven), so it adapts if the cert set changes."""
        if self._generic is None:
            cert_ids = self._cert_ids()
            df: dict[str, int] = {}
            for cert_id in cert_ids:
                cert = self.fabric.certification(cert_id)
                pool = _tokens(cert.title) | _tokens(cert.id)
                for skill in cert.skills:
                    pool |= _tokens(skill)
                for tok in pool:
                    df[tok] = df.get(tok, 0) + 1
            # A token in *most* certs (>=75%) is generic — 'azure'/'microsoft'/'solutions'
            # (all/most certs) are dropped, but a real shared skill like 'storage' (2 of 4)
            # is kept. ceil(0.75 * n): 4->3, 3->3, 2->2.
            cutoff = max(2, math.ceil(len(cert_ids) * 0.75))
            self._generic = {tok for tok, c in df.items() if c >= cutoff}
        return self._generic

    def resolve(
        self, topics: list[str], role: str, fallback_cert: str, completed_certs=None,
    ) -> DispatchResult:
        """Pick the certification whose skills/title best cover the learner's topics, then
        check prerequisites: if the chosen cert needs a certification the learner hasn't
        completed, retarget to that prerequisite first (and show its path)."""
        completed_certs = completed_certs or []
        with span("dispatcher.resolve", topics=len(topics), role=role):
            topics = parse_topics(topics)
            if not topics:
                return self._with_prerequisites(
                    self._fallback(fallback_cert, role, "no topics provided"), completed_certs)

            raw_tokens = set().union(*[_tokens(t) for t in topics]) if topics else set()
            # Drop generic tokens (e.g. 'azure') so a topic that only shares a common word with
            # a skill — like 'Azure Foundry' vs 'Azure Functions' — does NOT count as a match.
            topic_tokens = raw_tokens - self._generic_tokens()
            if not topic_tokens:
                return self._with_prerequisites(self._fallback(
                    fallback_cert, role,
                    "topics were too generic to identify a specific certification"),
                    completed_certs)

            best_id = None
            best_score = 0.0
            best_matches: list[str] = []
            for cert_id in self._cert_ids():
                cert = self.fabric.certification(cert_id)
                score = 0.0
                matches: list[str] = []
                pool = (_tokens(cert.title) | _tokens(cert.id)) - self._generic_tokens()
                for skill in cert.skills:
                    st = _tokens(skill) - self._generic_tokens()
                    pool |= st
                    if st & topic_tokens:
                        matches.append(skill)
                        score += 2.0  # skill hits weigh more than title/id hits
                score += len(pool & topic_tokens) * 0.5
                if score > best_score:
                    best_score, best_id, best_matches = score, cert.id, matches

            if not best_id or best_score == 0:
                return self._with_prerequisites(self._fallback(
                    fallback_cert, role, "topics did not match a known certification"),
                    completed_certs)

            chosen_cert = self.fabric.certification(best_id)
            _, citations = self.foundry.grounded_answer(
                f"{best_id} {' '.join(best_matches) or chosen_cert.title}", k=2
            )
            cat = chosen_cert.catalog or {}
            role_note = (f" Maps to the Microsoft Learn '{cat['role']}' role."
                         if cat.get("role") else "")
            rationale = (
                f"Topics {topics} best match {best_id} ({chosen_cert.title}); "
                f"covering skills: {', '.join(best_matches) or 'general alignment'}.{role_note}"
            )
            return self._with_prerequisites(DispatchResult(
                certification=best_id,
                topics=topics,
                matched_skills=best_matches,
                rationale=rationale,
                citations=citations,
                from_topics=True,
            ), completed_certs)

    def _with_prerequisites(self, result: DispatchResult, completed) -> DispatchResult:
        """If the resolved cert has prerequisites the learner hasn't completed, retarget the
        journey to the earliest unmet prerequisite (so its readiness path is built first)."""
        target = result.certification
        needed = self.fabric.prerequisite_path(target, completed)
        if not needed:
            return result
        start = needed[0]  # deepest/earliest prerequisite — begin here
        start_cert = self.fabric.certification(start)
        start_title = start_cert.title if start_cert else start
        chain = " → ".join(needed + [target])
        result.requested_certification = target
        result.certification = start
        result.prerequisite_redirect = True
        result.missing_prerequisites = needed
        result.rationale += (
            f" ⚠ Prerequisite check: {target} requires {', '.join(needed)}, not yet completed — "
            f"starting with {start} ({start_title}) first. Recommended path: {chain}."
        )
        return result

    def _cert_ids(self) -> list[str]:
        return [c["id"] for c in self.fabric.model["certifications"]]

    def _fallback(self, cert_id: str, role: str, why: str) -> DispatchResult:
        # Prefer the learner's current enrolment; else the role's primary certification.
        chosen = cert_id or self.fabric.primary_cert_for_role(role) or cert_id
        cert = self.fabric.certification(chosen)
        title = cert.title if cert else chosen
        return DispatchResult(
            certification=chosen,
            topics=[],
            matched_skills=[],
            rationale=f"Defaulting to {chosen} ({title}) — {why}.",
            citations=[],
            from_topics=False,
        )
