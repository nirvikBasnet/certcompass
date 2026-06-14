"""CertCompass — Streamlit demo frontend.

A lightweight UI over the same multi-agent backend used by the CLI. It reuses the
Orchestrator directly (no API layer), so the live Foundry model, the IQ layers, and the
grounded reasoning are exactly what you see in `python -m src.main`.

Run:
    streamlit run app/streamlit_app.py
"""
from __future__ import annotations

import html
import os
import sys
from pathlib import Path

# Keep the console clean during a demo; must be set before importing src.
os.environ.setdefault("LEARN_AGENT_TRACE", "0")

# Allow `from src...` when Streamlit runs this file directly.
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

from src.orchestrator import Orchestrator, load_learners  # noqa: E402

AGENT_ICONS = {
    "Learning Path Curator": "🧭",
    "Study Plan Generator": "🗓️",
    "Engagement Agent": "🔔",
    "Assessment Agent": "📝",
    "Manager Insights Agent": "📊",
}

# What each agent grounds itself in (IQ layers + external tools).
AGENT_USES = {
    "Learning Path Curator": ["Foundry IQ", "Fabric IQ", "Learn MCP", "Learn Catalog"],
    "Study Plan Generator": ["Fabric IQ", "Work IQ"],
    "Engagement Agent": ["Work IQ", "Google Calendar"],
    "Assessment Agent": ["Foundry IQ", "Fabric IQ", "Learn MCP"],
    "Manager Insights Agent": ["Fabric IQ", "Work IQ"],
}
BADGE_COLOR = {
    "Foundry IQ": "blue",
    "Fabric IQ": "green",
    "Work IQ": "orange",
    "Learn MCP": "violet",
    "Learn Catalog": "red",
    "Google Calendar": "gray",
}


def uses_badges(agent: str) -> str:
    """Colored badge markdown for the IQ layers / tools an agent uses."""
    return badges(AGENT_USES.get(agent, []))


def badges(layers) -> str:
    """Colored badge markdown for an arbitrary list of IQ layers / sources."""
    return " ".join(f":{BADGE_COLOR.get(l, 'gray')}-badge[{l}]" for l in layers)


@st.cache_resource(show_spinner=False)
def get_orchestrator() -> Orchestrator:
    """Build the orchestrator once (IQ layers + model client are reused across reruns)."""
    return Orchestrator()


@st.cache_data(show_spinner=False)
def get_learners():
    return load_learners()


def render_citations(citations) -> None:
    """Render citations as a small, collapsible block. Uses an HTML <details> element so it can
    nest inside the agent expander (Streamlit's st.expander can't be nested) and stay compact."""
    if not citations:
        return
    rows = []
    for c in citations:
        src = html.escape(str(c.source))
        head = html.escape(str(c.heading))
        snip = html.escape(str(c.snippet or ""))
        rows.append(
            f"<li style='margin:0 0 5px 0'><b>{src}</b> › <i>{head}</i>"
            f"<div style='color:#888'>{snip}</div></li>"
        )
    st.markdown(
        "<details style='font-size:0.78em; color:#777; margin-top:6px'>"
        f"<summary style='cursor:pointer'>📚 {len(citations)} grounded citation(s)</summary>"
        f"<ul style='margin:6px 0 0 0; padding-left:18px'>{''.join(rows)}</ul></details>",
        unsafe_allow_html=True,
    )


def render_skill_mastery(mastery: dict, threshold: int, weak: list) -> None:
    """Per-skill mastery bars — the diagnosis that drives targeted remediation."""
    if not mastery:
        return
    weak_set = set(weak or [])
    st.caption(f"🧪 Skill mastery (Fabric IQ decomposition · pass bar {threshold}%):")
    for skill, val in sorted(mastery.items(), key=lambda kv: kv[1]):
        gap = skill in weak_set
        tag = " :red-badge[gap]" if gap else " :green-badge[ok]"
        st.markdown(f"**{skill}** — {val}%{tag}")
        st.progress(min(100, int(val)) / 100)
    if weak:
        st.caption(f"→ Weakest: **{', '.join(weak)}** — remediation targets these.")


