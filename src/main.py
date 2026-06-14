"""CLI demo — end-to-end multi-agent enterprise learning flow.

Run:
    python -m src.main                 # full demo (all learners + manager view)
    python -m src.main --learner L-1001
    python -m src.main --manager TEAM-A

SYNTHETIC data only. The system runs fully offline with a deterministic mock model when
no Azure / Foundry endpoint is configured.
"""
from __future__ import annotations

import argparse

from .config import Settings
from .orchestrator import LearnerJourney, Orchestrator, load_learners


def _rule(char: str = "=", n: int = 78) -> str:
    return char * n


def _print_header(orch: Orchestrator) -> None:
    print(_rule())
    print("Enterprise Learning — Multi-Agent Reasoning System (Microsoft Foundry track)")
    print(_rule())
    print(f"Model backend : {orch.model.name}"
          + ("  (offline deterministic mock — set AZURE_AI_PROJECT_ENDPOINT for live)"
             if orch.model.name == "mock" else ""))
    print("IQ layers     : Foundry IQ (grounding+citations) | "
          "Fabric IQ (semantics) | Work IQ (work context)")
    print("Tools         : Microsoft Learn MCP (with graceful fallback)")
    print("Data          : SYNTHETIC — for demonstration only, no PII")
    print(_rule())
    print()


def _print_journey(journey: LearnerJourney) -> None:
    l = journey.learner
    print(_rule("-"))
    print(f"LEARNER {l.learner_id}  |  {l.role}  ->  target {journey.target_certification}  "
          f"(team {l.team_id})")
    print(_rule("-"))

    # Input + Dispatcher (entry stage).
    if journey.topics:
        print(f"\n[Input] Topics the learner wishes to learn: {', '.join(journey.topics)}")
    if journey.dispatch:
        if journey.dispatch.prerequisite_redirect:
            req = journey.dispatch.requested_certification
            miss = ", ".join(journey.dispatch.missing_prerequisites)
            print(f"[Dispatcher] ⚠ Prerequisite gate: topics point to {req}, which requires "
                  f"{miss} (not completed) — building the path to "
                  f"{journey.target_certification} first.")
        print(f"[Dispatcher] {journey.dispatch.rationale}")

    # Initial readiness subworkflow (curator/plan/engagement).
    initial = [s for s in journey.steps if s.agent != "Assessment Agent"]
    for step in initial:
        print(f"\n### {step.agent}")
        print(step.summary)
        if step.agent == "Learning Path Curator":
            res = step.data.get("resource_items", [])
            cat = step.data.get("catalog_items", [])
            if res:
                print("\n  Microsoft Learn docs [Learn MCP]:")
                for r in res:
                    print(f"    - {r.get('title','')} — {r.get('url','')}")
            if cat:
                print(f"\n  Learning paths [Learn Catalog API] (~{step.data.get('catalog_hours',0)}h):")
                for p in cat:
                    print(f"    - {p.get('title','')} ({p.get('level','')}, "
                          f"{p.get('duration_min',0)}min) — {p.get('url','')}")
        if step.agent == "Engagement Agent":
            sessions = step.data.get("calendar_events", [])
            if sessions:
                print(f"\n  📅 Bookable study sessions ({len(sessions)}):")
                for s in sessions:
                    print(f"    - {s}")

    # Each gated assessment round, with the human approval that opened it.
    assessments = [s for s in journey.steps if s.agent == "Assessment Agent"]
    prior = f", prior exam: {l.exam_outcome}" if l.exam_outcome else ""
    for rnd in journey.rounds:
        i = rnd["attempt"]
        print(f"\n[Human-in-the-loop] Round {i}: "
              + (rnd["progress_note"] if rnd.get("progress_note")
                 else "learner confirmed ready → running Assessment Agent."))
        print(f"[Feeding into Assessment] practice {rnd.get('fed_score','?')}%, "
              f"hours {rnd.get('fed_hours','?')}, target "
              f"{rnd.get('certification', journey.target_certification)}{prior}")
        mastery = rnd.get("skill_mastery", {})
        if mastery:
            weak = set(rnd.get("weak_skills", []))
            bits = [f"{s} {v}%{' ⚠' if s in weak else ''}"
                    for s, v in sorted(mastery.items(), key=lambda kv: kv[1])]
            print(f"[Skill mastery] {', '.join(bits)}")
        if i - 1 < len(assessments):
            print(f"\n### Assessment Agent (round {i})")
            print(assessments[i - 1].summary)

    print(f"\n>>> ORCHESTRATOR DECISION: {journey.decision}")

    # Latest revised plan (shown when awaiting re-assessment or after escalation).
    if journey.loopback_steps and not journey.ready:
        print(f"\n{_rule('~')}")
        print(f"↺ LOOP-BACK REPLAN — {journey.loopback_rationale}")
        if journey.loopback_focus_skills:
            print(f"🎯 Targeted weak skill(s): {', '.join(journey.loopback_focus_skills)}")
        print(_rule("~"))
        for step in journey.loopback_steps:
            print(f"\n### {step.agent} (revised)")
            print(step.summary)
    print()


