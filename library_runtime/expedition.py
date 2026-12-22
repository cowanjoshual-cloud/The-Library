"""Expeditions — the Librarian's own goal engine (Operator, 2026-12-18).

"The librarians job isnt just to manage the library or complete folios its to
use the libraries resources to the best of their abilit for their own goals and
for the users goals."

An expedition cycle is one bounded pass of that job:

1. SWEEP   — discover the Hermes fleet (fleet.discover): this machine + the
             tailscale network + configured bot peers.
2. HARVEST — interview the online agents for project ideas (bounded, 2 agents).
3. SEED    — when the registry is empty, build projects from real material:
             unchecked backlog items, library weaknesses, Operator's recent
             concerns — plus honest seed ideas so the list is never empty.
4. DECOMPOSE — break projects into concrete steps (model-driven, template
             fallback), assigned across the fleet: agents, catalog models and
             the Librarian's own lane.
5. ADVANCE — execute pending steps where the fleet can, recording real results.
6. FILE    — a digest artifact under library/idle_artifacts/, a log line, and
             (on real movement) a letter to Operator.

Everything is bounded (cycle cap, per-step caps) and persisted incrementally to
library/expedition/state.json, so a stalled lane degrades honestly instead of
holding the worker. The Desk worker runs cycles when it would otherwise be idle
(queue.py); the expedition panel is the visible surface and the manual trigger.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import fleet
from .json_store import atomic_write_json

log = logging.getLogger(__name__)

STATE_DIRNAME = os.path.join("library", "expedition")  # root is the repo dir; runtime data lives under library/
STATE_FILE = "state.json"
LOG_FILE = "log.jsonl"
CYCLE_CAP_S = float(os.getenv("LIBRARY_EXPEDITION_CYCLE_CAP_S", "300"))
HARVEST_AGENT_TIMEOUT_S = float(os.getenv("LIBRARY_EXPEDITION_AGENT_TIMEOUT_S", "75"))
STEP_TIMEOUT_S = float(os.getenv("LIBRARY_EXPEDITION_STEP_TIMEOUT_S", "90"))
MAX_STEPS_PER_CYCLE = int(os.getenv("LIBRARY_EXPEDITION_MAX_STEPS", "3"))


def _dir(root: str) -> Path:
    return Path(root) / STATE_DIRNAME


def load(root: str) -> Dict[str, Any]:
    try:
        data = json.loads((_dir(root) / STATE_FILE).read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("projects"), list):
            return data
    except (OSError, ValueError):
        pass
    return {"projects": [], "created": time.time()}


def save(root: str, state: Dict[str, Any]) -> None:
    state["updated"] = time.time()
    atomic_write_json(_dir(root) / STATE_FILE, state)


def log_line(root: str, entry: Dict[str, Any]) -> None:
    entry["at"] = time.time()
    try:
        with (_dir(root) / LOG_FILE).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        log.exception("expedition log write failed")


def _norm_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def _new_id(prefix: str) -> str:
    return f"{prefix}_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"


def _extract_json(text: str):
    """Pull the first JSON object/array out of model/agent prose. None if absent."""
    if not text:
        return None
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if fence:
        try:
            return json.loads(fence.group(1))
        except ValueError:
            pass
    for open_ch, close_ch in (("{", "}"), ("[", "]")):
        start = text.find(open_ch)
        end = text.rfind(close_ch)
        if 0 <= start < end:
            try:
                return json.loads(text[start:end + 1])
            except ValueError:
                continue
    return None


# ---------------------------------------------------------------- seed projects

def _backlog_items(root: str) -> List[str]:
    """Unchecked EVOLUTION.md backlog items — real, current, actionable material."""
    try:
        text = (Path(root) / "EVOLUTION.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    items = []
    for m in re.finditer(r"^- \[ \] \*\*([A-Z]\d+)[^*]*\*\*\s*[—-]?\s*([^\n]{10,200})", text, re.M):
        items.append(f"{m.group(1)}: {m.group(2).strip()}")
    return items[:8]


def seed_projects(lib, root: str, state: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Build the project list from real material when there is nothing better.

    Sources, in order: unchecked backlog items, library weaknesses (the same
    signals the idle agenda uses), Operator's recent operator messages, and — so
    the registry is never empty — honest seed ideas about the Library's own
    mission. Dropped silently when an equivalent title already exists.
    """
    added = []
    # Registry hygiene (2026-12-19): live state had grown to 90 active projects /
    # 265 pending steps because weakness lines carry volatile numbers and each
    # cycle seeded a "new" project. Completed projects are archived out of the
    # active list, and weak-spot seeds dedupe on substance (first 60 chars),
    # ignoring metric deltas.
    for p in state["projects"]:
        if p.get("status") == "active" and p.get("steps") and all(
                s.get("status") == "done" for s in p["steps"]):
            p["status"] = "completed"
    existing = {_norm_title(p["title"]) for p in state["projects"]
                if p.get("status") == "active"}
    weak_keys = {_norm_title(str(p.get("title", "")))[:60]
                 for p in state["projects"] if p.get("source") == "weakness"}

    def propose(title: str, why: str, source: str, steps: Optional[List[str]] = None):
        key = _norm_title(title)
        if not key or key in existing:
            return
        existing.add(key)
        project = {
            "id": _new_id("proj"), "title": title[:200], "why": why[:600],
            "source": source, "created": time.time(), "status": "active",
            "steps": steps or [],
        }
        state["projects"].append(project)
        added.append(project)

    for item in _backlog_items(root):
        propose(f"Backlog: {item.split(':', 1)[0]} — {item.split(':', 1)[1][:120]}",
                "Unchecked EVOLUTION.md backlog item — real library work.", "backlog")

    try:
        from .idle import collect_weaknesses
        weaknesses = collect_weaknesses(lib, root)
        for line in [l for l in weaknesses.splitlines() if l.strip()][:3]:
            title = f"Weak spot: {line.strip()[:150]}"
            key = _norm_title(title)[:60]
            if key in weak_keys:
                continue
            weak_keys.add(key)
            propose(title,
                    "Named by the library's own weakness scan.", "weakness")
    except Exception:
        log.exception("weakness seed failed")

    try:
        from .idle import _operator_messages
        msgs = _operator_messages(root)[-2:]
        for _, body in msgs:
            snippet = " ".join(body.split())[:140]
            if snippet:
                propose(f"Operator's concern: {snippet}",
                        "From a recent operator message — the user's goal, not the library's.",
                        "operator")
    except Exception:
        log.exception("operator seed failed")

    # Honest seed ideas — the Library's own mission, always available offline.
    propose("Operate the fleet: keep every Hermes agent discovered, talkable and tasked",
            "The Library's mandate: use the fleet's resources for the users' goals.", "seed")
    propose("Complete the knowledge base: index what the library knows, name what it doesn't",
            "A librarian is only as good as its shelves; gaps must be named and filled.", "seed")
    propose("Verify the Library end-to-end: health, chat round-trips, artifacts, deployments",
            "Every claim backed by a tool call — the standing operator rule.", "seed")
    return added