def render_learning_resources(step) -> None:
    """Curator resources, grouped by source with a tool badge next to each heading."""
    res = step.data.get("resource_items", [])
    cat = step.data.get("catalog_items", [])
    if not res and not cat:
        return
    st.markdown("**📚 Learning resources**")
    if res:
        st.markdown("Microsoft Learn docs  " + badges(["Learn MCP"]))
        for r in res:
            url = r.get("url", "")
            title = r.get("title", "")
            st.markdown(f"- [{title}]({url})" if url else f"- {title}")
    if cat:
        hrs = step.data.get("catalog_hours", 0)
        st.markdown(f"Learning paths  " + badges(["Learn Catalog"]) + f"  · ~{hrs}h total")
        for p in cat:
            meta = f"  \n  <span style='font-size:0.8em;color:#888'>{p.get('level','')} · {p.get('duration_min',0)} min</span>"
            st.markdown(f"- [{p.get('title','')}]({p.get('url','')}){meta}",
                        unsafe_allow_html=True)


def render_step(step, expanded: bool = False) -> None:
    """Render one agent's result as a collapsible dropdown, tagged with what it uses."""
    icon = AGENT_ICONS.get(step.agent, "🤖")
    uses = AGENT_USES.get(step.agent, [])
    # Tags in the dropdown header (visible while collapsed) + badges inside.
    label = f"{icon} {step.agent}" + (f"  —  uses: {', '.join(uses)}" if uses else "")
    with st.expander(label, expanded=expanded):
        if uses:
            st.markdown("**Grounding:** " + uses_badges(step.agent))
        st.markdown(step.summary)
        if step.agent == "Learning Path Curator":
            render_learning_resources(step)
        render_citations(step.citations)


