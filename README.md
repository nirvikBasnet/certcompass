# Enterprise Learning — Multi-Agent Reasoning System

A multi-agent enterprise learning system for the **Microsoft Foundry — Battle #2:
Reasoning Agents** challenge. It helps organisations run internal team certification
programmes: curating grounded learning paths, generating workload-aware study plans,
adapting engagement to work context, assessing readiness with cited questions, and giving
managers privacy-safe visibility into team readiness and risk.

> ⚠️ **Synthetic data only.** Every learner, employee, work signal, document, and metric in
> this repo is fabricated for demonstration (IDs like `L-1001`, `EMP-001`, `TEAM-A`). No real
> people, no PII, no customer data, no secrets.

---

## Quickstart

```bash
python3 -m venv .venv && source .venv/bin/activate   # macOS/Linux
# pip install -r requirements.txt                    # optional — see "Runs offline" below

python -m src.main                  # full demo: two contrasting learners + manager roll-up
python -m src.main --learner L-1001 # single learner journey
python -m src.main --learner L-1001 --topics "CI/CD, GitHub Actions"  # topics drive the cert target
python -m src.main --learner L-1001 --hold                            # stop at human-in-the-loop gate
python -m src.main --learner L-1001 --loop                            # drive the full gated re-assessment loop
python -m src.main --manager TEAM-A # manager view for one team
python -m src.main --cohort         # run the whole cohort, then manager insights from live assessments
python -m src.main --cohort TEAM-A  # same, scoped to one team
python -m evals.run_evals           # run the evaluation rubric (expect 7/7)

streamlit run app/streamlit_app.py  # interactive demo UI (learner journey + manager dashboard)
```

### Demo UI
The Streamlit app (`app/streamlit_app.py`) is the easiest way to demo: pick a learner and
watch the agent team produce a grounded path, a workload-aware plan, engagement timing, and
a READY / loop-back verdict — plus a manager dashboard with team readiness metrics. It reuses
the same `Orchestrator`, so it runs against your live Foundry model when `.env` is configured
and the offline mock otherwise.

### Runs offline by default
With no Azure configuration the system uses a **deterministic mock model** and **local
grounding**, so the demo and evals always run with zero external dependencies. To use a live
Microsoft Foundry / Azure OpenAI model, copy `.env.example` to `.env` and set
`AZURE_AI_PROJECT_ENDPOINT` + `AZURE_AI_MODEL_DEPLOYMENT`. The agents' grounded reasoning runs
in Python against the IQ layers; the model is the narration layer, so behaviour stays reliable
either way.

---

## Architecture

![CertCompass architecture](certCompass-architecture.png)


```
 Learner ─ topics ─▶ Dispatcher ─▶ ┌── Sequential Readiness Subworkflow ──┐
 "what I want          (topics→     │  Curator → Study Plan → Engagement   │
  to learn"             cert)       └───────────────┬──────────────────────┘
                                                    ▼
                                  🧑‍⚖️ Human-in-the-loop: "ready to be assessed?"
                                                    ▼
                                          Assessment Agent (grounded, cited)
                                          ┌─────────┴──────────┐
                                   pass ▶ advance        fail ▶ loop back ↺
                                                    │
                                                    ▼
                          Manager Insights Agent ──▶ Manager (team readiness + risk)

   Grounded by:  Foundry IQ (grounding+citations) · Fabric IQ (semantics) · Work IQ
                 + Microsoft Learn MCP tool
```

**Flow (matches the baseline scenario step-for-step):**
1. **Input** — the learner provides the **topics they wish to learn**.
2. **Dispatcher** (`src/dispatcher.py`) — maps those topics to the best-matching certification.
3. **Readiness subworkflow** — Curator → Study Plan → Engagement (sequential).
4. **Human-in-the-loop gate** — confirm "ready to be assessed?" before assessment.
5. **Assessment** — grounded, cited readiness evaluation.
6. **Decision** — pass → recommend next certification; fail → loop back to preparation.
7. **Manager Insights** — aggregate team readiness, risk, and completion patterns.

