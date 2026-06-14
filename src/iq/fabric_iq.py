"""Fabric IQ — semantic / ontology layer.

Loads the synthetic semantic model (data/semantic_model.json) and exposes business
meaning and rules: role -> certification, certification -> skills / recommended hours /
prerequisites, the pass threshold, readiness evaluation, and next-step advancement. This
is the structured reasoning backbone the planner, assessment, and manager-insight agents
reason over.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from ..config import DATA_DIR


@dataclass
class Certification:
    id: str
    title: str
    skills: list[str]
    recommended_hours: int
    difficulty: str
    prerequisites: list[str]
    catalog: dict | None = None  # Learn Catalog join hints: {role, product, keywords}


@dataclass
class Readiness:
    ready: bool
    score_ok: bool
    hours_ok: bool
    practice_score: float
    hours_studied: float
    recommended_hours: int
    pass_threshold: int
    rationale: str


@dataclass
class OutcomeForecast:
    """Interpretation of prior study signals into a pass-likelihood + risk band."""
    likelihood: int      # 0-100 estimated probability of passing
    risk_band: str       # "Low" | "Medium" | "High"
    factors: list[str]   # what is dragging the forecast (or that both bars are met)
    rationale: str


class FabricIQ:
    def __init__(self, path: Path | None = None):
        path = path or (DATA_DIR / "semantic_model.json")
        self.model = json.loads(path.read_text(encoding="utf-8"))
        self.pass_threshold: int = self.model["pass_threshold_practice_score"]
        self._certs: dict[str, Certification] = {}
        for c in self.model["certifications"]:
            self._certs[c["id"]] = Certification(
                id=c["id"],
                title=c["title"],
                skills=c["skills"],
                recommended_hours=c["recommended_hours"],
                difficulty=c["difficulty"],
                prerequisites=c.get("prerequisites", []),
                catalog=c.get("catalog"),
            )
        self._roles = {r["role"]: r for r in self.model["roles"]}
        self._next = self.model.get("next_step_map", {})

    # --- ontology lookups -------------------------------------------------
    def certification(self, cert_id: str) -> Certification | None:
        return self._certs.get(cert_id)

    def primary_cert_for_role(self, role: str) -> str | None:
        r = self._roles.get(role)
        return r["primary"] if r else None

    def skills_for(self, cert_id: str) -> list[str]:
        c = self._certs.get(cert_id)
        return c.skills if c else []

    def prerequisites_for(self, cert_id: str) -> list[str]:
        c = self._certs.get(cert_id)
        return c.prerequisites if c else []

    def next_step(self, cert_id: str) -> str | None:
        return self._next.get(cert_id)

    def prerequisite_path(self, cert_id: str, completed) -> list[str]:
        """Ordered list of prerequisite certs the learner still needs before `cert_id`,
        earliest-first (deepest prerequisite first). Empty when all prerequisites are held."""
        completed = set(completed or [])
        needed: list[str] = []
        visited: set[str] = set()

        def walk(cid: str) -> None:
            for p in self.prerequisites_for(cid):
                if p in completed or p in visited:
                    continue
                visited.add(p)
                walk(p)          # complete the prerequisite's own prerequisites first
                needed.append(p)

        walk(cert_id)
        return needed

    # --- skill decomposition (per-skill mastery) --------------------------
    def skill_mastery(
        self,
        practice_score: float,
        cert_id: str,
        seed_key: str = "",
        remediated: set[str] | list[str] | None = None,
    ) -> dict[str, int]:
        """Decompose an overall practice score into per-skill mastery.

        A learner is not uniformly strong across a cert's skills. Each skill varies around
        the overall practice score by a *stable, reproducible* offset derived from the
        learner+skill (so the same learner always has the same relative strengths and
        weaknesses), revealing WHICH skill is the gap — not just that there is one.

        Skills named in ``remediated`` get a focused-study lift, so targeted remediation
        visibly moves the right skill across re-assessment rounds.
        """
        remediated = set(remediated or [])
        skills = self.skills_for(cert_id)
        if not skills:
            return {}
        # Stable per-skill offsets, then re-centre so they sum to ~0 — the per-skill scores
        # average to the overall practice score, so the breakdown stays consistent with the
        # headline verdict (an overall below the bar always shows a skill below the bar).
        raw = {}
        for skill in skills:
            digest = hashlib.sha256(f"{seed_key}|{cert_id}|{skill}".encode()).hexdigest()
            raw[skill] = (int(digest[:8], 16) % 25) - 12     # stable -12..+12
        mean = sum(raw.values()) / len(raw)
        out: dict[str, int] = {}
        for skill in skills:
            centered = raw[skill] - mean
            # Focused remediation closes a weak skill's *deficit* — it catches up to at least
            # the learner's own average (centred offset -> 0), rather than overshooting past it.
            # Further gains then come from the rising overall practice score, so per-skill
            # mastery stays consistent with the headline verdict.
            if skill in remediated:
                centered = max(centered, 0.0)
            out[skill] = max(0, min(100, round(practice_score + centered)))
        return out

    def weak_skills(self, mastery: dict[str, int]) -> list[str]:
        """Skills below the pass threshold, weakest first — the remediation targets."""
        below = [(s, v) for s, v in mastery.items() if v < self.pass_threshold]
        return [s for s, _ in sorted(below, key=lambda kv: kv[1])]

    # --- rules ------------------------------------------------------------
    def evaluate_readiness(
        self, practice_score: float, hours_studied: float, cert_id: str
    ) -> Readiness:
        cert = self._certs.get(cert_id)
        recommended = cert.recommended_hours if cert else 20
        score_ok = practice_score >= self.pass_threshold
        hours_ok = hours_studied >= recommended
        ready = score_ok and hours_ok
        parts = []
        parts.append(
            f"practice {practice_score:.0f}% "
            f"{'>=' if score_ok else '<'} threshold {self.pass_threshold}%"
        )
        parts.append(
            f"hours {hours_studied:.0f} "
            f"{'>=' if hours_ok else '<'} recommended {recommended}"
        )
        rationale = "; ".join(parts)
        return Readiness(
            ready=ready,
            score_ok=score_ok,
            hours_ok=hours_ok,
            practice_score=practice_score,
            hours_studied=hours_studied,
            recommended_hours=recommended,
            pass_threshold=self.pass_threshold,
            rationale=rationale,
        )

    def forecast_outcome(
        self, practice_score: float, hours_studied: float, cert_id: str
    ) -> OutcomeForecast:
        """Interpret prior study signals into a pass-likelihood and risk band.

        Calibrated to the documented historical pattern (data/knowledge/team_learning_report
        & workload_insights): learners at/above the practice-score threshold AND the
        recommended study hours show materially stronger certification outcomes. Failing
        either bar lowers the likelihood; failing both flags High risk.
        """
        cert = self._certs.get(cert_id)
        recommended = cert.recommended_hours if cert else 20

        # Proximity to each bar, saturating at 1.0 once the bar is met.
        sp = min(1.0, practice_score / self.pass_threshold) if self.pass_threshold else 0.0
        hp = min(1.0, hours_studied / recommended) if recommended else 0.0
        likelihood = round(100 * (0.65 * sp + 0.35 * hp))

        meets_score = practice_score >= self.pass_threshold
        meets_hours = hours_studied >= recommended
        # Failing a bar caps the headline number (proximity alone over-rewards one strong signal).
        if not meets_score:
            likelihood = min(likelihood, 60)
        if not meets_hours:
            likelihood = min(likelihood, 70)

        if meets_score and meets_hours:
            band = "Low" if likelihood >= 80 else "Medium"
        elif not meets_score and not meets_hours:
            band = "High"
        else:
            band = "Medium"

        factors: list[str] = []
        if not meets_score:
            factors.append(
                f"practice {practice_score:.0f}% below {self.pass_threshold}% bar"
            )
        if not meets_hours:
            factors.append(
                f"{hours_studied:.0f}h studied below {recommended}h recommended"
            )
        if not factors:
            factors.append("meets both readiness bars")

        rationale = (
            f"{likelihood}% pass-likelihood ({band} risk). Calibrated to the historical "
            f"pattern that >={recommended}h study and >={self.pass_threshold}% practice "
            "correlate with stronger outcomes."
        )
        return OutcomeForecast(
            likelihood=likelihood, risk_band=band, factors=factors, rationale=rationale
        )
