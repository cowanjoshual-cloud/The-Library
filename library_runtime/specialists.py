"""Each specialist is registered like a regular panel and uses its own model."""
from panels import BasePanel
from .models import ask

ROLES = {
    "coding": "Edit and test code or propose a live appearance change.",
    "research": "Find original sources and verify claims against their actual contents.",
    "systems": "Inspect or operate the host directly with shell, files, Python or web.",
    "archivist": "Recall sources, organize pages, consolidate knowledge and test retrieval.",
    "reviewer": "Independently cross-check evidence. Look for missing tests and contradictions.",
}

TOOLS = """Return JSON with one tool and args. Never invent output. Supported forms:
web_fetch_page {url}, web_search {query}, papers {query}, terminal_execute {command,cwd?,timeout?},
file_list {path}, file_read {path}, file_write {path,content}, code_execute {code},
trial {code} for isolated calculations, system_info {}, memory {action:recall|search_documents|refresh,query},
self_modifier {action:read_source|apply_patch|write_source,path,old?,new?,content?},
mesh {target,task} to delegate a requested peer task, consolidate {}, archive_cold {}, evaluate {}, model_catalog {}, assessment {finding} for a reasoned cross-check only,
appearance {accent?,background?,panel?,text?,chatSize?,buttonSize?,inputSize?} for live styling.
Use #rrggbb hex colors and integer pixel sizes. For a color/font change choose appearance.
hotload {panel_id,code} builds and installs a live Python panel. For any other registered panel use its id and native arguments. Example:
{"tool":"file_read","args":{"path":"LIBRARIAN_SOUL.md"}}"""


class Specialist(BasePanel):
    def __init__(self, lib, role, model):
        super().__init__(role, role.title(), ROLES[role], ["ai_completion", "tool_selection"])
        self.lib, self.model_name = lib, model

    def execute(self, input_data, context=None):
        input_data = dict(input_data)
        input_data.setdefault("brief", input_data.get("input") or input_data.get("prompt") or "")
        prompt = (f"You are the {self.id} panel. {self.description}\n{TOOLS}\n"
                  + input_data["brief"] + "\nChoose the single next concrete action. JSON only.")
        if self.id == "reviewer":
            prompt = ("Check the evidence independently. Return only JSON "
                      '{"tool":"assessment","args":{"finding":"specific support or contradiction"}}. '
                      "Do not claim to have run tools.\n" + input_data["brief"][:850] +
                      "\n" + input_data["brief"][-1250:])
        return ask(self.lib, self.model_name, prompt, 1000 if self.id == "coding" else 320)


def register(lib):
    import json
    from .models import ROOT, assigned
    path = ROOT / "config/panel_models.json"
    saved = json.loads(path.read_text()) if path.exists() else {}
    for role in ROLES:
        if lib.panel_registry.has_panel(role):
            continue
        model = saved.get(role) or assigned(role)
        lib.panel_registry.register(Specialist(lib, role, model))