### Agents (`src/agents/`)
| Agent | Responsibility | Grounding |
|-------|----------------|-----------|
| **Learning Path Curator** | Map role/cert → skills + cited resources (incl. **real, skill-ranked Learn Catalog paths** + a real study-duration estimate) | Foundry IQ + Fabric IQ + Learn MCP + Learn Catalog |
| **Study Plan Generator** | Workload-aware schedule, milestones, sequencing — **readiness-aware hours** (closes the practice-score gap, not just the hour count) via a shared schedule the Engagement Agent reuses | Fabric IQ + Work IQ |
| **Engagement Agent** | Reminder timing + study windows from work rhythm, **location-aware** (learner's IANA timezone) → **bookable Google Calendar events** (direct API / ICS) | Work IQ + Google Calendar |
| **Assessment Agent** | Grounded, cited questions (one from a **live Learn page** via MCP `docs_fetch`, rest from approved docs) + readiness verdict + **per-skill mastery diagnosis** (which skill is the gap) | Foundry IQ + Fabric IQ + Learn MCP |
| **Manager Insights Agent** | Team readiness %, **outcome-risk bands + avg pass-likelihood**, capacity risk (aggregate only) | Fabric IQ + Work IQ |

### Orchestration (`src/orchestrator.py` + `src/dispatcher.py`)
- **Dispatcher** — resolves learner topics → certification target (Fabric IQ ontology +
  Foundry IQ rationale), then hands off into the readiness subworkflow. **Prerequisite-aware:**
  if the matched cert needs a certification the learner hasn't completed (Fabric IQ
  `prerequisite_path()` over `completed_certs`), it **retargets to the earliest unmet
  prerequisite first** and shows the path (e.g. topics → AZ-400 but AZ-204 not held →
  *"starting with AZ-204 first; path: AZ-204 → AZ-400"*), keeping the originally-requested cert
  as the goal.
- **Planner-Executor** — `plan()` lays out the steps; `prepare()` runs the readiness
  subworkflow, `assess()` runs assessment + decision.
- **Human-in-the-loop** — `prepare()` stops at a "ready to be assessed?" gate
  (`awaiting_assessment`); `assess()` clears it. In the UI this is an explicit button;
  in the CLI use `--hold` to pause at the gate.
- **Critic / Verifier** — the Assessment agent only emits questions that trace to an approved
  source; the verdict gates on `all_grounded`.
- **Self-reflection loop (real, gated, iterative) with skill-gap-targeted remediation** — a
  `NOT READY` verdict doesn't just say "study more". The Assessment agent **decomposes the
  practice signal into per-skill mastery** (Fabric IQ `skill_mastery()`) and names the
  **weakest skill(s)**; `_build_replan()` then aims the **revised study plan at exactly those
  skills** (mastered first in the milestone sequence) and re-opens the human-in-the-loop gate.
  The learner completes the plan (working signals improve, and the targeted skill's deficit
  closes — visible as that skill climbing across rounds), a human re-approves, and the
  Assessment agent **re-runs**. This repeats (`max_attempts`, default 3) until `READY` (advance
  via the Fabric IQ `next_step` map) or escalation. `run_for_learner()` runs one gated round;
  `run_to_completion()` drives the whole loop (CLI `--loop`); the UI shows the per-skill mastery
  bars and the targeted skill each round.
- **Readiness ledger (feedback loop)** — `assess()` writes each result to a shared
  `readiness_ledger`; the **Manager Insights Agent** consumes it, reporting how many signals
  come from completed assessments vs modelled from records (falling back to recompute for
  unassessed learners).
- **Role-based specialisation** — each agent owns one responsibility.

### Microsoft IQ layers (`src/iq/`)
- **Foundry IQ** (`foundry_iq.py` + `foundry_remote.py`) — grounded retrieval with citations.
  **Real mode:** when `FOUNDRY_SEARCH_ENDPOINT` + `FOUNDRY_KNOWLEDGE_BASE` are set, it queries a
  real **Foundry IQ knowledge base** (Azure AI Search agentic retrieval, `KnowledgeBaseRetrievalClient`,
  GA api-version `2026-04-01`) via `DefaultAzureCredential`, mapping the knowledge base's answer +
  `references` onto the same `Citation` interface — so the Curator/Assessment/Dispatcher are
  unchanged; only the grounding *source* swaps. Auth is **`DefaultAzureCredential`** (grant the
  identity the **Search Index Data Reader** role) or, if simpler, an API key via
  `FOUNDRY_SEARCH_KEY`. The knowledge-source kind (azureBlob / searchIndex / web / …) is
  **auto-detected** from the service, and references resolve to the real source document names.
  **Local fallback:** absent that config (or on any runtime/auth/network error) it uses a
  zero-dependency keyword retriever over the synthetic `data/knowledge/` docs, so the demo and
  evals always run. Headline IQ integration; every curator/assessment answer is cited either way.
  *(Verified live against an Azure AI Search knowledge base with an azureBlob source.)*
