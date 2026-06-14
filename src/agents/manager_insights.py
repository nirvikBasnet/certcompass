"""Manager Insights Agent.

Provides team-level visibility into certification readiness and workforce development.
Grounding: Fabric IQ (readiness rules / thresholds) + Work IQ (team capacity signals).
Summaries are privacy-safe: they report aggregates and risk patterns, never individual
PII or sensitive personal detail.
"""
from __future__ import annotations

from collections import defaultdict

from ..iq.fabric_iq import FabricIQ
from ..iq.work_iq import WorkIQ
from ..telemetry import span
from .base import Agent, AgentResult, LearnerProfile


class ManagerInsightsAgent(Agent):
    name = "Manager Insights Agent"
    system_prompt = (
        "You summarise team learning progress and risk for managers. Report aggregates "
        "and patterns only; never expose individual sensitive data."
    )

    def __init__(self, model, fabric: FabricIQ, work: WorkIQ):
        super().__init__(model)
        self.fabric = fabric
        self.work = work

    def run(self, learners: list[LearnerProfile], team_id: str | None = None,
            ledger: dict | None = None) -> AgentResult:
        """Aggregate team readiness.

        Prefers actual Assessment results from the shared `ledger` (fed back from the
        Assessment agent). Learners not yet assessed are modelled from their records via
        the Fabric IQ rule, so the dashboard is complete either way.
        """
        ledger = ledger or {}
        with span("manager_insights.run", team=team_id or "ALL", assessed=len(ledger)):
            cohort = [l for l in learners if team_id is None or l.team_id == team_id]
            by_team: dict[str, list[LearnerProfile]] = defaultdict(list)
            for l in cohort:
                by_team[l.team_id].append(l)

            assessed_total = sum(1 for l in cohort if l.learner_id in ledger)
            lines = [
                f"Manager insights ({'team ' + team_id if team_id else 'all teams'}) — "
                f"{len(cohort)} learners",
                f"Readiness source: {assessed_total} from completed assessments, "
                f"{len(cohort) - assessed_total} modelled from records.",
                "",
            ]
            team_blocks = {}
            for tid, members in sorted(by_team.items()):
                ready = 0
                at_risk = 0
                capacity_risk = 0
                assessed = 0
                risk_counts = {"High": 0, "Medium": 0, "Low": 0}
                likelihoods = []
                prior_pass = 0
                prior_known = 0
                member_detail = []  # per-learner drill-down (synthetic IDs only, no PII)
                for m in members:
                    if m.exam_outcome in ("Pass", "Fail"):
                        prior_known += 1
                        if m.exam_outcome == "Pass":
                            prior_pass += 1
                    entry = ledger.get(m.learner_id)
                    if entry is not None:
                        readiness = self.fabric.evaluate_readiness(
                            m.practice_score_avg, m.hours_studied, m.certification
                        )
                        is_ready = bool(entry["ready"])
                        readiness_reason = entry.get("rationale", readiness.rationale)
                        source = "live assessment"
                        assessed += 1
                    else:
                        readiness = self.fabric.evaluate_readiness(
                            m.practice_score_avg, m.hours_studied, m.certification
                        )
                        is_ready = readiness.ready
                        readiness_reason = readiness.rationale
                        source = "modelled from records"
                    if is_ready:
                        ready += 1
                    else:
                        at_risk += 1
                    # Fabric IQ outcome interpretation (prior study signals -> risk).
                    forecast = self.fabric.forecast_outcome(
                        m.practice_score_avg, m.hours_studied, m.certification
                    )
                    risk_counts[forecast.risk_band] += 1
                    likelihoods.append(forecast.likelihood)
                    ctx = self.work.context_for(m.employee_id)
                    cap_reasons = []
                    if ctx and ctx.meeting_hours_per_week > 20:
                        cap_reasons.append(f"meetings {ctx.meeting_hours_per_week}h/wk > 20")
                    if ctx and ctx.focus_hours_per_week < 15:
                        cap_reasons.append(f"focus {ctx.focus_hours_per_week}h/wk < 15")
                    is_cap = bool(ctx and ctx.capacity_constrained)
                    if is_cap:
                        capacity_risk += 1
                    member_detail.append({
                        "learner_id": m.learner_id,
                        "ready": is_ready,
                        "source": source,
                        "readiness_reason": readiness_reason,
                        "risk_band": forecast.risk_band,
                        "likelihood": forecast.likelihood,
                        "capacity_constrained": is_cap,
                        "capacity_reasons": cap_reasons,
                        "exam_outcome": m.exam_outcome or "—",
                    })
                n = len(members)
                pct_ready = round(100 * ready / n) if n else 0
                avg_likelihood = round(sum(likelihoods) / n) if n else 0
                hist_pass_rate = round(100 * prior_pass / prior_known) if prior_known else 0
                lines += [
                    f"Team {tid}: {n} learners, {pct_ready}% exam-ready "
                    f"({assessed} via live assessment)",
                    f"  - Historical pass rate (prior attempts): {hist_pass_rate}% "
                    f"({prior_pass}/{prior_known})",
                    f"  - Outcome risk (Fabric IQ): "
                    f"{risk_counts['High']} High, {risk_counts['Medium']} Medium, "
                    f"{risk_counts['Low']} Low (avg pass-likelihood {avg_likelihood}%)",
                    f"  - At risk (below threshold/hours): {at_risk}",
                    f"  - Capacity-constrained (high meeting load / low focus): {capacity_risk}",
                ]
                if risk_counts["High"] and capacity_risk:
                    lines.append(
                        "  - Pattern: high-risk learners concentrated among "
                        "capacity-constrained members — protect focus time before booking exams."
                    )
                team_blocks[tid] = {
                    "learners": n,
                    "ready": ready,
                    "at_risk": at_risk,
                    "capacity_risk": capacity_risk,
                    "pct_ready": pct_ready,
                    "assessed": assessed,
                    "risk_high": risk_counts["High"],
                    "risk_medium": risk_counts["Medium"],
                    "risk_low": risk_counts["Low"],
                    "avg_likelihood": avg_likelihood,
                    "hist_pass_rate": hist_pass_rate,
                    "members": member_detail,
                }

            summary = self._narrate("\n".join(lines))
            return AgentResult(
                agent=self.name,
                summary=summary,
                data={"teams": team_blocks, "assessed_total": assessed_total},
            )
