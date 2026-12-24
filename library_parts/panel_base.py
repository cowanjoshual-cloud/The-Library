from typing import Any, Dict, List, Optional


class BasePanel:
    """Base class for all decoupled panels in The Library.

    Subclass `execute()` is auto-wrapped at class-definition time to log every
    run (input, output, duration, status) to the activity log so the GUI can
    show what each panel is doing and what it has done.
    """
    # The Library facade — attached at startup when the panel needs the brain
    # chain (e.g. the Letterbox composing a reply). None for standalone use.
    lib: Any = None

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        if "execute" in cls.__dict__:
            _orig = cls.__dict__["execute"]
            if not getattr(_orig, "_activity_wrapped", False):
                def make(orig):
                    def execute(self, input_data, context=None):
                        from library_runtime import activity
                        import time as _t
                        activity.set_live(self.id, "running")
                        t0 = _t.time()
                        try:
                            out = orig(self, input_data, context)
                            status = "error" if isinstance(out, dict) and out.get("status") == "error" else "success"
                            activity.log_run(self.id, (context or {}).get("caller", "direct"), input_data, out,
                                             int((_t.time() - t0) * 1000), status)
                            return out
                        except Exception as e:
                            activity.log_run(self.id, (context or {}).get("caller", "direct"), input_data,
                                             {"error": str(e)}, int((_t.time() - t0) * 1000), "error")
                            raise
                        finally:
                            activity.set_live(self.id, "idle")
                    execute._activity_wrapped = True
                    return execute
                cls.execute = make(_orig)

    def __init__(
        self,
        panel_id: str,
        name: str,
        description: str,
        capabilities: Optional[List[str]] = None
    ):
        self.id = panel_id
        self.name = name
        self.description = description
        self.capabilities = capabilities or []
        # Declarative mini-agent contract (REDESIGN L1). Set by
        # PanelRegistry.register() via ManifestRegistry; None until registered.
        self.manifest = None

    def execute(self, input_data: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        raise NotImplementedError("Subclasses must implement execute()")

    def modify(self, **updates):
        """Allows modifying panel configuration dynamically at runtime."""
        for k, v in updates.items():
            if hasattr(self, k):
                setattr(self, k, v)
            elif hasattr(self, "config") and isinstance(self.config, dict):
                self.config[k] = v

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "capabilities": self.capabilities,
            "manifest": self.manifest.to_dict() if self.manifest is not None else None,
        }

    def __repr__(self) -> str:
        return f"<{self.__class__.__name__} id={self.id!r}>"