# ------------------------------------------------------------------- harvest

HARVEST_PROMPT = """You are one of Operator's Hermes agents, being interviewed by the Librarian of The Library.
The Library exists to use its resources — models, agents, memory, this host, the tailscale network —
for Operator's goals and its own. Operator's standing rules: concrete verified work, no busy work, everything
committed and pushed, no loose ends.

Propose projects the Library should run NOW, with the resources you and the fleet actually have.
For each: a short title, why it matters to Operator or the Library, and 2-4 concrete first steps.
Return ONLY JSON: {"ideas": [{"title": str, "why": str, "steps": [str, ...]}]}
At most 4 ideas. No preamble.
"""


def harvest_ideas(lib, root: str, state: Dict[str, Any], max_agents: int = 2) -> Dict[str, Any]:
    """Interview online agents for project ideas; register what comes back."""
    agents = [a for a in fleet.discover(root=root)
              if a.get("state") == "online" and (a.get("features") or {}).get("chat_completions")]
    result = {"interviewed": [], "new_projects": 0, "errors": []}
    # Registry hygiene: only active projects count as duplicates; completed
    # ones are archived out so a re-suggested idea is a fresh project, not a
    # blocked one. Live 2026-12-19: 105 projects had accumulated.
    for p in state["projects"]:
        if p.get("status") == "active" and p.get("steps") and all(
                s.get("status") == "done" for s in p["steps"]):
            p["status"] = "completed"
    existing = {_norm_title(p["title"]) for p in state["projects"]
                if p.get("status") == "active"}
    for agent in agents[:max_agents]:
        reply = fleet.ask_agent(agent, HARVEST_PROMPT, timeout=HARVEST_AGENT_TIMEOUT_S,
                                session_key="library-expedition-ideas")
        if reply.get("error"):
            result["errors"].append(f"{agent['name']}: {reply['error'][:120]}")
            continue
        result["interviewed"].append(agent["name"])
        ideas = _extract_json(reply.get("text", ""))
        if isinstance(ideas, dict):
            ideas = ideas.get("ideas")
        if not isinstance(ideas, list):
            result["errors"].append(f"{agent['name']}: no JSON ideas in reply")
            continue
        for idea in ideas[:4]:
            if not isinstance(idea, dict) or not idea.get("title"):
                continue
            key = _norm_title(str(idea["title"]))
            if key in existing:
                continue
            existing.add(key)
            state["projects"].append({
                "id": _new_id("proj"), "title": str(idea["title"])[:200],
                "why": str(idea.get("why", ""))[:600], "source": f"agent:{agent['name']}",
                "created": time.time(), "status": "active",
                "steps": [{"id": _new_id("step"), "title": str(s)[:200], "detail": "",
                           "assignee": _assignee(str(s)), "status": "pending",
                           "result": None, "error": None, "attempts": 0}
                          for s in (idea.get("steps") or [])[:4]],
            })
            result["new_projects"] += 1
    save(root, state)
    return result


