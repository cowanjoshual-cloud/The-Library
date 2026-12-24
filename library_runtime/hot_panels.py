"""Hot-reloadable panel code.

Each panel's editable source is stored in live_panels/<panel_id>.py. When present, the
registry swaps the panel's running instance to the loaded one on save, and the next
run picks up the new behaviour without restarting the server.

Live modules must define a ``build(registry, gateway, memory, panel_id)`` factory
returning a BasePanel instance. Starter template shown by the GUI editor.
"""
import importlib.util
import os
import sys
import traceback

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # repo root; this module lives in library_runtime/
PACKAGED_DIR = os.path.join(HERE, "live_panels")
LIVE_DIR = os.environ.get("LIBRARY_LIVE_DIR") or PACKAGED_DIR


def live_path(panel_id):
    os.makedirs(LIVE_DIR, exist_ok=True)
    return os.path.join(LIVE_DIR, f"{panel_id}.py")


def exists(panel_id):
    return os.path.exists(live_path(panel_id))


def read_source(panel_id):
    p = live_path(panel_id)
    if os.path.exists(p):
        return open(p, encoding="utf-8").read()
    return None


def compile_validate(code: str):
    """Return (ok, error_message)."""
    try:
        compile(code, "<live>", "exec")
    except SyntaxError as e:
        return False, f"SyntaxError at line {e.lineno}: {e.msg}"
    except Exception as e:
        return False, f"Compile error: {e}"
    return True, None


