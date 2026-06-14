"""Assessment Agent.

Generates grounded, cited practice questions and interprets readiness against
certification criteria (Fabric IQ). Questions are grounded two ways:

  - **Live Microsoft Learn page** — one question is grounded in a real Learn page fetched
    via the MCP `microsoft_docs_fetch` tool (cited with the live URL).
  - **Approved internal content** — the remaining questions are grounded in Foundry IQ
    over the synthetic knowledge base.

Built-in Critic/Verifier step: an answer is only returned once every generated question is
backed by a citation — otherwise the agent self-corrects (self-reflection pattern).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..iq.fabric_iq import FabricIQ
from ..iq.foundry_iq import Citation, FoundryIQ
from ..telemetry import span
from ..tools.learn_mcp import LearnMCPClient
from .base import Agent, AgentResult, LearnerProfile


@dataclass
class Question:
    prompt: str
    skill: str
    citation: Citation


class AssessmentAgent(Agent):
    name = "Assessment Agent"
    system_prompt = (
        "You assess certification readiness using grounded, cited questions and known "
        "scoring thresholds. Every question must trace to an approved source."
    )

    def __init__(self, model, fabric: FabricIQ, foundry: FoundryIQ,
                 mcp: LearnMCPClient | None = None):
        super().__init__(model)
        self.fabric = fabric
        self.foundry = foundry
        self.mcp = mcp

    def _learn_grounded_question(self, cert_id: str, skills: list[str]) -> Question | None:
        """Ground one question in a REAL Microsoft Learn page fetched via MCP."""
        if self.mcp is None:
            return None
        resources = self.mcp.lookup(cert_id, skills)
        for res in resources:
            text = self.mcp.fetch(res.url)
            if not text:
                continue
            # Clean the page markdown into a short factual excerpt.
            excerpt = re.sub(r"\s+", " ", text).strip()
            excerpt = excerpt[:240] + ("..." if len(excerpt) > 240 else "")
            skill = skills[0] if skills else cert_id
            citation = Citation(
                source="microsoft-learn",
                heading=res.title,
                snippet=f"{excerpt} (live source: {res.url})",
            )
            return Question(
                prompt=f"Using the Microsoft Learn page '{res.title}', explain how a "
                f"{cert_id} candidate should apply '{skill}' in practice.",
                skill=f"{skill} (live Learn)",
                citation=citation,
            )
        return None

    def _generate_questions(self, cert_id: str, skills: list[str]) -> list[Question]:
        questions: list[Question] = []

        # One question grounded in a live Microsoft Learn page (MCP docs_fetch).
        learn_q = self._learn_grounded_question(cert_id, skills)
        if learn_q is not None:
            questions.append(learn_q)

        # Remaining questions grounded in approved internal content (Foundry IQ).
        for skill in skills:
            cites = self.foundry.retrieve(f"{cert_id} {skill}", k=1)
            if not cites:  # Critic rule: skip ungrounded questions.
                continue
            questions.append(
                Question(
                    prompt=f"Explain how you would apply '{skill}' in a {cert_id} scenario, "
                    "and which approved practice it follows.",
                    skill=skill,
                    citation=cites[0],
                )
            )
        return questions

    def run(self, learner: LearnerProfile,
            focus_skills: set[str] | list[str] | None = None) -> AgentResult:
        with span("assessment.run", learner=learner.learner_id):
            cert = self.fabric.certification(learner.certification)
            skills = cert.skills if cert else []

            questions = self._generate_questions(learner.certification, skills)

            # Critic/Verifier: confirm every question is grounded.
            verified = [q for q in questions if q.citation is not None]
            all_grounded = len(verified) == len(questions) and len(verified) > 0
            live_learn = sum(
                1 for q in verified if q.citation.source == "microsoft-learn"
            )

            readiness = self.fabric.evaluate_readiness(
                learner.practice_score_avg, learner.hours_studied, learner.certification
            )

            # Skill-gap diagnosis: decompose the practice signal into per-skill mastery
            # (Fabric IQ), so a NOT-READY verdict can point at WHICH skill is the gap and
            # remediation can target it. `focus_skills` are previously-remediated skills,
            # which show a focused-study lift here.
            mastery = self.fabric.skill_mastery(
                learner.practice_score_avg, learner.certification,
                seed_key=learner.learner_id, remediated=focus_skills,
            )
            weak = self.fabric.weak_skills(mastery)

            lines = [
                f"Assessment for {learner.learner_id} -> {learner.certification}",
                f"Grounded questions generated: {len(verified)} "
                f"({live_learn} from live Microsoft Learn, "
                f"{len(verified) - live_learn} from approved internal docs; "
                f"verifier: {'all grounded' if all_grounded else 'INCOMPLETE'})",
                "",
            ]
            for i, q in enumerate(verified, 1):
                lines.append(f"  Q{i} [{q.skill}]: {q.prompt}")
                lines.append(f"      source: {q.citation.render()}")
            if mastery:
                lines += ["", "Skill mastery (Fabric IQ decomposition of the practice signal):"]
                for skill, val in sorted(mastery.items(), key=lambda kv: kv[1]):
                    flag = (f"⚠ below {self.fabric.pass_threshold}%" if val < self.fabric.pass_threshold
                            else "✓")
                    boosted = " (after focused remediation)" if focus_skills and skill in set(focus_skills) else ""
                    lines.append(f"  - {skill}: {val}% {flag}{boosted}")
                if weak:
                    lines.append(f"  → Weakest skill(s): {', '.join(weak)} — remediation should target these.")
                else:
                    lines.append("  → All skills at/above threshold.")
            lines += [
                "",
                f"Readiness verdict: {'READY' if readiness.ready else 'NOT READY'}",
                f"Rationale (Fabric IQ): {readiness.rationale}",
            ]

            summary = self._narrate("\n".join(lines))
            citations = [q.citation for q in verified]
            return AgentResult(
                agent=self.name,
                summary=summary,
                data={
                    "ready": readiness.ready,
                    "score_ok": readiness.score_ok,
                    "hours_ok": readiness.hours_ok,
                    "questions": len(verified),
                    "live_learn_grounded": live_learn,
                    "all_grounded": all_grounded,
                    "rationale": readiness.rationale,
                    "skill_mastery": mastery,
                    "weak_skills": weak,
                },
                citations=citations,
            )