def learner_journey_page(orch: Orchestrator, learners) -> None:
    st.subheader("Learner journey")
    ids = [f"{l.learner_id} — {l.role}" for l in learners]
    choice = st.selectbox("Choose a learner", ids, index=0)
    learner = learners[ids.index(choice)]

    # Step 0 — Input: the topics the learner wishes to learn (drives the Dispatcher).
    topics = st.text_input(
        "Topics the learner wishes to learn",
        placeholder="e.g. Azure Functions, Storage, API development",
        help="The Dispatcher maps these topics to the best-matching certification. "
             "Leave blank to use the role's default certification.",
    )

    st.metric("Role", learner.role)
    st.caption("ℹ️ The Dispatcher chooses the target certification from your topics (or the "
               "role's default if blank). The signals fed into each assessment (practice "
               "score, hours) are shown right before that round runs.")

    # Step 1 — Dispatcher + readiness subworkflow, revealed agent-by-agent as each completes.
    if st.button("▶ Build readiness plan", type="primary", use_container_width=True):
        st.session_state.pop("journey", None)
        journey = None
        progress = st.empty()
        # Immediate feedback the instant the button is pressed — the live agents (Curator
        # grounding, MCP, Catalog, model) take a few seconds, so show an animated spinner
        # that persists for the whole build, with per-agent status updates as each finishes.
        progress.info("⏳ **Building readiness plan…** dispatching topics and running the agent team")
        with st.spinner("Building readiness plan — curating, planning, scheduling…"):
            for kind, payload in orch.iter_prepare(learner, topics=topics):
                if kind == "dispatch":
                    journey = payload
                    progress.info(f"🧭 Target: **{journey.target_certification}** — "
                                  "running Curator → Study Plan → Engagement…")
                elif kind == "step":
                    # Each agent's result drops in as its own expander, in order.
                    render_step(payload)
                    progress.info(f"✓ {payload.agent} done — running next agent…")
        progress.success("Readiness plan ready ✓")
        st.session_state["journey"] = journey
        st.rerun()

    journey = st.session_state.get("journey")
    if not journey or journey.learner.learner_id != learner.learner_id:
        st.info("Enter topics (optional) and press **Build readiness plan** to start.")
        return

    # Dispatcher decision — make it explicit what topics arrived and what was decided.
    if journey.dispatch:
        if journey.topics:
            st.caption(f"📥 Topics received: {', '.join(journey.topics)}")
        if journey.dispatch.prerequisite_redirect:
            req = journey.dispatch.requested_certification
            miss = ", ".join(journey.dispatch.missing_prerequisites)
            st.warning(
                f"🎓 **Prerequisite first:** your topics point to **{req}**, but it requires "
                f"**{miss}**, which isn't complete yet. Building your path to "
                f"**{journey.target_certification}** first — then you'll be ready for **{req}**.")
            st.caption(journey.dispatch.rationale)
        elif journey.dispatch.from_topics:
            st.success(f"🧭 **Dispatcher matched your topics → {journey.target_certification}**: "
                       f"{journey.dispatch.rationale}")
        elif journey.topics:
            st.warning(
                f"🧭 Couldn't map topics {journey.topics} to a known certification — "
                f"defaulted to the role's certification **{journey.target_certification}**. "
                "Try skill-like terms, e.g. *Azure Functions*, *CI/CD*, *Data Pipelines*, "
                "*Governance*."
            )
        else:
            st.info(f"🧭 No topics entered — using the role's default certification "
                    f"**{journey.target_certification}**.")
        st.markdown("**Dispatcher grounding:** "
                    ":green-badge[Fabric IQ] :blue-badge[Foundry IQ]")

    # Sequential readiness subworkflow steps (the initial three; assessments render per round).
    initial = [s for s in journey.steps if s.agent != "Assessment Agent"]
    for step in initial:
        render_step(step)
        # The Engagement Agent's study sessions become bookable Google Calendar events.
        if step.agent == "Engagement Agent" and step.data.get("calendar_ics"):
            events = step.data.get("calendar_events", [])
            # One big collapsible listing ALL booked sessions (kept out of the booking box).
            with st.expander(f"📅 {len(events)} bookable study sessions", expanded=False):
                for ev in events:
                    st.markdown(f"- {ev}")
            with st.container(border=True):
                st.markdown("Add these study sessions to **Google Calendar**:")
                col_a, col_b = st.columns(2)
                col_a.download_button(
                    "⬇️ Add to Google Calendar (.ics)",
                    data=step.data["calendar_ics"],
                    file_name=f"certcompass_{journey.learner.learner_id}_study.ics",
                    mime="text/calendar",
                    use_container_width=True,
                )
                # Default: book in the learner's own location (a Work IQ signal — now a real
                # IANA zone). The override is for the demo case where you're booking another
                # learner's plan onto *your* calendar and want *your* local times.
                learner_tz = step.data.get("timezone", "") or "learner"
                learner_loc = step.data.get("location", "") or learner_tz
                LEARNER_OPT = f"Learner's location — {learner_loc}"
                tz_options = [
                    LEARNER_OPT, "Australia/Sydney", "Australia/Melbourne", "Australia/Perth",
                    "UTC", "America/Los_Angeles", "America/New_York", "Europe/London",
                    "Asia/Singapore", "Asia/Kolkata",
                ]
                default_tz = orch.settings.google_calendar_tz
                idx = tz_options.index(default_tz) if default_tz in tz_options else 0
                tz_choice = st.selectbox(
                    "Book in timezone", tz_options, index=idx,
                    key=f"tz_{journey.learner.learner_id}",
                    help="Default = the learner's Work IQ location. Override to book at your "
                         "own local time when testing on your calendar.")
                book_tz = "" if tz_choice == LEARNER_OPT else tz_choice

                # Live booking via the Google Calendar API (direct). Active only when OAuth
                # credentials exist; otherwise the .ics export remains the path.
                configured = orch.gcal.is_configured
                if col_b.button("📆 Book live on Google Calendar",
                                use_container_width=True, disabled=not configured,
                                help=None if configured else
                                "Add Google OAuth credentials (credentials.json) to enable live "
                                "booking. Without them, use the .ics export."):
                    with st.spinner("Booking study sessions on Google Calendar…"):
                        res = orch.book_study_sessions(journey, timezone=book_tz)
                    (st.success if res.live else st.info)(res.detail)
                    links = res.links or []
                    if links:
                        with st.expander(f"📅 {len(links)} event(s) created — open in Google "
                                         "Calendar", expanded=True):
                            for n, link in enumerate(links, 1):
                                st.markdown(f"{n}. [View event]({link})")
                if not configured:
                    st.caption("ℹ️ Live booking is **off** (no Google OAuth credentials). "
                               "The `.ics` export works with zero setup and imports into "
                               "Google Calendar.")

    # Render each completed assessment round as a dropdown, with its verdict below.
    assessments = [s for s in journey.steps if s.agent == "Assessment Agent"]
    for rnd in journey.rounds:
        i = rnd["attempt"]
        # Show exactly what is fed into this assessment round, before its result.
        st.info(f"📥 **Feeding into Assessment — round {i}:** practice "
                f"**{rnd.get('fed_score', '?')}%**, hours **{rnd.get('fed_hours', '?')}h**, "
                f"target **{rnd.get('certification', journey.target_certification)}**")
        uses = ', '.join(AGENT_USES["Assessment Agent"])
        with st.expander(f"📝 Assessment — round {i}: questions & grounding  —  uses: {uses}",
                         expanded=False):
            st.markdown("**Grounding:** " + uses_badges("Assessment Agent"))
            if rnd.get("progress_note"):
                st.caption(f"↺ {rnd['progress_note']}")
            if i - 1 < len(assessments):
                st.markdown(assessments[i - 1].summary)
        # Per-run skill mastery — shown openly right after the round (not hidden), and
        # persisted because it lives on journey.rounds.
        render_skill_mastery(rnd.get("skill_mastery", {}), orch.fabric.pass_threshold,
                             rnd.get("weak_skills", []))
        if rnd["ready"]:
            st.success(f"✅ Round {i}: READY — {rnd['rationale']}")
        else:
            st.error(f"🔁 Round {i}: NOT READY — {rnd['rationale']}")

    # Terminal states.
    if journey.ready:
        st.success(f"🎓 {journey.decision}")
        return
    if journey.escalated:
        st.error(f"⛔ {journey.decision}")
        return

    # Loop-back: show the revised plan, then REOPEN the gate for human re-approval + re-assess.
    if journey.loopback_steps:
        st.markdown("### ↺ Loop-back replan")
        if journey.loopback_focus_skills:
            st.warning("🎯 **Targeted remediation** — the revised plan focuses on the "
                       "weakest diagnosed skill(s): "
                       + ", ".join(f"**{s}**" for s in journey.loopback_focus_skills)
                       + ". The next assessment shows these lifted after focused study.")
        st.info(journey.loopback_rationale)
        for step in journey.loopback_steps:
            render_step(step)

    # Human-in-the-loop gate (initial assessment, or re-assessment after a revised plan).
    if journey.awaiting_assessment:
        # Preview the exact signals the upcoming assessment will receive — BEFORE clicking.
        ps, ph, will_progress = orch.preview_next_signals(journey)
        st.info(f"📥 **Will feed into Assessment — round {journey.attempt + 1}:** practice "
                f"**{ps}%**, hours **{ph}h**, target **{journey.target_certification}**"
                + ("  _(projected after completing the revised plan)_" if will_progress else ""))
        if journey.remediation_pending:
            st.warning(f"🧑‍⚖️ **Human-in-the-loop (round {journey.attempt + 1}):** has the "
                       "learner completed the revised plan and is ready to be re-assessed?")
            label = "✅ Completed revised plan — re-assess"
        else:
            st.warning("🧑‍⚖️ **Human-in-the-loop:** is the learner ready to be assessed?")
            label = "✅ Confirm ready — run assessment"
        if st.button(label, type="primary", use_container_width=True):
            with st.spinner("Assessment Agent generating grounded, cited questions…"):
                orch.assess(journey)
                st.session_state["journey"] = journey
            st.rerun()


