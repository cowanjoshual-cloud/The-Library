"""Secret redaction for folios, panel traces, and journal-bound prints.

Narrow, pattern-based: obvious credential shapes only. This is not a
general-purpose scrubber; it keeps keys/tokens that tools happen to read
from being copied into permanent folio Markdown/JSON or the service
journal, while leaving ordinary content untouched.

This pattern list is canonical: the Node/web lane mirrors it in
``src/redaction.ts``. Keep the two files in sync when adding shapes.
"""
from __future__ import annotations

import re
from typing import Any

_PATTERNS = [
    (re.compile(r"sk-(?:ant-|proj-)?[A-Za-z0-9_-]{16,}"), "sk-[REDACTED]"),
    (re.compile(r"(?:ghp|gho|ghu|ghs|github_pat)_[A-Za-z0-9_]{16,}"), "[REDACTED]"),
    (re.compile(r"AKIA[A-Z0-9]{16}"), "[REDACTED]"),
    (re.compile(r"AIza[A-Za-z0-9_-]{16,}"), "[REDACTED]"),
    (re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), "[REDACTED]"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-+/=]{12,}"), "Bearer [REDACTED]"),
    (re.compile(r"(?i)\b(api[_-]?key|apikey|secret|access[_-]?token|auth[_-]?token|password|passwd)\b\s*[:=]\s*[\"']?[^\s\"',}]{8,}"),
     r"\1=[REDACTED]"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
     "[REDACTED PRIVATE KEY]"),
]


_CHUNK = 60_000


def redact_text(text: Any) -> str:
    if not isinstance(text, str):
        text = str(text)
    # Chunked scan: a single regex pass over a giant value can run away
    # (observed live 2026-12-20: folio saves redacting multi-MB tool output
    # hung the director loop in pat.sub). Chunking bounds each pass; secrets
    # are far shorter than the chunk so boundary misses are negligible.
    if len(text) <= _CHUNK:
        for pat, repl in _PATTERNS:
            text = pat.sub(repl, text)
        return text
    out = text
    for pat, repl in _PATTERNS:
        pieces, last = [], 0
        for m in pat.finditer(out):
            pieces.append(out[last:m.start()])
            pieces.append(repl)
            last = m.end()
        if not pieces:
            continue
        pieces.append(out[last:])
        out = "".join(pieces)
    return out


def redact(value: Any) -> Any:
    """Recursively redact strings in dicts/lists/tuples; pass scalars through."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {k: redact(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    return value