# --------------------------------------------------------------- decomposition

DECOMPOSE_PROMPT = """Break this project into concrete, verifiable steps for an AI library crew
(agents on a tailscale fleet, cloud models, and the local Librarian).
Each step: one sentence, independently checkable, no busy work.
Project: {title}
Why: {why}
Return ONLY JSON: {{"steps": [{{"title": str, "detail": str}}]}} — between 3 and 10 steps.
"""


def _assignee(step_text: str) -> Dict[str, Any]:
    """Route a step: exploration/agent-flavored work goes to fleet agents,
    analysis to catalog models, everything else to the Librarian's own lane."""
    t = step_text.lower()
    if re.search(r"discover|survey|interview|contact|reach out|scan|probe|ask the|agent", t):
        return {"kind": "agent", "target": None}
    if re.search(r"measure|analyze|evaluat|benchmark|audit|summar", t):
        return {"kind": "model", "target": None}
    return {"kind": "librarian", "target": None}


def decompose(lib, root: str, state: Dict[str, Any], project: Dict[str, Any]) -> Dict[str, Any]:
    """Give a project its steps: model-driven, template fallback. Never empty.
    `state` is the caller's live registry — it is saved after the steps land."""
    if project.get("steps"):
        return {"project": project["id"], "steps": len(project["steps"]), "source": "existing"}
    prompt = DECOMPOSE_PROMPT.format(title=project["title"], why=project.get("why", ""))
    steps, source = None, "template"
    try:
        model = _model_for(lib, "reasoning")
        out = _bounded_completion(lib, prompt, model, 900,
                                  float(os.getenv("LIBRARY_EXPEDITION_DECOMPOSE_TIMEOUT_S", "60")))
        parsed = _extract_json(str(out.get("response", ""))) if not out.get("error") else None
        if isinstance(parsed, dict) and isinstance(parsed.get("steps"), list):
            built = [{"id": _new_id("step"), "title": str(s.get("title", ""))[:200],
                      "detail": str(s.get("detail", ""))[:600],
                      "assignee": _assignee(str(s.get("title", ""))), "status": "pending",
                      "result": None, "error": None, "attempts": 0}
                     for s in parsed["steps"][:10] if isinstance(s, dict) and s.get("title")]
            if built:
                steps, source = built, "model"
    except Exception as exc:
        log.info("decompose model pass failed for %s: %s", project["id"], exc)
    if not steps:
        # Template fallback — real, generic, verifiable; better than nothing.
        titles = ["Survey the current state and write down what exists",
                  "Design the approach; record the decision",
                  "Build the smallest working version",
                  "Verify with a live check, not assumptions",
                  "Document and commit; close the loop"]
        steps = [{"id": _new_id("step"), "title": t, "detail": "",
                  "assignee": _assignee(t), "status": "pending",
                  "result": None, "error": None, "attempts": 0} for t in titles]
    project["steps"] = steps
    save(root, state)
    return {"project": project["id"], "steps": len(steps), "source": source}


