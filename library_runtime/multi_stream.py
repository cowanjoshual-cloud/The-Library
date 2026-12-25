"""Unified multi-stream atomic session engine for the Python runtime.

Mirrors src/multiStreamEngine.ts so both Node (server.ts) and Python (gui.py)
expose identical /api/memory/multistream endpoints, SSE events, soft wave
checkpoints, stop/continue controls, and .runtime/multi_stream_sessions.json
persistence.

Routing matches user policy:
- persona == "librarian": tries the local model lane first (falls back to Gemini REST if GEMINI_API_KEY is set).
- persona == "concierge": uses Gemini directly (never local model).
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .concierge import local_reply, respond
from .concierge_tools import _is_smalltalk

MAX_SAVED_SESSIONS = 50
_DEFAULT_CHECKPOINT_WAVES = 3
# Operator, 2026-12-24 (post-mortem of the 'Greetings :))' session): 'hi'
# spawned ten drifting streams over 13 minutes because maxWaves=0 meant
# unlimited and the refiner only deduped exact objective strings. Guardrails:
_DEFAULT_MAX_WAVES = 3
_MAX_SESSION_STREAMS = 10


def _local_model_reachable(timeout_s: float = 4.0) -> bool:
    """Cheap probe of the configured OpenAI-compatible endpoint."""
    try:
        from .model_defaults import compatible_base_url
        base = compatible_base_url()
        if not base:
            return False
        req = urllib.request.Request(base.rstrip("/") + "/v1/models",
                                     headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return resp.status == 200
    except Exception:
        return False


_ARTIFACT_PATH_RE = re.compile(
    r"(?:[\w.-]+/)+[\w.-]+\.[A-Za-z0-9]{1,8}|[\w.-]+\.(?:jsonl|sqlite3)(?!\w)")


def _artifact_check(summary: str, root: Path) -> List[str]:
    """Claimed-but-missing file paths in a stream summary (artifact-first rule).

    The 19:13 stream reported 'Schema designed and seeded' at
    library/memory_schema.json and three more files that were never written.
    Any path a summary names as existing must actually exist."""
    missing: List[str] = []
    seen = set()
    for m in _ARTIFACT_PATH_RE.finditer(summary or ""):
        p = m.group(0).strip(".,;:()")
        if p in seen or len(missing) >= 6:
            continue
        seen.add(p)
        candidates = [Path(p)]
        if not p.startswith("/"):
            candidates += [root / p, Path.home() / p]
        if not any(c.exists() for c in candidates):
            missing.append(p)
    return missing


def _objective_stems(obj: str) -> set:
    return {w[:5] for w in re.findall(r"[a-z0-9_]+", str(obj).lower()) if len(w) > 3}


def _similar_objective(obj: str, seen: set) -> bool:
    """Fuzzy duplicate check: exact match, or >=30% stem overlap with any
    previously seen objective. Exact-only dedup let catalog_bootstrap /
    catalog_enrichment / capability_tagging — three wordings of one task —
    run back to back in the 'Greetings' session."""
    t = _objective_stems(obj)
    if not t:
        return True
    for prev in seen:
        prev_stems = _objective_stems(prev) if isinstance(prev, str) else prev
        union = len(t | prev_stems)
        if union and len(t & prev_stems) / union >= 0.3:
            return True
    return False


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _extract_json(text: str) -> Optional[Dict[str, Any]]:
    if not text:
        return None
    m = re.search(r"\{[\s\S]*\}", text)
    if not m:
        return None
    try:
        parsed = json.loads(m.group(0))
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def _call_gemini_rest(system_instruction: str, prompt: str, preferred_model: str = "fast") -> Optional[Tuple[str, str, str]]:
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key:
        return None
    model = "gemini-4-hydrogen" if preferred_model == "primary" else "gemini-3.5-flash-lite"
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = {
        "systemInstruction": {"parts": [{"text": system_instruction}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        cands = data.get("candidates") or []
        if not cands:
            return None
        parts = ((cands[0].get("content") or {}).get("parts")) or []
        text = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()
        if text:
            return text, model, "google"
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, OSError):
        return None
    return None


class _ActiveControl:
    def __init__(self) -> None:
        self.stop_event = threading.Event()
        self.checkpoint_event = threading.Event()
        self.checkpoint_action: str = "continue"
        self.waiting_checkpoint = False
        self.lock = threading.Lock()


class MultiStreamEngine:
    def __init__(self, root_dir: Path | str) -> None:
        self.root_dir = Path(root_dir)
        self.sessions_file = self.root_dir / ".runtime" / "multi_stream_sessions.json"
        self._lock = threading.Lock()
        self._sessions: Dict[str, Dict[str, Any]] = {}
        self._controls: Dict[str, _ActiveControl] = {}
        self._load_sessions()

    def _load_soul_excerpt(self) -> str:
        soul_path = self.root_dir / "LIBRARIAN_SOUL.md"
        try:
            if soul_path.exists():
                text = soul_path.read_text(encoding="utf-8")[:480]
                return re.sub(r"\s+", " ", text).strip()
        except OSError:
            pass
        return "You are The Librarian orchestrating parallel stateless atomic reasoning streams."

    def _load_sessions(self) -> None:
        try:
            if not self.sessions_file.exists():
                return
            parsed = json.loads(self.sessions_file.read_text(encoding="utf-8"))
            if isinstance(parsed, list):
                for s in parsed:
                    if isinstance(s, dict) and isinstance(s.get("id"), str):
                        self._sessions[s["id"]] = s
        except Exception:
            pass

    def _save_sessions(self) -> None:
        try:
            self.sessions_file.parent.mkdir(parents=True, exist_ok=True)
            with self._lock:
                latest = sorted(
                    self._sessions.values(),
                    key=lambda s: str(s.get("startedAt") or ""),
                    reverse=True,
                )[:MAX_SAVED_SESSIONS]
            tmp = self.sessions_file.with_name(
                f"{self.sessions_file.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp"
            )
            tmp.write_text(json.dumps(latest, indent=2), encoding="utf-8")
            os.replace(tmp, self.sessions_file)
        except OSError:
            pass

    def list_sessions(self, limit: int = 20) -> List[Dict[str, Any]]:
        self._load_sessions()
        with self._lock:
            items = sorted(
                self._sessions.values(),
                key=lambda s: str(s.get("startedAt") or ""),
                reverse=True,
            )
            return items[: max(1, min(limit, MAX_SAVED_SESSIONS))]

    def get_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            found = self._sessions.get(session_id)
        if found is not None:
            return found
        self._load_sessions()
        with self._lock:
            return self._sessions.get(session_id)

    def stop_session(self, session_id: str) -> Dict[str, Any]:
        with self._lock:
            session = self._sessions.get(session_id)
            ctrl = self._controls.get(session_id)
        if session is None:
            return {"ok": False, "status": "not_found"}
        if ctrl is None:
            return {"ok": False, "status": session.get("status", "completed")}
        ctrl.stop_event.set()
        with ctrl.lock:
            ctrl.checkpoint_action = "stop"
            ctrl.checkpoint_event.set()
        return {"ok": True, "status": "stopping"}

    def continue_session(self, session_id: str) -> Dict[str, Any]:
        with self._lock:
            session = self._sessions.get(session_id)
            ctrl = self._controls.get(session_id)
        if session is None:
            return {"ok": False, "status": "not_found"}
        if ctrl is None:
            return {"ok": False, "status": session.get("status", "completed")}
        with ctrl.lock:
            if not ctrl.waiting_checkpoint:
                return {"ok": False, "status": session.get("status", "running")}
            ctrl.checkpoint_action = "continue"
            ctrl.waiting_checkpoint = False
            session["status"] = "running"
            ctrl.checkpoint_event.set()
        return {"ok": True, "status": "running"}

    def _call_stateless_llm(
        self,
        desk: Any,
        persona: str,
        system_instruction: str,
        prompt: str,
        preferred_model: str = "fast",
    ) -> Optional[Tuple[str, str, str]]:
        # Policy: only Librarian uses the local uncensored model; Concierge uses Gemini directly.
        if persona == "librarian":
            reply = local_reply(desk, system_instruction, prompt, num_predict=650)
            if reply:
                lib = getattr(desk, "lib", None)
                model_name = (
                    getattr(desk, "librarian_model", "")
                    or getattr(lib, "chat_model", "")
                    or "local-librarian"
                )
                return reply, str(model_name), "local"

        gem = _call_gemini_rest(system_instruction, prompt, preferred_model)
        if gem:
            return gem

        # Concierge fallback via Google Live text lane when configured in Python runtime.
        if persona == "concierge":
            try:
                from .google_live import chat as live_chat
                text = (live_chat(f"{system_instruction}\n\n{prompt}", None) or "").strip()
                if text:
                    return text, "gemini-live-1", "google-live"
            except Exception:
                pass
        return None

    def _plan_initial_streams(
        self, desk: Any, user_query: str, persona: str
    ) -> Optional[Tuple[List[Dict[str, str]], str, str]]:
        soul = self._load_soul_excerpt()
        prompt = (
            f"Identity (reloaded): {soul}\n"
            f'User Request: "{user_query}"\n'
            "Decompose this request into 2 to 4 complementary, independent atomic investigation streams.\n"
            'Return ONLY valid JSON: {"streams": [{"label": "short name", "objective": "focused single goal"}]}'
        )
        res = self._call_stateless_llm(
            desk,
            persona,
            "You are The Library's multi-stream session planner. Output ONLY valid JSON.",
            prompt,
            "fast",
        )
        if not res:
            return None
        text, model, provider = res
        parsed = _extract_json(text)
        streams: List[Dict[str, str]] = []
        if parsed and isinstance(parsed.get("streams"), list):
            for idx, item in enumerate(parsed["streams"][:5]):
                if isinstance(item, dict) and str(item.get("objective") or "").strip():
                    streams.append({
                        "id": f"stream_{uuid.uuid4().hex[:6]}",
                        "label": str(item.get("label") or f"stream_{idx + 1}").strip()[:40],
                        "objective": str(item.get("objective")).strip(),
                    })
        if not streams:
            streams.append({
                "id": f"stream_{uuid.uuid4().hex[:6]}",
                "label": "primary",
                "objective": user_query,
            })
        return streams, model, provider

    def _run_one_stream(
        self,
        desk: Any,
        plan: Dict[str, str],
        wave: int,
        user_query: str,
        persona: str,
        session_id: str,
        ctrl: _ActiveControl,
        emit: Callable[[Dict[str, Any]], None],
    ) -> Dict[str, Any]:
        started_at = _iso_now()
        emit({
            "type": "stream_started",
            "sessionId": session_id,
            "wave": wave,
            "streamId": plan["id"],
            "label": plan["label"],
            "objective": plan["objective"],
        })
        if ctrl.stop_event.is_set():
            rec = {
                "streamId": plan["id"],
                "wave": wave,
                "label": plan["label"],
                "objective": plan["objective"],
                "traceId": "",
                "stepsCount": 0,
                "avgTokensPerHop": 0,
                "maxTokensPerHop": 0,
                "model": "none",
                "provider": "none",
                "status": "completed",
                "summary": "Stopped before execution.",
                "distilledFacts": [],
                "startedAt": started_at,
                "completedAt": _iso_now(),
            }
            emit({"type": "stream_completed", "sessionId": session_id, "wave": wave, "record": rec})
            return rec

        # Model-health gate (Operator, 2026-12-24): when the local model is
        # down, streams must SKIP — never degrade into _grounded_fallback's
        # keyword dumps of $HOME, which is what turned 'hi' into find_files
        # hits for 'acknowledge'/'greeting' across unrelated repos.
        if persona == "librarian" and not _local_model_reachable():
            rec = {
                "streamId": plan["id"],
                "wave": wave,
                "label": plan["label"],
                "objective": plan["objective"],
                "traceId": "",
                "stepsCount": 0,
                "avgTokensPerHop": 0,
                "maxTokensPerHop": 0,
                "model": "none",
                "provider": "none",
                "status": "skipped",
                "summary": ("Local model unreachable at wave start; stream "
                            "skipped instead of degrading to stacks keyword "
                            "search."),
                "distilledFacts": [],
                "startedAt": started_at,
                "completedAt": _iso_now(),
            }
            emit({"type": "stream_completed", "sessionId": session_id, "wave": wave, "record": rec})
            return rec

        try:
            stream_prompt = f"[Stream: {plan['label']}] {plan['objective']}\n(Overall user goal: {user_query})"
            if persona == "librarian":
                out = respond(desk, stream_prompt, owner="librarian", direct=True)
            else:
                out = respond(desk, stream_prompt, force=False)

            raw_steps = out.get("panel_trace") or []
            steps_count = 0
            for idx, st in enumerate(raw_steps, start=1):
                if isinstance(st, dict):
                    steps_count += 1
                    emit({
                        "type": "stream_hop",
                        "sessionId": session_id,
                        "wave": wave,
                        "streamId": plan["id"],
                        "step": {
                            "stepIndex": idx,
                            "panel": str(st.get("panel") or st.get("origin") or "step"),
                            "action": str(st.get("action") or st.get("explanation") or st.get("functioning") or ""),
                        },
                    })
            summary = str(out.get("answer") or out.get("reply") or out.get("final_answer") or "").strip()
            rec = {
                "streamId": plan["id"],
                "wave": wave,
                "label": plan["label"],
                "objective": plan["objective"],
                "traceId": str(out.get("trace_id") or ""),
                "stepsCount": steps_count or 1,
                "avgTokensPerHop": 0,
                "maxTokensPerHop": 0,
                "model": str(out.get("model") or ("local-librarian" if persona == "librarian" else "google")),
                "provider": str(out.get("provider") or ("local" if persona == "librarian" else "google")),
                "status": "completed",
                "summary": summary,
                "distilledFacts": [],
                "startedAt": started_at,
                "completedAt": _iso_now(),
            }
            # Artifact-first rule: summaries that claim files were written
            # get checked against the disk before they enter the evidence
            # pool, so an ungrounded claim can't masquerade as a deliverable.
            missing = _artifact_check(summary, self.root_dir)
            if missing:
                rec["artifactCheck"] = {"missing": missing}
                rec["summary"] = summary + (
                    "\n\n⚠ Artifact check: described as written but NOT found "
                    "on disk: " + ", ".join(missing))
        except Exception as exc:
            rec = {
                "streamId": plan["id"],
                "wave": wave,
                "label": plan["label"],
                "objective": plan["objective"],
                "traceId": "",
                "stepsCount": 0,
                "avgTokensPerHop": 0,
                "maxTokensPerHop": 0,
                "model": "none",
                "provider": "none",
                "status": "error",
                "summary": str(exc)[:300],
                "distilledFacts": [],
                "startedAt": started_at,
                "completedAt": _iso_now(),
            }
        emit({"type": "stream_completed", "sessionId": session_id, "wave": wave, "record": rec})
        return rec

    def _refine_and_plan_next_wave(
        self,
        desk: Any,
        user_query: str,
        persona: str,
        wave: int,
        all_streams: List[Dict[str, Any]],
        seen_objectives: set[str],
        session_id: str,
    ) -> Dict[str, Any]:
        soul = self._load_soul_excerpt()
        wave_summary = "\n".join(
            f"[Wave {s['wave']} · {s['label']}] ({s['stepsCount']} hops): {str(s.get('summary') or '')[:220]}"
            for s in all_streams[-8:]
        )
        prompt = (
            f"Identity (reloaded): {soul}\n"
            f'User Request: "{user_query}"\n'
            f"Completed Wave: {wave}\n"
            f"Stream Findings So Far:\n{wave_summary}\n\n"
            "Extract durable verified facts and decide whether another wave of atomic streams is needed.\n"
            'Return ONLY valid JSON: {"claims": [{"claim_key": "domain.key", "content": "concise verified fact"}], '
            '"next_streams": [{"label": "name", "objective": "focused follow-up goal"}], '
            '"done": true|false, "rationale": "short reason"}'
        )
        res = self._call_stateless_llm(
            desk,
            persona,
            "You are The Library's recursive memory refiner. Output ONLY valid JSON.",
            prompt,
            "fast",
        )
        if not res:
            return {
                "wave": wave,
                "committedClaims": [],
                "nextStreams": [],
                "done": True,
                "rationale": "No live refiner model reachable; finalizing with collected evidence.",
                "model": "none",
            }
        text, model, _ = res
        parsed = _extract_json(text) or {}
        committed: List[Dict[str, str]] = []
        next_streams: List[Dict[str, str]] = []

        lib = getattr(desk, "lib", None)
        memory = getattr(lib, "memory", None)
        for c in (parsed.get("claims") or [])[:8]:
            if not isinstance(c, dict):
                continue
            key = str(c.get("claim_key") or "").strip()
            content = str(c.get("content") or "").strip()
            if key and len(content) >= 6:
                cid = f"claim_{uuid.uuid4().hex[:8]}"
                if memory is not None and hasattr(memory, "remember"):
                    try:
                        memory.remember(content, metadata={"claim_key": key, "source": f"multistream:{session_id}:w{wave}"})
                    except Exception:
                        pass
                committed.append({"id": cid, "claimKey": key, "content": content})

        for ns in (parsed.get("next_streams") or [])[:3]:
            if not isinstance(ns, dict):
                continue
            obj = str(ns.get("objective") or "").strip()
            if obj and not _similar_objective(obj, seen_objectives):
                seen_objectives.add(obj)
                next_streams.append({
                    "id": f"stream_{uuid.uuid4().hex[:6]}",
                    "label": str(ns.get("label") or f"refine_w{wave + 1}").strip()[:40],
                    "objective": obj,
                })

        done = bool(parsed.get("done") is True or not next_streams)
        rationale = str(parsed.get("rationale") or "Memory refined.").strip()
        return {
            "wave": wave,
            "committedClaims": committed,
            "nextStreams": next_streams,
            "done": done,
            "rationale": rationale,
            "model": model,
        }

    def run_session(
        self,
        desk: Any,
        user_query: str,
        persona: str = "concierge",
        max_waves: int = 0,
        checkpoint_every_waves: int = 0,
        on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        user_query = user_query.strip()
        persona = "librarian" if str(persona).lower() == "librarian" else "concierge"
        # Unlimited waves only when explicitly requested; the 2026-12-24
        # 'Greetings' session ran unbounded because maxWaves defaulted to 0.
        max_w = int(max_waves) if max_waves and int(max_waves) > 0 else _DEFAULT_MAX_WAVES
        ckpt_w = int(checkpoint_every_waves) if checkpoint_every_waves and checkpoint_every_waves > 0 else 0

        def emit(ev: Dict[str, Any]) -> None:
            if on_event is not None:
                try:
                    on_event(ev)
                except Exception:
                    pass

        session_id = f"ms_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
        session: Dict[str, Any] = {
            "id": session_id,
            "persona": persona,
            "userQuery": user_query,
            "status": "planning",
            "startedAt": _iso_now(),
            "wavesRun": 0,
            "totalHops": 0,
            "totalRefinedClaims": 0,
            "streams": [],
            "refinements": [],
            "finalAnswer": "",
            "modelUsed": "none",
            "providerUsed": "none",
        }
        ctrl = _ActiveControl()
        with self._lock:
            self._sessions[session_id] = session
            self._controls[session_id] = ctrl
        self._save_sessions()
        emit({"type": "session_started", "sessionId": session_id, "userQuery": user_query, "persona": persona})

        # Small-talk guard (Operator, 2026-12-24): a greeting is answered
        # politely, not decomposed into investigation streams. 'hi' must get
        # 'How may I assist you?' — never a wave of self-generated tasks.
        if _is_smalltalk(user_query):
            session["status"] = "completed"
            session["finalAnswer"] = ("Hello! I'm the Librarian — how may I "
                                      "assist you?")
            session["completedAt"] = _iso_now()
            self._save_sessions()
            emit({"type": "session_completed", "sessionId": session_id,
                  "totalStreams": 0, "totalHops": 0, "totalRefinedClaims": 0})
            return {
                "session": session,
                "final_answer": session["finalAnswer"],
                "trace": {"steps": []},
                "avgTokensPerHop": 0,
                "maxTokensPerHop": 0,
                "model": "none",
                "provider": "none",
            }

        try:
            planned = self._plan_initial_streams(desk, user_query, persona)
            if not planned:
                session["status"] = "error"
                session["finalAnswer"] = (
                    "No live LLM is configured or reachable right now, so I could not decompose this prompt "
                    "into multi-stream atomic sessions. Connect GEMINI_API_KEY or a local OpenAI-compatible model endpoint."
                )
                session["completedAt"] = _iso_now()
                self._save_sessions()
                return {
                    "session": session,
                    "final_answer": session["finalAnswer"],
                    "trace": {"steps": []},
                    "avgTokensPerHop": 0,
                    "maxTokensPerHop": 0,
                    "model": "none",
                    "provider": "none",
                }

            current_streams, model, provider = planned
            session["modelUsed"] = model
            session["providerUsed"] = provider
            seen_objectives = {s["objective"].lower() for s in current_streams}
            combined_steps: List[Dict[str, Any]] = []

            wave = 1
            while (current_streams and (max_w == 0 or wave <= max_w)
                   and len(session["streams"]) < _MAX_SESSION_STREAMS
                   and not ctrl.stop_event.is_set()):
                session["status"] = "running"
                session["wavesRun"] = wave
                emit({"type": "wave_planned", "sessionId": session_id, "wave": wave, "streams": current_streams, "model": model})

                wave_records: List[Dict[str, Any]] = []
                with ThreadPoolExecutor(max_workers=min(len(current_streams), 5)) as pool:
                    futs = [
                        pool.submit(self._run_one_stream, desk, p, wave, user_query, persona, session_id, ctrl, emit)
                        for p in current_streams
                    ]
                    for fut in as_completed(futs):
                        wave_records.append(fut.result())

                for rec in wave_records:
                    session["streams"].append(rec)
                    session["totalHops"] += int(rec.get("stepsCount") or 0)
                    combined_steps.append({
                        "stepIndex": len(combined_steps) + 1,
                        "panel": f"{rec['label']}/step",
                        "action": str(rec.get("summary") or rec.get("objective") or "")[:120],
                        "stream": rec["label"],
                        "wave": wave,
                    })
                self._save_sessions()

                if ctrl.stop_event.is_set():
                    break

                session["status"] = "refining"
                refinement = self._refine_and_plan_next_wave(
                    desk, user_query, persona, wave, session["streams"], seen_objectives, session_id
                )
                session["refinements"].append(refinement)
                session["totalRefinedClaims"] += len(refinement.get("committedClaims") or [])
                emit({"type": "refinement_completed", "sessionId": session_id, "refinement": refinement})
                self._save_sessions()

                if ctrl.stop_event.is_set() or refinement.get("done") or not refinement.get("nextStreams"):
                    break

                if ckpt_w > 0 and wave % ckpt_w == 0 and (max_w == 0 or wave < max_w):
                    session["status"] = "paused"
                    self._save_sessions()
                    with ctrl.lock:
                        ctrl.checkpoint_event.clear()
                        ctrl.waiting_checkpoint = True
                    emit({
                        "type": "wave_checkpoint",
                        "sessionId": session_id,
                        "wave": wave,
                        "totalHops": session["totalHops"],
                        "totalStreams": len(session["streams"]),
                        "totalRefinedClaims": session["totalRefinedClaims"],
                        "nextStreamsCount": len(refinement["nextStreams"]),
                        "rationale": refinement["rationale"],
                    })
                    ctrl.checkpoint_event.wait(timeout=600)
                    if ctrl.stop_event.is_set() or ctrl.checkpoint_action == "stop":
                        ctrl.stop_event.set()
                        break

                current_streams = refinement["nextStreams"]
                wave += 1

            session["status"] = "synthesizing"
            soul_final = self._load_soul_excerpt()
            evidence = "\n\n".join(
                f"### Wave {s['wave']} · {s['label']} ({s['stepsCount']} hops)\n{s['summary']}"
                for s in session["streams"]
            )
            claims_text = "\n".join(
                f"- [{c['claimKey']}] {c['content']}"
                for r in session["refinements"]
                for c in (r.get("committedClaims") or [])
            )
            synth_prompt = (
                f"Identity (reloaded): {soul_final}\n"
                f'User Request: "{user_query}"\n\n'
                f"Cross-Stream Evidence ({session['wavesRun']} wave(s), {len(session['streams'])} stream(s), {session['totalHops']} total hops):\n"
                f"{evidence}\n\n"
                + (f"Newly Refined Memory Claims:\n{claims_text}\n\n" if claims_text else "")
                + "Synthesize one crisp, coherent, authoritative final answer grounded strictly in the collected evidence."
            )
            synth_sys = (
                "You are The Librarian of The Library. Deliver a rigorous, clear synthesis of all cross-stream evidence."
                if persona == "librarian"
                else "You are the Concierge at the front desk of The Library. Deliver a warm, clear, direct synthesis of all cross-stream evidence."
            )
            final_res = self._call_stateless_llm(desk, persona, synth_sys, synth_prompt, "primary")
            if final_res:
                session["finalAnswer"], session["modelUsed"], session["providerUsed"] = final_res
            else:
                session["finalAnswer"] = "\n\n".join(
                    f"**{s['label']}**: {s['summary']}" for s in session["streams"]
                )

            stopped = ctrl.stop_event.is_set()
            session["status"] = "stopped" if stopped else "completed"
            session["completedAt"] = _iso_now()
            self._save_sessions()

            if stopped:
                emit({
                    "type": "session_stopped",
                    "sessionId": session_id,
                    "wavesRun": session["wavesRun"],
                    "totalHops": session["totalHops"],
                    "totalRefinedClaims": session["totalRefinedClaims"],
                })
            else:
                emit({
                    "type": "session_completed",
                    "sessionId": session_id,
                    "totalStreams": len(session["streams"]),
                    "totalHops": session["totalHops"],
                    "totalRefinedClaims": session["totalRefinedClaims"],
                })

            return {
                "session": session,
                "final_answer": session["finalAnswer"],
                "trace": {"steps": combined_steps},
                "avgTokensPerHop": 0,
                "maxTokensPerHop": 0,
                "model": session["modelUsed"],
                "provider": session["providerUsed"],
            }
        finally:
            with self._lock:
                self._controls.pop(session_id, None)


_DEFAULT_CHECKPOINT = _DEFAULT_CHECKPOINT_WAVES
