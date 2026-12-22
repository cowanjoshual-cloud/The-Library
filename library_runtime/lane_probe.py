"""Lane probes for the Librarian's heartbeat.

Every heartbeat beat probes each inference lane with a tiny streaming
chat completion and records time-to-first-token (TTFT) plus success.

A lane is *ok* when HTTP 2xx returns at least one token before its
per-lane timeout. A dark lane is honest pulse data (ok: false + error)
— probes never raise and never stall the pulse: they run in parallel,
each bounded by its own timeout, and the beat log records what each
lane was doing at that beat.

Lanes:
  openrouter  OpenRouter glm-5.3:free      (primary cloud lane)
  nim         NVIDIA NIM nemotron-3-nano-omni-30b-a3b-reasoning
              (OpenRouter NIM lane, nvidia/ ids)
  studio      local local model studio :8888   (local GGUF / brain lane)

Each probe result carries ok, ttft_ms and error. The probe keeps a
rolling window per lane so every beat also reports the lane's success
rate over the window.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional

from .credentials import secret

PROBE_TIMEOUT_S = float(os.getenv("LIBRARY_LANE_PROBE_TIMEOUT_S", "12"))
PROBE_MAX_TOKENS = int(os.getenv("LIBRARY_LANE_PROBE_MAX_TOKENS", "3"))
PROBE_WINDOW = max(1, int(os.getenv("LIBRARY_LANE_PROBE_WINDOW", "32")))
PROBE_PROMPT = os.getenv("LIBRARY_LANE_PROBE_PROMPT", "Ping.")

OPENROUTER_BASE = os.getenv("LIBRARY_OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1").rstrip("/")
STUDIO_BASE = os.getenv("LIBRARY_STUDIO_URL", "http://127.0.0.1:8888/v1").rstrip("/")

DEFAULT_LANES: List[Dict[str, Any]] = [
    {
        "id": "openrouter",
        "label": "OpenRouter glm-5.3:free",
        "base": OPENROUTER_BASE,
        "model": os.getenv("LIBRARY_LANE_OPENROUTER_MODEL", "z-ai/glm-5.3:free"),
        "key_env": "OPENROUTER_API_KEY",
    },
    {
        "id": "nim",
        "label": "NVIDIA NIM nemotron-3-nano-omni",
        "base": OPENROUTER_BASE,
        "model": os.getenv(
            "LIBRARY_LANE_NIM_MODEL",
            "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
        ),
        "key_env": "OPENROUTER_API_KEY",
    },
    {
        "id": "studio",
        "label": "local Studio :8888",
        "base": STUDIO_BASE,
        "model": os.getenv("LIBRARY_LANE_STUDIO_MODEL", "") or None,
        "key_env": None,
    },
]


def _first_token(base: str, model: str, headers: Dict[str, str], timeout: float) -> tuple:
    """One streaming chat completion.

    Returns (ok, ttft_ms_or_None, error). Never raises.
    """
    started = time.time()
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": PROBE_PROMPT}],
        "max_tokens": PROBE_MAX_TOKENS,
        "stream": True,
    }
    hdrs = {"Accept": "text/event-stream", "Content-Type": "application/json", **headers}
    req = urllib.request.Request(
        base.rstrip("/") + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers=hdrs,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status < 200 or resp.status >= 300:
                return False, None, f"HTTP {resp.status}"
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if line.startswith("data:") and line != "data: [DONE]":
                    return True, int(round((time.time() - started) * 1000)), None
            return True, None, None  # 2xx but no token arrived
    except urllib.error.HTTPError as exc:
        return False, None, f"HTTP {exc.code}"
    except Exception as exc:  # connect refused, DNS, timeout — honest lane state
        return False, None, f"{type(exc).__name__}: {exc}"


def _studio_model(base: str, timeout: float) -> Optional[str]:
    """Pick Studio's loaded chat model, else the first listed model."""
    try:
        req = urllib.request.Request(
            base.rstrip("/") + "/models", headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        models = [m for m in (data.get("data") or []) if isinstance(m, dict)]
        loaded = [m for m in models if m.get("loaded")]
        target = loaded[0] if loaded else (models[0] if models else None)
        return str(target.get("id") or "") if target else None
    except Exception:
        return None


class LaneProbe:
    """Probes all lanes in parallel; keeps a rolling window per lane."""

    def __init__(self, lanes: Optional[List[Dict[str, Any]]] = None) -> None:
        self.lanes = list(lanes or DEFAULT_LANES)
        self._lock = threading.Lock()
        self._window: Dict[str, List[Dict[str, Any]]] = {
            lane["id"]: [] for lane in self.lanes
        }

    # ------------------------------------------------------------ one lane

    def probe_one(self, lane: Dict[str, Any]) -> Dict[str, Any]:
        lid = lane["id"]
        model = lane.get("model")
        if lid == "studio" and not model:
            model = _studio_model(lane["base"], min(PROBE_TIMEOUT_S, 8.0)) or "unknown"
        headers: Dict[str, str] = {}
        key_env = lane.get("key_env")
        if key_env:
            key = secret(key_env)
            if key:
                headers["Authorization"] = "Bearer " + key
        ok, ttft_ms, error = _first_token(
            lane["base"], str(model or "unknown"), headers, PROBE_TIMEOUT_S)
        return {
            "lane": lid,
            "label": lane.get("label", lid),
            "model": str(model or "unknown"),
            "ok": bool(ok and ttft_ms is not None),
            "ttft_ms": ttft_ms,
            "error": error,
        }

    # ------------------------------------------------------------ all lanes

    def probe(self) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=len(self.lanes)) as pool:
            futs = {pool.submit(self.probe_one, lane): lane["id"]
                    for lane in self.lanes}
            try:
                for fut in as_completed(futs, timeout=PROBE_TIMEOUT_S + 2.0):
                    try:
                        results.append(fut.result())
                    except Exception as exc:  # a probe must never kill the beat
                        lid = futs[fut]
                        results.append({"lane": lid, "label": lid, "model": "unknown",
                                        "ok": False, "ttft_ms": None,
                                        "error": f"{type(exc).__name__}: {exc}"})
            except TimeoutError:
                done = {futs[f] for f in futs if f.done()}
                for lane in self.lanes:
                    if lane["id"] not in done:
                        results.append(
                            {"lane": lane["id"], "label": lane.get("label", lane["id"]),
                             "model": str(lane.get("model") or "unknown"), "ok": False,
                             "ttft_ms": None, "error": "probe timed out"})
        self._record(results)
        return results

    def _record(self, results: List[Dict[str, Any]]) -> None:
        with self._lock:
            for res in results:
                slot = self._window.setdefault(res["lane"], [])
                slot.append(res)
                if len(slot) > PROBE_WINDOW:
                    del slot[: len(slot) - PROBE_WINDOW]

    # ------------------------------------------------------------ summary

    def summary(self) -> Dict[str, Any]:
        with self._lock:
            window = {lid: list(slot) for lid, slot in self._window.items()}
        out: Dict[str, Any] = {}
        for lane in self.lanes:
            lid = lane["id"]
            samples = window.get(lid, [])
            ok_count = sum(1 for s in samples if s["ok"])
            latest = samples[-1] if samples else None
            rate = round(ok_count / len(samples), 3) if samples else None
            out[lid] = {
                "label": lane.get("label", lid),
                "model": latest["model"] if latest else str(lane.get("model") or "unknown"),
                "ok": bool(latest and latest["ok"]),
                "ttft_ms": latest["ttft_ms"] if latest else None,
                "error": latest["error"] if (latest and not latest["ok"]) else None,
                "rate": rate,
                "samples": len(samples),
                "ok_count": ok_count,
            }
        return out

    def probe_and_summary(self) -> Dict[str, Any]:
        self.probe()
        return self.summary()


# Module-level singleton: the heartbeat probes on every beat; status()
# reports the rolling window without re-probing.
probe = LaneProbe()
