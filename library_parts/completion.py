from library_runtime.model_defaults import compatible_base_url, role_model
from typing import Dict, Any
import os





class Completion:
    def _do_ai_completion(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Call the explicitly configured provider without silently switching models."""
        prompt = params.get("prompt", "")
        compatible_base = compatible_base_url()
        compatible_override = os.environ.get("LIBRARY_OPENAI_COMPATIBLE_MODEL", "").strip()
        model = (params.get("model") or compatible_override or role_model("universal")) if compatible_base else (params.get("model") or role_model("universal"))
        temperature = params.get("temperature", 0.0)
        num_predict = int(params.get("num_predict", 300))

        # Smart routing (Operator, 2026-12-17): a resolved model id that looks like
        # a Google model (gemini-*/gemma-*) runs on Google's generateContent
        # API with the project key, instead of the local OpenAI-compatible or
        # Ollama provider. The free tier is the everyday lane; the stronger
        # Google models are used only for the roles configured to them (code,
        # reasoning). Everything else stays local.
        if model and model.startswith(("gemini-", "gemma-")):
            return self._do_google_completion(model, prompt, temperature, num_predict, params)
        if model and model.startswith("nvidia/"):
            # Rotating Nvidia NIM lane (Operator, 2026-12-17): OpenRouter serves the
            # nvidia/nemotron family with per-model free quotas, so the Library
            # rotates across them instead of burning one model's limit.
            return self._do_nvidia_completion(model, prompt, temperature, num_predict, params)
        if model and model.startswith("mesh:"):
            # RD-L6: mesh-discovered lane — the task is delegated to the peer
            # on the Library's own mesh hub, which runs its advertised model.
            return self._do_mesh_completion(model, prompt, temperature, num_predict, params)

        try:
            if compatible_base:
                if not model:
                    return {"error": "No model is available from the configured OpenAI-compatible provider.", "fallback": False}
                # Native function calling (Operator, 2026-12-19): callers may pass
                # a real message array and tool schemas instead of a bare
                # prompt + text TOOL protocol. Studio's :8888 (llama.cpp --jinja)
                # returns structured tool_calls, so the caller executes them and
                # feeds observations back — no markup parsing, no keyword guessing.
                messages = params.get("messages") or [{"role": "user", "content": prompt}]
                body = {
                    "model": model,
                    "messages": messages,
                    "temperature": temperature,
                    "max_tokens": num_predict,
                    "stream": False,
                }
                tools = params.get("tools")
                if tools:
                    body["tools"] = tools
                    body["tool_choice"] = params.get("tool_choice", "auto")
                # Repetition-control pass-through: the concierge sets mild
                # frequency/presence penalties so a repeated-answer context
                # cannot lock the model into copying its own last reply.
                for _k in ("frequency_penalty", "presence_penalty", "repeat_penalty"):
                    if params.get(_k) is not None:
                        body[_k] = params[_k]
                # Qwen3/Qwen4-family Jinja templates reason by default; the
                # OpenAI-compatible path has no `think` param, so the template
                # knob is the only reliable suppressor (verified 2026-12-12:
                # enable_thinking=False -> reasoning=0, content intact).
                if not params.get("think", False):
                    body["chat_template_kwargs"] = {"enable_thinking": False}
                if params.get("json"):
                    body["response_format"] = {"type": "json_object"}
                from library_runtime.models import provider
                from library_runtime.http_client import post_json
                from library_runtime import settings

                def _endpoint():
                    endpoint, _key = provider()
                    return endpoint + "/chat/completions"

                def _headers():
                    _endpoint_url, key = provider()
                    headers = {}
                    if key:
                        headers["Authorization"] = f"Bearer {key}"
                    return headers

                # Retry semantics (transient statuses, Retry-After capped,
                # provider re-read per attempt) live in http_client.
                # Callers may cap the local fallback lane (timeout_s/attempts);
                # the global completion timeout stays the default ceiling.
                timeout = params.get("timeout_s") or settings.completion_timeout_s()
                attempts = params.get("attempts") or 4
                payload = post_json(
                    _endpoint, body,
                    timeout=timeout,
                    headers=_headers, attempts=attempts)
                choices = payload.get("choices") or []
                message = choices[0].get("message", {}) if choices else {}
                answer = message.get("content") or ""
                if isinstance(answer, list):
                    answer = "".join(
                        str(part.get("text", "")) for part in answer if isinstance(part, dict)
                    )
                answer = str(answer).strip()
                tool_calls = message.get("tool_calls") or []
                # A tool call is a valid turn even with empty text content.
                if not answer and not tool_calls:
                    return {"error": "Provider returned no final content.", "fallback": False}
                return {
                    "status": "success", "provider": "openai-compatible",
                    "model": payload.get("model") or model, "response": answer,
                    "tool_calls": tool_calls,
                }

            # No OpenAI-compatible provider configured (Ollama was removed
            # 2026-12-19, Operator): fail honestly instead of dialing a dead port.
            return {"error": "No OpenAI-compatible provider configured "
                             "(set LIBRARY_OPENAI_COMPATIBLE_BASE_URL).", "fallback": False}
        except Exception as exc:
            return {"error": f"OpenAI-compatible completion failed: {exc}", "fallback": False}

    def _do_mesh_completion(self, model, prompt, temperature, num_predict, params):
        """Mesh lane (RD-L6): `mesh:<peer>::<model>` delegates the task to a
        peer discovered on the Library's own mesh hub. The peer runs its
        advertised model — the mesh is a first-class lane, not a fallback."""
        spec = str(model)[len("mesh:"):]
        peer, sep, _advertised = spec.partition("::")
        peer = peer.strip()
        if not peer or not sep:
            return {"error": "Mesh model id must be mesh:<peer>::<model>.",
                    "fallback": False}
        from library_runtime.mesh import delegate
        timeout = params.get("timeout_s") or 120
        try:
            res = delegate(peer, prompt, timeout=timeout)
        except Exception as exc:
            return {"error": f"Mesh delegation failed: {type(exc).__name__}",
                    "fallback": False}
        if res.get("error"):
            return {"error": f"Mesh peer {peer}: {res['error']}", "fallback": False}
        answer = str(res.get("result", ""))
        if not answer.strip():
            return {"error": f"Mesh peer {peer} returned an empty answer",
                    "fallback": False}
        return {"status": "success", "provider": "mesh", "model": model,
                "response": answer.strip()}

    def _do_google_completion(self, model, prompt, temperature, num_predict, params):
        """Google generateContent lane: the free-tier everyday API for the
        Library, with the stronger Google models reserved for the roles
        configured to them. Credentials stay in the host provider file."""
        from library_runtime.provider_http import GOOGLE, key, request
        token = key("google")
        if not token:
            return {"error": "Google completion needs GEMINI_API_KEY in the provider file.",
                    "fallback": False}
        body = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": temperature, "maxOutputTokens": num_predict},
        }
        if params.get("json"):
            body["generationConfig"]["responseMimeType"] = "application/json"
        try:
            out = request(GOOGLE + "/models/" + model + ":generateContent", "google", body)
            parts = out["candidates"][0]["content"]["parts"]
            answer = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
            if not answer:
                return {"error": "Google returned no final content.", "fallback": False}
            return {"status": "success", "provider": "google", "model": model,
                    "response": answer}
        except Exception as exc:
            return {"error": f"Google completion failed: {exc}", "fallback": False}

    def _do_nvidia_completion(self, model, prompt, temperature, num_predict, params):
        """Nvidia NIM lane through OpenRouter: OpenAI-compatible chat
        completions with the OpenRouter key. Per-model free quotas are the
        point — rotate across the nvidia/ family instead of one model."""
        from library_runtime.provider_http import key
        token = key("openrouter")
        if not token:
            return {"error": "Nvidia completion needs OPENROUTER_API_KEY in the provider file.",
                    "fallback": False}
        body = {"model": model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": temperature, "max_tokens": num_predict, "stream": False}
        if params.get("json"):
            body["response_format"] = {"type": "json_object"}
        from library_runtime import settings
        from library_runtime.http_client import post_json
        try:
            payload = post_json(
                "https://openrouter.ai/api/v1/chat/completions", body,
                timeout=settings.completion_timeout_s(),
                headers=lambda: {"Authorization": "Bearer " + key("openrouter")}, attempts=3)
            choices = payload.get("choices") or []
            answer = (choices[0].get("message", {}) or {}).get("content") or ""
            answer = str(answer).strip()
            if not answer:
                return {"error": "Nvidia returned no final content.", "fallback": False}
            return {"status": "success", "provider": "openrouter-nvidia", "model": model,
                    "response": answer}
        except Exception as exc:
            return {"error": f"Nvidia completion failed: {exc}", "fallback": False}
