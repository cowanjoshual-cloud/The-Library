from __future__ import annotations


import os
import json
import re
import datetime


from typing import Any, Dict, List


class Articles:
    def _synthesize_knowledge_article(self, topic: str, folios: List[Dict[str, Any]]) -> str:
        """Writes a master synthesized Markdown article in library/knowledge/."""
        topic_slug = re.sub(r"[^a-z0-9_]", "_", topic.lower())
        path = os.path.join(self.knowledge_dir, f"{topic_slug}.md")
        now = datetime.datetime.now()
        formatted_date = now.strftime("%B %d, %Y")
        title = topic.replace("_", " ").title()

        # Sort folios by creation time for chronological narrative
        folios_sorted = sorted(folios, key=lambda f: f.get("created_at", ""))

        # Calculate cluster stats
        avg_quality = sum(f.get("quality_score", 0.0) for f in folios) / max(len(folios), 1)
        lora_eligible = [f for f in folios if f.get("quality_score", 0.0) >= self.LORA_QUALITY_THRESHOLD]

        lines: List[str] = []
        lines.append(f"# Master Knowledge Folio: {title}\n")
        lines.append("| Attribute | Value |")
        lines.append("| :--- | :--- |")
        lines.append(f"| **Domain** | `{topic}` |")
        lines.append(f"| **Compiled Date** | {formatted_date} |")
        lines.append(f"| **Contributing Folios** | {len(folios)} records |")
        lines.append(f"| **Average Quality Score** | `{avg_quality:.2f}` / 1.00 |")
        lines.append(f"| **LoRA-Eligible Folios** | {len(lora_eligible)} / {len(folios)} |")
        lines.append("| **Status** | Active Knowledge Node |")
        lines.append("\n---\n")

        lines.append("## 1. Executive Knowledge Synthesis\n")
        lines.append(
            f"This master folio aggregates and synthesizes {len(folios)} interaction entries "
            f"recorded in The Library related to **{title}**.\n"
        )

        # Compile a compact, evidence-linked knowledge synthesis with the configured model.
        # Keep every background compilation call small (atomic-call design law,
        # Operator 2026-12-20): the old shape inlined up to 16 folios × ~500 chars
        # plus 1800 of prior knowledge plus 1000 of soul context ≈ 12k per topic,
        # five topics per pass, recompiled on every entry completion. Now: 8
        # folios with tighter trims, prior knowledge capped at 1000, soul at 500
        # — and an unchanged-cluster fingerprint skips the model call entirely.
        marker = "## Compiled Knowledge from Evidence"
        prior_compiled = ""
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    text = fh.read()
                if marker in text:
                    seg = text.split(marker, 1)[1]
                    # Only the synthesis itself: stop at the next section heading
                    # so reused text never drags folio references along.
                    cut = seg.find("\n## ")
                    prior_compiled = seg[:cut] if cut != -1 else seg
            except OSError:
                prior_compiled = ""
        previous_knowledge = " ".join(prior_compiled.split())[:1000]
        selected_folios = folios_sorted[-8:]
        evidence = []
        for folio in selected_folios:
            evidence.append({
                "folio_id": folio.get("id"),
                "created_at": folio.get("created_at"),
                "prompt": (folio.get("user_prompt") or "")[:140],
                "synthesis": (folio.get("synthesis") or "")[:220],
                "tags": folio.get("tags", []),
            })
        # Fingerprint of what the model would see: the selected folio identities
        # and the prior compiled section. Same fingerprint + existing article =
        # nothing changed; reuse the prior synthesis and spend no model call.
        import hashlib
        fingerprint = hashlib.sha256(json.dumps(
            [[f.get("id"), f.get("created_at")] for f in selected_folios],
            ensure_ascii=False).encode() + prior_compiled.encode("utf-8", "ignore")
        ).hexdigest()[:16]
        meta_path = os.path.join(self.knowledge_dir, f"{topic_slug}.meta.json")
        unchanged = False
        try:
            if os.path.exists(path) and os.path.exists(meta_path):
                with open(meta_path, "r", encoding="utf-8") as fh:
                    unchanged = json.load(fh).get("fingerprint") == fingerprint
        except (OSError, ValueError):
            unchanged = False
        if unchanged:
            compiled_synthesis = prior_compiled.strip()
        else:
            compiled_synthesis = ""
        if not unchanged:
            try:
                from soul import SoulPanel
                soul_result = SoulPanel(self.base_dir, self.memory).execute({
                    "entry_id": f"background-compile-{topic_slug}",
                    "location": f"librarian/knowledge_compilation/{topic_slug}",
                    "phase": "background_compilation",
                    "next_need": f"Compile {len(selected_folios)} recent {title} records with prior compiled knowledge.",
                    "memory_refs": [folio.get("id") for folio in selected_folios],
                    "last_step": {"panel_id": "librarian", "action": "knowledge_compilation"},
                })
                soul_context = soul_result.get("data", {}).get("soul_context", "")
                self.gateway.grant_permission("librarian", "ai_completion")
                result = self.gateway.execute("librarian", "ai_completion", {
                    "prompt": (
                        "You are The Library compiling a fresh background knowledge step. "
                        "Use only the compact identity, current location, prior compiled article, and selected records below. "
                        "Separate explicit records from inferences, preserve disagreements and dates, "
                        "do not invent missing facts, cite contributing folio IDs, and state open questions. "
                        "Carry forward durable knowledge from the prior article and add only supported changes. "
                        "Return concise Markdown.\n\n"
                        f"Library Soul and current location:\n{soul_context[:500] or '(not loaded)'}\n\n"
                        f"Prior compiled knowledge:\n{previous_knowledge or '(none)'}\n\n"
                        "Selected recent records:\n"
                        + json.dumps(evidence, ensure_ascii=False, default=str)
                    ),
                    "num_predict": 550,
                })
                if isinstance(result, dict):
                    compiled_synthesis = (result.get("response") or "").strip()
            except Exception:
                compiled_synthesis = ""
            if compiled_synthesis:
                try:
                    with open(meta_path, "w", encoding="utf-8") as fh:
                        json.dump({"fingerprint": fingerprint,
                                   "compiled_at": now.isoformat(timespec="seconds")}, fh)
                except OSError:
                    pass

        # Domain-specific timeline / synthesis section
        if "crypto" in topic:
            lines.append("### Asset Price Progression and Observations\n")
            lines.append("| Timestamp | Observation | Recorded Price | Quality | Source Folio |")
            lines.append("| :--- | :--- | :--- | :--- | :--- |")
            for f in folios_sorted:
                synth = f.get("synthesis", "")
                price_match = re.search(r"\$[\d,]+(?:\.\d{2})?", synth)
                price_str = price_match.group(0) if price_match else "N/A"
                date_str = f["created_at"][:19].replace("T", " ")
                qs = f.get("quality_score", 0.0)
                lines.append(
                    f"| `{date_str}` | Bitcoin Spot Price Verification | **{price_str}** "
                    f"| `{qs:.2f}` | [{f['id']}](file://{f['path']}) |"
                )
            lines.append("")

        elif "architecture" in topic or "system" in topic or "memory" in topic:
            lines.append("### Core Architectural Principles Extracted\n")
            lines.append("- **Decoupled Panel Isolation:** No single model receives full tool dumps or full context dumps.")
            lines.append("- **Open Markdown Memory:** Every reasoning step and functioning explanation is logged in human-readable Markdown.")
            lines.append("- **Evidence-backed episode archive:** Original folios remain available as the source record.")
            lines.append("- **Legacy graph state:** Existing weighted edges are persisted, but ordinary recall does not use them and new broad tag-based links are disabled.")
            lines.append("- **Lexical Folio Retrieval:** In-process TF-IDF token weighting runs without GPU overhead.\n")

        elif "ml_training" in topic or "lora" in topic:
            lines.append("### LoRA Training Pipeline Summary\n")
            lines.append("- Training data is distilled from high-quality episodic folios (quality_score >= 0.5).")
            lines.append("- Format: ChatML JSONL for trl/local_studio SFTTrainer.")
            lines.append("- The trained adapter is packaged into an Ollama Modelfile for local deployment.")
            lines.append("- Each training run refines the model's understanding of The Library's own architecture.\n")

        elif "computational" in topic:
            lines.append("### Computational Patterns Observed\n")
            lines.append("- Sandboxed Python execution via CodeRunnerPanel prevents host-system side effects.")
            lines.append("- Outputs are logged verbatim including stdout/stderr for full auditability.\n")

        elif "web_research" in topic:
            lines.append("### Web Research Patterns\n")
            lines.append("- DuckDuckGo search used as primary retrieval layer.")
            lines.append("- WebReaderPanel deep-fetches HTML pages and strips them to clean Markdown.")
            lines.append("- All fetched content is stored in the folio step record for future recall.\n")

        lines.append("## Compiled Knowledge from Evidence\n")
        if compiled_synthesis:
            lines.append(compiled_synthesis + "\n")
        else:
            lines.append("Model synthesis was unavailable during this pass; the source-linked timeline follows.\n")

        # Chronological folio references
        lines.append("## 2. Contributing Folio References\n")
        for f in folios_sorted:
            clean_prompt = (f.get("user_prompt") or "Interaction inquiry")[:100]
            clean_synth = (f.get("synthesis") or "Resolved")[:150]
            qs = f.get("quality_score", 0.0)
            lora_badge = " `[LoRA eligible]`" if qs >= self.LORA_QUALITY_THRESHOLD else ""
            lines.append(f"- **[{f['id']}](file://{f['path']})** (`{f['created_at'][:10]}`){lora_badge}")
            lines.append(f"  - *Prompt:* \"{clean_prompt}\"")
            lines.append(f"  - *Outcome:* {clean_synth}")
            lines.append(f"  - *Quality:* `{qs:.2f}`\n")

        lines.append("## 3. Neural Network and Memory Weight Status\n")
        lines.append(f"- High-value memory density: `{len(folios)} verified nodes`.")
        lines.append(f"- LoRA Training Status: {len(lora_eligible)} folios ready for extraction into `loras/datasets/{topic_slug}_instruct.jsonl`.")
        lines.append(f"- Average quality across cluster: `{avg_quality:.2f}` / 1.00.\n")

        tmp_path = path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as out:
            out.write("\n".join(lines))
        os.replace(tmp_path, path)
        return path

    def _update_master_index(self, folios: List[Dict[str, Any]], articles: List[Dict[str, Any]]) -> str:
        """Generates library/master_index.md summarizing the complete library state."""
        path = os.path.join(self.base_dir, "library", "master_index.md")
        now = datetime.datetime.now()

        lines: List[str] = []
        lines.append("# The Library: Master Memory and Knowledge Index\n")
        lines.append(f"*Last Consolidated: {now.strftime('%B %d, %Y %H:%M:%S')}*\n")
        lines.append(f"- **Total Interaction Folios:** {len(folios)}")

        total_lora_eligible = sum(
            1 for f in folios if f.get("quality_score", 0.0) >= self.LORA_QUALITY_THRESHOLD
        )
        lines.append(f"- **LoRA-Eligible Folios:** {total_lora_eligible} / {len(folios)}")
        lines.append(f"- **Thematic Knowledge Domains:** {len(articles)}\n")

        lines.append("## Thematic Knowledge Folios\n")
        lines.append("| Domain Topic | Contributing Folios | Avg Quality | Knowledge Document |")
        lines.append("| :--- | :--- | :--- | :--- |")
        for a in articles:
            # Compute avg quality for this topic's folios
            topic_folios = [f for f in folios if a["topic"].lower() in " ".join(f.get("tags", [])).lower() or a["topic"] in f.get("content", "").lower()]
            avg_q = sum(f.get("quality_score", 0.0) for f in topic_folios) / max(len(topic_folios), 1)
            lines.append(
                f"| **{a['topic'].replace('_', ' ').title()}** "
                f"| {a['folios_count']} folios "
                f"| `{avg_q:.2f}` "
                f"| [Read Folio](file://{a['path']}) |"
            )

        lines.append("\n## Recent Interaction Folios\n")
        for f in reversed(folios[-15:]):
            qs = f.get("quality_score", 0.0)
            badge = " `[LoRA]`" if qs >= self.LORA_QUALITY_THRESHOLD else ""
            lines.append(
                f"- `{f['created_at'][:19].replace('T', ' ')}` "
                f"[{f['id']}](file://{f['path']}){badge}: "
                f"*\"{f.get('user_prompt', '')[:80]}\"*"
            )

        tmp_path = path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as out:
            out.write("\n".join(lines))
        os.replace(tmp_path, path)
        return path