- **Fabric IQ** (`fabric_iq.py`) — also **interprets prior study signals**:
  `forecast_outcome()` returns a pass-likelihood + risk band (Low/Medium/High), calibrated to
  the documented pattern (≥ recommended hours and ≥ threshold practice correlate with stronger
  outcomes). Used by the Manager Insights Agent to surface risk, not just ready/not-ready.
- **Fabric IQ** (`fabric_iq.py`) — semantic model / ontology (`data/semantic_model.json`):
  role→cert→skills, recommended hours, prerequisites, pass threshold, readiness rules, and
  advancement mapping.
- **Work IQ** (`work_iq.py`) — work-context signals (`data/work_signals.json`): meeting load,
  focus time, preferred slot, and **location** (a city label + real **IANA timezone**, e.g.
  *Sydney, AU · Australia/Sydney*) → weekly capacity, study windows, reminder strategy, and
  **location-aware scheduling**. The Engagement Agent schedules study sessions in the learner's
  *local* time and books them into Google Calendar in that timezone — so an 8am block is 8am
  where the learner actually is.

### Per-skill mastery — the diagnostic that makes loop-back *targeted*
A single overall practice score tells you a learner isn't ready; it doesn't tell you **which
skill** is the gap. `FabricIQ.skill_mastery()` decomposes the one overall score into a score
**per skill**, so a `NOT READY` verdict can point at the specific weakness and the revised plan
can target it (mastered first in the milestone sequence) — not just "study more". It is
**deterministic** (same inputs → same bars; no call-time randomness), computed in four steps:

1. **Stable per-skill offset (hash, not RNG).** Hash `"{learner_id}|{cert_id}|{skill}"` with
   SHA-256 and fold it into **−12…+12**. Because it hashes stable strings, the *same learner
   always has the same relative strengths/weaknesses*, every round and every run — reproducible,
   not random.
2. **Re-centre to ~0 mean.** Subtract the mean offset so the per-skill scores **average back to
   the overall practice score** — the breakdown can never drift above the headline number (no
   "all bars green but verdict NOT READY").
3. **Remediation closes the deficit.** A skill targeted by a previous loop-back can't stay below
   the learner's own average (`centered = max(centered, 0)`) — so a targeted skill visibly
   *climbs* across rounds as its gap closes; further gains come from the rising overall score,
   not an artificial boost that overshoots.
4. **Final score** = `practice_score + centered`, clamped to 0–100. `weak_skills()` then returns
   the skills below the pass threshold, weakest first — the remediation targets.

Worked example (L-1001, AZ-204, overall 58% → loop runs to READY):

| Round | Overall | Per-skill mastery | Verdict |
|------:|--------:|-------------------|---------|
| 1 | 58% | **Storage 56% ⚠**, API 58% ⚠, Functions 61% ⚠ → target Storage/API | NOT READY |
| 2 | 74% | API 74% ⚠, Storage 74% ⚠ *(deficit closed)*, Functions 77% | NOT READY |
| 3 | 81% | Storage 81%, API 81%, Functions 83% | **READY → advance** |

> **Honest framing:** the readiness **gate stays the overall score + hours** — per-skill mastery
> is a *diagnostic/targeting* layer, it doesn't change the pass rule. In production this
> decomposition would come from real per-objective LMS telemetry; here it is modelled
> deterministically from the overall signal so the synthetic demo stays reproducible.

### External tools
Two complementary live Microsoft integrations ground the **inputs** (the MCP grounds the
**docs**, the Catalog API grounds the **certification structure itself**), and a calendar
integration turns the **output** into action:

- **Microsoft Learn MCP** (`src/tools/learn_mcp.py`) — a **live** connection to the public
  Microsoft Learn MCP server (`https://learn.microsoft.com/api/mcp`, streamable-HTTP). The
  Curator calls its `microsoft_docs_search` tool for official, current learning paths/docs
  (results labelled `[microsoft-learn-mcp]`); the Assessment agent calls `microsoft_docs_fetch`
  to ground one question in a real Learn page. Network/`mcp` package are optional: on any
  failure it degrades gracefully to curated references (`[microsoft-learn-mcp (fallback)]`),
  so the demo always runs. Override or disable via `LEARN_MCP_URL`.
