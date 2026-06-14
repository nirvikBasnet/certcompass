"""Study Plan Generator Agent.

Converts learning content into a practical, capacity-aware schedule. Grounding:
Fabric IQ (recommended hours, skills, prerequisites, difficulty) + Work IQ (weekly
capacity from focus/meeting load). Recommends milestones, allocates hours to the
learner's real capacity, and sequences by prerequisite/difficulty.
"""
from __future__ import annotations

import math

from ..iq.fabric_iq import FabricIQ
from ..iq.work_iq import WorkContext, WorkIQ
from ..scheduling import compute_schedule
from ..telemetry import span
from .base import Agent, AgentResult, LearnerProfile


class StudyPlanAgent(Agent):
    name = "Study Plan Generator"
    system_prompt = (
        "You convert certification requirements into a realistic, workload-aware study "
        "schedule. Never exceed the learner's weekly capacity."
    )

    def __init__(self, model, fabric: FabricIQ, work: WorkIQ):
        super().__init__(model)
        self.fabric = fabric
        self.work = work

    def run(self, learner: LearnerProfile, remediation: dict | None = None) -> AgentResult:
        with span("study_plan.run", learner=learner.learner_id,
                  mode="remediation" if remediation else "initial"):
            cert = self.fabric.certification(learner.certification)
            recommended = cert.recommended_hours if cert else 20
            skills = cert.skills if cert else []
            prereqs = cert.prerequisites if cert else []

            ctx: WorkContext | None = self.work.context_for(learner.employee_id)

            # One shared, readiness-aware schedule — the Engagement Agent computes the SAME one,
            # so the plan and the booked sessions always agree (weeks, weekly load, cadence).
            sched = compute_schedule(
                recommended_hours=recommended,
                hours_studied=learner.hours_studied,
                practice_score=learner.practice_score_avg,
                pass_threshold=self.fabric.pass_threshold,
                ctx=ctx,
                intensify=bool(remediation),
            )
            remaining = sched.remaining_hours
            weekly_capacity = sched.weekly_hours  # planned weekly load (within Work IQ capacity)
            weeks = sched.weeks

            # Milestone sequencing: remediation focus first, then prereqs, then skills.
            sequence = []
            if remediation and remediation.get("focus"):
                sequence.append(f"Remediation focus: {remediation['focus']}")
            if prereqs:
                sequence.append(f"Refresh prerequisites: {', '.join(prereqs)}")
            # On a loop-back, master the targeted weak skills first.
            targeted = list((remediation or {}).get("skills", []))
            ordered = targeted + [s for s in skills if s not in targeted]
            sequence += [f"Master: {s}" + ("  ← targeted gap" if s in targeted else "")
                         for s in ordered]
            sequence.append("Full practice assessment + gap review")

            # If the readiness-driven schedule spans more weeks than there are milestones,
            # pad with revision weeks so no week is left empty (weeks come from hours, not the
            # skill count, so the two can differ).
            while len(sequence) < weeks:
                sequence.append("Revision + timed practice exam")

            # Distribute milestones across the available weeks.
            milestones = []
            per_week = max(1, math.ceil(len(sequence) / weeks))
            for w in range(weeks):
                chunk = sequence[w * per_week : (w + 1) * per_week]
                if chunk:
                    milestones.append(
                        f"Week {w + 1} (~{weekly_capacity}h): " + "; ".join(chunk)
                    )

            header = (
                f"REVISED study plan (loop-back) for {learner.learner_id} -> "
                f"{learner.certification}"
                if remediation
                else f"Study plan for {learner.learner_id} -> {learner.certification}"
            )
            # Explain "remaining" honestly: it's what's needed to reach READINESS, not just
            # recommended-minus-studied (a low practice score needs more study than the hours gap).
            if sched.score_gap > 0:
                need = (f"~{remaining:.0f}h to reach readiness — closing the "
                        f"{sched.hours_shortfall:.0f}h hours gap AND lifting practice "
                        f"{learner.practice_score_avg:.0f}%→{self.fabric.pass_threshold}%")
            else:
                need = (f"~{remaining:.0f}h remaining (practice already at/above the "
                        f"{self.fabric.pass_threshold}% bar)")
            lines = [
                header,
                f"Recommended baseline: {recommended}h (already studied: "
                f"{learner.hours_studied:.0f}h).",
                f"Study still needed: {need}.",
                f"Planned weekly study: {weekly_capacity}h via {sched.sessions_per_week}×"
                f"{sched.session_minutes}-min sessions (Work IQ capacity {sched.capacity_hours}h)"
                f"{' — intensified' if remediation else ''} => ~{weeks} week(s).",
                f"Difficulty: {cert.difficulty if cert else 'n/a'}",
                "",
                "Milestones:",
            ]
            lines += [f"  - {m}" for m in milestones]
            if remediation and remediation.get("rationale"):
                lines.append(f"  ↺ Loop-back trigger: {remediation['rationale']}")
            if ctx and ctx.capacity_constrained:
                lines.append(
                    "  ! Capacity-constrained learner: plan uses shorter sessions and a "
                    "longer runway to stay realistic."
                )

            summary = self._narrate("\n".join(lines))
            return AgentResult(
                agent=self.name,
                summary=summary,
                data={
                    "recommended_hours": recommended,
                    "remaining_hours": remaining,
                    "hours_shortfall": sched.hours_shortfall,
                    "score_gap": sched.score_gap,
                    "weekly_capacity": weekly_capacity,
                    "capacity_hours": sched.capacity_hours,
                    "weeks": weeks,
                    "sessions_per_week": sched.sessions_per_week,
                    "session_minutes": sched.session_minutes,
                    "milestones": milestones,
                    "remediation": bool(remediation),
                },
            )
