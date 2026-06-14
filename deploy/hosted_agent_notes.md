# Deployment Story — Hosted Agents in Foundry Agent Service

This document describes how the local multi-agent system maps onto a managed deployment
in **Microsoft Foundry Agent Service** (Hosted Agents). It is the "production-minded"
half of the submission; a live deploy requires an Azure subscription + Foundry project.

## Why Hosted Agents
The system is "bring your own code" (Microsoft Agent Framework + custom orchestration),
needs persisted state across a learner journey, and benefits from a dedicated endpoint and
managed identity rather than embedded secrets — exactly the Hosted Agents sweet spot.

## Topology
```
                     ┌─────────────────────────────┐
   user request ───▶ │  Entry / Orchestrator agent │  (Hosted Agent, this repo)
                     │  Planner-Executor + Critic   │
                     └──────────────┬──────────────┘
            ┌───────────┬───────────┼───────────┬────────────────┐
            ▼           ▼           ▼           ▼                ▼
        Curator     Study Plan  Engagement  Assessment    Manager Insights
            │           │           │           │                │
   ┌────────┴───────────┴───────────┴───────────┴────────────────┴────────┐
   │  Foundry IQ (grounding+citations) │ Fabric IQ (semantics) │ Work IQ   │
   │  + Microsoft Learn MCP tool                                           │
   └──────────────────────────────────────────────────────────────────────┘
```

## Deployment steps (reference)
1. Build the image: `docker build -t learn-agent -f deploy/Dockerfile .`
2. Push to Azure Container Registry (ACR).
3. Create a Hosted Agent in Foundry Agent Service pointing at the ACR image; the platform
   provisions compute, assigns a **Microsoft Entra ID agent identity**, and exposes a
   dedicated endpoint.
4. At runtime the agent calls Foundry models, the Foundry IQ knowledge base, and downstream
   Azure services using that managed identity — no secrets in the image.

## Production mapping of the IQ layers
- **Foundry IQ**: replace the local keyword retriever (`src/iq/foundry_iq.py`) with a real
  Foundry IQ knowledge base over the same synthetic docs (Azure AI Search index). The
  `retrieve() -> cited chunks` interface is unchanged.
- **Fabric IQ**: promote `data/semantic_model.json` to a Fabric IQ ontology; keep the same
  readiness/threshold rules.
- **Work IQ**: swap `data/work_signals.json` for Work IQ tenant signals behind the same
  `WorkIQ.context_for()` interface.

## Operational guidance
- Start with a minimal sandbox size; scale only when justified.
- Use immutable image versions + staged rollout.
- Keep state/files in the managed runtime, not ad-hoc local storage.
- Emit telemetry (the `span()` tracer maps to OpenTelemetry) for grounding/quality checks.
