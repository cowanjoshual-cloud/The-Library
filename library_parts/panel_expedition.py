"""Expedition panel — the visible surface of the Librarian's own goal engine.

Operator (2026-12-18): the Library must look through the computer and the tailscale
network on its own, discover the Hermes agents, talk to them, build a massive
project list broken into steps, and assign the work to models and agents.
The Desk worker runs bounded expedition cycles when otherwise idle
(queue.py); this panel is what Operator can see and trigger by hand:

- status    registry stats + fleet summary + recent cycle log (fast)
- fleet     force a fresh sweep of this machine + the tailscale network
- seed      build projects from real material now (backlog, weaknesses, Operator)
- ideas     interview the online agents for project ideas now (bounded)
- decompose give the first step-less project its steps (model, template fallback)
- advance   execute up to `max_steps` pending steps now (bounded)
"""
from typing import Any, Dict, Optional

from library_parts.panel_base import BasePanel


class ExpeditionPanel(BasePanel):
    def __init__(self, memory=None, gateway=None):
        super().__init__(
            panel_id="expedition",
            name="Expedition Panel",
            description="The Librarian's own goal engine: discovers the Hermes agents on this machine and the tailscale network, interviews them for project ideas, keeps a project registry broken into steps, and assigns steps to agents, models and the Librarian's own lane. The Desk worker runs bounded cycles when idle; use this panel to see the fleet, the registry, or to push a cycle by hand.",
            capabilities=["expedition_status", "expedition_fleet", "expedition_seed",
                          "expedition_ideas", "expedition_decompose", "expedition_advance"],
        )
        self.memory = memory
        self.gateway = gateway

    def _root(self) -> str:
        from library_runtime.idle import root_for
        lib = getattr(self, "lib", None)
        if lib is not None and getattr(lib, "memory", None) is not None:
            return root_for(lib)
        import os
        return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "library")

    def _ok(self, action: str, data: Dict[str, Any]) -> Dict[str, Any]:
        return {"status": "success", "action": action, "data": data}

    def execute(self, input_data: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        action = str(input_data.get("action", "status")).strip().lower()
        root = self._root()
        from library_runtime import expedition, fleet

        if action == "status":
            state = expedition.load(root)
            agents = fleet.discover(root=root)
            projects = state.get("projects", [])
            steps = [s for p in projects for s in p.get("steps", [])]
            return self._ok("status", {
                "projects": len(projects),
                "active": sum(1 for p in projects if p.get("status") == "active"),
                "steps_total": len(steps),
                "steps_done": sum(1 for s in steps if s.get("status") == "done"),
                "steps_pending": sum(1 for s in steps if s.get("status") == "pending"),
                "agents_online": sum(1 for a in agents if a.get("state") == "online"),
                "agents_probed": len(agents),
                "fleet": fleet.summarize(agents),
                "recent": self._recent_log(root, 5),
            })

        if action == "fleet":
            agents = fleet.discover(force=True, root=root)
            return self._ok("fleet", {"agents": agents, "summary": fleet.summarize(agents)})

        if action == "seed":
            state = expedition.load(root)
            added = expedition.seed_projects(getattr(self, "lib", None), root, state)
            from library_runtime.json_store import atomic_write_json
            from pathlib import Path
            atomic_write_json(Path(root) / expedition.STATE_DIRNAME / expedition.STATE_FILE, state)
            return self._ok("seed", {"added": len(added),
                                     "titles": [p["title"] for p in added],
                                     "projects_total": len(state["projects"])})

        if action == "ideas":
            state = expedition.load(root)
            result = expedition.harvest_ideas(getattr(self, "lib", None), root, state)
            return self._ok("ideas", result)

        if action == "decompose":
            state = expedition.load(root)
            target = next((p for p in state["projects"]
                           if p.get("status") == "active" and not p.get("steps")), None)
            if target is None:
                return self._ok("decompose", {"note": "every active project already has steps"})
            result = expedition.decompose(getattr(self, "lib", None), root, state, target)
            return self._ok("decompose", result)

        if action == "advance":
            state = expedition.load(root)
            max_steps = int(input_data.get("max_steps", 2) or 2)
            result = expedition.advance(getattr(self, "lib", None), root, state,
                                        max_steps=max_steps, budget_s=180.0)
            return self._ok("advance", result)

        return {"status": "error", "error": f"unknown action '{action}'",
                "actions": ["status", "fleet", "seed", "ideas", "decompose", "advance"]}

    def _recent_log(self, root: str, limit: int) -> list:
        from pathlib import Path
        import json
        from library_runtime import expedition
        try:
            lines = (Path(root) / expedition.STATE_DIRNAME / expedition.LOG_FILE).read_text(
                encoding="utf-8").splitlines()[-limit:]
            return [json.loads(l) for l in lines if l.strip()]
        except (OSError, ValueError):
            return []
