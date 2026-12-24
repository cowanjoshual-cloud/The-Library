"""Build before replacing either a live panel file or the running instance."""
import inspect
import os
from pathlib import Path
import tempfile
import threading
from library_runtime import hot_panels
_lock = threading.RLock()


def editable(lib, pid):
    obj = lib.panel_registry.get(pid)
    if obj is None:
        return None
    cls = type(obj)
    if not cls.__module__.startswith("library_parts.panel_"):
        return None
    init = {"memory": "memory", "gateway": "gateway", "registry": "registry",
            "document_rag": "document_rag", "panel_id": "panel_id"}
    fields = list(inspect.signature(cls).parameters)
    if not all(k in init for k in fields):
        return None
    args = ", ".join(f"{k}={init[k]}" for k in fields)
    return (inspect.getsource(inspect.getmodule(cls)).replace("from .panel_base", "from library_runtime.panels") +
            f"\n\ndef build(registry, gateway, memory, panel_id):\n    return {cls.__name__}({args})\n")


def install(lib, pid, code, apply=True):
    if not pid.isidentifier():
        return {"ok": False, "error": "Use a Python identifier for panel_id"}
    path = Path(hot_panels.live_path(pid))
    with _lock:
        try:
            ns = {"__file__": str(path), "__name__": "live_" + pid, "document_rag": lib.document_rag}
            compiled = compile(code, str(path), "exec")
            if apply:
                exec(compiled, ns)
                inst = ns["build"](lib.model_registry, lib.gateway, lib.memory, pid)
                if inst.id != pid or not callable(inst.execute):
                    raise ValueError("Panel ID or execute method mismatch")
                old = lib.panel_registry.get(pid)
                if getattr(old, "model_name", None):
                    inst.model_name = old.model_name
            with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as f:
                f.write(code)
            os.replace(f.name, path)
            if apply:
                lib.panel_registry.register(inst)
            lib.document_rag.index_file(str(path), force=True)
            return {"ok": True, "applied": apply, "panel": pid}
        except Exception as exc:
            return {"ok": False, "applied": False, "error": str(exc)}
