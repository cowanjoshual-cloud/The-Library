"""Operator-directed (2026-12-20) — Projects Panel.

The visible answer to "can you tell me if the library has a projects list
its working on?": long-form work the Library is carrying, each project
broken into steps, with done/in-progress status per project — so Operator can
see at a glance what work has been done and what is in progress.

Reads the expedition registry (library/expedition/state.json, the same
state the Desk worker and the Expedition panel write) and exposes it as a
read-only panel surface: POST /api/panel/projects/run with {"action": "status"}.
The panel room opens from the scene like any registered panel (F1).

Actions:
- status   per-project summary (title, status, source, created, steps
           done/total, pending steps, next step, last step) plus overall
           stats and the latest cycle log lines.
"""
import os
from datetime import datetime
from typing import Any, Dict, Optional

from library_parts.panel_base import BasePanel
from library_runtime import expedition


def _fmt(ts: Any) -> str:
    if isinstance(ts, str):
        return ts
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError, OSError):
        return ""


class ProjectsPanel(BasePanel):
    def __init__(self, memory=None, gateway=None):
        super().__init__(
            panel_id="projects",
            name="Projects Panel",
            description="The Library's project list: long-form work the Librarian is carrying, each project broken into steps with done/in-progress status — the at-a-glance view of what has been done and what is in progress.",
            capabilities=["projects_status"],
        )
        self.memory = memory
        self.gateway = gateway

    def _root(self) -> str:
        lib = getattr(self, "lib", None)
        if lib is not None and getattr(lib, "memory", None) is not None:
            sd = getattr(lib.memory, "storage_dir", None)
            if sd:
                return os.path.dirname(os.path.abspath(str(sd)))
        return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def _recent_log(self, root: str, limit: int = 5) -> list:
        from pathlib import Path
        import json
        try:
            lines = (Path(root) / expedition.STATE_DIRNAME / expedition.LOG_FILE).read_text(
                encoding="utf-8"
            ).splitlines()[-limit:]
            return [json.loads(l) for l in lines if l.strip()]
        except (OSError, ValueError):
            return []

    def execute(self, input_data: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        action = str(input_data.get("action", "status")).strip().lower()
        root = self._root()
        state = expedition.load(root)
        projects = state.get("projects", []) or []

        if action == "status":
            per_project = []
            steps_done = steps_total = 0
            for p in projects:
                steps = p.get("steps", []) or []
                done = [s for s in steps if s.get("status") == "done"]
                pending = [s for s in steps if s.get("status") == "pending"]
                steps_done += len(done)
                steps_total += len(steps)
                per_project.append(
                    {
                        "id": p.get("id"),
                        "title": p.get("title"),
                        "status": p.get("status"),
                        "source": p.get("source"),
                        "created": _fmt(p.get("created")),
                        "steps_done": len(done),
                        "steps_total": len(steps),
                        "pending_steps": [s.get("title") for s in pending],
                        "next_step": pending[0].get("title") if pending else None,
                        "last_step": steps[-1].get("title") if steps else None,
                        "last_step_status": steps[-1].get("status") if steps else None,
                    }
                )
            def _created_key(p: Dict[str, Any]) -> float:
                try:
                    return float(p.get("created") or 0)
                except (TypeError, ValueError):
                    return 0.0

            per_project.sort(key=lambda p: (p["status"] != "active", -_created_key(p)))
            return self._ok(
                "status",
                {
                    "projects": len(projects),
                    "active": sum(1 for p in projects if p.get("status") == "active"),
                    "completed": sum(1 for p in projects if p.get("status") == "completed"),
                    "steps_done": steps_done,
                    "steps_pending": steps_total - steps_done,
                    "steps_total": steps_total,
                    "projects": per_project,
                    "recent": self._recent_log(root),
                },
            )

        return self._err(action, "Unknown action. Actions: status.")

    def _ok(self, action: str, data: Dict[str, Any]) -> Dict[str, Any]:
        return {"status": "success", "action": action, "result": data}

    def _err(self, action: str, message: str) -> Dict[str, Any]:
        return {"status": "error", "action": action, "error": message}
