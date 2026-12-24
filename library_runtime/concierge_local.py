"""Concierge local-model lanes: the never-dead completion fallbacks.

Split out of concierge.py on 2026-12-24 (monolith modularization, second
pass after the server/ split). Both lanes talk to the Library's own local
model through the gateway and fail soft: they return '' / ("", []) on any
error so callers can surface an honest error instead of silence.
"""
import json

from .settings import local_reply_timeout_s


def local_reply(desk, system, prompt, num_predict=500):
    """Answer from the Library's own local model (local model studio lane).

    This is the never-dead fallback: Jarvis and the Librarian must answer
    even when the Google Live lane is unreachable. Returns '' on any
    failure so callers can surface an honest error instead of silence.
    """
    lib = getattr(desk, "lib", None)
    if lib is None:
        return ""
    try:
        gateway = getattr(lib, "gateway", None)
        execute = getattr(gateway, "execute", None) if gateway is not None else None
        params = {
            "prompt": system + "\n\n" + prompt,
            "num_predict": num_predict, "temperature": 0.4,
            # The never-dies fallback lane must fail fast and degrade honestly
            # when Studio's /v1 stalls (observed 2026-12-17: Studio held
            # requests 300s+ and answered 499 while its own agent session
            # monopolised the single llama slot; llama-server itself healthy).
            "timeout_s": local_reply_timeout_s(), "attempts": 1,
        }
        if execute is not None:
            result = execute("library_core", "ai_completion", params)
        else:
            fn = getattr(lib, "_do_ai_completion", None) or getattr(gateway, "_do_ai_completion", None)
            if not fn:
                return ""
            result = fn(params)
    except Exception:
        return ""
    if isinstance(result, dict) and result.get("response"):
        return str(result["response"]).strip()
    return ""



def _local_chat(desk, system, messages, tools=None, num_predict=1200):
    """One completion with native function calling. Returns (text, tool_calls).

    tool_calls is a list of {name, args} dicts when the model asked for a tool,
    else []. text is the model's plain content (may be empty when it chose a
    tool). Never raises — returns ("", []) on any failure.
    """
    lib = getattr(desk, "lib", None)
    if lib is None:
        return "", []
    try:
        gateway = getattr(lib, "gateway", None)
        execute = getattr(gateway, "execute", None) if gateway is not None else None
        params = {
            "messages": [{"role": "system", "content": system}] + list(messages),
            "num_predict": num_predict, "temperature": 0.4,
            # Repression against verbatim loops: without penalties a small
            # model in a repeated-answer context locks onto one paragraph and
            # copies it to everything (observed 2026-12-19: the same answer to
            # "lol" fifteen turns running). Mild values keep tool JSON intact.
            "frequency_penalty": 0.5, "presence_penalty": 0.3,
            "timeout_s": local_reply_timeout_s(), "attempts": 1,
        }
        if tools:
            params["tools"] = tools
        if execute is not None:
            result = execute("library_core", "ai_completion", params)
        else:
            fn = getattr(lib, "_do_ai_completion", None) or getattr(gateway, "_do_ai_completion", None)
            if not fn:
                return "", []
            result = fn(params)
    except Exception:
        return "", []
    if not isinstance(result, dict):
        return "", []
    text = str(result.get("response") or "").strip()
    calls = []
    for tc in (result.get("tool_calls") or []):
        try:
            fn = tc.get("function") or {}
            name = str(fn.get("name") or "").strip()
            raw = fn.get("arguments") or "{}"
            args = json.loads(raw) if isinstance(raw, str) else (raw if isinstance(raw, dict) else {})
            if name:
                calls.append({"name": name, "args": args, "id": tc.get("id")})
        except Exception:
            continue
    return text, calls

