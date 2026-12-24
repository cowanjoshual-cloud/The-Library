import datetime
from library_runtime.gateway import ToolGateway


from .panel_base import BasePanel

class MemoryPanel(BasePanel):
    """Persistent episodic memory and source-aware document retrieval."""
    def __init__(self, memory, gateway: ToolGateway, document_rag=None):
        super().__init__(
            panel_id="memory",
            name="Memory & Document Library",
            description="Recalls and synthesizes episodic memory; searches and manages persistent document sources.",
            capabilities=["memory_hotload", "folio_create", "memory_recall", "memory_synthesize",
                          "memory_evolve", "document_search", "document_sources", "document_index", "ai_completion",
                          "working_memory"]
        )
        self.memory, self.gateway, self.document_rag = memory, gateway, document_rag
        self._working = []

    def _refresh_tier1(self, working_state=None, identity=""):
        """Rebuild the Tier-1 core block in place (best-effort, never raises)."""
        try:
            from library_runtime.core_block import refresh_core_block
            ledger = getattr(self.memory, "ledger", None)
            records = ledger.list() if ledger is not None else []
            return refresh_core_block(
                getattr(self.memory, "storage_dir", "") or "",
                records, working_state or {}, identity)
        except Exception:
            return None

    def _format_hits(self, memories, documents, claims=None, query=""):
        lines = []
        for item in memories:
            body = (self.memory.evidence_text(item, query, 260)
                    if query and self.memory and hasattr(self.memory, "evidence_text")
                    else str(item.get("content") or item.get("summary") or "")[:260])
            lines.append(f"- Memory {item.get('entry_id') or item.get('id', '?')}: {body}")
        for item in claims or []:
            refs = ", ".join(item.get("source_refs", []))
            lines.append(f"- Curated {item.get('type', 'memory')} [{item.get('id')}]: {item.get('content')} (sources: {refs})")
        for item in documents:
            lines.append(f"- {item.get('path') or item.get('source')} (chunk {item.get('chunk_index', 0)}): {str(item.get('text') or item.get('content') or '')[:500]}")
        return "\n".join(lines) or "No matching memories or documents."

    def _answer(self, query, memories, documents, soul_context="", claims=None):
        evidence = []
        for item in memories:
            body = (self.memory.evidence_text(item, query, 700)
                    if self.memory and hasattr(self.memory, "evidence_text")
                    else str(item.get("content") or item.get("summary") or item.get("title") or "")[:700])
            if body:
                evidence.append(f"Memory [{item.get('entry_id') or item.get('id', '?')}]: {body}")
        for item in documents:
            evidence.append(
                f"Document [{item.get('path') or item.get('source')}#chunk-{item.get('chunk_index', 0)}]: "
                f"{str(item.get('text') or item.get('content') or '')[:900]}"
            )
        for item in claims or []:
            evidence.append(
                f"Curated memory [{item.get('id')}], type={item.get('type')}, "
                f"confidence={item.get('confidence')}, sources={', '.join(item.get('source_refs', []))}: "
                f"{item.get('content')}"
            )
        if not evidence:
            return "I could not find relevant material in the indexed memories or documents."
        prompt = (
            "Answer the question using only the evidence below. Synthesize the records into a direct answer; "
            "do not dump raw records. Separate explicit facts from inference, preserve conflicts and uncertainty, "
            "and cite folio IDs or document paths. State what is missing when evidence is insufficient.\n\n"
            f"Current Library state: {str(soul_context)[:900]}\n"
            f"Question: {query}\n\nEvidence:\n" + "\n\n".join(evidence)
        )
        try:
            result = self.gateway.execute("memory", "ai_completion", {"prompt": prompt, "num_predict": 450})
            if isinstance(result, dict) and result.get("response"):
                return result["response"].strip()
        except Exception:
            pass
        return "\n".join(evidence)

    def execute(self, input_data, context=None):
        data = input_data or {}
        action = data.get("action", "recall")
        query = str(data.get("query") or data.get("prompt") or data.get("text") or "")
        if action in ("hotload", "checkpoint"):
            record = {
                "entry_id": (context or {}).get("entry_id"),
                "prompt": query,
                "panel_outputs": data.get("panel_outputs", []),
                "timestamp": datetime.datetime.now().isoformat(),
            }
            self._working.append(record)
            return {"origin": "memory", "status": "success",
                    "data": {"working_count": len(self._working), "entry": record},
                    "functioning": "Captured the current memory checkpoint."}
        active_id = (context or {}).get("entry_id")
        ledger = getattr(self.memory, "ledger", None)
        if action == "memory_propose":
            if ledger is None:
                return {"origin": "memory", "status": "error", "data": {"error": "Typed memory ledger is unavailable."}}
            refs = data.get("source_refs") or ([f"folio:{active_id}"] if active_id else [])
            if isinstance(refs, str):
                refs = [refs]
            try:
                record = ledger.propose(data.get("content") or query, kind=data.get("type", "fact"),
                                       source_refs=refs, confidence=data.get("confidence", 0.5),
                                       valid_from=data.get("valid_from"), valid_until=data.get("valid_until"),
                                       tags=data.get("tags", []), claim_key=data.get("claim_key"),
                                       depends_on=data.get("depends_on", []))
            except (TypeError, ValueError) as exc:
                return {"origin": "memory", "status": "error", "data": {"error": str(exc)}}
            return {"origin": "memory", "status": "success", "data": {"record": record, "result": record},
                    "functioning": f"Proposed a source-linked {record['type']} memory for review."}
        if action == "memory_confirm":
            try:
                record = ledger.confirm(str(data.get("memory_id", "")))
            except (KeyError, ValueError) as exc:
                return {"origin": "memory", "status": "error", "data": {"error": str(exc)}}
            self._refresh_tier1()
            return {"origin": "memory", "status": "success", "data": {"record": record, "result": record},
                    "functioning": "Confirmed or reconfirmed a memory after checking its dependencies; source evidence remains linked."}
        if action == "memory_supersede":
            try:
                refs = data.get("source_refs")
                if isinstance(refs, str):
                    refs = [refs]
                record = ledger.supersede(str(data.get("memory_id", "")), data.get("content") or query,
                                          kind=data.get("type"), source_refs=refs,
                                          confidence=data.get("confidence", 0.8),
                                          valid_from=data.get("valid_from"), valid_until=data.get("valid_until"),
                                          tags=data.get("tags"), claim_key=data.get("claim_key"),
                                          depends_on=data.get("depends_on"))
            except (KeyError, TypeError, ValueError) as exc:
                return {"origin": "memory", "status": "error", "data": {"error": str(exc)}}
            self._refresh_tier1()
            return {"origin": "memory", "status": "success", "data": {"record": record, "result": record},
                    "functioning": "Superseded the prior claim without deleting its history."}
        if action == "memory_confirm_supersede":
            if ledger is None:
                return {"origin": "memory", "status": "error", "data": {"error": "Typed memory ledger is unavailable."}}
            try:
                record = ledger.confirm_supersede(str(data.get("memory_id", "")))
            except (KeyError, TypeError, ValueError) as exc:
                return {"origin": "memory", "status": "error", "data": {"error": str(exc)}}
            self._refresh_tier1()
            return {"origin": "memory", "status": "success", "data": {"record": record, "result": record},
                    "functioning": "Confirmed a proposed supersession: the prior claim is superseded by this replacement; the candidate is consumed."}
        if action == "sleep_consolidation":
            if ledger is None:
                return {"origin": "memory", "status": "error", "data": {"error": "Typed memory ledger is unavailable."}}
            from library_runtime.sleep_consolidation import run_sleep_consolidation
            folios = [
                {"entry_id": node.get("entry_id") or node.get("id"),
                 "content": node.get("content", ""), "created_at": node.get("created_at")}
                for node in (getattr(self.memory, "nodes", None) or [])
                if not node.get("is_knowledge")
            ]
            try:
                report = run_sleep_consolidation(
                    ledger, folios,
                    dry_run=bool(data.get("dry_run", False)),
                    limit=int(data.get("limit", 20)),
                    since=data.get("since"),
                )
            except (TypeError, ValueError) as exc:
                return {"origin": "memory", "status": "error", "data": {"error": str(exc)}}
            mode = "would propose" if report["dry_run"] else "proposed as candidates"
            return {"origin": "memory", "status": "success",
                    "data": {**report, "result": report["proposals"]},
                    "functioning": (
                        f"Sleep-time consolidation scanned {report['folios_scanned']} folios against "
                        f"{report['active_slotted_claims']} active claim_key slots and {mode} "
                        f"{report['proposed']} supersession(s); nothing was promoted or superseded — "
                        "candidates await Librarian review (memory_confirm_supersede to approve, "
                        "memory_retract to discard)."
                    )}
        if action == "contextual_headers":
            # Pre-fill LLM session-anchor headers into the cache (item 8b).
            # Explicit Librarian invocation only — the hot recall path never
            # calls the model; it reads this cache or the deterministic anchor.
            from library_runtime.contextual_headers import headers_for, status_brief as _ctx_brief, store_for
            kind = str(data.get("kind") or "folio")
            limit = max(1, min(int(data.get("limit", 20)), 100))
            dry_run = bool(data.get("dry_run", False))
            storage_dir = getattr(self.memory, "storage_dir", "") or ""
            store = store_for(storage_dir)

            def _generate(prompt):
                result = self.gateway.execute("memory", "ai_completion",
                                              {"prompt": prompt, "num_predict": 160})
                if isinstance(result, dict) and result.get("response"):
                    return result["response"]
                raise RuntimeError("gateway returned no response")

            generate_fn = None if dry_run else _generate
            items, texts = [], []
            if kind == "claim" and ledger is not None:
                for rec in ledger.list():
                    if rec.get("status") == "active":
                        items.append(dict(rec))
                        texts.append(" ".join([rec.get("content", ""), rec.get("type", ""),
                                               *rec.get("tags", [])]))
                    if len(items) >= limit:
                        break
            else:
                kind = "folio"
                for node in (getattr(self.memory, "nodes", None) or []):
                    if node.get("is_knowledge"):
                        continue
                    items.append(dict(node))
                    texts.append(" ".join([node.get("title", ""), " ".join(node.get("tags", [])),
                                           node.get("content", "")]))
                    if len(items) >= limit:
                        break
            _headers = headers_for(items, texts, kind, store=store,
                                  generate_fn=generate_fn) if items else []
            origins = {}
            for it in items:
                origins[it.get("contextual_header_origin", "?")] = origins.get(it.get("contextual_header_origin", "?"), 0) + 1
            report = {"kind": kind, "dry_run": dry_run, "items": len(items),
                      "by_origin": origins, "cached": len(store),
                      "examples": [{"source": it.get("entry_id") or it.get("id"),
                                    "header": it.get("contextual_header")} for it in items[:3]]}
            return {"origin": "memory", "status": "success",
                    "data": {**report, "result": report},
                    "functioning": (
                        f"Contextual headers for {len(items)} {kind} item(s): "
                        f"{origins or 'none'}; cache holds {len(store)} header(s). "
                        + ("Dry run — no model calls made. " if dry_run else "")
                        + "Headers only prefix embedding text; source records are unchanged.")}
        if action == "memory_retract":
            try:
                record = ledger.retract(str(data.get("memory_id", "")), data.get("reason", ""))
            except (KeyError, ValueError) as exc:
                return {"origin": "memory", "status": "error", "data": {"error": str(exc)}}
            self._refresh_tier1()
            return {"origin": "memory", "status": "success", "data": {"record": record, "result": record},
                    "functioning": "Retracted this memory from normal recall; its evidence and event history remain."}
        if action == "core_block":
            working = data.get("working_state") if isinstance(data.get("working_state"), dict) else {
                "location": data.get("location", ""), "phase": data.get("phase", ""),
                "next_need": data.get("next_need") or query}
            block = self._refresh_tier1(working, str(data.get("identity", "")))
            if block is None:
                return {"origin": "memory", "status": "error", "data": {"error": "Tier-1 core block refresh failed."}}
            return {"origin": "memory", "status": "success",
                    "data": {**block, "result": block},
                    "functioning": (
                        f"Tier-1 core block refreshed in place: {len(block.get('slots') or {})} slot(s) "
                        f"({', '.join(block.get('slot_names') or []) or 'none'}), "
                        f"{block.get('token_estimate')} token estimate of {block.get('max_tokens')} cap"
                        + (f"; omitted (recall lane): {', '.join(block.get('omitted_slots') or [])}" if block.get("omitted_slots") else "")
                        + ("" if block.get("enabled") else "; DISABLED via LIBRARY_TIER1=0 — text empty, consumers fall back."))}
        if action == "memory_feedback":
            helpful_value = data.get("helpful")
            if isinstance(helpful_value, bool):
                helpful = helpful_value
            elif isinstance(helpful_value, str) and helpful_value.strip().lower() in ("true", "yes", "1", "helpful"):
                helpful = True
            elif isinstance(helpful_value, str) and helpful_value.strip().lower() in ("false", "no", "0", "unhelpful"):
                helpful = False
            else:
                return {"origin": "memory", "status": "error", "data": {"error": "Set helpful to true or false."}}
            source_ref = data.get("source_ref") or (f"folio:{active_id}" if active_id else "")
            try:
                record = ledger.record_feedback(str(data.get("memory_id", "")), helpful,
                                                source_ref, data.get("note", ""))
            except (KeyError, ValueError) as exc:
                return {"origin": "memory", "status": "error", "data": {"error": str(exc)}}
            return {"origin": "memory", "status": "success", "data": {"record": record, "result": record},
                    "functioning": f"Recorded {'helpful' if helpful else 'unhelpful'} feedback linked to {source_ref}."}
        if action == "memory_list":
            records = ledger.list(status=data.get("status"), kind=data.get("type")) if ledger else []
            return {"origin": "memory", "status": "success", "data": {"records": records, "result": records},
                    "functioning": f"Listed {len(records)} typed memory records."}
        if action == "working_memory":
            # The Librarian's bounded working memory (library_runtime.working_memory):
            # list open jobs, or read one job's notes/digest by entry_id.
            import os as _os
            from library_runtime import working_memory as _wm
            root = _os.path.dirname(getattr(self.memory, "storage_dir", "") or "") or None
            entry_id = str(data.get("entry_id") or "").strip()
            if entry_id:
                mem = _wm.load(entry_id, root)
                return {"origin": "memory", "status": "success" if mem else "error",
                        "data": {"entry_id": entry_id, "memory": mem,
                                 "digest": _wm.digest(entry_id, 800, root), "result": mem or {}},
                        "functioning": (f"Read the working memory for {entry_id}." if mem
                                        else f"No working memory found for {entry_id}.")}
            opens = _wm.list_open(root)
            return {"origin": "memory", "status": "success",
                    "data": {"open": opens, "result": opens},
                    "functioning": f"Listed {len(opens)} open working memories."}
        if action == "memory_search":
            records = ledger.search(query, top_k=int(data.get("top_k", 5)),
                                    include_candidates=bool(data.get("include_candidates", False))) if ledger and query else []
            return {"origin": "memory", "status": "success", "data": {"query": query, "records": records, "result": records},
                    "functioning": f"Found {len(records)} source-linked typed memories."}
        if action in ("recall", "answer"):
            memories = self.memory.recall(query, depth=0, top_k=5, reinforce=False, exclude_entry_id=active_id) if self.memory and query else []
            documents = self.document_rag.search(query, top_k=5, exclude_entry_id=active_id) if self.document_rag and query else []
            claims = ledger.search(query, top_k=5) if ledger and query else []
            answer = self._answer(query, memories, documents, data.get("soul_context", ""), claims) if action == "answer" else ""
            return {"origin": "memory", "status": "success",
                    "data": {"query": query, "results": memories, "claims": claims, "documents": documents,
                             "answer": answer, "result": answer or self._format_hits(memories, documents, claims, query=query)},
                    "functioning": f"Retrieved {len(memories)} folios, {len(claims)} typed memories and {len(documents)} document passages."}
        if action == "search_documents":
            hits = self.document_rag.search(query, top_k=int(data.get("top_k", 8)), exclude_entry_id=active_id) if self.document_rag else []
            return {"origin": "memory", "status": "success",
                    "data": {"query": query, "results": hits, "result": self._format_hits([], hits)},
                    "functioning": f"Document RAG found {len(hits)} passages."}
        if action == "add_source":
            if not self.document_rag:
                return self._source_result({"status": "error", "error": "Document RAG is unavailable."})
            result = self.document_rag.add_root(data.get("path", ""))
            if result.get("status") == "success":
                result.update(self.document_rag.refresh([result["root"]]))
            return self._source_result(result)
        if action == "remove_source":
            result = self.document_rag.remove_root(data.get("path", "")) if self.document_rag else None
            return self._source_result(result)
        if action == "index_path":
            result = self.document_rag.index_path(data.get("path", ""), add_root=bool(data.get("add_root", False))) if self.document_rag else None
            return self._source_result(result)
        if action == "sources":
            roots = self.document_rag.list_roots() if self.document_rag else []
            return {"origin": "memory", "status": "success", "data": {"sources": roots, "result": roots},
                    "functioning": f"Listed {len(roots)} persistent document roots."}
        if action == "refresh":
            result = self.document_rag.refresh() if self.document_rag else {}
            return {"origin": "memory", "status": "success", "data": result, "functioning": "Refreshed document sources."}
        if action in ("status", "synthesize"):
            result = self.memory.get_time_aware_stats() if self.memory and hasattr(self.memory, "get_time_aware_stats") else {}
            result["working"] = len(self._working)
            try:
                from library_runtime.contextual_headers import status_brief as _ctx_brief
                result["contextual_headers"] = _ctx_brief(getattr(self.memory, "storage_dir", "") or "")
            except Exception:
                result["contextual_headers"] = {"contextual_headers": False}
            try:
                from library_runtime.hybrid_retrieval import status_brief
                result["hybrid_retrieval"] = status_brief()
            except Exception:
                result["hybrid_retrieval"] = {"hybrid": False}
            try:
                from library_runtime.core_block import status_brief as _tier1_brief
                result["tier1_core_block"] = _tier1_brief(getattr(self.memory, "storage_dir", "") or "")
            except Exception:
                result["tier1_core_block"] = {"tier1_core_block": False}
            if self.document_rag:
                result["document_index"] = self.document_rag.status()
            return {"origin": "memory", "status": "success", "data": result,
                    "typed_memory": {"records": len(self.memory.ledger.list()) if getattr(self.memory, "ledger", None) else 0,
                                 "events": self.memory.ledger.event_count if getattr(self.memory, "ledger", None) else 0},
                "functioning": "Reported memory and document-index state."}
        return {"origin": "memory", "status": "error", "data": {"error": f"unknown action: {action}"},
                "functioning": "Unknown Memory Panel action."}

    def _source_result(self, result):
        if result is None:
            result = {"status": "error", "error": "Document RAG is unavailable."}
        return {"origin": "memory", "status": result.get("status", "success"), "data": result,
                "functioning": "Document source operation completed."}
