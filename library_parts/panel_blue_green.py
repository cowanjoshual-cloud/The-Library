"""Additive upgrade workflow; ordinary host tools keep their existing access."""
from pathlib import Path
import os

from library_runtime.blue_green import SOURCE_ROOT, UpgradeManager, run_action

from .panel_base import BasePanel


class BlueGreenPanel(BasePanel):
    def __init__(self, memory=None):
        super().__init__("blue_green", "Blue/Green Self-Upgrade",
                         "Rehearse isolated core changes and deliberately stage a next-launch release.",
                         ["source_upgrade"])
        storage = getattr(memory, "storage_dir", None) or Path(os.environ.get("LIBRARY_HOME") or SOURCE_ROOT) / "library"
        self._upgrade = UpgradeManager(SOURCE_ROOT, storage)

    def execute(self, input_data, context=None):
        args = dict(input_data or {})
        if (context or {}).get("caller") == "gui":
            args.pop("input", None)  # generic panel editor's JSON text wrapper
        return run_action(self._upgrade, args.pop("action", "status"), args)
