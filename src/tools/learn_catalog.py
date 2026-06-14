"""Microsoft Learn Catalog API client.

A second, complementary external integration to the Learn MCP. Where the MCP grounds the
*docs*, the **Learn Catalog API** (https://learn.microsoft.com/api/catalog/, public, no auth)
grounds the *certification structure itself*: real Microsoft learning paths with real titles,
URLs, durations and levels.

For a target certification the client pulls the catalog's ``learningPaths``, filters them to
the cert's role + product, and ranks them by how well each path's title/summary covers the
cert's skill keywords (so an AZ-204 developer gets "Implement Azure App Service web apps",
not a generic fundamentals path). The top paths are returned as cited resources and a real,
catalog-grounded study-duration estimate.

Resilience (same contract as the MCP client): the network call is optional. On any failure —
or when pinned to the deterministic mock backend (LEARN_AGENT_USE_MOCK=1) — it serves a small
**snapshot of real catalog data** captured from the live API, so the demo and evals always run
and always show genuine Learn paths. Live results are labelled ``learn-catalog``; snapshot
results ``learn-catalog (snapshot)``.
"""
from __future__ import annotations

import json
import os
import urllib.request
from dataclasses import dataclass

# A small snapshot of REAL learning paths captured from the live Catalog API (top skill-relevant
# paths per cert). Used only when the live call is unavailable or the mock backend is pinned.
_SNAPSHOT: dict[str, list[dict]] = {
    "AZ-204": [
        {"title": "Implement Azure App Service web apps", "duration_min": 153, "level": "intermediate",
         "url": "https://learn.microsoft.com/training/paths/create-azure-app-service-web-apps/"},
        {"title": "Develop solutions that use Blob storage", "duration_min": 94, "level": "intermediate",
         "url": "https://learn.microsoft.com/training/paths/develop-solutions-that-use-blob-storage/"},
        {"title": "Implement Azure Functions", "duration_min": 86, "level": "intermediate",
         "url": "https://learn.microsoft.com/training/paths/implement-azure-functions/"},
    ],
    "AZ-400": [
        {"title": "Define and implement continuous integration", "duration_min": 81, "level": "beginner",
         "url": "https://learn.microsoft.com/training/paths/az-400-define-implement-continuous-integration/"},
        {"title": "Implement security through a pipeline using Azure DevOps", "duration_min": 438, "level": "intermediate",
         "url": "https://learn.microsoft.com/training/paths/implement-security-through-pipeline-using-devops/"},
        {"title": "AZ-400: Implement security and validate code bases for compliance", "duration_min": 336, "level": "advanced",
         "url": "https://learn.microsoft.com/training/paths/az-400-implement-security-validate-code-bases-compliance/"},
    ],
    "AZ-305": [
        {"title": "AZ-305: Design infrastructure solutions", "duration_min": 219, "level": "advanced",
         "url": "https://learn.microsoft.com/training/paths/design-infranstructure-solutions/"},
        {"title": "AZ-305: Design identity, governance, and monitor solutions", "duration_min": 145, "level": "advanced",
         "url": "https://learn.microsoft.com/training/paths/design-identity-governance-monitor-solutions/"},
        {"title": "Design security solutions for infrastructure", "duration_min": 342, "level": "advanced",
         "url": "https://learn.microsoft.com/training/paths/sc-100-design-security-solutions-infrastructure/"},
    ],
    "DP-203": [
        {"title": "Large-Scale Data Processing with Azure Data Lake Storage Gen2", "duration_min": 110, "level": "beginner",
         "url": "https://learn.microsoft.com/training/paths/data-processing-with-azure-adls/"},
        {"title": "Store data in Azure", "duration_min": 75, "level": "beginner",
         "url": "https://learn.microsoft.com/training/paths/store-data-in-azure/"},
        {"title": "Develop solutions that use Blob storage", "duration_min": 94, "level": "intermediate",
         "url": "https://learn.microsoft.com/training/paths/develop-solutions-that-use-blob-storage/"},
    ],
}