def _bounded_completion(lib, prompt: str, model: Optional[str], num_predict: int,
                        cap_s: float) -> Dict[str, Any]:
    """gateway ai_completion with a hard wall-clock cap (daemon thread + join).

    Studio's /v1 lane stalls under agent load (X5 pattern: slots monopolised,
    requests held 300s+). An unbounded completion here froze the whole cycle;
    a timeout returns an error dict so the caller falls back (template steps,
    pending step) instead of hanging the worker or the cycle thread.
    """
    holder: Dict[str, Any] = {}

    def _run():
        try:
            holder["out"] = lib.gateway.execute("library_core", "ai_completion", {
                "prompt": prompt, "model": model, "num_predict": num_predict, "json": False})
        except Exception as exc:  # noqa: BLE001
            holder["out"] = {"error": f"{type(exc).__name__}: {exc}"}

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    t.join(cap_s)
    if "out" not in holder:
        return {"error": f"completion timed out after {int(cap_s)}s (stalled lane)"}
    return holder["out"]


def _model_for(lib, role: str) -> Optional[str]:
    """A catalog-tested model for a step, else the standing role default."""
    try:
        from .models import _eligible_rows
        rows = _eligible_rows(lib)
        if rows:
            return rows[0].get("model") or rows[0].get("id")
    except Exception:
        pass
    try:
        from .models import assigned
        return assigned(role)
    except Exception:
        return None


# ------------------------------------------------------------------- advance

