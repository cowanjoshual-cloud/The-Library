from model_defaults import compatible_api_key, compatible_base_url, role_model
from typing import Dict, Any
import os

import json
import urllib.request
import urllib.parse
import urllib.error

import re

import time


class Completion:
    def _do_ai_completion(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Call the explicitly configured provider without silently switching models."""
        prompt = params.get("prompt", "")
        compatible_base = compatible_base_url()
        compatible_override = os.environ.get("LIBRARY_OPENAI_COMPATIBLE_MODEL", "").strip()
        model = (params.get("model") or compatible_override or role_model("universal")) if compatible_base else (params.get("model") or role_model("universal"))
        temperature = params.get("temperature", 0.0)
        num_predict = int(params.get("num_predict", 300))

        try:
            if compatible_base:
                if not model:
                    return {"error": "No model is available from the configured OpenAI-compatible provider.", "fallback": False}
                body = {
                    "model": model,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": temperature,
                    "max_tokens": num_predict,
                    "stream": False,
                }
                # Qwen3/Qwen4-family Jinja templates reason by default; the
                # OpenAI-compatible path has no `think` param, so the template
                # knob is the only reliable suppressor (verified 2026-12-12:
                # enable_thinking=False -> reasoning=0, content intact).
                if not params.get("think", False):
                    body["chat_template_kwargs"] = {"enable_thinking": False}
                if params.get("json"):
                    body["response_format"] = {"type": "json_object"}
                from library_runtime.models import provider
                payload = None
                retry_after = 0.0
                for attempt in range(4):
                    endpoint, key = provider()
                    headers = {"Content-Type": "application/json"}
                    if key:
                        headers["Authorization"] = f"Bearer {key}"
                    req = urllib.request.Request(
                        endpoint + "/chat/completions", data=json.dumps(body).encode("utf-8"), headers=headers
                    )
                    try:
                        with urllib.request.urlopen(req, timeout=300) as response:
                            payload = json.load(response)
                        break
                    except urllib.error.HTTPError as exc:
                        if exc.code not in (408, 425, 429, 500, 502, 503, 504) or attempt >= 3:
                            raise
                        # Honour Retry-After when the provider sends it
                        # (seconds form; HTTP-date form falls back to backoff).
                        retry_after = 0.0
                        raw = exc.headers.get("Retry-After") if exc.headers else None
                        if raw:
                            try:
                                retry_after = max(0.0, min(float(raw), 120.0))
                            except (TypeError, ValueError):
                                retry_after = 0.0
                    except (TimeoutError, OSError):
                        if attempt >= 3:
                            raise
                        retry_after = 0.0
                    time.sleep(retry_after if retry_after else 1 + attempt)
                if payload is None:  # unreachable: loop breaks or raises
                    raise RuntimeError("Compatible provider returned no payload")
                choices = payload.get("choices") or []
                message = choices[0].get("message", {}) if choices else {}
                answer = message.get("content") or ""
                if isinstance(answer, list):
                    answer = "".join(
                        str(part.get("text", "")) for part in answer if isinstance(part, dict)
                    )
                answer = str(answer).strip()
                if not answer:
                    return {"error": "Provider returned no final content.", "fallback": False}
                return {
                    "status": "success", "provider": "openai-compatible",
                    "model": payload.get("model") or model, "response": answer,
                }

            # Default provider remains Ollama unless an OpenAI-compatible URL is set.
            options = {"temperature": temperature, "num_predict": num_predict}
            if "num_ctx" in params and params["num_ctx"]:
                options["num_ctx"] = int(params["num_ctx"])
            body = {
                "model": model,
                "stream": False,
                "think": params.get("think", False),
                "options": options,
                "messages": [{"role": "user", "content": prompt}],
            }
            if params.get("json"):
                body["format"] = "json"
            req = urllib.request.Request(
                "http://localhost:11434/api/chat",
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json"}
            )
            with urllib.request.urlopen(req, timeout=300) as response:
                payload = json.loads(response.read().decode("utf-8"))
            message = payload.get("message", {})
            answer = (message.get("content") or "").strip()
            thinking = (message.get("thinking") or "").strip()
            if not answer and thinking:
                lines = [line.strip() for line in thinking.split("\n") if line.strip()]
                answer = lines[-1] if lines else thinking
            if "<think>" in answer:
                answer = re.sub(r'<think>.*?</think>', '', answer, flags=re.DOTALL).strip()
            return {"status": "success", "provider": "ollama", "model": model, "response": answer}
        except Exception as exc:
            provider = "OpenAI-compatible" if compatible_base_url() else "Ollama"
            return {"error": f"{provider} completion failed: {exc}", "fallback": False}
