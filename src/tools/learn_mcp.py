"""Microsoft Learn MCP client.

Connects the Learning Path Curator to the **live Microsoft Learn MCP server**
(https://learn.microsoft.com/api/mcp, streamable-HTTP transport) and calls its
``microsoft_docs_search`` tool to retrieve official, up-to-date learning paths and docs
for a certification.

Resilience: the network call and the `mcp` package are both optional. On any failure
(no URL, package missing, timeout, network error) the client degrades gracefully to a
curated set of Microsoft Learn references, so the demo always runs. Live results are
labelled ``microsoft-learn-mcp``; fallbacks are labelled ``microsoft-learn-mcp (fallback)``.
"""
from __future__ import annotations

import asyncio
import json
import threading
from dataclasses import dataclass

# Curated fallback references (used only when the live MCP call is unavailable).
_FALLBACK = {
    "AZ-204": [
        ("AZ-204 learning path: Develop Azure compute solutions",
         "https://learn.microsoft.com/training/paths/create-azure-app-service-web-apps/"),
        ("AZ-204 learning path: Implement Azure security",
         "https://learn.microsoft.com/training/paths/implement-azure-security/"),
    ],
    "AZ-400": [
        ("AZ-400 learning path: Implement CI with Azure Pipelines / GitHub Actions",
         "https://learn.microsoft.com/training/paths/az-400-implement-ci/"),
    ],
    "AZ-305": [
        ("AZ-305 learning path: Design identity, governance, and monitoring",
         "https://learn.microsoft.com/training/paths/design-identity-governance-monitor-solutions/"),
    ],
    "DP-203": [
        ("DP-203 learning path: Data integration at scale with Azure Synapse",
         "https://learn.microsoft.com/training/paths/data-integration-scale-azure-data-factory/"),
    ],
}


@dataclass
class LearnResource:
    title: str
    url: str
    source: str  # "microsoft-learn-mcp" or "microsoft-learn-mcp (fallback)"

    def render(self) -> str:
        return f"[{self.source}] {self.title} — {self.url}"


class LearnMCPClient:
    def __init__(self, url: str = "", timeout: float = 15.0, max_results: int = 3):
        self.url = url
        self.timeout = timeout
        self.max_results = max_results
        self._live = False  # True after a successful live call
        self._cache: dict[str, list[LearnResource]] = {}
        self._fetch_cache: dict[str, str] = {}

    def lookup(self, certification: str, skills: list[str]) -> list[LearnResource]:
        """Return Microsoft Learn resources for a certification (live MCP, else fallback)."""
        if certification in self._cache:
            return self._cache[certification]

        results = self._try_live(certification, skills)
        if not results:
            items = _FALLBACK.get(certification, [])
            results = [
                LearnResource(title, url, "microsoft-learn-mcp (fallback)")
                for title, url in items
            ]
        self._cache[certification] = results
        return results

    @property
    def is_live(self) -> bool:
        return self._live

    def fetch(self, url: str) -> str:
        """Fetch the full text of a Microsoft Learn page via the MCP `microsoft_docs_fetch`
        tool. Returns "" on any failure (offline / package missing / timeout)."""
        if not self.url or not url:
            return ""
        if url in self._fetch_cache:
            return self._fetch_cache[url]
        text = ""
        try:
            text = self._run_async(lambda: self._fetch_async(url)) or ""
        except Exception as exc:  # pragma: no cover - network/runtime dependent
            print(f"[learn_mcp] fetch failed ({exc}); skipping live page grounding.")
            text = ""
        if text:
            self._live = True
        self._fetch_cache[url] = text
        return text

    async def _fetch_async(self, url: str) -> str:
        from mcp.client.session import ClientSession
        from mcp.client.streamable_http import streamablehttp_client

        async with streamablehttp_client(self.url) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                res = await session.call_tool("microsoft_docs_fetch", {"url": url})
        for block in res.content:
            text = getattr(block, "text", "")
            if text:
                return text
        return ""

    # --- live MCP call ----------------------------------------------------
    def _try_live(self, certification: str, skills: list[str]) -> list[LearnResource]:
        if not self.url:
            return []
        query = (
            f"{certification} certification learning path "
            + ", ".join(skills[:4])
        ).strip()
        try:
            raw = self._run_async(lambda: self._search_async(query))
        except Exception as exc:  # pragma: no cover - network/runtime dependent
            print(f"[learn_mcp] live MCP call failed ({exc}); using fallback references.")
            return []

        out: list[LearnResource] = []
        seen: set[str] = set()
        for r in raw:
            url = (r.get("contentUrl") or r.get("url") or "").strip()
            title = (r.get("title") or "").strip()
            if not url or not title or url in seen:
                continue
            seen.add(url)
            out.append(LearnResource(title, url, "microsoft-learn-mcp"))
            if len(out) >= self.max_results:
                break
        if out:
            self._live = True
        return out

    async def _search_async(self, query: str) -> list[dict]:
        from mcp.client.session import ClientSession
        from mcp.client.streamable_http import streamablehttp_client

        async with streamablehttp_client(self.url) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                res = await session.call_tool(
                    "microsoft_docs_search", {"query": query}
                )
        text = ""
        for block in res.content:
            text = getattr(block, "text", "") or text
            if text:
                break
        if not text:
            return []
        data = json.loads(text)
        if isinstance(data, dict):
            return data.get("results", [])
        return data if isinstance(data, list) else []

    def _run_async(self, make_coro):
        """Run an async coroutine from sync code, even if a loop is already running."""
        async def _wrapped():
            return await asyncio.wait_for(make_coro(), timeout=self.timeout)

        try:
            return asyncio.run(_wrapped())
        except RuntimeError:
            # An event loop is already running in this thread (e.g. some hosts):
            # execute in a dedicated thread with its own loop.
            box: dict = {}

            def runner():
                loop = asyncio.new_event_loop()
                try:
                    box["value"] = loop.run_until_complete(_wrapped())
                finally:
                    loop.close()

            t = threading.Thread(target=runner)
            t.start()
            t.join()
            return box.get("value", [])
