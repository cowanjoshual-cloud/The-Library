from __future__ import annotations

import os

import json

import re
import datetime


import functools

from typing import Any, Dict, List, Optional

from library_parts.redaction import redact


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _serialized_memory_method(func):
    """Serialize graph reads and writes; RLock permits nested persistence calls."""
    @functools.wraps(func)
    def wrapped(self, *args, **kwargs):
        with self.lock:
            return func(self, *args, **kwargs)
    return wrapped


def _now_iso() -> str:
    return datetime.datetime.now().isoformat()


def _parse_dt(value) -> datetime.datetime:
    """Safely coerce a value to datetime (string, datetime, or now)."""
    if isinstance(value, datetime.datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.datetime.fromisoformat(value)
        except ValueError:
            pass
    return datetime.datetime.now()


def _hours_ago(dt: datetime.datetime) -> float:
    """Returns fractional hours between now and dt (always >= 0)."""
    return max((datetime.datetime.now() - dt).total_seconds() / 3600.0, 0.0)


# ---------------------------------------------------------------------------
# LibraryStep — atomic execution record
# ---------------------------------------------------------------------------

class LibraryStep:
    """
    Represents one atomic execution step recorded inside a Library folio.
    Records not just what happened but HOW the panel functioned —
    making every decision permanently auditable and human-readable.
    """

    def __init__(
        self,
        step_index: int,
        panel_id: str,
        action: str,
        input_data: Any,
        functioning_explanation: str,
        output_data: Any,
        timestamp: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ):
        self.step_index = step_index
        self.timestamp = timestamp or _now_iso()
        self.panel_id = panel_id
        self.action = action
        self.input_data = input_data
        self.functioning_explanation = functioning_explanation
        self.output_data = output_data
        self.metadata: Dict[str, Any] = metadata or {}

    def to_dict(self) -> Dict[str, Any]:
        # Redact credential-shaped strings before anything reaches disk:
        # tool inputs/outputs are recorded verbatim otherwise, and a tool
        # that read a key file would copy the secret into permanent folios.
        return redact({
            "step_index": self.step_index,
            "timestamp": self.timestamp,
            "panel_id": self.panel_id,
            "action": self.action,
            "input_data": self.input_data,
            "functioning_explanation": self.functioning_explanation,
            "output_data": self.output_data,
            "metadata": self.metadata,
        })

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "LibraryStep":
        return cls(
            step_index=d.get("step_index", 0),
            panel_id=d.get("panel_id", "unknown"),
            action=d.get("action", ""),
            input_data=d.get("input_data"),
            functioning_explanation=d.get("functioning_explanation", ""),
            output_data=d.get("output_data"),
            timestamp=d.get("timestamp"),
            metadata=d.get("metadata", {}),
        )


# ---------------------------------------------------------------------------
# LibraryEntry — a single open memory folio
# ---------------------------------------------------------------------------

class LibraryEntry:
    """
    A single, human-readable, trackable Memory Entry in The Library.

    Records every single step between user input and final synthesis,
    including HOW each panel functioned. Doubles as both the agent's
    working memory and an open, transparent Markdown document that any
    human (or future agent) can read.

    Stored as: library/entries/<entry_id>.md
    """

    def __init__(
        self,
        entry_id: str,
        user_prompt: str,
        session_id: str = "default",
        session_name: str = "MainSession",
        title: Optional[str] = None,
        entry_point: Optional[str] = None,
    ):
        self.id = entry_id
        self.session_id = session_id
        self.session_name = session_name
        # REDESIGN L2: where the reply returns to — "user" (chat, default) or
        # an entry point like "letters" when the request came from a letter.
        self.entry_point = entry_point
        self.created_at = _now_iso()
        self.completed_at: Optional[str] = None
        self.status = "in_progress"  # in_progress | completed | failed
        self.user_prompt = user_prompt
        self.title = title or self._generate_title(user_prompt)
        self.recalled_context: List[Dict[str, Any]] = []
        self.working_context: Dict[str, Any] = {}
        self.steps: List[LibraryStep] = []
        self.synthesis: Optional[str] = None
        self.links: List[str] = []
        self.tags: List[str] = []
        # Quality signal for LoRA extraction (0.0-1.0)
        self.quality_score: float = 0.0

    # -- Construction helpers -------------------------------------------------

    def _generate_title(self, prompt: str) -> str:
        clean = re.sub(r"[^a-zA-Z0-9\s]", "", prompt).strip()
        words = clean.split()
        if not words:
            return "Library Entry"
        return " ".join(words[:6]).title()

    # -- Mutation API ---------------------------------------------------------

    def add_recalled_context(self, context_items: List[Dict[str, Any]]):
        """Records memory nodes retrieved to inform this task."""
        self.recalled_context.extend(context_items)

    def add_step(
        self,
        panel_id: str,
        action: str,
        input_data: Any,
        functioning_explanation: str,
        output_data: Any,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> LibraryStep:
        """Records an intermediate execution step."""
        step = LibraryStep(
            step_index=len(self.steps) + 1,
            panel_id=panel_id,
            action=action,
            input_data=input_data,
            functioning_explanation=functioning_explanation,
            output_data=output_data,
            metadata=metadata,
        )
        self.steps.append(step)
        # RD-L3 write-first protocol: the folio write IS the memory update.
        # The route index (library/routes/) is refreshed on every step; a
        # broken route write never kills the folio write.
        try:
            from library_parts import route_store
            route_store.record_step(step, route_id=self.id)
        except Exception:
            pass
        return step

    def complete(
        self,
        synthesis: str,
        links: Optional[List[str]] = None,
        tags: Optional[List[str]] = None,
    ):
        """Marks the entry complete and scores it for LoRA suitability."""
        self.status = "completed"
        self.completed_at = _now_iso()
        self.synthesis = synthesis
        if links:
            self.links = list(dict.fromkeys(self.links + [l for l in links if l not in self.links]))
        if tags:
            self.tags = list(dict.fromkeys(self.tags + [t for t in tags if t not in self.tags]))
        self.quality_score = self._compute_quality_score()

    def _compute_quality_score(self) -> float:
        """
        Heuristic quality score (0.0-1.0) indicating how valuable this folio
        is as a LoRA training example. Factors:
          - Has a substantive prompt (> 15 chars)             +0.2
          - Has a substantive synthesis (> 30 chars)          +0.3
          - Has 2+ execution steps logged                     +0.2
          - References recalled memory context                +0.1
          - Has explicit tags                                  +0.1
          - Synthesis references factual data ($, date, URL)  +0.1
        """
        score = 0.0
        if len(self.user_prompt) > 15:
            score += 0.2
        synth = self.synthesis or ""
        if len(synth) > 30:
            score += 0.3
        if len(self.steps) >= 2:
            score += 0.2
        if self.recalled_context:
            score += 0.1
        if self.tags:
            score += 0.1
        if re.search(r"(\$[\d,]+|\d{4}-\d{2}-\d{2}|https?://)", synth):
            score += 0.1
        return round(min(score, 1.0), 2)

    # -- Serialisation --------------------------------------------------------

    def to_dict(self) -> Dict[str, Any]:
        return redact({
            "id": self.id,
            "title": self.title,
            "session_id": self.session_id,
            "session_name": self.session_name,
            "created_at": self.created_at,
            "completed_at": self.completed_at,
            "status": self.status,
            "user_prompt": self.user_prompt,
            "recalled_context": self.recalled_context,
            "working_context": self.working_context,
            "steps": [s.to_dict() for s in self.steps],
            "synthesis": self.synthesis,
            "links": self.links,
            "tags": self.tags,
            "quality_score": self.quality_score,
        })

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "LibraryEntry":
        e = cls(
            entry_id=d["id"],
            user_prompt=d.get("user_prompt", ""),
            session_id=d.get("session_id", "default"),
            session_name=d.get("session_name", "MainSession"),
            title=d.get("title"),
        )
        e.created_at = d.get("created_at", e.created_at)
        e.completed_at = d.get("completed_at")
        e.status = d.get("status", "in_progress")
        e.recalled_context = d.get("recalled_context", [])
        e.working_context = d.get("working_context", {})
        e.steps = [LibraryStep.from_dict(s) for s in d.get("steps", [])]
        e.synthesis = d.get("synthesis")
        e.links = d.get("links", [])
        e.tags = d.get("tags", [])
        e.quality_score = d.get("quality_score", 0.0)
        return e

    # -- Markdown rendering ---------------------------------------------------

    def to_markdown(self) -> str:
        """Renders the entire folio as clean GitHub-flavored Markdown."""
        created_dt = _parse_dt(self.created_at)
        from library_runtime.clock import long_date
        fmt_date = f"{long_date(created_dt)} {created_dt.strftime('%H:%M:%S')}"

        lines: List[str] = []

        lines.append(f"# Library Folio: {self.title}\n")
        lines.append("| Metadata | Record |")
        lines.append("| :--- | :--- |")
        lines.append(f"| **Entry ID** | `{self.id}` |")
        lines.append(f"| **Created At** | {fmt_date} |")
        if self.status == "completed":
            status_icon = "COMPLETED"
        elif self.status == "failed":
            status_icon = "FAILED"
        else:
            status_icon = "IN PROGRESS"
        lines.append(f"| **Status** | `{status_icon}` |")
        lines.append(f"| **Session** | {self.session_name} (`{self.session_id}`) |")
        lines.append(f"| **Quality Score** | `{self.quality_score:.2f}` / 1.00 |")
        tags_str = ", ".join(f"`{t}`" for t in self.tags) if self.tags else "*None*"
        lines.append(f"| **Tags** | {tags_str} |")
        if self.links:
            links_str = ", ".join(
                f"[{link}]({link}.md)"
                for link in self.links
            )
        else:
            links_str = "*None*"
        lines.append(f"| **Linked Folios** | {links_str} |")
        lines.append("\n---\n")

        # Section 1: User Request
        lines.append("## 1. Initial Inquiry and Entry Objective\n")
        lines.append(f"> **User Input:**\n> {self.user_prompt}\n")
        lines.append(
            "*The Library opened this entry to complete the above request. "
            "Every subsequent panel interaction and routing decision is recorded below.*"
        )
        lines.append("\n---\n")

        # Section 2: Recalled Memory
        lines.append("## 2. Recalled Memory and Context Trails\n")
        if self.recalled_context:
            lines.append(f"Recalled **{len(self.recalled_context)}** prior memory nodes/folios to inform this task:\n")
            for item in self.recalled_context:
                item_id = item.get("id", "Unknown")
                content = str(item.get("content", "")).strip()[:200]
                ctx = item.get("context", "General")
                score = item.get("recall_score", "")
                score_str = f" (score: {score:.2f})" if isinstance(score, float) else ""
                lines.append(f"- **Node {item_id}** `[{ctx}]`{score_str}: {content}")
        else:
            lines.append(
                "*No previous memory context was required or found for this interaction. "
                "A clean context trail was initiated.*"
            )
        lines.append("\n---\n")

        # Section 3: Execution Narrative
        lines.append("## 3. Execution Narrative: Step-by-Step Functioning\n")
        lines.append(
            "*This section details how the Library and its decoupled panels functioned "
            "sequentially without exposing full tools or context dumps to any single LLM.*\n"
        )
        for step in self.steps:
            lines.append(f"### Step {step.step_index}: `{step.panel_id}` Action: `{step.action}`\n")
            lines.append(f"- **Timestamp:** `{step.timestamp}`")
            lines.append(f"- **How It Functioned:**\n  > {step.functioning_explanation}\n")

            lines.append("- **Input Provided to Panel:**")
            if isinstance(step.input_data, (dict, list)):
                lines.append("```json")
                lines.append(json.dumps(redact(step.input_data), indent=2, default=str))
                lines.append("```")
            else:
                lines.append(f"  `{str(redact(step.input_data))[:300]}`")

            lines.append("- **Output Returned by Panel:**")
            if isinstance(step.output_data, (dict, list)):
                lines.append("```json")
                lines.append(json.dumps(redact(step.output_data), indent=2, default=str))
                lines.append("```")
            else:
                lines.append(f"  `{str(redact(step.output_data))[:300]}`")
            lines.append("")

        lines.append("---\n")

        # Section 4: Final Synthesis
        lines.append("## 4. Final Synthesis and Resolution\n")
        if self.synthesis:
            lines.append(f"{self.synthesis}\n")
        else:
            lines.append("*Entry still in progress. Final synthesis pending panel completion.*")
        lines.append("\n---\n")

        # Section 5: Memory Network Links
        lines.append("## 5. Network and Graph Linkages\n")
        lines.append(f"- **Entry File:** `library/entries/{self.id}.md`")
        lines.append(f"- **Session Archive:** `library/sessions/{self.session_name}/`")
        if self.links:
            lines.append("- **Direct Graph Edges:**")
            for link in self.links:
                lines.append(
                    f"  - Linked to folio: "
                    f"[{link}]({link}.md)"
                )
        else:
            lines.append("- *Entry stands as a primary root node in the current session graph.*")

        return "\n".join(lines)

    def save(self, base_dir: Optional[str] = None) -> str:
        """Atomically persist a readable folio and resumable JSON snapshot."""
        if base_dir is None:
            home = os.environ.get("LIBRARY_HOME") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            base_dir = os.path.join(home, "library", "entries")
        os.makedirs(base_dir, exist_ok=True)
        md_path = os.path.join(base_dir, f"{self.id}.md")
        json_path = os.path.join(base_dir, f"{self.id}.json")
        for target, writer in (
            (json_path, lambda fh: json.dump(self.to_dict(), fh, ensure_ascii=False, indent=2, default=str)),
            (md_path, lambda fh: fh.write(self.to_markdown())),
        ):
            tmp_path = target + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as fh:
                writer(fh)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, target)
        return md_path

# ---------------------------------------------------------------------------
# TF-IDF Vocabulary — lightweight semantic scorer (no GPU)
# ---------------------------------------------------------------------------