def _list_members(members, kind: str) -> None:
    """Render a drill-down list of learners with the reason for their bucket."""
    if not members:
        st.caption("None.")
        return
    for m in members:
        rid = f"**{m['learner_id']}**"
        # The IQ layers behind the decision: a live assessment uses Foundry IQ (grounded
        # questions) + Fabric IQ (verdict); a modelled verdict uses Fabric IQ only.
        readiness_layers = (["Foundry IQ", "Fabric IQ"]
                            if m["source"] == "live assessment" else ["Fabric IQ"])
        if kind == "ready":
            st.markdown(f"{rid} — ✅ ready ({m['source']}) · risk {m['risk_band']} "
                        f"({m['likelihood']}%)  \n  {m['readiness_reason']}  \n  "
                        f"decided by: {badges(readiness_layers)}")
        elif kind == "at_risk":
            st.markdown(f"{rid} — 🔁 not ready ({m['source']}) · risk {m['risk_band']} "
                        f"({m['likelihood']}%)  \n  {m['readiness_reason']}  \n  "
                        f"decided by: {badges(readiness_layers)} · risk: {badges(['Fabric IQ'])}")
        elif kind == "capacity":
            st.markdown(f"{rid} — ⏳ {', '.join(m['capacity_reasons']) or 'constrained'}  \n  "
                        f"decided by: {badges(['Work IQ'])}")
    st.caption("Synthetic learner IDs only — no personal data.")