def main() -> None:
    parser = argparse.ArgumentParser(description="Enterprise learning multi-agent demo")
    parser.add_argument("--learner", help="Run the flow for a single learner id (e.g. L-1001)")
    parser.add_argument("--topics",
                        help="Topics the learner wishes to learn (comma-separated). "
                             "The Dispatcher maps them to a certification target.")
    parser.add_argument("--hold", action="store_true",
                        help="Stop at the human-in-the-loop gate (prepare only, skip assessment)")
    parser.add_argument("--loop", action="store_true",
                        help="Drive the full gated loop to completion (re-approve + re-assess "
                             "each round, human approval simulated, until ready or escalated)")
    parser.add_argument("--manager", nargs="?", const="__ALL__",
                        help="Show manager insights (optionally for a team id, e.g. TEAM-A)")
    parser.add_argument("--cohort", nargs="?", const="__ALL__",
                        help="Run the full flow for a whole cohort/team (optionally a team id), "
                             "then surface manager insights from the live assessments")
    args = parser.parse_args()

    orch = Orchestrator(settings=Settings.load())
    learners = load_learners()
    _print_header(orch)

    if args.manager is not None:
        team = None if args.manager == "__ALL__" else args.manager
        result = orch.manager_view(learners, team_id=team)
        print(f"### {result.agent}")
        print(result.summary)
        print()
        return

    if args.cohort is not None:
        team = None if args.cohort == "__ALL__" else args.cohort
        journeys, manager = orch.run_cohort(learners, team_id=team, topics=args.topics)
        print(_rule())
        print(f"COHORT RUN ({'team ' + team if team else 'all teams'}) — "
              f"{len(journeys)} learners assessed")
        print(_rule())
        for j in journeys:
            f = orch.fabric.forecast_outcome(
                j.learner.practice_score_avg, j.learner.hours_studied, j.target_certification
            )
            verdict = "READY ✓" if j.ready else "loop-back"
            print(f"  {j.learner.learner_id}  {j.learner.role:<20} {j.target_certification:<7} "
                  f"{verdict:<10} risk={f.risk_band} ({f.likelihood}%)")
        print(f"\n### {manager.agent}")
        print(manager.summary)
        print()
        return

    if args.learner:
        selected = [l for l in learners if l.learner_id == args.learner]
        if not selected:
            print(f"No learner '{args.learner}'. Known: {[l.learner_id for l in learners]}")
            return
    else:
        # Default demo: two contrasting learners chosen dynamically from the generated
        # roster — the first not-ready (loop-back) and the first ready (advance).
        def _ready(l):
            return orch.fabric.evaluate_readiness(
                l.practice_score_avg, l.hours_studied, l.certification
            ).ready
        not_ready = next((l for l in learners if not _ready(l)), None)
        ready = next((l for l in learners if _ready(l)), None)
        selected = [l for l in (not_ready, ready) if l is not None]

    for learner in selected:
        if args.loop:
            journey = orch.run_to_completion(learner, topics=args.topics)
        else:
            journey = orch.run_for_learner(
                learner, topics=args.topics, auto_assess=not args.hold
            )
        _print_journey(journey)
        if journey.awaiting_assessment and not journey.remediation_pending:
            print(">>> Paused at human-in-the-loop gate (--hold). "
                  "Re-run without --hold to assess.\n")
        elif journey.awaiting_assessment and journey.remediation_pending:
            print(">>> Awaiting human approval to re-assess after the revised plan "
                  "(use --loop to drive the full loop to completion).\n")

    # Always close with a manager-level view across all teams for the demo.
    print(_rule())
    print("MANAGER ROLL-UP (all teams)")
    print(_rule())
    mv = orch.manager_view(learners, team_id=None)
    print(mv.summary)
    print()


if __name__ == "__main__":
    main()