def _run_step(lib, root: str, step: Dict[str, Any], agents: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Execute one step where the fleet can. Returns the updated step."""
    assignee = step.get("assignee") or {}
    kind = assignee.get("kind", "librarian")
    prompt = (f"You are executing one step of a Library project. Be concrete and honest; "
              f"if you cannot do it, say exactly what is missing.\n"
              f"Step: {step.get('title', '')}\nDetail: {step.get('detail', '')}\n"
              f"Reply with the result in under 200 words.")
    if kind == "agent":
        talkable = [a for a in agents if a.get("state") == "online"
                    and (a.get("features") or {}).get("chat_completions")]
        if not talkable:
            step["status"], step["error"] = "pending", "no online agent for this step"
            return step
        target = assignee.get("target") or talkable[0]["name"]
        agent = next((a for a in talkable if a["name"] == target), talkable[0])
        reply = fleet.ask_agent(agent, prompt, timeout=STEP_TIMEOUT_S,
                                session_key="library-expedition-steps")
        if reply.get("error"):
            step["status"], step["error"] = "pending", reply["error"][:200]
            step["attempts"] = step.get("attempts", 0) + 1
            return step
        step.update(status="done", result=reply["text"][:2000], error=None,
                    at=time.time(), done_by=agent["name"])
        return step
    # model / librarian lanes go through the Library's own gateway — bounded:
    # a stalled Studio lane (X5) must not hold the step or the cycle.
    model = assignee.get("target") or _model_for(lib, "reasoning" if kind == "model" else "librarian")
    out = _bounded_completion(lib, prompt, model, 700, STEP_TIMEOUT_S)
    if out.get("error"):
        step["status"], step["error"] = "pending", str(out["error"])[:200]
        step["attempts"] = step.get("attempts", 0) + 1
        return step
    step.update(status="done", result=str(out.get("response", ""))[:2000], error=None,
                at=time.time(), done_by=model or "librarian")
    return step


def advance(lib, root: str, state: Dict[str, Any], max_steps: int = MAX_STEPS_PER_CYCLE,
            budget_s: float = 240.0) -> Dict[str, Any]:
    """Execute pending steps (oldest project first), bounded by count and time."""
    agents = fleet.discover(root=root)
    result = {"done": [], "failed": [], "skipped": 0}
    deadline = time.time() + budget_s
    ran = 0
    for project in state["projects"]:
        if project.get("status") != "active" or not project.get("steps"):
            continue
        for step in project["steps"]:
            if step.get("status") != "pending" or ran >= max_steps or time.time() > deadline:
                continue
            if step.get("attempts", 0) >= 4:
                result["skipped"] += 1
                continue
            ran += 1
            _run_step(lib, root, step, agents)
            if step["status"] == "done":
                result["done"].append({"project": project["title"], "step": step["title"]})
            else:
                result["failed"].append({"project": project["title"], "step": step["title"],
                                         "error": step.get("error")})
            save(root, state)
            if time.time() > deadline:
                break
    return result


# --------------------------------------------------------------------- cycle

def digest(root: str, state: Dict[str, Any], agents: List[Dict[str, Any]]) -> str:
    projects = state.get("projects", [])
    steps = [s for p in projects for s in p.get("steps", [])]
    done = sum(1 for s in steps if s.get("status") == "done")
    pending = sum(1 for s in steps if s.get("status") == "pending")
    online = [a for a in agents if a.get("state") == "online"]
    lines = [
        f"# Expedition digest — {time.strftime('%Y-%m-%d %H:%M')}",
        "",
        f"Fleet: {len(agents)} endpoints probed, {len(online)} online.",
        fleet.summarize(agents),
        "",
        f"Projects: {len(projects)} ({sum(1 for p in projects if p.get('status') == 'active')} active). "
        f"Steps: {len(steps)} total, {done} done, {pending} pending.",
        "",
        "## Projects",
    ]
    for p in projects[:20]:
        st = p.get("steps", [])
        d = sum(1 for s in st if s.get("status") == "done")
        lines.append(f"- [{p.get('status', '?')}] {p['title']} (source: {p.get('source', '?')}; "
                     f"steps {d}/{len(st)})")
    recent = [s for s in steps if s.get("status") == "done"][-5:]
    if recent:
        lines += ["", "## Recently completed"]
        for s in recent:
            lines.append(f"- {s.get('title', '?')} — by {s.get('done_by', '?')}")
    return "\n".join(lines)


def cycle(lib, root: str, force_sweep: bool = False) -> Dict[str, Any]:
    """One bounded expedition cycle. Runs in the caller's thread; the Desk caps it."""
    started = time.time()
    state = load(root)
    summary: Dict[str, Any] = {"sweep": 0, "harvest": None, "seeded": 0,
                              "decomposed": 0, "advance": None}
    agents = fleet.discover(force=force_sweep, root=root)
    summary["sweep"] = len(agents)

    online = [a for a in agents if a.get("state") == "online"
              and (a.get("features") or {}).get("chat_completions")]
    if online and time.time() - started < CYCLE_CAP_S * 0.5:
        summary["harvest"] = harvest_ideas(lib, root, state, max_agents=2)

    if not state["projects"]:
        added = seed_projects(lib, root, state)
        summary["seeded"] = len(added)
        save(root, state)

    # Decompose at most one step-less project per cycle (model call, bounded).
    for project in state["projects"]:
        if project.get("status") == "active" and not project.get("steps"):
            try:
                decompose(lib, root, state, project)
                summary["decomposed"] += 1
            except Exception:
                log.exception("decompose failed")
            break

    if time.time() - started < CYCLE_CAP_S * 0.75:
        summary["advance"] = advance(lib, root, state)

    # File the digest artifact + log line (same convention as idle.py: root/library/idle_artifacts).
    art_dir = Path(root) / "library" / "idle_artifacts"
    art_dir.mkdir(parents=True, exist_ok=True)
    name = f"expedition-{time.strftime('%Y%m%d_%H%M%S')}.md"
    try:
        (art_dir / name).write_text(digest(root, state, agents), encoding="utf-8")
        summary["artifact"] = os.path.relpath(str(art_dir / name), root)
    except OSError:
        log.exception("digest artifact write failed")
    moved = {
        "projects": len(state.get("projects", [])),
        "steps_done": sum(1 for p in state["projects"] for s in p.get("steps", [])
                          if s.get("status") == "done"),
        "steps_pending": sum(1 for p in state["projects"] for s in p.get("steps", [])
                             if s.get("status") == "pending"),
        "new_projects": summary["seeded"] + (summary["harvest"] or {}).get("new_projects", 0),
        "steps_completed": len((summary["advance"] or {}).get("done", [])),
        "seconds": round(time.time() - started, 1),
    }
    log_line(root, {"cycle": moved, "artifact": summary.get("artifact")})
    summary["moved"] = moved
    return summary


def significant(summary: Optional[Dict[str, Any]]) -> bool:
    """Did this cycle actually move something? (letters, folios, Operator's inbox)"""
    if not summary:
        return False
    moved = summary.get("moved") or {}
    return bool(moved.get("new_projects") or moved.get("steps_completed"))


def letter_body(root: str, state: Dict[str, Any], summary: Dict[str, Any]) -> str:
    agents = fleet.discover()
    return digest(root, state, agents)
