from typing import Any, Dict, List, Optional
import logging
import os
import json
from gateway import ToolGateway
from model_registry import ModelRegistry

from library_parts.panel_base import BasePanel
from library_parts.panel_prompt_optimizer import PromptOptimizerPanel
from library_parts.panel_search import SearchPanel
from library_parts.panel_code_runner import CodeRunnerPanel
from library_parts.panel_file_system import FileSystemPanel
from library_parts.panel_web_reader import WebReaderPanel
from library_parts.panel_model_selection import ModelSelectionPanel
from library_parts.panel_model_check import ModelCheckPanel
from library_parts.panel_expedition import ExpeditionPanel
# Re-exported: main.py constructs CustomPanel via panels (public surface
# of this module — ruff F401 would wrongly strip it; see pyproject).
from library_parts.panel_custom import CustomPanel  # noqa: F401
from library_parts.panel_librarian import LibrarianPanel
from library_parts.panel_router import RouterPanel
from library_parts.panel_computer_use import ComputerUsePanel
from library_parts.panel_terminal import TerminalPanel
from library_parts.panel_records import RecordsPanel
from library_parts.panel_memory import MemoryPanel
from library_parts.panel_blue_green import BlueGreenPanel
from library_parts.panel_letters import LettersPanel
from library_runtime.blue_green import CORE_UPGRADE
from library_runtime.local_config import config_path


class PanelRegistry:
    """
    Dynamic Registry of Panels for The Library.
    Panels can be registered, modified, hotloaded, and made on the fly from within the program.
    """
    def __init__(self, registry: ModelRegistry, gateway: ToolGateway, memory: Any = None, document_rag=None):
        self.model_registry = registry
        self.gateway = gateway
        self.memory = memory
        self.document_rag = document_rag
        self._panels: Dict[str, BasePanel] = {}
        self.routing_trace: List[Dict[str, Any]] = []

        # Register default core functional panels
        self.register(PromptOptimizerPanel(self.model_registry, self.gateway, memory=self.memory, document_rag=self.document_rag))
        self.register(SearchPanel(self.model_registry, self.gateway))
        self.register(CodeRunnerPanel(self.model_registry, self.gateway))
        self.register(TerminalPanel(self.model_registry, self.gateway))
        self.register(FileSystemPanel(self.model_registry, self.gateway))
        self.register(WebReaderPanel(self.model_registry, self.gateway))
        from library_parts.panel_camofox import CamofoxReaderPanel
        camofox_reader = CamofoxReaderPanel.configured()
        if camofox_reader is not None:
            self.register(camofox_reader)
        self.register(ModelSelectionPanel(self.model_registry))
        self.register(ModelCheckPanel(self.memory, self.gateway))
        self.register(ExpeditionPanel(self.memory, self.gateway))
        self.register(ComputerUsePanel(self.model_registry, self.gateway))

        if self.memory:
            self.register(LibrarianPanel(self.memory, self.gateway))
            self.register(RecordsPanel(self.memory, self.gateway))
            self.register(MemoryPanel(self.memory, self.gateway, document_rag=self.document_rag))
            from soul import SoulPanel
            self.register(SoulPanel(os.path.dirname(os.path.abspath(__file__)), self.memory, document_rag=self.document_rag))
        self.register(RouterPanel(self, self.gateway))
        self.register(BlueGreenPanel(memory=self.memory))
        self.register(LettersPanel(self.memory, self.gateway))
        from library_parts.panel_gpu import GpuPanel
        self.register(GpuPanel(self.memory, self.gateway))
        from library_parts.panel_voice import VoicePanel
        self.register(VoicePanel(self.memory, self.gateway))
        self._core_ids = frozenset(self._panels) | {
            "self_modifier", "coding", "research", "systems", "archivist", "reviewer",
        }

        # Hot-load any custom live panels created on the fly in live_panels/
        try:
            import hot_panels
            ctx = {"registry": self.model_registry, "gateway": self.gateway, "memory": self.memory, "document_rag": self.document_rag}
            hot_panels.load_all(self, ctx)
        except Exception:
            logging.getLogger(__name__).warning(
                "hot panel loading failed; built-in panels only", exc_info=True)

        # Restore persisted panel model selections (config/models.json "panels")
        try:
            _f = config_path("models.json")
            if os.path.exists(_f):
                with open(_f) as fh:
                    _data = json.load(fh)
                _saved = _data.get("panels", {}) if isinstance(_data, dict) else {}
                if not isinstance(_saved, dict):
                    _saved = {}
                from model_defaults import compatible_base_url, list_models
                available = set(list_models()) if compatible_base_url() else None
                for pid, m in _saved.items():
                    if not isinstance(m, str):
                        continue
                    if available is not None and m not in available:
                        continue
                    if pid in self._panels and hasattr(self._panels[pid], "model_name"):
                        self._panels[pid].model_name = m
        except Exception:
            pass

    def is_core_panel(self, panel_id: str) -> bool:
        return panel_id in self._core_ids

    def create_panel(self, panel_id: str, name: str = "", description: str = "", capabilities: List[str] = None, code: str = None):
        """Creates or hotloads a non-core extension."""
        if self.is_core_panel(panel_id):
            return None, CORE_UPGRADE
        import hot_panels
        ctx = {"registry": self.model_registry, "gateway": self.gateway, "memory": self.memory, "document_rag": self.document_rag}
        inst, err = hot_panels.create_or_update(
            panel_id=panel_id,
            name=name or panel_id,
            description=description or f"Hotloaded panel '{panel_id}'",
            capabilities=capabilities or [],
            code=code,
            namespace_ctx=ctx
        )
        if inst:
            self.register(inst)
            return inst, None
        return None, err

    def register(self, panel: BasePanel):
        """Adds a panel to the registry."""
        self._panels[panel.id] = panel
        for cap in panel.capabilities:
            self.gateway.grant_permission(panel.id, cap)
        if os.environ.get("LIBRARY_DEBUG"):
            print(f" [PanelRegistry] Registered panel: '{panel.name}' (`{panel.id}`)")

    def modify(self, panel_id: str, **updates) -> bool:
        """Modifies an existing panel dynamically."""
        if panel_id in self._panels:
            self._panels[panel_id].modify(**updates)
            print(f" [PanelRegistry] Modified panel: `{panel_id}` with {updates}")
            return True
        return False

    def remove(self, panel_id: str) -> bool:
        """Removes a panel from the registry."""
        if panel_id in self._panels:
            del self._panels[panel_id]
            print(f" [PanelRegistry] Removed panel: `{panel_id}`")
            return True
        return False

    def get(self, panel_id: str) -> Optional[BasePanel]:
        return self._panels.get(panel_id)

    def list_panels(self) -> List[Dict[str, Any]]:
        return [p.to_dict() for p in self._panels.values()]

    def has_panel(self, panel_id: str) -> bool:
        return panel_id in self._panels
