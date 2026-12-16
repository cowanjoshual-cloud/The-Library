import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from model_defaults import compatible_api_key, compatible_base_url

log = logging.getLogger(__name__)


def default_model_dir() -> Path:
    """Local GGUF store: LIBRARY_LOCAL_MODEL_DIR wins, else ~/.local/share/the-library/models."""
    override = os.environ.get("LIBRARY_LOCAL_MODEL_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".local" / "share" / "the-library" / "models"


class ModelRegistry:
    """Dynamic registry for Ollama, configured OpenAI-compatible providers, and local GGUFs.

    Discovery is lazy: construction does no network I/O (it used to, which
    made every PanelRegistry/Router construction pay two 5s timeouts when
    Ollama was down). First access to ``models``/``list_*``/``get_*``
    triggers ``load_models()``; call ``refresh()`` to re-scan explicitly.
    """

    def __init__(self, ollama_url: str = "http://localhost:11434"):
        self.ollama_url = ollama_url
        self._models: List[Dict[str, Any]] = []
        self._loaded = False

    @property
    def models(self) -> List[Dict[str, Any]]:
        if not self._loaded:
            self.load_models()
        return self._models

    @models.setter
    def models(self, value: List[Dict[str, Any]]) -> None:
        self._models = value
        self._loaded = True

    def load_models(self):
        self._models = []
        self._loaded = True

        # 1. Discover Ollama models
        try:
            from library_runtime.http_client import get_json
            data = get_json(f"{self.ollama_url}/api/tags", timeout=5)
            for m in data.get("models", []) if isinstance(data, dict) else []:
                name = m.get("name", "")
                details = m.get("details", {})
                param_size = details.get("parameter_size", "")
                quant = details.get("quantization_level", "")
                ctx_len = details.get("context_length", 262144)
                size_gb = round(m.get("size", 0) / (1024**3), 2)
                caps = self._infer_ollama_capabilities(name, param_size, details.get("families", []))

                self._models.append({
                    "name": name,
                    "source": "ollama",
                    "path": f"ollama://{name}",
                    "parameter_size": param_size,
                    "quantization": quant,
                    "native_context": ctx_len,
                    "size_gb": size_gb,
                    "capabilities": caps,
                    "details": details
                })
        except Exception as e:
            log.warning("Could not reach Ollama at %s: %s", self.ollama_url, e)

        # 2. Discover explicitly configured OpenAI-compatible models.
        compatible_base = compatible_base_url()
        if compatible_base:
            headers = {}
            api_key = compatible_api_key()
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            try:
                from library_runtime.http_client import get_json
                data = get_json(f"{compatible_base}/models", timeout=5, headers=headers)
                for item in data.get("data", data.get("models", [])) if isinstance(data, dict) else []:
                    name = str(item.get("id") or item.get("name") or "").strip()
                    if not name or any(m["name"] == name and m.get("source") == "openai_compatible" for m in self._models):
                        continue
                    self._models.append({
                        "name": name,
                        "source": "openai_compatible",
                        "path": f"{compatible_base}/models",
                        "capabilities": self._infer_ollama_capabilities(name, "", []),
                        "details": item,
                    })
            except Exception as exc:
                log.warning("Could not reach configured OpenAI-compatible provider: %s", exc)

        # 3. Discover local GGUF models in Hermes directory
        model_dir = str(default_model_dir())
        if os.path.exists(model_dir):
            for root, _, files in os.walk(model_dir):
                for file in files:
                    if file.endswith(".gguf"):
                        full_path = os.path.join(root, file)
                        self._models.append({
                            "name": file,
                            "source": "local_gguf",
                            "path": full_path,
                            "capabilities": self._infer_gguf_capabilities(file)
                        })

    def _infer_ollama_capabilities(self, name: str, param_size: str, families: List[str]) -> List[str]:
        caps = ["general"]
        lower = name.lower()
        if "embed" in lower or "bge" in lower:
            return ["embedding"]
        if "lfm" in lower or "flash" in lower or "1." in param_size:
            caps.extend(["fast_inference", "routing", "distillation"])
        if "orca" in lower or "qwen" in lower or "27" in param_size or "70" in param_size:
            caps.extend(["reasoning", "synthesis", "code", "deep_analysis"])
        if "vision" in lower or "vl" in lower:
            caps.append("vision")
        return list(set(caps))

    def _infer_gguf_capabilities(self, filename: str) -> List[str]:
        caps = []
        if "Flash" in filename: caps.append("fast_inference")
        if "Qwen" in filename: caps.append("reasoning")
        if "IQ4" in filename: caps.append("balanced")
        if "mmproj" in filename: caps.append("vision")
        return caps if caps else ["general"]

    def get_model(self, name: str) -> Optional[Dict[str, Any]]:
        for m in self.models:
            if m["name"] == name:
                return m
        return None

    def get_best_model(self, requirement: str) -> Dict[str, Any]:
        for m in self.models:
            if requirement in m.get("capabilities", []):
                return m
        return self._models[0] if self._models else {"name": "unknown", "path": "unknown", "capabilities": []}

    def list_all(self) -> List[Dict[str, Any]]:
        return self.models

    def list_names(self) -> List[str]:
        """Returns all model names as a simple list (useful for dropdowns)."""
        return [m["name"] for m in self.models]

    def refresh(self) -> "ModelRegistry":
        """Re-scans Ollama and local GGUF models. Returns self for chaining."""
        self._loaded = False
        self.load_models()
        return self
