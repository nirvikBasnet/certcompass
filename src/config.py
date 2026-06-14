"""Configuration + model-client factory.

Design goal: the system MUST always run and demo, even with no Azure access and no
extra packages installed. So we expose a small ModelClient interface with two
implementations:

  - FoundryModelClient : Microsoft Agent Framework / Azure AI Foundry backed (real LLM).
  - MockModelClient    : deterministic, offline narrator used for the demo + evals.

Agents do their grounded *reasoning* in Python against the IQ layers; the model client
is the *narration* layer. This keeps outputs reliable and gradeable regardless of which
backend is active, while still supporting a real Foundry model when configured.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

# Load .env if python-dotenv is available (optional).
try:  # pragma: no cover - convenience only
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # pragma: no cover
    pass

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
KNOWLEDGE_DIR = DATA_DIR / "knowledge"


@dataclass
class Settings:
    project_endpoint: str = ""
    model_deployment: str = "gpt-4o"
    use_mock: bool = True
    learn_mcp_url: str = ""
    learn_catalog_url: str = ""
    # Foundry IQ (real grounding) — Azure AI Search knowledge base. Blank = local retriever.
    foundry_search_endpoint: str = ""
    foundry_knowledge_base: str = ""
    foundry_knowledge_source: str = ""
    foundry_knowledge_source_kind: str = ""  # azureBlob/searchIndex/web/...; blank = auto-detect
    foundry_search_key: str = ""  # optional admin/query key; blank = DefaultAzureCredential (AAD)
    calendar_mcp_url: str = ""
    calendar_mcp_token: str = ""
    calendar_mcp_tool: str = "create_event"
    google_calendar_credentials: str = "credentials.json"
    google_calendar_token: str = "token.json"
    google_calendar_id: str = "primary"
    google_calendar_tz: str = ""  # IANA zone to book in (e.g. Australia/Sydney); blank = learner's
    openai_api_version: str = "2024-10-21"

    @classmethod
    def load(cls) -> "Settings":
        endpoint = os.getenv("AZURE_AI_PROJECT_ENDPOINT", "").strip()
        forced_mock = os.getenv("LEARN_AGENT_USE_MOCK", "0") in ("1", "true", "True")
        # We use the real backend only when an endpoint is configured AND mock isn't forced.
        use_mock = forced_mock or not endpoint
        return cls(
            project_endpoint=endpoint,
            model_deployment=os.getenv("AZURE_AI_MODEL_DEPLOYMENT", "gpt-4o"),
            use_mock=use_mock,
            learn_mcp_url=os.getenv(
                "LEARN_MCP_URL", "https://learn.microsoft.com/api/mcp"
            ).strip(),
            learn_catalog_url=os.getenv(
                "LEARN_CATALOG_URL", "https://learn.microsoft.com/api/catalog/"
            ).strip(),
            foundry_search_endpoint=os.getenv("FOUNDRY_SEARCH_ENDPOINT", "").strip(),
            foundry_knowledge_base=os.getenv("FOUNDRY_KNOWLEDGE_BASE", "").strip(),
            foundry_knowledge_source=os.getenv("FOUNDRY_KNOWLEDGE_SOURCE", "").strip(),
            foundry_knowledge_source_kind=os.getenv("FOUNDRY_KNOWLEDGE_SOURCE_KIND", "").strip(),
            foundry_search_key=os.getenv("FOUNDRY_SEARCH_KEY", "").strip(),
            calendar_mcp_url=os.getenv("CALENDAR_MCP_URL", "").strip(),
            calendar_mcp_token=os.getenv("CALENDAR_MCP_TOKEN", "").strip(),
            calendar_mcp_tool=os.getenv("CALENDAR_MCP_TOOL", "create_event").strip(),
            google_calendar_credentials=os.getenv(
                "GOOGLE_CALENDAR_CREDENTIALS", "credentials.json").strip(),
            google_calendar_token=os.getenv(
                "GOOGLE_CALENDAR_TOKEN", "token.json").strip(),
            google_calendar_id=os.getenv("GOOGLE_CALENDAR_ID", "primary").strip(),
            google_calendar_tz=os.getenv("GOOGLE_CALENDAR_TZ", "").strip(),
            openai_api_version=os.getenv("AZURE_OPENAI_API_VERSION", "2024-10-21").strip(),
        )


class ModelClient:
    """Minimal text-completion interface used by all agents."""

    name = "base"

    def complete(self, system: str, user: str, *, agent: str = "agent") -> str:
        raise NotImplementedError


class MockModelClient(ModelClient):
    """Deterministic offline narrator.

    The agents pre-compute a structured "brief" and pass it as the user message already
    formatted for human reading. The mock simply returns that brief verbatim (prefixed),
    which makes the end-to-end demo and the evals fully deterministic.
    """

    name = "mock"

    def complete(self, system: str, user: str, *, agent: str = "agent") -> str:
        return user.strip()


class FoundryModelClient(ModelClient):
    """Microsoft Agent Framework / Azure AI Foundry backed narrator.

    Lazily imports the SDK so the project still runs when it is not installed.
    Falls back to the mock client if construction or a call fails.
    """

    name = "foundry"

    def __init__(self, settings: Settings):
        self.settings = settings
        self._fallback = MockModelClient()
        self._client = None
        self._openai = None  # cached OpenAI-compatible client
        try:  # pragma: no cover - requires Azure access
            from azure.ai.projects import AIProjectClient
            from azure.identity import DefaultAzureCredential

            self._client = AIProjectClient(
                endpoint=settings.project_endpoint,
                credential=DefaultAzureCredential(),
            )
        except Exception as exc:  # pragma: no cover
            print(f"[config] Foundry client unavailable ({exc}); using mock narrator.")
            self._client = None

    def _get_openai_client(self):
        """Resolve an OpenAI-compatible chat client across azure-ai-projects versions.

        The SDK surface has churned: GA exposes ``project.get_openai_client(...)`` while
        older betas exposed ``project.inference.get_azure_openai_client(...)``. We probe
        them in order and cache the first that works.
        """
        if self._openai is not None:
            return self._openai
        c = self._client
        api_version = self.settings.openai_api_version

        # GA path: AIProjectClient.get_openai_client(api_version=...) -> openai.AzureOpenAI
        getter = getattr(c, "get_openai_client", None)
        if getter is not None:
            try:
                self._openai = getter(api_version=api_version)
                return self._openai
            except TypeError:
                self._openai = getter()
                return self._openai

        # Older beta path: project.inference.get_azure_openai_client(api_version=...)
        inference = getattr(c, "inference", None)
        if inference is not None:
            beta_getter = getattr(inference, "get_azure_openai_client", None)
            if beta_getter is not None:
                self._openai = beta_getter(api_version=api_version)
                return self._openai

        raise AttributeError(
            "No known OpenAI client accessor on AIProjectClient "
            "(tried get_openai_client / inference.get_azure_openai_client)."
        )

    def complete(self, system: str, user: str, *, agent: str = "agent") -> str:
        if self._client is None:
            return self._fallback.complete(system, user, agent=agent)
        try:  # pragma: no cover - requires Azure access
            client = self._get_openai_client()
            resp = client.chat.completions.create(
                model=self.settings.model_deployment,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            )
            return resp.choices[0].message.content or ""
        except Exception as exc:  # pragma: no cover
            print(f"[config] Foundry call failed ({exc}); using mock narrator.")
            return self._fallback.complete(system, user, agent=agent)


def build_model_client(settings: Settings | None = None) -> ModelClient:
    settings = settings or Settings.load()
    if settings.use_mock:
        return MockModelClient()
    return FoundryModelClient(settings)
