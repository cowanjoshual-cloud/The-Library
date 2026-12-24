from __future__ import annotations

from library_runtime.model_defaults import default_model
import os
import json
import re
import datetime
import math


from typing import Any, Dict, Optional


class Dataset:
    def prepare_lora_dataset(
        self,
        topic: Optional[str] = None,
        quality_threshold: float = None,
        base_model: str = default_model(),
    ) -> Dict[str, Any]:
        """
        Distills high-quality episodic folios into instruction fine-tuning datasets.

        Outputs:
          - {topic}_instruct.jsonl  (ChatML, for trl/local_studio SFTTrainer)
          - {topic}_alpaca.json     (Alpaca format, for general use)
          - lora_config_{topic}.json
          - Modelfile.{topic}       (Ollama packaging)
          - train_lora_{topic}.py   (ready-to-run local_studio training script)
        """
        threshold = quality_threshold or self.LORA_QUALITY_THRESHOLD
        print(f" [Librarian] Distilling memory into LoRA fine-tuning dataset (threshold: {threshold})...")
        folios = self._load_all_folio_data()

        # Filter by topic if specified
        if topic:
            t_lower = topic.lower()
            folios = [
                f for f in folios
                if t_lower in " ".join(f.get("tags", [])).lower()
                or t_lower in f["content"].lower()
            ]

        # Quality-filter and deduplicate
        seen_prompts = set()
        dataset_entries = []
        alpaca_entries = []
        skipped_quality = 0
        skipped_dupe = 0

        # Build a richer system prompt that captures Library identity
        system_prompt = (
            "You are The Library, an autonomous reasoning agent operating on an open, "
            "time-aware, human-readable memory graph. You respond with precision and "
            "always cite relevant context from your memory when available. "
            "Your answers are concise, factual, and grounded in your recorded experience."
        )

        for f in sorted(folios, key=lambda x: x.get("quality_score", 0.0), reverse=True):
            prompt = f.get("user_prompt", "").strip()
            synthesis = f.get("synthesis", "").strip()
            qs = f.get("quality_score", 0.0)

            if qs < threshold:
                skipped_quality += 1
                continue
            if not prompt or not synthesis or len(prompt) < 10 or len(synthesis) < 10:
                skipped_quality += 1
                continue

            # Deduplicate by prompt fingerprint (normalised)
            norm = re.sub(r"\s+", " ", prompt.lower().strip())
            if norm in seen_prompts:
                skipped_dupe += 1
                continue
            seen_prompts.add(norm)

            # Build context from recalled memory if available
            context_hint = ""
            recalled_section = re.search(
                r"## 2\..+?Recalled.*?\n+(.*?)\n\n---", f["content"], re.DOTALL
            )
            if recalled_section:
                recalled_text = recalled_section.group(1).strip()
                if "No previous memory" not in recalled_text and len(recalled_text) > 10:
                    context_hint = f"\n[Context from memory: {recalled_text[:300]}]"

            # ChatML / OpenAI JSONL format
            dataset_entries.append({
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": prompt + context_hint},
                    {"role": "assistant", "content": synthesis},
                ],
                "metadata": {
                    "folio_id": f["id"],
                    "created_at": f["created_at"],
                    "quality_score": qs,
                    "domain": f.get("tags", ["general"]),
                },
            })

            # Alpaca format
            alpaca_entries.append({
                "instruction": prompt,
                "input": context_hint.strip(),
                "output": synthesis,
            })

        topic_tag = re.sub(r"[^a-z0-9_]", "_", topic.lower()) if topic else "master_library"
        jsonl_path = os.path.join(self.datasets_dir, f"{topic_tag}_instruct.jsonl")
        alpaca_path = os.path.join(self.datasets_dir, f"{topic_tag}_alpaca.json")

        # Atomic writes
        tmp = jsonl_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as out:
            for item in dataset_entries:
                out.write(json.dumps(item) + "\n")
        os.replace(tmp, jsonl_path)

        tmp = alpaca_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as out:
            json.dump(alpaca_entries, out, indent=2)
        os.replace(tmp, alpaca_path)

        config_path = self._generate_training_config(topic_tag, len(dataset_entries), base_model)
        modelfile_path = self._generate_ollama_modelfile(topic_tag, base_model)
        script_path = self._generate_training_script(topic_tag, jsonl_path, base_model)

        print(
            f" [Librarian] LoRA dataset saved: {len(dataset_entries)} examples "
            f"({skipped_quality} below threshold, {skipped_dupe} duplicates skipped)"
        )
        return {
            "status": "success",
            "topic": topic_tag,
            "training_samples": len(dataset_entries),
            "skipped_quality": skipped_quality,
            "skipped_duplicates": skipped_dupe,
            "quality_threshold": threshold,
            "jsonl_dataset_path": jsonl_path,
            "alpaca_dataset_path": alpaca_path,
            "train_config_path": config_path,
            "modelfile_path": modelfile_path,
            "training_script_path": script_path,
        }

    def _generate_training_config(self, topic: str, sample_count: int, base_model: str) -> str:
        """Generates training parameters config for LoRA fine-tuning."""
        path = os.path.join(self.loras_dir, f"lora_config_{topic}.json")

        # Auto-scale batch size and rank based on sample count
        rank = 16 if sample_count < 500 else 32
        batch_size = 1 if sample_count < 50 else 2
        epochs = max(3, min(10, math.ceil(200 / max(sample_count, 1))))

        config = {
            "model_base": base_model,
            "task_type": "CAUSAL_LM",
            "training_framework": "local_studio",  # falls back to trl/peft if local_studio unavailable
            "lora_parameters": {
                "r": rank,
                "lora_alpha": rank * 2,
                "target_modules": ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
                "lora_dropout": 0.05,
                "bias": "none",
                "use_rslora": True,  # scaled rank normalisation for stability
            },
            "training_parameters": {
                "learning_rate": 2e-4,
                "num_train_epochs": epochs,
                "per_device_train_batch_size": batch_size,
                "gradient_accumulation_steps": max(1, 4 // batch_size),
                "warmup_ratio": 0.05,
                "lr_scheduler_type": "cosine",
                "fp16": False,
                "bf16": True,  # Ampere+ GPUs
                "optim": "adamw_8bit",
                "dataset_samples": sample_count,
                "max_seq_length": 2048,
                "dataset_format": "chatml",
                "output_adapter_path": os.path.join(self.weights_dir, f"{topic}_lora"),
            },
            "dataset": {
                "jsonl_path": os.path.join(self.datasets_dir, f"{topic}_instruct.jsonl"),
                "split": "train",
                "test_size": 0.0,
            },
        }
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2)
        os.replace(tmp, path)
        return path

    def _generate_ollama_modelfile(self, topic: str, base_model: str) -> str:
        """Generates an Ollama Modelfile to package the fine-tuned adapter."""
        path = os.path.join(self.loras_dir, f"Modelfile.{topic}")
        adapter_path = os.path.join(self.weights_dir, f"{topic}_lora")
        content = (
            f"# Ollama Modelfile for The Library ({topic} LoRA)\n"
            f"# Generated by TheLibrarian on {datetime.datetime.now().strftime('%Y-%m-%d %H:%M')}\n\n"
            f"FROM {base_model}\n\n"
            f"# Path to the distilled LoRA adapter weights directory\n"
            f"# Run: ollama create library-{topic.replace('_', '-')} -f {path}\n"
            f"ADAPTER {adapter_path}\n\n"
            f"PARAMETER temperature 0.15\n"
            f"PARAMETER top_p 0.9\n"
            f"PARAMETER repeat_penalty 1.1\n"
            f"PARAMETER stop \"<|im_end|>\"\n"
            f"PARAMETER stop \"<|im_start|>\"\n\n"
            f"SYSTEM \"\"\"\n"
            f"You are The Library, an autonomous reasoning agent operating on an open,\n"
            f"time-aware, human-readable memory graph. Your responses are grounded in\n"
            f"your recorded episodic experience. You internalize patterns from your\n"
            f"persistent folios and apply them with precision and transparency.\n"
            f"\"\"\"\n"
        )
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(content)
        os.replace(tmp, path)
        return path
