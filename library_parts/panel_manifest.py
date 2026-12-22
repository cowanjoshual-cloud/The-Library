"""Panel mini-agent contract (REDESIGN L1, 2026-12-19).

Every panel in The Library declares a PanelManifest: its single task, the
gateway actions it may call, its model assignment, and how it participates
in route folios. The manifest is the declarative source of truth for the
panel contract:

- ``PanelRegistry.register()`` loads a manifest for every panel (explicit
  ``MANIFEST`` class attribute when the panel declares one, otherwise a
  baseline derived from its declared capabilities plus the gateway's
  historical grants) and grants gateway permissions from ``manifest.scope``.
- ``ToolGateway`` enforces task scope at dispatch: an action outside the
  panel's declared scope is refused (``ScopeViolation``) when
  ``enforce_scope`` is set, or recorded as a deviation when it is not.
- The orchestrator (L2) reads manifests to route requests and assign models.

Operator's design law (2026-12-19): panels are stand-alone "mini agents" that
can only do that panel's specific task; built-ins are enforced, user-made
(hot/custom) panels are observe-only so modularity never straitjackets the
operator. Scope is a task boundary, independent of filesystem openness
(``LIBRARY_OPEN_ACCESS``): open access widens what an action may touch, the
manifest narrows which actions a panel may call at all.
"""

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

# Modules whose panel classes are built-ins (enforced by default).
BUILTIN_MODULE_PREFIXES = ("library_parts.panel_", "soul")


def _is_builtin(panel: Any) -> bool:
    """Built-in = a panel class from library_parts/panel_*.py or soul.py,
    and not a CustomPanel (the operator's arbitrary-code panel is open)."""
    from library_parts.panel_custom import CustomPanel  # local import: no cycle
    if isinstance(panel, CustomPanel):
        return False
    module = type(panel).__module__ or ""
    return module.startswith(BUILTIN_MODULE_PREFIXES)


@dataclass
class PanelManifest:
    """The declarative contract of one panel."""

    panel_id: str
    task: str = ""                          # one line: the single task this panel does
    scope: List[str] = field(default_factory=list)  # gateway actions allowed ("*" = all)
    model: Optional[str] = None            # declared model assignment (None = resolve by role)
    role: Optional[str] = None             # resolver role used when model is None
    folio_role: str = "worker"             # worker | core | librarian | memory | council | ...
    enforce_scope: bool = True             # False = observe-only (deviations logged, calls pass)
    standalone: bool = True                # panel can be constructed and run outside the app
    version: int = 1

    def allows(self, action: str) -> bool:
        return "*" in self.scope or action in self.scope

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def baseline(cls, panel: Any, historical: Optional[List[str]] = None) -> "PanelManifest":
        """Manifest derived from a panel's declared capabilities plus the
        gateway's historical grants for that panel id, so nothing that works
        today is cut off on day one. Enforced only for built-in panels."""
        caps = list(getattr(panel, "capabilities", []) or [])
        scope = sorted(set(caps) | set(historical or ()))
        return cls(
            panel_id=panel.id,
            task=getattr(panel, "description", "") or panel.id,
            scope=scope,
            model=getattr(panel, "model_name", None),
            folio_role=getattr(panel, "folio_role", "worker"),
            enforce_scope=_is_builtin(panel),
        )


class ManifestRegistry:
    """Holds every panel's manifest. Built-ins load via baseline or explicit
    MANIFEST; hot/custom panels are observe-only. Records scope deviations
    for observability (the GUI and folios can surface them)."""

    def __init__(self):
        self._manifests: Dict[str, PanelManifest] = {}
        self.deviations: List[Dict[str, Any]] = []  # bounded, newest last

    def load(self, panel: Any, historical: Optional[List[str]] = None) -> PanelManifest:
        """Load (or refresh) the manifest for a panel and attach it to it."""
        manifest = getattr(type(panel), "MANIFEST", None)
        if manifest is None:
            manifest = PanelManifest.baseline(panel, historical)
        elif manifest.panel_id != panel.id:
            # A copied/reused manifest: keep its fields, correct the identity.
            manifest = PanelManifest(**{**manifest.to_dict(), "panel_id": panel.id})
        self._manifests[panel.id] = manifest
        panel.manifest = manifest
        return manifest

    def add(self, manifest: PanelManifest) -> None:
        """Register a manifest for a virtual panel id (e.g. library_core)."""
        self._manifests[manifest.panel_id] = manifest

    def get(self, panel_id: str) -> Optional[PanelManifest]:
        return self._manifests.get(panel_id)

    def all(self) -> Dict[str, PanelManifest]:
        return dict(self._manifests)

    def check(self, panel_id: str, action: str) -> bool:
        """True = the action is inside the panel's declared scope. Out-of-scope
        calls are recorded as deviations (bounded to the newest 200)."""
        manifest = self._manifests.get(panel_id)
        if manifest is None or manifest.allows(action):
            return True
        self.deviations.append({
            "panel_id": panel_id,
            "action": action,
            "task": manifest.task,
            "scope": manifest.scope,
            "enforced": manifest.enforce_scope,
        })
        del self.deviations[:-200]
        return False
