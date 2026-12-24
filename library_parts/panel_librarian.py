from typing import Any, Dict, Optional


from library_runtime.gateway import ToolGateway


from .panel_base import BasePanel
from .panel_manifest import PanelManifest

class LibrarianPanel(BasePanel):
    """
    The Librarian Panel:
    Autonomous memory consolidation, thematic synthesis into library/knowledge/,
    and LoRA dataset preparation.
    """
    # REDESIGN L1: the Librarian is Operator's stand-alone agent with full access
    # (computer, internet, library tools) — unrestricted scope by design.
    MANIFEST = PanelManifest(
        panel_id="librarian",
        task="Librarian — stand-alone agent: research, memory consolidation, synthesis, and user assistance with full library access",
        scope=["*"], folio_role="librarian", enforce_scope=True, standalone=True,
    )

    def __init__(self, memory, gateway: ToolGateway):
        super().__init__(
            panel_id="librarian",
            name="The Librarian Consolidation Panel",
            description="Performs autonomous memory consolidation, topic synthesis into library/knowledge/, and LoRA dataset preparation.",
            capabilities=["memory_consolidation", "knowledge_synthesis", "lora_preparation"]
        )
        self.memory = memory
        self.gateway = gateway
        from librarian import TheLibrarian
        self.librarian = TheLibrarian(memory=memory, gateway=gateway)

    def execute(self, input_data: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        action = input_data.get("action", "consolidate")
        topic = input_data.get("topic")

        if action in ["consolidate", "consolidate_memory"]:
            res = self.librarian.consolidate_memory()
            res["result"] = (
                f"Consolidated {res.get('total_folios_analyzed', 0)} folios into "
                f"{res.get('topics_synthesized', 0)} master knowledge articles."
            )
            functioning = f"The Librarian consolidated {res.get('total_folios_analyzed', 0)} folios into {res.get('topics_synthesized', 0)} master knowledge articles."
            return {"origin": "librarian", "status": "success", "data": res, "functioning": functioning}
        elif action in ["prepare_lora", "lora_dataset"]:
            res = self.librarian.prepare_lora_dataset(topic=topic)
            res["result"] = (
                f"Prepared LoRA dataset with {res.get('training_samples', 0)} instruction examples "
                f"(topic: {res.get('topic')})."
            )
            functioning = f"The Librarian extracted {res.get('training_samples', 0)} instruction examples into LoRA dataset for topic '{res.get('topic')}'."
            return {"origin": "librarian", "status": "success", "data": res, "functioning": functioning}
        else:
            res = self.librarian.get_memory_status()
            res["result"] = (
                f"Folios: {res.get('total_interaction_folios', 0)} | "
                f"Knowledge articles: {res.get('consolidated_knowledge_articles', 0)} | "
                f"Avg quality: {res.get('average_quality_score', 0):.2f}"
            )
            functioning = f"The Librarian compiled memory metrics across {res.get('total_interaction_folios', 0)} folios."
            return {"origin": "librarian", "status": "success", "data": res, "functioning": functioning}
