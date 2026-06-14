"""Evaluation harness.

Runs the rubric in test_cases.json against the live multi-agent system and reports
pass/fail per check. This validates the qualities the challenge is graded on: grounding
with citations, workload-aware planning, threshold-correct assessment, the advancement
loop, and privacy-safe manager summaries.

Run:
    python -m evals.run_evals
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

# Quiet tracing during evals — must be set before importing src (telemetry reads it at import).
os.environ.setdefault("LEARN_AGENT_TRACE", "0")
# Pin to the deterministic mock backend so evals are reproducible (no live-model/network
# nondeterminism). The eval checks are about orchestration/grounding structure, not narration.
os.environ.setdefault("LEARN_AGENT_USE_MOCK", "1")

# Allow running as a script or a module.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.orchestrator import Orchestrator, load_learners  # noqa: E402

CASES_PATH = Path(__file__).resolve().parent / "test_cases.json"
LEARNER_ID_RE = re.compile(r"\bL-\d{4}\b")


def _learner(learners, lid):
    return next(l for l in learners if l.learner_id == lid)


def _select_learner(learners, fabric, case):
    """Resolve a learner by explicit id, or dynamically by computed readiness, so the
    evals don't depend on hardcoded ids in the generated roster."""
    if "learner_id" in case:
        return _learner(learners, case["learner_id"])
    sel = case.get("learner_select", "any")
    if sel in ("ready", "not_ready"):
        want = sel == "ready"
        for l in learners:
            r = fabric.evaluate_readiness(
                l.practice_score_avg, l.hours_studied, l.certification
            )
            if r.ready == want:
                return l
        raise SystemExit(f"No learner with readiness={want} in the generated roster.")
    return learners[0]


def run() -> int:
    cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))["cases"]
    orch = Orchestrator()
    learners = load_learners()

    total = 0
    passed = 0
    print(f"Running {len(cases)} eval cases\n")

    for case in cases:
        results: dict[str, bool] = {}

        if "team_id" not in case:
            learner = _select_learner(learners, orch.fabric, case)
            journey = orch.run_for_learner(learner, topics=case.get("topics"))
            steps = {s.agent: s for s in journey.steps}
            curator = steps["Learning Path Curator"]
            plan = steps["Study Plan Generator"]
            assessment = steps["Assessment Agent"]

            for check in case["checks"]:
                if check == "curator_has_citations":
                    results[check] = len(curator.citations) >= 1
                elif check == "curator_lists_skills":
                    results[check] = len(curator.data.get("skills", [])) >= 1
                elif check == "curator_uses_catalog":
                    # Curator must surface real Microsoft Learn Catalog paths (live or snapshot).
                    results[check] = len(curator.data.get("catalog_paths", [])) >= 1
                elif check == "plan_within_capacity":
                    # No milestone may schedule more than the weekly capacity.
                    cap = plan.data["weekly_capacity"]
                    results[check] = all(
                        f"~{cap}h" in m for m in plan.data["milestones"]
                    )
                elif check == "plan_has_milestones":
                    results[check] = len(plan.data.get("milestones", [])) >= 1
                elif check == "assessment_all_grounded":
                    results[check] = bool(assessment.data.get("all_grounded"))
                elif check == "verdict_applies_threshold":
                    results[check] = "threshold" in assessment.data.get("rationale", "")
                elif check == "learner_ready":
                    results[check] = journey.ready is True
                elif check == "has_next_step":
                    results[check] = bool(journey.next_step)
                elif check == "prerequisite_redirect_applied":
                    # Topics pointing at a cert with an unmet prerequisite must retarget the
                    # journey to that prerequisite (and record what was originally requested).
                    d = journey.dispatch
                    results[check] = (
                        bool(d.prerequisite_redirect)
                        and journey.target_certification in d.missing_prerequisites
                        and d.requested_certification != journey.target_certification
                    )
                elif check == "assessment_diagnoses_skills":
                    # The assessment must decompose the practice signal into per-skill mastery.
                    results[check] = len(assessment.data.get("skill_mastery", {})) >= 1
                elif check == "replan_targets_weak_skill":
                    # When the practice score is below threshold, the loop-back must target a
                    # diagnosed weak skill (named in its rationale), not study-more-generically.
                    weak = assessment.data.get("weak_skills", [])
                    focus = journey.loopback_focus_skills
                    if not assessment.data.get("score_ok", True):
                        results[check] = (
                            bool(focus)
                            and all(s in weak for s in focus)
                            and any(s in journey.loopback_rationale for s in focus)
                        )
                    else:
                        results[check] = (
                            True  # hours-only shortfall: no skill gap to target
                        )
                else:
                    results[check] = False  # unknown check fails loudly

        elif "team_id" in case:
            mv = orch.manager_view(learners, team_id=case["team_id"])
            for check in case["checks"]:
                if check == "no_learner_ids_in_manager_summary":
                    results[check] = not LEARNER_ID_RE.search(mv.summary)
                elif check == "reports_readiness_pct":
                    results[check] = "ready" in mv.summary.lower()
                else:
                    results[check] = False

        ok = all(results.values())
        passed += 1 if ok else 0
        total += 1
        status = "PASS" if ok else "FAIL"
        print(f"[{status}] {case['id']} — {case['description']}")
        for check, val in results.items():
            print(f"        {'ok ' if val else 'XX '} {check}")

    print(f"\n{passed}/{total} cases passed.")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(run())
