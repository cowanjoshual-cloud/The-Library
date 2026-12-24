import os
from typing import List, Dict, Any

class LoRAManager:
    """Manages and selects LoRA weights based on context-specific requirements."""
    def __init__(self, base_dir: str = None):
        home = os.path.abspath(base_dir or os.environ.get("LIBRARY_HOME") or os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        self.lora_dir = os.path.join(home, "loras")
        if not os.path.exists(self.lora_dir):
            os.makedirs(self.lora_dir, exist_ok=True)
        
        # Registry of loaded LoRAs with their associated 'tags'
        self.registry = {}
        self.refresh_registry()

    def refresh_registry(self):
        """Scans the lora directory and loads metadata for available weights."""
        self.registry = {}
        for filename in os.listdir(self.lora_dir):
            if filename.endswith(".bin") or filename.endswith(".pt"):
                name = filename.split(".")[0]
                # Simple tag inference based on name
                tags = []
                if "coding" in name.lower(): tags.append("code")
                if "legal" in name.lower(): tags.append("legal")
                if "creative" in name.lower(): tags.append("creative")
                
                self.registry[name] = {
                    "path": os.path.join(self.lora_dir, filename),
                    "tags": tags
                }

    def select_lora(self, required_tags: List[str]) -> str:
        """Returns the best matching LoRA path or 'default'."""
        for name, data in self.registry.items():
            if all(tag in data["tags"] for tag in required_tags):
                return data["path"]
        
        return "default_weights"

    def prepare_training_batch(self, memory_nodes: List[Dict[str, Any]]) -> List[str]:
        """Example method to extract content for fine-tuning."""
        # This would be used by the Library to generate new LoRAs
        return [node["content"] for node in memory_nodes]