def manager_dashboard_page(orch: Orchestrator, learners) -> None:
    st.subheader("Manager dashboard")
    teams = sorted({l.team_id for l in learners})
    scope = st.selectbox("Team", ["All teams", *teams], index=0)
    team_id = None if scope == "All teams" else scope

    result = orch.manager_view(learners, team_id=team_id)
    blocks = result.data.get("teams", {})

    # Aggregate metric cards.
    total = sum(b["learners"] for b in blocks.values())
    ready = sum(b["ready"] for b in blocks.values())
    at_risk = sum(b["at_risk"] for b in blocks.values())
    capacity = sum(b["capacity_risk"] for b in blocks.values())
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Learners", total)
    m2.metric("Exam-ready", ready, f"{round(100 * ready / total) if total else 0}%")
    m3.metric("At risk", at_risk)
    m4.metric("Capacity-constrained", capacity)

    st.divider()
    for tid, b in blocks.items():
        with st.container(border=True):
            st.markdown(f"#### 📊 Team {tid}")
            t1, t2, t3, t4 = st.columns(4)
            t1.metric("Exam-ready", f"{b['pct_ready']}%")
            t1.markdown(badges(["Fabric IQ"]))
            t2.metric("At risk", b["at_risk"])
            t2.markdown(badges(["Fabric IQ"]))
            t3.metric("Capacity-constrained", b["capacity_risk"])
            t3.markdown(badges(["Work IQ"]))
            t4.metric("Historical pass rate", f"{b.get('hist_pass_rate', 0)}%",
                      help="Share of the team that passed a prior exam attempt "
                           "(from the exam_outcome signal).")
            t4.markdown(badges(["records"]))
            st.progress(b["pct_ready"] / 100)

            # Click-to-drill-down: who, and why (synthetic IDs only — no PII).
            members = b.get("members", [])
            p1, p2, p3 = st.columns(3)
            with p1.popover(f"👤 Exam-ready ({b['ready']})"):
                _list_members([m for m in members if m["ready"]], kind="ready")
            with p2.popover(f"⚠️ At risk ({b['at_risk']})"):
                _list_members([m for m in members if not m["ready"]], kind="at_risk")
            with p3.popover(f"⏳ Capacity-constrained ({b['capacity_risk']})"):
                _list_members([m for m in members if m["capacity_constrained"]],
                              kind="capacity")

    with st.expander("Narrative summary (aggregate, privacy-safe)"):
        st.markdown(result.summary)