- **Microsoft Learn Catalog API** (`src/tools/learn_catalog.py`) — a **live** call to the public
  catalog (`https://learn.microsoft.com/api/catalog/`, no auth) for **real learning paths** with
  real titles, URLs, durations and levels. For the target cert it filters the catalog's
  `learningPaths` to the cert's role + product and **ranks them by skill-keyword relevance**
  (so AZ-204 surfaces *Implement Azure App Service web apps* / *Develop solutions that use Blob
  storage*, not a generic fundamentals path), then reports a **real catalog study estimate**
  (sum of path durations) alongside the synthetic recommended hours. Paths become first-class
  cited resources (`[learn-catalog]`). Resilience mirrors the MCP: on any failure — or when
  pinned to the mock backend — it serves a **snapshot of real catalog data** (`[learn-catalog
  (snapshot)]`), so the demo and evals always run and always show genuine paths. Uses `certifi`
  for HTTPS verification where the system bundle is missing (e.g. macOS). Override via
  `LEARN_CATALOG_URL`. The join hints (role/product/keywords) live in `data/semantic_model.json`
  per cert — data-driven, not hardcoded in Python.
- **Google Calendar** (`src/tools/calendar.py`) — turns the Engagement Agent's Work-IQ-timed
  study windows into **concrete, bookable calendar events**: the preferred slot sets the time of
  day, the timezone is carried through, and the capacity-constrained flag sets session length +
  cadence (shorter/fewer when overloaded). Two ways to book:
    - **`.ics` export (zero auth, always works)** — a standard VCALENDAR that imports into Google
      Calendar / Outlook / Apple Calendar. The Streamlit UI offers a one-click *Add to Google
      Calendar (.ics)* download. Deterministic UIDs mean re-imports update rather than duplicate.
    - **Live booking via the Google Calendar API (direct, primary)** — `GoogleCalendarClient.book()`
      calls the Calendar REST API (`events().insert()`) once per event, via
      `orchestrator.book_study_sessions()` (UI button *Book live on Google Calendar*). Auth is the
      standard Google desktop-app OAuth flow with a **least-privilege `calendar.events` scope**
      (`credentials.json` → `token.json`, both git-ignored secrets; `GOOGLE_CALENDAR_ID` can target
      a dedicated "Study" calendar). Sessions are booked in the **learner's Work IQ location**
      (real IANA timezone) so they land at sensible local hours; a per-booking timezone override
      (UI picker / `GOOGLE_CALENDAR_TZ`) covers the demo case of booking another learner's plan
      onto your own calendar. Activates only when OAuth credentials exist; absent or on any error
      it falls back to the `.ics`, so the demo always runs.
    - *(Optional alternate)* **Google Calendar MCP** — `CalendarMCPClient.book()` routes the same
      events through a calendar MCP server (`create_event` over streamable-HTTP) when
      `CALENDAR_MCP_URL` is set, for those who prefer an MCP path over the direct API.
  Events are privacy-safe (synthetic learner id + cert only). This is the step from
  *recommendation* → *action*.

---

## Data sources (`data/`) — all synthetic
The learner roster is **generated, not hand-authored** (`src/synthetic_data.py`): a seeded
RNG produces each learner's performance signals, and the **certification is derived from the
role** via the Fabric IQ ontology (so nothing is a typed-in literal). A fixed seed
(`LEARN_AGENT_DATA_SEED`, default 42) keeps the demo/evals reproducible; the first two
learners are stratified to guarantee one not-ready and one ready exemplar.

- `src/synthetic_data.py` — the generator (source of truth for learners + Work IQ signals).
  Each learner also gets an `exam_outcome` (prior attempt Pass/Fail) which feeds the Manager
  Insights **historical pass rate** (completion pattern), and a **location** (city + IANA
  timezone, sampled from a global set) used for location-aware scheduling. The first learner is
  pinned to Sydney so the default demo books calendar sessions in a sensible local time.
- `data/learners.json`, `data/work_signals.json` — **generated exports** for inspection only
  (the app reads from the generator, not these files); regenerate with
  `python -m src.synthetic_data` (or set `LEARN_AGENT_DATA_SEED=<n>`).
- `semantic_model.json` — Fabric IQ ontology seed (authored reference knowledge).
- `knowledge/*.md` — approved-content documents for Foundry IQ grounding (authored).

---

## Evaluation, telemetry & deployment
- **Evals** — `python -m evals.run_evals` checks grounding/citations, capacity-respecting
  plans, threshold-correct assessment, the advancement path, and privacy-safe manager output.
