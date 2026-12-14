from __future__ import annotations


import os

import re
import datetime


from typing import Any, Dict, List


class Consolidation:
    def consolidate_memory(self, min_cluster_size: int = None) -> Dict[str, Any]:
        """
        Full consolidation pass:
          1. Load and parse all episodic folios
          2. Cluster by inferred domain tags
          3. Synthesize a Master Knowledge Folio per cluster
          4. Avoid inferring graph edges from broad heuristic topic clusters
          5. Update the master index
          6. Reload memory graph to include new knowledge articles
        """
        min_size = min_cluster_size or self.MIN_CLUSTER_SIZE
        print(" [Librarian] Initiating memory consolidation pass...")
        entries = self._load_all_folio_data()
        if not entries:
            return {"status": "no_entries", "message": "No folios found to consolidate."}

        # Cluster folios by primary inferred domain. Stored tags alone dumped
        # 263/330 folios into one "general" bucket: the router tags almost
        # everything without a keyword hit as `general`, and clustering
        # trusted tags[0] blindly. A specific inferred domain (from the
        # prompt + synthesis) outranks a generic stored tag; a specific
        # stored tag outranks the generic fallback.
        generic = {"general", "general_knowledge", ""}
        clusters: Dict[str, List[Dict[str, Any]]] = {}
        for entry in entries:
            stored = [t for t in (entry.get("tags") or []) if t not in generic]
            inferred = [t for t in self._infer_tags(
                entry.get("user_prompt", "") + " " + entry.get("synthesis", ""))
                if t not in generic]
            primary_tag = (inferred or stored or ["general_knowledge"])[0]
            clusters.setdefault(primary_tag, []).append(entry)

        synthesized_articles = []
        for tag, cluster_entries in clusters.items():
            if len(cluster_entries) >= min_size:
                article_path = self._synthesize_knowledge_article(tag, cluster_entries)
                synthesized_articles.append({
                    "topic": tag,
                    "folios_count": len(cluster_entries),
                    "path": article_path,
                })
                # Compatibility hook; does not infer graph links from this cluster.
                self._wire_cluster_edges(cluster_entries)

        master_index_path = self._update_master_index(entries, synthesized_articles)

        # Reload memory graph to include newly written knowledge articles
        if hasattr(self.memory, "_load_existing_entries"):
            self.memory._load_existing_entries()

        print(f" [Librarian] Consolidation complete: {len(synthesized_articles)} topic articles compiled.")
        return {
            "status": "success",
            "total_folios_analyzed": len(entries),
            "topics_synthesized": len(synthesized_articles),
            "articles": synthesized_articles,
            "master_index_path": master_index_path,
        }

    def _wire_cluster_edges(self, cluster_entries: List[Dict[str, Any]]):
        """Do not infer graph relationships from broad topic clusters.

        The persisted graph has no typed relation or evidence span. A shared
        heuristic tag is not enough to make two episodes neighbors. Keep this
        compatibility hook inert until graph edges carry an explicit relation
        and provenance.
        """
        return

    def _load_all_folio_data(self) -> List[Dict[str, Any]]:
        """Parses all markdown folios in library/entries/."""
        entries_dir = os.path.join(self.base_dir, "library", "entries")
        if not os.path.exists(entries_dir):
            return []

        entries = []
        for fname in sorted(os.listdir(entries_dir)):
            if not fname.endswith(".md"):
                continue
            entry_id = fname[:-3]
            path = os.path.join(entries_dir, fname)
            try:
                with open(path, "r", encoding="utf-8") as f:
                    text = f.read()

                if re.search(r"\| \*\*Status\*\* \| `(?:FAILED|IN PROGRESS)`", text[:1200]):
                    continue
                # Extract structured fields from Markdown
                user_prompt = ""
                synthesis = ""
                tags: List[str] = []
                quality_score: float = 0.0
                created_at = datetime.datetime.fromtimestamp(os.path.getmtime(path)).isoformat()

                # User prompt
                prompt_match = re.search(
                    r"## 1\..+?Initial Inquiry.*?\n+> \*\*User Input:\*\*\s*\n?> (.*?)\n\n",
                    text, re.DOTALL
                )
                if prompt_match:
                    user_prompt = prompt_match.group(1).strip()

                # Final synthesis
                synth_match = re.search(
                    r"## 4\..+?Final Synthesis.*?\n+(.*?)\n\n---",
                    text, re.DOTALL
                )
                if synth_match:
                    synthesis = synth_match.group(1).strip()
                    # Strip markdown italics on "in progress" placeholder
                    if synthesis.startswith("*Entry still in progress"):
                        synthesis = ""

                # Tags
                tags_match = re.search(r"\|\s*\*\*Tags\*\*\s*\|\s*(.*?)\s*\|", text)
                if tags_match:
                    raw = tags_match.group(1)
                    tags = [t.strip(" `") for t in raw.split(",") if t.strip(" `") and t.strip(" `") != "*None*"]

                # Quality score
                qs_match = re.search(r"\*\*Quality Score\*\*\s*\|\s*`([\d.]+)`", text)
                if qs_match:
                    quality_score = float(qs_match.group(1))
                else:
                    # Heuristic fallback for old folios without quality score field
                    quality_score = self._estimate_quality(user_prompt, synthesis, text)

                entries.append({
                    "id": entry_id,
                    "created_at": created_at,
                    "user_prompt": user_prompt,
                    "synthesis": synthesis,
                    "content": text,
                    "tags": tags,
                    "quality_score": quality_score,
                    "path": path,
                })
            except Exception as e:
                print(f" [Librarian] Note reading {fname}: {e}")
        return entries

    def _estimate_quality(self, prompt: str, synthesis: str, full_text: str) -> float:
        """Heuristic quality estimate for folios that predate the quality_score field."""
        score = 0.0
        if len(prompt) > 15:
            score += 0.2
        if len(synthesis) > 30:
            score += 0.3
        step_count = len(re.findall(r"### Step \d+:", full_text))
        if step_count >= 2:
            score += 0.2
        if re.search(r"(\$[\d,]+|\d{4}-\d{2}-\d{2}|https?://)", synthesis):
            score += 0.1
        if "recalled" in full_text.lower() and "prior memory" in full_text.lower():
            score += 0.1
        return round(min(score, 1.0), 2)

    def _infer_tags(self, text: str) -> List[str]:
        """Rule-based domain tagger. Lightweight — no LLM call.

        Order matters: identity/smalltalk and host operations are checked
        before the broad keyword buckets so "what model are you" lands in
        conversation, not ml_training, and "run ollama ps" lands in host
        operations, not ml_training. `general_knowledge` is the residual.
        """
        t = text.lower()
        tags = []
        if re.search(r"\b(who are you|what(?:\s+\w+)?\s+model(?:\s+are)?\s+you|"
                     r"which model(?:\s+are)?\s+you|"
                     r"what(?:'s| is) your name|how are you|do you remember who)\b", t) \
                or t.strip() in ("hello", "hi", "hey", "hello.", "hi."):
            tags.append("conversation")
        if any(w in t for w in ["bitcoin", "btc", "crypto", "ethereum", "coin"]):
            tags.append("cryptocurrency_markets")
        if re.search(r"\d+\s*[+\-*/x×]\s*\d+", t) or any(
                w in t for w in ["fibonacci", "calculate", "python code", "algorithm",
                                 "computation", "function"]):
            tags.append("computational_logic")
        if any(w in t for w in ["ollama ps", "in the terminal", "terminal",
                                "running processes", "list files", "ls in", "directory",
                                "run command", "ps aux", "systemctl", "hostname"]):
            tags.append("host_operations")
        if any(w in t for w in ["memory library", "decentralized", "session persistence",
                                "neural", "persistence", "router", "panel trace",
                                "librarian", "jarvis", "soul", "recall", "folio"]):
            tags.append("system_architecture")
        if any(w in t for w in ["webpage", "web page", "read the page", "article at",
                                "https://", "http://", "browse", "url",
                                "search the web", "search for", "look up"]):
            tags.append("web_research")
        if any(w in t for w in ["train", "lora", "fine-tune", "dataset", "llm", "weight"]):
            tags.append("ml_training")
        return tags if tags else ["general_knowledge"]