def cohort_run_page(orch: Orchestrator, learners) -> None:
    st.subheader("Cohort run")
    st.caption("Runs the full flow for every learner, then surfaces manager insights built "
               "entirely from the live assessments.")
    teams = sorted({l.team_id for l in learners})
    scope = st.selectbox("Cohort", ["All teams", *teams], index=0)
    team_id = None if scope == "All teams" else scope
    topics = st.text_input("Topics for the cohort (optional)",
                           placeholder="e.g. CI/CD, Monitoring")

    if st.button("▶ Run whole cohort", type="primary", use_container_width=True):
        cohort = [l for l in learners if team_id is None or l.team_id == team_id]
        with st.spinner(f"Running {len(cohort)} learners through the full flow…"):
            journeys, manager = orch.run_cohort(learners, team_id=team_id, topics=topics)
            st.session_state["cohort"] = (journeys, manager)

    bundle = st.session_state.get("cohort")
    if not bundle:
        st.info("Press **Run whole cohort** to assess everyone and build the dashboard.")
        return
    journeys, manager = bundle

    rows = []
    for j in journeys:
        f = orch.fabric.forecast_outcome(
            j.learner.practice_score_avg, j.learner.hours_studied, j.target_certification
        )
        rows.append({
            "Learner": j.learner.learner_id,
            "Role": j.learner.role,
            "Target": j.target_certification,
            "Verdict": "READY" if j.ready else "loop-back",
            "Risk": f.risk_band,
            "Pass-likelihood": f"{f.likelihood}%",
        })
    st.dataframe(rows, use_container_width=True, hide_index=True)

    st.divider()
    blocks = manager.data.get("teams", {})
    total = sum(b["learners"] for b in blocks.values())
    ready = sum(b["ready"] for b in blocks.values())
    high = sum(b["risk_high"] for b in blocks.values())
    m1, m2, m3 = st.columns(3)
    m1.metric("Learners", total)
    m2.metric("Exam-ready", ready, f"{round(100 * ready / total) if total else 0}%")
    m3.metric("High risk", high)
    with st.expander("Manager narrative"):
        st.markdown(manager.summary)


def main() -> None:
    st.set_page_config(page_title="CertCompass", page_icon="🧭", layout="wide")
    orch = get_orchestrator()
    learners = get_learners()

    st.title("🧭 CertCompass")
    st.caption("Enterprise Multi-Agent Certification Readiness System — *your team's path to certified.*")

    with st.sidebar:
        st.header("System")
        live = orch.model.name == "foundry"
        st.markdown(f"**Model backend:** `{orch.model.name}`"
                    + ("  🟢 live" if live else "  ⚪ offline mock"))
        st.markdown(
            "**IQ layers**\n\n"
            "- 🔎 Foundry IQ — grounding + citations\n"
            "- 🧩 Fabric IQ — semantics & rules\n"
            "- 🕓 Work IQ — work-context signals"
        )
        mcp_live = getattr(orch.mcp, "is_live", False)
        st.markdown("**Tool:** Microsoft Learn MCP"
                    + ("  🟢 live" if mcp_live else "  ⚪ (calls on first lookup)"))
        st.divider()
        page = st.radio("View", ["Learner journey", "Manager dashboard", "Cohort run"])
        st.divider()
        # Clears cached resources so code edits take effect without restarting the server.
        if st.button("🔄 Rebuild system", help="Reload agents/config after a code change"):
            st.cache_resource.clear()
            st.cache_data.clear()
            st.session_state.pop("journey", None)
            st.rerun()
        st.caption("⚠️ Synthetic data only — for demonstration, no PII.")

    if page == "Learner journey":
        learner_journey_page(orch, learners)
    elif page == "Manager dashboard":
        manager_dashboard_page(orch, learners)
    else:
        cohort_run_page(orch, learners)


# Streamlit runs this file as the main module, so this guard fires under `streamlit run`.
if __name__ == "__main__":
    main()