- **Telemetry** — every agent step runs inside a `span()` (`src/telemetry.py`), printed when
  `LEARN_AGENT_TRACE=1`; OpenTelemetry-shaped for easy swap to the OTel SDK.
- **Deployment** — `deploy/Dockerfile` + `deploy/hosted_agent_notes.md` describe deploying as
  a Hosted Agent in Foundry Agent Service with a managed identity.

---

## Reasoning patterns & best practices — where each lives
Every pattern below is backed by real logic, not a label. File:line anchors so it's verifiable.

| Pattern | Verdict | Implementation (file:line) |
|---------|:------:|----------------------------|
| **Planner–Executor** — plan separated from action | ✅ | `src/orchestrator.py:85` `plan()` lays out the static flow; `iter_prepare()`/`prepare()` (`:103`, `:133`) and `assess()` (`:174`) execute it |
| **Critic / Verifier** — validation before a final answer | ✅ | `src/agents/assessment.py:84` drops ungrounded questions; `:104` builds `verified`; the verdict gates on `all_grounded` (`src/orchestrator.py:197`) |
| **Self-reflection & iteration** — refine when readiness is low | ✅ | `src/orchestrator.py:230` `NOT READY` → `_build_replan()` (`:247`) **targets the diagnosed weakest skill** (`src/iq/fabric_iq.py` `skill_mastery()`/`weak_skills()`, `src/agents/assessment.py`) and re-opens the gate; loops to `max_attempts=3`; `run_to_completion()` drives it |
| **Role-based specialisation** — one responsibility per agent | ✅ | five agents in `src/agents/`, each wired to its own IQ layers (table above); orchestrated once-each in sequence |
| **Telemetry / traces** — collaboration is observable | ✅ | `src/telemetry.py:19` `span()` (OTel-shaped) wraps every orchestrator + agent call; toggle `LEARN_AGENT_TRACE=1` (`:14`). Streamlit UI is the visual workflow |
| **Evaluation strategies** — test cases + rubric + human review | ✅ | `evals/run_evals.py` runs `evals/test_cases.json` (7 cases / 15 checks, incl. `replan_targets_weak_skill`, `curator_uses_catalog`, `prerequisite_redirect_applied`) on a pinned mock backend (`:23`); human review at the HITL gate |
| **Responsible AI** — across logic **and** data | ✅ | see the dedicated section below |

> **Honest framing for judges:** between loop-back rounds the learner's improved signals are a
> **projected simulation** (`_projected_progress` / `preview_next_signals` in `src/orchestrator.py`),
> not a real re-test of a real person — correct for a synthetic demo, and the UI labels these
> values "projected."

---

## Responsible AI
Responsible AI spans both the application logic and the data design:

- **Transparency** — outputs are clearly AI-generated; the model backend is printed each run
  (`src/main.py`).
- **Grounding** — curator and assessment outputs are cited; ungrounded questions are dropped
  (`src/agents/assessment.py:84`).
- **Privacy (logic)** — manager insights report aggregates and patterns only, never individual
  PII; per-learner detail uses synthetic IDs only (`src/agents/manager_insights.py:63`) and the
  narrative is enforced PII-free by the `no_learner_ids_in_manager_summary` eval
  (`evals/run_evals.py:103`).
- **Synthetic data (data design)** — the whole roster is generated from a seeded RNG, no
  hand-authored records, no PII (`src/synthetic_data.py:37`, `:103`).
- **Human oversight** — the readiness verdict is advisory; the loop-back/advance decision is
  surfaced at a human-in-the-loop gate (`src/orchestrator.py:126`).
- **Guardrails** — re-assessment is capped (`max_attempts=3`) and study plans never exceed the
  learner's weekly capacity.
- **Secret hygiene** — `.env` is git-ignored; no credentials in code or the container image.

---

## Submission checklist (challenge requirements)
- [x] Multi-agent system aligned to the scenario (5 specialised agents + orchestrator)
- [x] Microsoft Agent Framework / Foundry SDK path (with offline fallback)
- [x] Reasoning + multi-step decision-making (Planner-Executor, Critic, loop-back)
- [x] External tool integration (Microsoft Learn MCP + Microsoft Learn Catalog API + Google Calendar)
- [x] At least one Microsoft IQ layer (Foundry IQ headline; Work IQ + Fabric IQ wired)
- [x] Synthetic data + documents only
- [x] Demoable + documented (this README, traces, evals, deployment notes)
