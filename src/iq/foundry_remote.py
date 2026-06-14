"""Real Foundry IQ grounding — Azure AI Search knowledge base.

Foundry IQ knowledge bases are served by Azure AI Search's **agentic retrieval**. This client
queries a knowledge base via `KnowledgeBaseRetrievalClient` (azure-search-documents, GA REST
api-version 2026-04-01) and maps the grounded answer + references onto the same `Citation`
interface the local `FoundryIQ` exposes — so every agent (Curator, Assessment, Dispatcher) is
unchanged; only the grounding source is swapped from local keyword search to the real
knowledge base.

Activated only when `FOUNDRY_SEARCH_ENDPOINT` + `FOUNDRY_KNOWLEDGE_BASE` are configured. The
Azure libraries, network, and auth are all optional: on any failure it transparently falls
back to the local `FoundryIQ` retriever, so the demo and evals always run.

Auth is `DefaultAzureCredential` (managed identity in production, `az login` locally) — no keys
in source. The caller needs the **Search Index Data Reader** role on the search service.
"""
from __future__ import annotations

from .foundry_iq import Citation, FoundryIQ


class RemoteFoundryIQ:
    """Same interface as FoundryIQ (`retrieve` / `grounded_answer`), backed by a real Foundry IQ
    knowledge base, with graceful fallback to a local FoundryIQ on anything going wrong."""

    def __init__(self, endpoint: str, knowledge_base: str, knowledge_source: str,
                 api_key: str = "", source_kind: str = "",
                 local_fallback: FoundryIQ | None = None):
        self.endpoint = endpoint
        self.knowledge_base = knowledge_base
        self.knowledge_source = knowledge_source
        self.api_key = api_key
        # Knowledge-source kind (azureBlob / searchIndex / web / ...). If blank, it is
        # auto-detected from the service's error on the first call and cached.
        self._kind = source_kind or ""
        self.local = local_fallback or FoundryIQ()
        self._client = None
        self._live = False
        self._broken = False
        self._cache: dict[tuple[str, int], list[Citation]] = {}
        self._answer_cache: dict[tuple[str, int], str] = {}

    @staticmethod
    def _source_params_class(kind: str):
        """Map a knowledge-source kind to its *KnowledgeSourceParams class."""
        from azure.search.documents.knowledgebases import models as m
        return {
            "azureBlob": m.AzureBlobKnowledgeSourceParams,
            "searchIndex": m.SearchIndexKnowledgeSourceParams,
            "web": m.WebKnowledgeSourceParams,
            "indexedOneLake": m.IndexedOneLakeKnowledgeSourceParams,
            "indexedSharePoint": m.IndexedSharePointKnowledgeSourceParams,
            "remoteSharePoint": m.RemoteSharePointKnowledgeSourceParams,
        }.get(kind, m.SearchIndexKnowledgeSourceParams)

    @property
    def is_live(self) -> bool:
        return self._live

    # --- public interface (mirrors FoundryIQ) -----------------------------
    def retrieve(self, query: str, k: int = 3) -> list[Citation]:
        cites, _ = self._query(query, k)
        return cites if cites else self.local.retrieve(query, k=k)

    def grounded_answer(self, query: str, k: int = 3) -> tuple[str, list[Citation]]:
        cites, answer = self._query(query, k)
        if cites:
            return (answer or " ".join(c.snippet for c in cites[:2]), cites)
        return self.local.grounded_answer(query, k=k)

    # --- real knowledge-base call -----------------------------------------
    def _query(self, query: str, k: int) -> tuple[list[Citation], str]:
        """Return (citations, synthesized_answer) from the knowledge base, or ([], "") so the
        caller falls back to local. Never raises."""
        key = (query, k)
        if key in self._cache:
            return self._cache[key], self._answer_cache.get(key, "")
        if self._broken or not (self.endpoint and self.knowledge_base):
            return [], ""
        try:
            result = self._retrieve(query)
        except Exception as exc:  # pragma: no cover - network/SDK/auth dependent
            # Self-correct a knowledge-source kind mismatch once (e.g. server expects azureBlob
            # but we sent searchIndex), then retry with the right params class.
            detected = self._kind_from_error(str(exc))
            if detected and detected != self._kind:
                self._kind = detected
                try:
                    result = self._retrieve(query)
                except Exception as exc2:  # pragma: no cover
                    print(f"[foundry_iq] knowledge base query failed ({exc2}); using local grounding.")
                    self._broken = True
                    return [], ""
            else:
                print(f"[foundry_iq] knowledge base query failed ({exc}); using local grounding.")
                self._broken = True  # don't hammer a misconfigured endpoint every call
                return [], ""

        answer = self._extract_answer(result)
        cites = self._extract_citations(result, k)
        if cites or answer:
            self._live = True
        self._cache[key] = cites
        self._answer_cache[key] = answer
        return cites, answer

    def _retrieve(self, query: str):
        """Issue one knowledge-base retrieve call using the current source kind."""
        from azure.search.documents.knowledgebases.models import (
            KnowledgeBaseRetrievalRequest,
            KnowledgeRetrievalSemanticIntent,
        )
        params_cls = self._source_params_class(self._kind or "searchIndex")
        ks = params_cls(
            knowledge_source_name=self.knowledge_source or self.knowledge_base,
            include_references=True,
            include_reference_source_data=True,
        )
        request = KnowledgeBaseRetrievalRequest(
            intents=[KnowledgeRetrievalSemanticIntent(search=query)],
            knowledge_source_params=[ks],
        )
        return self._get_client().retrieve(request)

    @staticmethod
    def _kind_from_error(message: str) -> str:
        """Pull the expected source kind out of a 'does not match the kind X' error."""
        import re
        m = re.search(r"kind '([^']+)' of knowledge source", message)
        return m.group(1) if m else ""

    def _get_client(self):
        if self._client is None:
            from azure.search.documents.knowledgebases import KnowledgeBaseRetrievalClient
            # API key (AzureKeyCredential) when provided, else AAD via DefaultAzureCredential.
            if self.api_key:
                from azure.core.credentials import AzureKeyCredential
                credential = AzureKeyCredential(self.api_key)
            else:
                from azure.identity import DefaultAzureCredential
                credential = DefaultAzureCredential()
            self._client = KnowledgeBaseRetrievalClient(
                endpoint=self.endpoint,
                knowledge_base_name=self.knowledge_base,
                credential=credential,
            )
        return self._client

    def _extract_answer(self, result) -> str:
        """The KB answer. Extractive sources return a JSON array of {ref_id, content}; parse it
        into readable prose. A synthesised answer (LLM-configured KB) is returned as-is."""
        try:
            raw = result.response[0].content[0].text or ""
        except Exception:
            return ""
        text = raw.strip()
        if text.startswith("[") or text.startswith("{"):
            try:
                import json
                data = json.loads(text)
                items = data if isinstance(data, list) else [data]
                parts = [str(it.get("content") or it.get("snippet") or "").strip()
                         for it in items if isinstance(it, dict)]
                joined = " ".join(p for p in parts if p)
                if joined:
                    return joined
            except Exception:
                pass
        return raw

    @staticmethod
    def _source_label(ref, sd: dict) -> str:
        """A readable citation source — the blob filename when available, else an id."""
        from urllib.parse import unquote
        blob = sd.get("blob_url") or getattr(ref, "blob_url", "") or ""
        if blob:
            return unquote(blob.split("?")[0].rstrip("/").rsplit("/", 1)[-1])
        return str(sd.get("title") or sd.get("source") or sd.get("uid")
                   or getattr(ref, "id", "") or "foundry-iq")

    def _extract_citations(self, result, k: int) -> list[Citation]:
        """Map the knowledge base `references` onto Citation objects (defensive across source
        types — azureBlob exposes {uid, blob_url, snippet}; others vary)."""
        out: list[Citation] = []
        refs = getattr(result, "references", None) or []
        for r in refs[:k]:
            sd = getattr(r, "source_data", None) or {}
            if not isinstance(sd, dict):
                sd = getattr(sd, "as_dict", lambda: {})() or getattr(sd, "__dict__", {}) or {}
            source = self._source_label(r, sd)
            text = (sd.get("snippet") or sd.get("content") or sd.get("text")
                    or sd.get("chunk") or "")
            snippet = text if len(text) <= 240 else text[:237] + "..."
            out.append(Citation(source=str(source), heading="Foundry IQ knowledge base",
                                snippet=snippet or "(grounded reference)"))
        if not out:
            ans = self._extract_answer(result)
            if ans:
                snip = ans if len(ans) <= 240 else ans[:237] + "..."
                out.append(Citation(source=self.knowledge_base,
                                    heading="Foundry IQ knowledge base", snippet=snip))
        return out