def load_module(panel_id: str, namespace_ctx: dict, source_dir=None):
    """Load (or reload) an existing live_panels/<panel_id>.py and build its panel.

    Returns (instance, None) or (None, error). Reload-safe: repeated calls re-exec
    the module fresh (importlib reload semantics).
    """
    path = os.path.join(source_dir or LIVE_DIR, f"{panel_id}.py")
    if not os.path.exists(path):
        return None, f"no live source for '{panel_id}'"
    mod_name = f"live_{panel_id}"
    try:
        spec = importlib.util.spec_from_file_location(mod_name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = module
        ns = module.__dict__
        ns.update(namespace_ctx)
        spec.loader.exec_module(module)
    except Exception as e:
        sys.modules.pop(mod_name, None)
        return None, f"Import error: {str(e)[:400]}\n{traceback.format_exc()[-400:]}"
    build = getattr(module, "build", None)
    if build is None:
        return None, "Live module must define a `build(registry, gateway, memory, panel_id)` factory."
    try:
        inst = build(namespace_ctx["registry"], namespace_ctx.get("gateway"), namespace_ctx.get("memory"), panel_id)
    except Exception as e:
        return None, f"Build error: {str(e)[:400]}\n{traceback.format_exc()[-400:]}"
    return inst, None


def load_all(registry, namespace_ctx: dict):
    """Startup hook: re-apply every live_panels/<panel_id>.py into the registry.

    Called by PanelRegistry after construction so hot-reloaded panels survive
    a server restart. Panels that fail to load are reported and skipped (the
    static class stays active).
    """
    applied = []
    failed = []
    import json as _json
    import logging
    from library_runtime.local_config import config_path
    models_file = config_path("models.json")
    saved_models = {}
    try:
        if os.path.exists(models_file):
            with open(models_file) as fh:
                _data = _json.load(fh)
            _panels = _data.get("panels", {}) if isinstance(_data, dict) else {}
            saved_models = {k: v for k, v in _panels.items() if isinstance(v, str)} \
                if isinstance(_panels, dict) else {}
    except Exception:
        logging.getLogger(__name__).warning(
            "could not read saved panel models from %s; hot panels keep defaults",
            models_file, exc_info=True)
    candidates = {}
    for source_dir in dict.fromkeys((PACKAGED_DIR, LIVE_DIR)):
        if not os.path.isdir(source_dir):
            continue
        for fname in sorted(os.listdir(source_dir)):
            pid = fname[:-3]
            if not fname.endswith(".py") or not pid.isidentifier():
                continue
            if source_dir != PACKAGED_DIR and registry.is_core_panel(pid):
                continue
            candidates[pid] = source_dir
    for pid, source_dir in sorted(candidates.items()):
        inst, err = load_module(pid, namespace_ctx, source_dir)
        if err:
            failed.append({"panel_id": pid, "error": err})
            continue
        if pid in registry._panels:
            old_model = getattr(registry._panels[pid], "model_name", None)
        else:
            old_model = None
        registry._panels[pid] = inst
        for cap in getattr(inst, "capabilities", []) or []:
            registry.gateway.grant_permission(pid, cap)
        # Mini-agent contract (REDESIGN L1): hot panels load a manifest too
        # (observe-only), so every panel in the registry has one.
        if hasattr(registry, "attach_manifest"):
            try:
                registry.attach_manifest(inst)
            except Exception:
                logging.getLogger(__name__).warning(
                    "manifest load failed for hot panel %s", pid, exc_info=True)
        model = saved_models.get(pid, old_model)
        if model is not None and hasattr(inst, "model_name"):
            inst.model_name = model
        applied.append(pid)
    return {"applied": applied, "failed": failed}


def apply(panel_id: str, code: str, namespace_ctx: dict):
    """Write code, load it, build the panel instance, return (instance, None) or (None, error)."""
    ok, err = compile_validate(code)
    if not ok:
        return None, err
    path = live_path(panel_id)
    os.makedirs(LIVE_DIR, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(code)
    try:
        mod_name = f"live_{panel_id}"
        spec = importlib.util.spec_from_file_location(mod_name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = module
        # Seed namespace before exec
        ns = module.__dict__
        ns.update(namespace_ctx)
        spec.loader.exec_module(module)
    except Exception as e:
        return None, f"Import error: {str(e)[:400]}\n{traceback.format_exc()[-400:]}"
    build = getattr(module, "build", None)
    if build is None:
        return None, "Live module must define a `build(registry, gateway, memory, panel_id)` factory."
    try:
        inst = build(namespace_ctx["registry"], namespace_ctx.get("gateway"), namespace_ctx.get("memory"), panel_id)
    except Exception as e:
        return None, f"Build error: {str(e)[:400]}\n{traceback.format_exc()[-400:]}"
    return inst, None


def template(panel_id: str, name: str, description: str, capabilities):
    caps = capabilities or []
    return (
        "from library_runtime.panels import BasePanel\n\n"
        "\n"
        "def build(registry, gateway, memory, panel_id):\n"
        f'    class LivePanel(BasePanel):\n'
        f'        def __init__(self):\n'
        f'            super().__init__(panel_id={panel_id!r}, name={name!r}, \\\n'
        f'                             description={description!r}, \\\n'
        f'                             capabilities={caps!r})\n'
        f'            self.registry = registry\n'
        f'            self.gateway = gateway\n'
        f'            self.model_name = None\n'
        "\n"
        "        def execute(self, input_data, context=None):\n"
        '            val = input_data.get("input") or input_data.get("query") or input_data.get("prompt") or input_data\n'
        '            msg = f"Live panel \'{panel_id}\' executed for: {val}"\n'
        '            return {\n'
        f'                "origin": {panel_id!r},\n'
        '                "status": "success",\n'
        '                "result": msg,\n'
        '                "data": {"result": msg, "input": input_data},\n'
        '                "functioning": "Live hot-reloaded panel"\n'
        '            }\n'
        "\n"
        "    return LivePanel()\n"
    )


def remove(panel_id: str) -> bool:
    """Removes the live panel file from live_panels/ directory if it exists."""
    p = live_path(panel_id)
    if os.path.exists(p):
        try:
            os.remove(p)
            return True
        except Exception:
            pass
    return False


def create_or_update(panel_id: str, name: str, description: str, capabilities, code: str = None, namespace_ctx: dict = None):
    """Creates or updates a hot-reloadable panel, compiling and activating it immediately."""
    if not code:
        code = template(panel_id, name, description, capabilities)
    ctx = namespace_ctx or {}
    return apply(panel_id, code, ctx)