DEFAULT_CATALOG_URL = "https://learn.microsoft.com/api/catalog/"


@dataclass
class CatalogPath:
    title: str
    url: str
    duration_min: int
    level: str
    source: str  # "learn-catalog" | "learn-catalog (snapshot)"

    def render(self) -> str:
        hrs = self.duration_min / 60
        return f"[{self.source}] {self.title} ({hrs:.1f}h, {self.level}) — {self.url}"


class LearnCatalogClient:
    def __init__(self, url: str = DEFAULT_CATALOG_URL, locale: str = "en-us",
                 timeout: float = 12.0):
        self.url = url
        self.locale = locale
        self.timeout = timeout
        self._live = False
        self._paths: list[dict] | None = None       # cached live learningPaths
        self._fetch_failed = False
        self._cache: dict[str, list[CatalogPath]] = {}

    @property
    def is_live(self) -> bool:
        return self._live

    def paths_for(self, cert_id: str, catalog: dict | None, top: int = 3) -> list[CatalogPath]:
        """Top skill-relevant real learning paths for a certification (live, else snapshot)."""
        if cert_id in self._cache:
            return self._cache[cert_id]

        catalog = catalog or {}
        role = catalog.get("role", "")
        product = catalog.get("product", "azure")
        keywords = [k.lower() for k in catalog.get("keywords", [])]

        results = self._rank_live(role, product, keywords, top)
        if not results:
            results = [
                CatalogPath(p["title"], p["url"], p["duration_min"], p["level"],
                            "learn-catalog (snapshot)")
                for p in _SNAPSHOT.get(cert_id, [])[:top]
            ]
        self._cache[cert_id] = results
        return results

    @staticmethod
    def recommended_hours(paths: list[CatalogPath]) -> float:
        """A real, catalog-grounded study estimate from the paths' actual durations."""
        return round(sum(p.duration_min for p in paths) / 60, 1)

    # --- live Catalog API call -------------------------------------------
    def _rank_live(self, role: str, product: str, keywords: list[str],
                   top: int) -> list[CatalogPath]:
        paths = self._learning_paths()
        if not paths:
            return []
        scored = []
        for p in paths:
            if product and product not in (p.get("products") or []):
                continue
            text = (p.get("title", "") + " " + p.get("summary", "")).lower()
            score = sum(2 for kw in keywords if kw in text)
            if role and role in (p.get("roles") or []):
                score += 1
            if score >= 2:  # require real skill overlap, not just a role tag
                scored.append((score, p.get("popularity", 0.0), p))
        scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
        out = []
        for _, _, p in scored[:top]:
            out.append(CatalogPath(
                title=p.get("title", "").strip(),
                url=(p.get("url") or "").split("?")[0],
                duration_min=int(p.get("duration_in_minutes", 0)),
                level=(p.get("levels") or ["intermediate"])[0],
                source="learn-catalog",
            ))
        if out:
            self._live = True
        return out

    def _learning_paths(self) -> list[dict]:
        """Fetch (once) the catalog's learningPaths. Skipped under the mock backend."""
        if self._paths is not None:
            return self._paths
        if self._fetch_failed or os.getenv("LEARN_AGENT_USE_MOCK") == "1" or not self.url:
            return []
        try:
            url = f"{self.url}?type=learningPaths&locale={self.locale}"
            req = urllib.request.Request(url, headers={"User-Agent": "CertCompass/1.0"})
            # Use certifi's CA bundle when available (some Python installs — notably macOS —
            # ship without a urllib-visible system bundle, which would fail verification).
            ctx = None
            try:
                import certifi
                import ssl
                ctx = ssl.create_default_context(cafile=certifi.where())
            except Exception:
                ctx = None
            with urllib.request.urlopen(req, timeout=self.timeout, context=ctx) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            self._paths = data.get("learningPaths", []) or []
        except Exception as exc:  # pragma: no cover - network dependent
            print(f"[learn_catalog] live Catalog API call failed ({exc}); using snapshot.")
            self._fetch_failed = True
            self._paths = None
            return []
        return self._paths
