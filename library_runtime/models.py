"""One stateless request per turn. Provider discovery is separate from role selection."""
import json
import os
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]


def provider():
    descriptor = os.getenv("LIBRARY_PROVIDER_FILE")
    if descriptor:
        data = json.loads(Path(descriptor).expanduser().read_text())
        return data["base_url"].rstrip("/"), data.get("api_key")
    return (os.getenv("LIBRARY_OPENAI_COMPATIBLE_BASE_URL", "").strip().rstrip("/") or None,
            os.getenv("LIBRARY_OPENAI_COMPATIBLE_API_KEY", "").strip() or None)


def assigned(role):
    from model_defaults import default_model
    env = os.getenv("LIBRARY_" + role.upper() + "_MODEL")
    if env:
        return env
    if role == "jarvis" and os.getenv("LIBRARY_JARVIS_URL"):
        return "jarvis-local"
    return os.getenv("LIBRARY_LIBRARIAN_MODEL") or default_model()


def ask(lib, model, prompt, limit=500, structured=True):
    local = os.getenv("LIBRARY_JARVIS_URL")
    if local and model == "jarvis-local":
        body = {"model": model, "messages": [{"role": "user", "content": prompt}],
                "temperature": 0, "max_tokens": limit, "stream": False,
                "chat_template_kwargs": {"enable_thinking": False}}
        if structured:
            body["response_format"] = {"type": "json_object"}
        req = Request(local.rstrip("/") + "/chat/completions", json.dumps(body).encode(),
                      {"Content-Type": "application/json"})
        with urlopen(req, timeout=90) as reply:
            answer = json.load(reply)["choices"][0]["message"]["content"]
    else:
        result = lib.gateway.execute("library_core", "ai_completion", {
            "prompt": prompt, "model": model, "num_predict": limit, "json": structured})
        if result.get("error"):
            raise RuntimeError(result["error"])
        answer = result.get("response", "")
    if not answer or not answer.strip():
        raise ValueError("The model returned an empty response")
    if not structured:
        return answer.strip()
    obj = json.loads(answer[answer.find("{"):answer.rfind("}") + 1])
    if not isinstance(obj, dict):
        raise ValueError("Expected a decision object")
    return obj
