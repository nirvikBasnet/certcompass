"""Engagement Agent.

Keeps the learner progressing by adapting reminders to work rhythm. Grounding: Work IQ
(meeting load, focus time, preferred slot). Avoids one-size-fits-all reminders and stays
supportive + privacy-conscious.
"""
from __future__ import annotations

from ..iq.fabric_iq import FabricIQ
from ..iq.work_iq import WorkIQ
from ..scheduling import compute_schedule
from ..telemetry import span
from ..tools.calendar import (
    build_study_events,
    to_google_events,
    to_ics,
    to_mcp_payloads,
)
from .base import Agent, AgentResult, LearnerProfile


class EngagementAgent(Agent):
    name = "Engagement Agent"
    system_prompt = (
        "You keep learners on track with supportive, well-timed nudges based on their "
        "work context. Be encouraging and never disruptive during peak work periods."
    )

    def __init__(self, model, work: WorkIQ, fabric: FabricIQ):
        super().__init__(model)
        self.work = work
        self.fabric = fabric

    def run(self, learner: LearnerProfile, intensify: bool = False) -> AgentResult:
        with span("engagement.run", learner=learner.learner_id,
                  mode="intensified" if intensify else "initial"):
            ctx = self.work.context_for(learner.employee_id)
            if ctx is None:
                summary = self._narrate(
                    f"No work signals for {learner.employee_id}; defaulting to a single "
                    "weekly reminder at a neutral time."
                )
                return AgentResult(self.name, summary, data={"windows": []})

            guidance = ctx.reminder_guidance()

            # Same shared schedule the Study Plan Generator used → the booked sessions match the
            # plan's weeks and weekly load exactly (no more "1 week / 8h" vs "3 weeks / 2.5h").
            cert = self.fabric.certification(learner.certification)
            recommended = cert.recommended_hours if cert else 20
            sched = compute_schedule(
                recommended_hours=recommended,
                hours_studied=learner.hours_studied,
                practice_score=learner.practice_score_avg,
                pass_threshold=self.fabric.pass_threshold,
                ctx=ctx,
                intensify=intensify,
            )
            # Study windows derived from the actual schedule so they match the booked sessions
            # exactly (not a generic "45–60 min, 3–4x" that contradicts the real cadence).
            windows = [
                f"{ctx.preferred_learning_slot} focus block — {sched.session_minutes} min, "
                f"{sched.sessions_per_week}×/week",
                "Protected focus time outside peak meeting hours",
            ]
            events = build_study_events(
                learner_id=learner.learner_id,
                certification=learner.certification,
                slot=ctx.preferred_learning_slot,
                timezone=ctx.timezone,
                sessions_per_week=sched.sessions_per_week,
                session_minutes=sched.session_minutes,
                weeks=sched.weeks,
            )

            header = ("REVISED engagement plan (loop-back) for"
                      if intensify else "Engagement plan for")
            where = f"{ctx.location} · {ctx.timezone}" if ctx.location else ctx.timezone
            lines = [
                f"{header} {learner.learner_id} ({ctx.employee_id})",
                f"Location (Work IQ): {where} — sessions scheduled in local time.",
                f"Work context: {ctx.meeting_hours_per_week}h meetings, "
                f"{ctx.focus_hours_per_week}h focus, prefers {ctx.preferred_learning_slot}.",
                "",
                "Recommended study windows:",
            ]
            lines += [f"  - {w}" for w in windows]
            lines += ["", f"Reminder strategy: {guidance}"]
            if intensify:
                lines.append(
                    "  ↺ Loop-back: add a mid-week check-in and a short weekend catch-up "
                    "session until the readiness gap closes (without overloading peak weeks)."
                )
            if events:
                # Only a summary in the narration — the actual session dates are returned as
                # structured data and rendered verbatim by the UI / CLI (never narrated, so the
                # model can't invent or miscount dates).
                lines += ["", f"Scheduled {len(events)} study session(s) over {sched.weeks} "
                          f"week(s) ({sched.sessions_per_week}×{sched.session_minutes}min/wk "
                          f"≈ {sched.weekly_hours}h/wk), booked to Google Calendar in the "
                          "learner's local time. (Do not list individual dates.)"]

            summary = self._narrate("\n".join(lines))
            return AgentResult(
                agent=self.name,
                summary=summary,
                data={
                    "windows": windows,
                    "capacity_constrained": ctx.capacity_constrained,
                    "preferred_slot": ctx.preferred_learning_slot,
                    "location": ctx.location,
                    "timezone": ctx.timezone,
                    "calendar_events": [e.human() for e in events],
                    "calendar_ics": to_ics(events) if events else "",
                    "calendar_payloads": to_mcp_payloads(events),
                    "calendar_google": to_google_events(events),
                },
            )
