"""Entry / orchestrator (Dispatcher + workflow coordinator).

Implements the architecture in architecture/reasoning-agents-architecture.png:

  Input             : the learner provides the *topics they wish to learn*.
  Dispatcher        : resolves those topics to a certification target.
  Readiness subflow : Curator -> Study Plan -> Engagement (sequential).
  Human-in-the-loop : a "ready to be assessed?" gate before the Assessment agent.
  Assessment        : grounded, cited readiness evaluation.
  Decision          : pass -> recommend next step; fail -> loop back to preparation.
  Aggregate         : Manager Insights summarises team readiness for the manager.

Reasoning patterns: Planner-Executor, Critic/Verifier (grounded-question gate),
self-reflection loop-back, human oversight, and role-based specialisation. Ties together
Foundry IQ (grounding), Fabric IQ (semantics), and Work IQ (work context).
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

from .agents.assessment import AssessmentAgent
from .agents.base import AgentResult, LearnerProfile
from .agents.curator import CuratorAgent
from .agents.engagement import EngagementAgent
from .agents.manager_insights import ManagerInsightsAgent
from .agents.study_plan import StudyPlanAgent
from .config import ModelClient, Settings, build_model_client
from .dispatcher import Dispatcher, DispatchResult, parse_topics
from .iq.fabric_iq import FabricIQ
from .iq.foundry_iq import build_foundry_iq
from .iq.work_iq import WorkIQ
from .telemetry import span
from .tools.calendar import CalendarMCPClient
from .tools.google_calendar import GoogleCalendarClient
from .tools.learn_catalog import LearnCatalogClient
from .tools.learn_mcp import LearnMCPClient


@dataclass
class LearnerJourney:
    learner: LearnerProfile
    topics: list[str] = field(default_factory=list)
    dispatch: DispatchResult | None = None
    steps: list[AgentResult] = field(default_factory=list)
    awaiting_assessment: bool = False  # True whenever the HITL gate is open (initial or re-assess)
    ready: bool = False
    next_step: str | None = None
    decision: str = ""
    loopback_steps: list[AgentResult] = field(default_factory=list)  # latest revised plan on a fail
    loopback_rationale: str = ""
    # Iterative loop state.
    attempt: int = 0                      # assessment rounds completed
    max_attempts: int = 3
    remediation_pending: bool = False     # a revised plan awaits completion before re-assessment
    escalated: bool = False               # still not ready after max_attempts
    working_score: float = 0.0            # signals that improve as the learner completes replans
    working_hours: float = 0.0
    rounds: list[dict] = field(default_factory=list)  # per-attempt verdict history
    remediated_skills: set = field(default_factory=set)   # skills targeted by past replans
    loopback_focus_skills: list = field(default_factory=list)  # skills the latest replan targets

    @property
    def target_certification(self) -> str:
        return self.dispatch.certification if self.dispatch else self.learner.certification


class Orchestrator:
    def __init__(self, model: ModelClient | None = None, settings: Settings | None = None):
        self.settings = settings or Settings.load()
        self.model = model or build_model_client(self.settings)

        # IQ layers + tools (shared across agents).
        self.fabric = FabricIQ()
        self.foundry = build_foundry_iq(self.settings)  # real Foundry IQ KB if configured, else local
        self.work = WorkIQ()
        self.mcp = LearnMCPClient(self.settings.learn_mcp_url)
        self.catalog = LearnCatalogClient(self.settings.learn_catalog_url)
        # Direct Google Calendar API (primary live-booking path); the MCP client remains an
        # optional alternate for those who prefer to route through a calendar MCP server.
        self.gcal = GoogleCalendarClient(
            self.settings.google_calendar_credentials,
            self.settings.google_calendar_token,
            self.settings.google_calendar_id,
        )
        self.calendar_mcp = CalendarMCPClient(
            self.settings.calendar_mcp_url,
            self.settings.calendar_mcp_token,
            self.settings.calendar_mcp_tool,
        )

        # Shared readiness ledger: Assessment results fed back for team aggregation.
        self.readiness_ledger: dict[str, dict] = {}

        # Dispatcher (entry stage) + specialised agents.
        self.dispatcher = Dispatcher(self.fabric, self.foundry, self.catalog)
        self.curator = CuratorAgent(self.model, self.fabric, self.foundry, self.mcp, self.catalog)
        self.study_plan = StudyPlanAgent(self.model, self.fabric, self.work)
        self.engagement = EngagementAgent(self.model, self.work, self.fabric)
        self.assessment = AssessmentAgent(self.model, self.fabric, self.foundry, self.mcp)
        self.manager = ManagerInsightsAgent(self.model, self.fabric, self.work)

    # --- Planner ----------------------------------------------------------
    def plan(self) -> list[str]:
        """Static plan for the baseline flow (Planner half of Planner-Executor)."""
        return [
            "dispatch", "curate", "study_plan", "engagement",
            "human_gate", "assessment", "decide",
        ]

    def _effective_learner(self, journey: LearnerJourney) -> LearnerProfile:
        """The learner aimed at the dispatched cert, using the *current* (working) signals,
        which improve across loop-back rounds as the learner completes revised plans."""
        return replace(
            journey.learner,
            certification=journey.target_certification,
            practice_score_avg=journey.working_score,
            hours_studied=journey.working_hours,
        )

    # --- Executor: Dispatcher + readiness subworkflow ---------------------
    def iter_prepare(self, learner: LearnerProfile, topics=None):
        """Streaming variant of prepare(): yields events as each agent completes so a UI can
        reveal them progressively.

        Yields ('dispatch', journey), then ('step', AgentResult) for each subworkflow agent
        in turn, then ('gate', journey) at the human-in-the-loop gate.
        """
        topics = parse_topics(topics)
        with span("orchestrator.prepare", learner=learner.learner_id, topics=len(topics)):
            dispatch = self.dispatcher.resolve(
                topics, learner.role, fallback_cert=learner.certification,
                completed_certs=learner.completed_certs,
            )
            journey = LearnerJourney(
                learner=learner, topics=topics, dispatch=dispatch,
                working_score=learner.practice_score_avg,
                working_hours=learner.hours_studied,
            )
            yield ("dispatch", journey)
            eff = self._effective_learner(journey)
            for agent in (self.curator, self.study_plan, self.engagement):
                result = agent.run(eff)
                journey.steps.append(result)
                yield ("step", result)
            journey.awaiting_assessment = True
            journey.decision = (
                f"Preparation complete for {dispatch.certification}. "
                "Human-in-the-loop: confirm the learner is ready to be assessed."
            )
            yield ("gate", journey)

    def prepare(self, learner: LearnerProfile, topics=None) -> LearnerJourney:
        """Dispatch topics -> cert, then run the sequential readiness subworkflow, stopping
        at the human-in-the-loop gate (the Assessment agent is intentionally NOT run here)."""
        journey = None
        for kind, payload in self.iter_prepare(learner, topics=topics):
            if kind == "dispatch":
                journey = payload
        return journey

    def _projected_progress(self, score: float, hours: float, cert_id: str):
        """Pure projection of post-remediation signals (no mutation). Single source of truth
        shared by _apply_study_progress() and preview_next_signals()."""
        cert = self.fabric.certification(cert_id)
        recommended = cert.recommended_hours if cert else 20
        new_hours = max(hours, recommended)
        gain = max(self.fabric.pass_threshold - score, 0) * 0.6 + 6
        new_score = min(95.0, score + gain)
        return new_score, new_hours

    def _apply_study_progress(self, journey: LearnerJourney) -> str:
        """Simulate the learner completing the revised plan: working signals improve toward
        the bars. Returns a human-readable note. (In production these would come from real
        LMS telemetry; here they are simulated so the loop can converge.)"""
        before = (round(journey.working_score), round(journey.working_hours))
        journey.working_score, journey.working_hours = self._projected_progress(
            journey.working_score, journey.working_hours, journey.target_certification
        )
        return (
            f"Simulated study progress after the revised plan: "
            f"practice {before[0]}%→{round(journey.working_score)}%, "
            f"hours {before[1]}→{round(journey.working_hours)}."
        )

    def preview_next_signals(self, journey: LearnerJourney):
        """The signals the NEXT assessment will use, computed WITHOUT mutating the journey.
        Returns (score, hours, will_apply_progress)."""
        score, hours = journey.working_score, journey.working_hours
        if journey.remediation_pending:
            score, hours = self._projected_progress(score, hours, journey.target_certification)
        return round(score), round(hours), journey.remediation_pending

    def assess(self, journey: LearnerJourney) -> LearnerJourney:
        """Clear the human-in-the-loop gate and run one assessment round.

        On a re-assessment (a revised plan was pending), the learner's working signals are
        advanced first to reflect the completed remediation. On a fail with attempts left,
        a revised plan is issued and the gate REOPENS for human re-approval + re-assessment.
        """
        if not journey.awaiting_assessment:
            return journey
        with span("orchestrator.assess", learner=journey.learner.learner_id,
                  attempt=journey.attempt + 1):
            progress_note = ""
            if journey.remediation_pending:
                progress_note = self._apply_study_progress(journey)
                journey.remediation_pending = False

            eff = self._effective_learner(journey)
            assessment = self.assessment.run(eff, focus_skills=journey.remediated_skills)
            journey.steps.append(assessment)
            journey.attempt += 1
            journey.awaiting_assessment = False

            ready = bool(assessment.data.get("ready"))
            grounded = bool(assessment.data.get("all_grounded"))
            journey.ready = ready and grounded
            reason = assessment.data.get("rationale", "readiness criteria not met")

            # Feed the result back into the shared ledger for team aggregation.
            self.readiness_ledger[journey.learner.learner_id] = {
                "learner_id": journey.learner.learner_id,
                "team_id": journey.learner.team_id,
                "certification": journey.target_certification,
                "ready": journey.ready,
                "score_ok": bool(assessment.data.get("score_ok")),
                "hours_ok": bool(assessment.data.get("hours_ok")),
                "rationale": reason,
            }
            journey.rounds.append({
                "attempt": journey.attempt,
                "ready": journey.ready,
                "rationale": reason,
                "progress_note": progress_note,
                # The exact signals fed into THIS assessment round.
                "fed_score": round(journey.working_score),
                "fed_hours": round(journey.working_hours),
                "certification": journey.target_certification,
                # Per-skill diagnosis for this round (drives targeted remediation).
                "skill_mastery": assessment.data.get("skill_mastery", {}),
                "weak_skills": assessment.data.get("weak_skills", []),
            })

            if journey.ready:
                nxt = self.fabric.next_step(journey.target_certification)
                journey.next_step = nxt
                journey.loopback_steps = []
                journey.decision = (
                    f"ADVANCE (after {journey.attempt} attempt(s)): learner is ready. "
                    f"Recommend next step: {nxt or 'capstone / role review'}."
                )
            elif journey.attempt < journey.max_attempts:
                # Self-reflection loop-back: issue a revised plan and REOPEN the gate.
                self._build_replan(journey, assessment)
                journey.remediation_pending = True
                journey.awaiting_assessment = True
                journey.decision = (
                    f"Round {journey.attempt}: NOT READY ({reason}). Revised plan issued — "
                    "awaiting learner completion + human approval to re-assess."
                )
            else:
                journey.escalated = True
                journey.decision = (
                    f"NOT READY after {journey.attempt} attempts ({reason}). "
                    "Escalate: extend timeline / manager review."
                )
        return journey

    def _build_replan(self, journey: LearnerJourney, assessment: AgentResult) -> None:
        """Generate a REVISED plan targeting the current gap (from this round's signals)."""
        cert = self.fabric.certification(journey.target_certification)
        recommended = cert.recommended_hours if cert else 20
        skills = cert.skills if cert else []

        gaps = []
        extra_hours = 0.0
        focus = None
        if not assessment.data.get("hours_ok", True):
            extra_hours = max(0.0, recommended - journey.working_hours)
            gaps.append(f"+{extra_hours:.0f}h to reach {recommended}h recommended")
        # Skill-gap-targeted remediation: aim the revised plan at the WEAKEST skills the
        # assessment diagnosed, not generic "study more". Falls back to the cert's core
        # skills if the gap is hours-only (no skill below threshold).
        weak = assessment.data.get("weak_skills", [])
        targeted = weak[:2] or (skills[:2] if not assessment.data.get("score_ok", True) else [])
        if not assessment.data.get("score_ok", True):
            focus = (f"raise practice score to ≥ {self.fabric.pass_threshold}% with focused "
                     f"remediation on {', '.join(targeted) or 'core skills'}")
            gaps.append(f"weak skill(s): {', '.join(targeted) or 'practice score below threshold'}")
        journey.remediated_skills.update(targeted)
        journey.loopback_focus_skills = targeted
        reason = assessment.data.get("rationale", "readiness criteria not met")

        remediation = {"extra_hours": extra_hours, "focus": focus, "rationale": reason,
                       "skills": targeted}
        eff = self._effective_learner(journey)
        journey.loopback_steps = [
            self.study_plan.run(eff, remediation=remediation),
            self.engagement.run(eff, intensify=True),
        ]
        journey.loopback_rationale = (
            f"Loop-back (round {journey.attempt}, {reason}). Remediation: "
            + ("; ".join(gaps) if gaps else "intensify cadence and re-assess.")
        )

    def run_for_learner(
        self, learner: LearnerProfile, topics=None, auto_assess: bool = True,
    ) -> LearnerJourney:
        """Single-round flow: prepare, then (if auto_assess) run ONE assessment. A fail
        leaves the journey awaiting human re-approval + re-assessment (see run_to_completion)."""
        journey = self.prepare(learner, topics=topics)
        if auto_assess:
            self.assess(journey)
        return journey

    def run_to_completion(
        self, learner: LearnerProfile, topics=None,
    ) -> LearnerJourney:
        """Drive the full gated loop to a terminal state — re-approving + re-assessing each
        round (human approval simulated) until the learner is READY or attempts are exhausted."""
        journey = self.prepare(learner, topics=topics)
        while journey.awaiting_assessment and journey.attempt < journey.max_attempts:
            self.assess(journey)
        return journey

    def run_cohort(
        self, learners: list[LearnerProfile], team_id: str | None = None, topics=None,
    ) -> tuple[list[LearnerJourney], AgentResult]:
        """Run the full flow for every learner in a team/cohort, then surface Manager
        Insights built entirely from the resulting (live) assessments."""
        cohort = [l for l in learners if team_id is None or l.team_id == team_id]
        with span("orchestrator.cohort", team=team_id or "ALL", learners=len(cohort)):
            journeys = [self.run_for_learner(l, topics=topics) for l in cohort]
            manager = self.manager_view(cohort, team_id=team_id)
        return journeys, manager

    def book_study_sessions(self, journey: LearnerJourney, calendar_id: str | None = None,
                            timezone: str | None = None):
        """Book the Engagement Agent's study sessions on Google Calendar (direct API).
        `timezone` (IANA, e.g. 'Australia/Sydney') re-times the wall-clock into your zone so
        the sessions land at sensible local hours; blank uses the synthetic learner's offset.
        Returns a BookingResult; falls back gracefully (live=False) when not configured."""
        from .tools.calendar import with_timezone

        eng = next((s for s in journey.steps if s.agent == "Engagement Agent"), None)
        events = eng.data.get("calendar_google", []) if eng else []
        tz = timezone if timezone is not None else self.settings.google_calendar_tz
        if tz:
            events = with_timezone(events, tz)
        with span("orchestrator.book_calendar", learner=journey.learner.learner_id,
                  events=len(events), tz=tz or "learner"):
            return self.gcal.book(events, calendar_id=calendar_id)

    def manager_view(self, learners: list[LearnerProfile], team_id: str | None = None) -> AgentResult:
        with span("orchestrator.manager_view", team=team_id or "ALL"):
            return self.manager.run(learners, team_id=team_id, ledger=self.readiness_ledger)


def load_learners() -> list[LearnerProfile]:
    """Load the generated roster (not hand-authored). See src/synthetic_data.py."""
    from .synthetic_data import get_dataset

    out = []
    for r in get_dataset()["learners"]:
        out.append(
            LearnerProfile(
                learner_id=r["learner_id"],
                employee_id=r["employee_id"],
                team_id=r["team_id"],
                role=r["role"],
                certification=r["certification"],
                practice_score_avg=r["practice_score_avg"],
                hours_studied=r["hours_studied"],
                exam_outcome=r.get("exam_outcome", ""),
                completed_certs=r.get("completed_certs", []),
            )
        )
    return out
