"""Learning Path Curator Agent.

Maps a certification target to relevant skills and grounded resources. Grounding:
Fabric IQ (skills/role mapping) + Foundry IQ (cited approved content) + Microsoft Learn
MCP (external learning paths). Returns CITED content, never unsupported free text.
"""
from __future__ import annotations

from ..iq.fabric_iq import FabricIQ
from ..iq.foundry_iq import Citation, FoundryIQ
from ..telemetry import span
from ..tools.learn_catalog import LearnCatalogClient
from ..tools.learn_mcp import LearnMCPClient
from .base import Agent, AgentResult, LearnerProfile


class CuratorAgent(Agent):
    name = "Learning Path Curator"
    system_prompt = (
        "You curate grounded learning paths for enterprise certification. "
        "Always cite approved sources; never invent resources."
    )

    def __init__(self, model, fabric: FabricIQ, foundry: FoundryIQ, mcp: LearnMCPClient,
                 catalog: LearnCatalogClient | None = None):
        super().__init__(model)
        self.fabric = fabric
        self.foundry = foundry
        self.mcp = mcp
        self.catalog = catalog

    def run(self, learner: LearnerProfile) -> AgentResult:
        with span("curator.run", learner=learner.learner_id, cert=learner.certification):
            cert_id = learner.certification
            cert = self.fabric.certification(cert_id)
            skills = self.fabric.skills_for(cert_id)
            prereqs = self.fabric.prerequisites_for(cert_id)

            # Foundry IQ grounding for the role/cert.
            query = f"{learner.role} {cert_id} certification skills study pattern"
            grounded, citations = self.foundry.grounded_answer(query, k=3)

            # External tool: Microsoft Learn MCP (grounds the docs).
            resources = self.mcp.lookup(cert_id, skills)

            # External tool: Microsoft Learn Catalog API (grounds the cert structure) — real
            # learning paths ranked by skill relevance, with real durations -> a catalog
            # study estimate cited alongside the synthetic recommended hours.
            catalog_paths = []
            catalog_hours = 0.0
            if self.catalog is not None and cert is not None:
                catalog_paths = self.catalog.paths_for(cert_id, cert.catalog)
                catalog_hours = self.catalog.recommended_hours(catalog_paths)

            title = cert.title if cert else cert_id
            rec_hours = cert.recommended_hours if cert else 0
            # The narrated summary is the grounded guidance; the resource lists are returned as
            # structured data and rendered (badged by source) by the UI / CLI.
            lines = [
                f"Learning path for {learner.role} -> {cert_id} ({title})",
                f"Target skills: {', '.join(skills) or 'n/a'}",
                f"Prerequisites: {', '.join(prereqs) if prereqs else 'none'}",
                "",
                "Grounded guidance (Foundry IQ):",
                f"  {grounded}",
                "",
                f"({len(resources)} Microsoft Learn resource(s) and {len(catalog_paths)} "
                f"learning path(s), ~{catalog_hours}h, are displayed separately — summarise "
                "the guidance and target skills only; do NOT list any resources or learning "
                "paths or invent titles/URLs.)",
            ]

            # Catalog paths become first-class citations (real source + URL).
            catalog_citations = [
                Citation(source=p.source, heading=f"{p.level} · {p.duration_min}min",
                         snippet=f"{p.title} — {p.url}")
                for p in catalog_paths
            ]

            summary = self._narrate("\n".join(lines))
            return AgentResult(
                agent=self.name,
                summary=summary,
                data={
                    "certification": cert_id,
                    "skills": skills,
                    "prerequisites": prereqs,
                    "resources": [r.render() for r in resources],
                    "catalog_paths": [p.render() for p in catalog_paths],
                    "catalog_hours": catalog_hours,
                    "catalog_live": bool(self.catalog and self.catalog.is_live),
                    # Structured, source-tagged items for badged rendering.
                    "resource_items": [{"title": r.title, "url": r.url} for r in resources],
                    "catalog_items": [
                        {"title": p.title, "url": p.url, "level": p.level,
                         "duration_min": p.duration_min} for p in catalog_paths
                    ],
                },
                citations=citations + catalog_citations,
            )
