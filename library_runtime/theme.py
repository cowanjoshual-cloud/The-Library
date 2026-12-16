"""A coding panel stages a live style change. The Librarian commits after review."""
import json
import re
from pathlib import Path

DEFAULT = {"accent": "#5b8cff", "background": "#0b0d12", "text": "#e6e8ee",
           "panel": "#13161e", "chatSize": 14, "buttonSize": 14, "inputSize": 14}


def validate(changes):
    if not isinstance(changes, dict) or not changes:
        raise ValueError("Provide at least one style field")
    for key, value in changes.items():
        if key not in DEFAULT:
            raise ValueError("Unknown style property " + key)
        if key.endswith("Size"):
            if type(value) != int or not 8 <= value <= 96:
                raise ValueError("Use an integer size in pixels from 8 through 96")
        elif not re.fullmatch(r"#[0-9a-fA-F]{6}", str(value)):
            raise ValueError("Use a six-digit hex color")
    return changes


class Theme:
    def __init__(self, lib):
        self.path = Path(lib.base_dir) / "library" / "appearance.json"
        self.pending = {}

    def read(self):
        if not self.path.exists():
            return dict(DEFAULT)
        return {**DEFAULT, **validate(json.loads(self.path.read_text()))}

    def stage(self, changes):
        self.pending = {**self.pending, **validate(changes)}
        return {"before": self.read(), "proposed": {**self.read(), **self.pending}}

    def publish(self):
        if not self.pending:
            return {}
        merged = {**self.read(), **self.pending}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(merged, indent=2))
        tmp.replace(self.path)
        if self.read() != merged:
            raise IOError("Style verification failed")
        return merged


def appearance_request(text):
    text = text.lower()
    style = re.search(r"\b(accent|theme|background|chat|font|button|input|interface|ui|text size)\b", text)
    change = re.search(r"\b(make|set|change|increase|decrease|resize|enlarge|turn|bigger|smaller)\b", text)
    value = re.search(r"#[a-f0-9]{6}|\d+\s*(px|pixels)|\b(colou?r|size|bigger|larger|smaller|font|red|blue|green|orange|purple|pink|yellow|black|white|teal)\b", text)
    return bool(style and change and value and not text.startswith("idle initiative"))


def propose(book, theme, panel, task):
    from .models import ask
    from .context import compact
    prompt = ("You are the coding panel. Return ONLY a flat JSON object with changed appearance fields. "
              "Use #rrggbb hex and integer pixel sizes. Allowed keys exactly as in current settings. "
              "Do not emit CSS or code. Current: " + compact(theme.read(), 400) +
              "\nRequest: " + book.entry.user_prompt + "\nAssignment: " + task)
    return ask(book.lib, panel.model_name, prompt, 150)
