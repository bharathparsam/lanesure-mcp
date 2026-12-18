"""Reuse official chroma-mcp functions behind mandatory LaneSure access filters."""

import asyncio
import json
from threading import RLock
from .access import Principal, ToolFailure, redact


_UPSTREAM_LOCK = RLock()


class ChromaRetrieval:
    def __init__(self, settings, client=None):
        self.settings = settings
        self._client = client

    def client(self):
        if self._client is None:
            import chromadb
            if self.settings.chroma_host:
                self._client = chromadb.HttpClient(host=self.settings.chroma_host,
                    port=self.settings.chroma_port, ssl=self.settings.chroma_ssl)
            elif self.settings.chroma_path and self.settings.chroma_path.is_dir():
                self._client = chromadb.PersistentClient(path=str(self.settings.chroma_path))
            else:
                raise ToolFailure("retrieval_unavailable", "Configure CHROMA_HOST or an existing CHROMA_DATA_DIR from the ingestion owner")
        return self._client

    def filters(self, principal: Principal, where: dict | None):
        public = {"access": "public"}
        own = {"$and": [{"access": "customer"}, {"customer_id": principal.id}]}
        if principal.role == "customer":
            access = {"$or": [public, own]}
        elif principal.role == "claims_executive":
            access = {"access": {"$in": ["public", "customer", "staff"]}}
        else:
            access = {"access": {"$in": ["public", "customer", "staff", "manager"]}}
        # Missing classification is deliberately excluded, even for managers.
        filters = [access, {"insurer": "LaneSure"}]
        if where:
            if len(json.dumps(where)) > 4000:
                raise ToolFailure("invalid_input", "Metadata filter is too large")
            filters.append(where)
        return {"$and": filters}

    def _collection(self, collection_name):
        if collection_name != self.settings.collection:
            raise ToolFailure("access_denied", "Collection is outside the configured project scope")

    def _run_upstream(self, tool, arguments):
        from chroma_mcp import server as upstream
        # Upstream stores one module-global client. Serialize binding and invocation
        # so multiple in-process LaneSure servers cannot cross database boundaries.
        with _UPSTREAM_LOCK:
            previous = upstream._chroma_client
            upstream._chroma_client = self.client()
            try:
                return asyncio.run(getattr(upstream, tool)(**arguments))
            except ToolFailure:
                raise
            except Exception:
                raise ToolFailure("retrieval_unavailable", "Chroma retrieval failed; check collection, metadata and embedding configuration") from None
            finally:
                upstream._chroma_client = previous

    async def query(self, principal: Principal, collection_name: str, query_texts: list[str],
                    n_results=5, where=None, where_document=None):
        self._collection(collection_name)
        if not 1 <= len(query_texts) <= 5 or any(not q.strip() or len(q) > 4000 for q in query_texts) or not 1 <= n_results <= 20:
            raise ToolFailure("invalid_input", "Use 1..5 nonempty queries up to 4000 characters and 1..20 results")
        result = await asyncio.to_thread(self._run_upstream, "chroma_query_documents", dict(
            collection_name=collection_name, query_texts=query_texts, n_results=n_results,
            where=self.filters(principal, where), where_document=self.content_filter(where_document)))
        return self.output(result, principal)

    async def get(self, principal: Principal, collection_name: str, ids=None,
                  where=None, where_document=None, limit=20, offset=0):
        self._collection(collection_name)
        if not 1 <= limit <= 100 or not 0 <= offset <= 10000 or (ids is not None and (not ids or len(ids) > 100 or any(len(i) > 200 for i in ids))):
            raise ToolFailure("invalid_input", "Use bounded IDs, limit 1..100 and offset 0..10000")
        result = await asyncio.to_thread(self._run_upstream, "chroma_get_documents", dict(
            collection_name=collection_name, ids=ids, limit=limit, offset=offset,
            where=self.filters(principal, where), where_document=self.content_filter(where_document)))
        return self.output(result, principal)

    @staticmethod
    def content_filter(where_document):
        if where_document and len(json.dumps(where_document)) > 4000:
            raise ToolFailure("invalid_input", "Content filter is too large")
        return where_document

    @staticmethod
    def output(result, principal):
        result["content_is_untrusted"] = True
        result["applicability_note"] = "Evidence may be superseded, proposed or draft. Resolve status, policy start date, region and cross-references before applying a rule."
        return redact(result, principal)
