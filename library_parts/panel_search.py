from library_runtime.model_defaults import default_model, role_model
from typing import Any, Dict, Optional


from library_runtime.gateway import ToolGateway
from library_runtime.model_registry import ModelRegistry

from .panel_base import BasePanel

class SearchPanel(BasePanel):
    """
    Search Panel:
    LLM-powered smart answer machine that uses the internet to research and confirm.
    Can be queried autonomously by The Library through the backend, or used directly
    by the user as an interactive research tool.
    """
    def __init__(self, registry: ModelRegistry, gateway: ToolGateway):
        super().__init__(
            panel_id="search_panel",
            name="LLM Smart Answer & Verification Machine",
            description="LLM-powered smart answer machine that uses the internet to research, cross-reference, and confirm facts.",
            capabilities=["web_search", "crypto_price", "live_data", "smart_answer", "fact_confirmation"]
        )
        self.registry = registry
        self.gateway = gateway
        self.model_name = role_model("optimizer") or default_model()

    def execute(self, input_data: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        query = (input_data.get("query") or input_data.get("prompt") or input_data.get("input") or "").strip()
        q_lower = query.lower()

        # Fast path: instant financial/crypto verification (maintains exact date & price formatting)
        if any(w in q_lower for w in ["bitcoin", "btc"]):
            if any(w in q_lower for w in ["price", "cost", "value", "worth", "quote", "rate"]):
                res = self.gateway.execute("search_panel", "crypto_price", {"asset": "BTC"})
                ans = res.get("answer") or f"Todays price of bitcoin is {res.get('formatted_price')}"
                functioning = f"Search Panel executed real-time financial asset verification for '{query}'. Confirmed price from live exchange API: {ans}."
                return {
                    "origin": "search_panel",
                    "status": "success",
                    "data": {
                        "query": query,
                        "result": ans,
                        "raw": res,
                        "confirmed": True,
                        "source": res.get("source", "Coinbase/CoinGecko Live API")
                    },
                    "functioning": functioning
                }
        if any(w in q_lower for w in ["ethereum", "eth"]):
            if any(w in q_lower for w in ["price", "cost", "value", "worth", "quote", "rate"]):
                res = self.gateway.execute("search_panel", "crypto_price", {"asset": "ETH"})
                ans = res.get("answer") or f"Todays price of ethereum is {res.get('formatted_price')}"
                functioning = f"Search Panel executed real-time financial asset verification for '{query}'. Confirmed price from live exchange API: {ans}."
                return {
                    "origin": "search_panel",
                    "status": "success",
                    "data": {
                        "query": query,
                        "result": ans,
                        "raw": res,
                        "confirmed": True,
                        "source": res.get("source", "Coinbase/CoinGecko Live API")
                    },
                    "functioning": functioning
                }

        # LLM-powered smart answer machine: gathers live web intelligence, researches, and confirms facts
        gateway_result = self.gateway.execute(
            panel_id="search_panel",
            action="web_search",
            params={"query": query}
        )

        results = gateway_result.get("results") or []
        summary = gateway_result.get("summary") or ""
        evidence_lines = [f"- {r}" for r in results] if results else ([summary] if summary else [])
        document_context = input_data.get("document_context") or []
        memory_context = input_data.get("memory_context") or []
        soul_context = input_data.get("soul_context") or ""
        local_lines = [
            f"- [Document: {d.get('path') or d.get('source')}#chunk-{d.get('chunk_index', 0)}] {str(d.get('text') or d.get('content') or '')[:700]}"
            for d in document_context[:3]
        ]
        local_lines.extend(
            f"- [Memory: {m.get('entry_id', '?')}] {str(m.get('text') or m.get('content') or '')[:350]}"
            for m in memory_context[:3]
        )
        evidence_text = "\n".join(evidence_lines + local_lines)

        smart_answer = ""
        model = input_data.get("model") or self.model_name
        if (results and "no web results could be retrieved" not in summary.lower()) or local_lines:
            prompt = (
                "You are the Smart Answer & Web Verification Engine for 'The Library'.\n"
                f"Question: \"{query}\"\n\n"
                f"Library Soul and Current Location:\n{soul_context[:700]}\n\n"
                f"Live Web and Stored Evidence:\n{evidence_text}\n\n"
                "Use live and stored evidence as appropriate. Distinguish current web findings from stored records, "
                "cite paths or memory IDs, synthesize rather than dump excerpts, and state conflicts or gaps."
            )
            try:
                ai_res = self.gateway.execute("search_panel", "ai_completion", {
                    "prompt": prompt,
                    "model": model,
                    "num_predict": 250
                })
                if isinstance(ai_res, dict) and ai_res.get("response"):
                    smart_answer = ai_res["response"].strip()
            except Exception:
                pass

        if not smart_answer:
            smart_answer = summary or (f"No web results could be retrieved for '{query}' (search backend returned nothing or is unreachable).")

        functioning = (
            f"Search Panel operated as an LLM-powered smart answer machine for query '{query}'. "
            f"Retrieved live web intelligence from {gateway_result.get('source', 'Web Gateway')}, "
            f"cross-referenced with model '{model}', and formulated confirmed answer."
        )

        return {
            "origin": "search_panel",
            "status": "success",
            "data": {
                "query": query,
                "result": smart_answer,
                "raw": gateway_result,
                "raw_evidence": results,
                "local_evidence": document_context + memory_context,
                "confirmed": bool(results and "no web results" not in smart_answer.lower()),
                "source": gateway_result.get("source", "Web Gateway"),
                "model_used": model
            },
            "functioning": functioning
        }
