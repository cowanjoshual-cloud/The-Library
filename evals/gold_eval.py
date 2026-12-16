#!/usr/bin/env python3
"""Gold-standard paired memory evaluation for The Library.

The default cases are fictional and portable. Pass --cases and --storage
explicitly to evaluate your own memories. Each case is answered twice by
the SAME model:

  OFF  -- the bare question, no memory.
  ON   -- the question plus injected memory context: active typed ledger
          claims (ledger.search) and recalled folios (memory.recall),
          the same channels the live memory panel / router inject.

A judge model (LLM-as-judge, one paired call per case) scores each answer's
coverage of the case's key_facts 0..1 and flags hallucinated specifics.
A deterministic keyword-coverage scorer runs alongside as a floor check.

Modes:
  dry      Retrieval only, no model calls: reports what memory WOULD inject
           per case and whether the injected text covers the key facts.
           Runnable while the brain lane is down.
  paired   Full OFF vs ON answers + judge. Uses local Studio by default.
           Set GOLD_EVAL_BASE_URL and GOLD_EVAL_MODEL for another endpoint.
           Non-loopback endpoints require explicit --allow-remote consent.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DEFAULT_CASES = ROOT / "evals" / "fixtures" / "workshop.json"
DEFAULT_STORAGE = ROOT / "library"


# --------------------------------------------------------------------------
# Case loading / validation
# --------------------------------------------------------------------------

def load_cases(path=DEFAULT_CASES):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    cases = data["cases"]
    validate_cases(cases)
    return cases


def validate_cases(cases, root=ROOT):
    ids = [c["id"] for c in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate case ids")
    for case in cases:
        for field in ("id", "category", "question", "key_facts", "source_refs"):
            if field not in case or not case[field]:
                raise ValueError(f"{case.get('id', '?')}: missing/empty {field}")
        if len(case["key_facts"]) < 1:
            raise ValueError(f"{case['id']}: no key_facts")
        for group in case["key_facts"]:
            if not group or not all(isinstance(s, str) and s for s in group):
                raise ValueError(f"{case['id']}: bad key_fact group {group!r}")
        for ref in case["source_refs"]:
            p = Path(ref).expanduser()
            if not p.is_absolute():
                p = Path(root) / p
            if not p.is_file():
                raise ValueError(f"{case['id']}: source_ref does not exist: {ref}")
    return True


# --------------------------------------------------------------------------
# Deterministic scoring (floor check, no model)
# --------------------------------------------------------------------------

def keyfact_coverage(text, key_facts):
    """Fraction of fact groups satisfied (any alternative substring hit)."""
    low = (text or "").lower()
    hit = []
    for group in key_facts:
        hit.append(any(alt.lower() in low for alt in group))
    return (sum(hit) / len(hit)) if hit else 0.0, hit


# --------------------------------------------------------------------------
# Memory context (the ON arm's injected evidence)
# --------------------------------------------------------------------------

def build_memory_context(memory, question, top_k=5, claim_k=3):
    """Ledger claims + folio recall, formatted for prompt injection.

    Works against the real TheLibraryMemory and against test stubs with
    the same shape (ledger.search / recall).
    """
    parts = []
    sources = []
    ledger = getattr(memory, "ledger", None)
    if ledger is not None:
        try:
            for rec in ledger.search(question, top_k=claim_k):
                parts.append(f"[claim {rec.get('id','?')}] {rec.get('content','')}")
                sources.append(f"claim:{rec.get('id','?')}")
        except Exception as exc:  # memory is an enhancement, never fatal
            parts.append(f"[claim search unavailable: {exc}]")
    try:
        hits = memory.recall(question, depth=0, top_k=top_k, reinforce=False)
    except TypeError:
        hits = memory.recall(question, depth=0, top_k=top_k)
    for node in hits[:top_k]:
        title = node.get("title", "")
        snippet = (node.get("synthesis") or node.get("summary")
                   or node.get("content") or node.get("snippet") or "")
        snippet = re.sub(r"\s+", " ", str(snippet))[:600]
        label = node.get("entry_id", node.get("id", "?"))
        parts.append(f"[folio {label}] {title}: {snippet}")
        sources.append(f"folio:{label}")
    return "\n".join(parts), sources


# --------------------------------------------------------------------------
# Model endpoint (OpenAI-compatible)
# --------------------------------------------------------------------------

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ModelClient:
    def __init__(self, base_url=None, model=None, api_key=None, timeout=120,
                 *, allow_remote=False):
        self.base_url = (base_url or os.getenv("GOLD_EVAL_BASE_URL")
                         or "http://127.0.0.1:8888/v1").rstrip("/")
        parsed = urlsplit(self.base_url)
        if (parsed.scheme not in ("http", "https") or not parsed.hostname
                or parsed.username or parsed.password or parsed.query or parsed.fragment):
            raise ValueError("Set GOLD_EVAL_BASE_URL to a plain HTTP(S) API URL.")
        local = parsed.hostname in ("127.0.0.1", "::1")
        if not local and (not allow_remote or parsed.scheme != "https"):
            raise ValueError(
                "Use a literal loopback endpoint or explicitly pass --allow-remote "
                "with HTTPS; remote paired eval sends questions, memory excerpts, and answer keys."
            )
        self.model = model or os.getenv("GOLD_EVAL_MODEL") or (
            "AtomicChat/Qwen4-35B-A3B-Uncensored-GGUF" if local else None
        )
        if not self.model:
            raise ValueError("Set GOLD_EVAL_MODEL for remote paired eval.")
        self.api_key = api_key or os.getenv("GOLD_EVAL_API_KEY")
        self.timeout = timeout
        handlers = [NoRedirect()]
        if local:
            handlers.append(urllib.request.ProxyHandler({}))
        self.opener = urllib.request.build_opener(*handlers)

    def probe(self):
        req = urllib.request.Request(
            self.base_url + "/models",
            headers={"Authorization": f"Bearer {self.api_key}"} if self.api_key else {})
        with self.opener.open(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        ids = [m.get("id") for m in data.get("data", [])]
        return self.model in ids, ids[:5]

    def chat(self, prompt, max_tokens=4000, retries=3):
        body = json.dumps({
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
        }).encode()
        last = None
        for attempt in range(retries):
            req = urllib.request.Request(
                self.base_url + "/chat/completions", data=body, method="POST",
                headers={"Content-Type": "application/json",
                         **({"Authorization": f"Bearer {self.api_key}"} if self.api_key else {})})
            try:
                with self.opener.open(req, timeout=self.timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8", "replace"))
                msg = data["choices"][0]["message"]
                text = (msg.get("content") or "").strip()
                if text:
                    return text
                last = "empty content (reasoning ate the token budget?)"
            except urllib.error.HTTPError as exc:
                last = f"HTTP {exc.code}: {exc.read().decode('utf-8','replace')[:300]}"
                if exc.code not in (408, 425, 429, 500, 502, 503):
                    break
            except Exception as exc:  # URLError etc: retry, then report
                last = f"{type(exc).__name__}: {exc}"
            time.sleep(2 ** attempt)
        raise RuntimeError(f"model call failed after {retries} tries: {last}")


# --------------------------------------------------------------------------
# Prompts
# --------------------------------------------------------------------------

ANSWER_OFF = """Answer the question directly and specifically. If you do not know, say so plainly instead of guessing.

Question: {question}"""

ANSWER_ON = """Answer the question directly and specifically, using the library memory context below when it is relevant. Cite memory by its [claim ...]/[folio ...] label when you use it. If the context does not answer the question, say what is missing instead of inventing specifics.

Question: {question}

Library memory context:
{context}"""

JUDGE = """You are scoring two answers to a factual question about a specific project's history. The ground-truth key facts are listed. Score each answer's coverage of those facts from 0.0 (none) to 1.0 (all), and flag whether the answer invents specific details (names, numbers, hosts, dates) that are not in the key facts.

Question: {question}
Key facts (each bullet must be covered to count):
{facts}

Answer OFF (no memory):
{off}

Answer ON (with memory injected):
{on}

Reply with ONLY a JSON object:
{{"off_coverage": <0..1>, "on_coverage": <0..1>, "off_hallucination": <true|false>, "on_hallucination": <true|false>, "notes": "<one sentence>"}}"""


def parse_judge(text):
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError(f"judge reply has no JSON object: {text[:200]!r}")
    obj = json.loads(text[start:end + 1])
    return {
        "off_coverage": float(obj["off_coverage"]),
        "on_coverage": float(obj["on_coverage"]),
        "off_hallucination": bool(obj.get("off_hallucination", False)),
        "on_hallucination": bool(obj.get("on_hallucination", False)),
        "notes": str(obj.get("notes", ""))[:300],
    }


# --------------------------------------------------------------------------
# Runs
# --------------------------------------------------------------------------

def run_case_dry(case, memory):
    context, sources = build_memory_context(memory, case["question"])
    coverage, _ = keyfact_coverage(context, case["key_facts"])
    return {
        "id": case["id"], "category": case["category"],
        "sources_injected": sources,
        "context_chars": len(context),
        "injected_keyfact_coverage": round(coverage, 3),
    }


def run_case_paired(case, memory, client):
    context, sources = build_memory_context(memory, case["question"])
    off = client.chat(ANSWER_OFF.format(question=case["question"]))
    on = client.chat(ANSWER_ON.format(question=case["question"], context=context))
    off_kw, _ = keyfact_coverage(off, case["key_facts"])
    on_kw, _ = keyfact_coverage(on, case["key_facts"])
    facts = "\n".join(f"- {' / '.join(g)}" for g in case["key_facts"])
    judge = None
    try:
        judge = parse_judge(client.chat(
            JUDGE.format(question=case["question"], facts=facts, off=off, on=on),
            max_tokens=4000))
    except Exception as exc:
        judge = {"error": str(exc)[:300]}
    return {
        "id": case["id"], "category": case["category"],
        "sources_injected": sources,
        "answer_off": off, "answer_on": on,
        "keyword_coverage": {"off": round(off_kw, 3), "on": round(on_kw, 3)},
        "judge": judge,
    }


def summarize(rows):
    def mean(vals):
        vals = [v for v in vals if v is not None]
        return round(sum(vals) / len(vals), 3) if vals else None
    scored = [r for r in rows if isinstance(r.get("judge"), dict)
              and "off_coverage" in r["judge"]]
    kw = [r for r in rows if "keyword_coverage" in r]
    return {
        "cases": len(rows),
        "dry_injected_coverage_mean": mean(
            [r.get("injected_keyfact_coverage") for r in rows]),
        "keyword_off_mean": mean([r["keyword_coverage"]["off"] for r in kw]),
        "keyword_on_mean": mean([r["keyword_coverage"]["on"] for r in kw]),
        "judge_off_mean": mean([r["judge"]["off_coverage"] for r in scored]),
        "judge_on_mean": mean([r["judge"]["on_coverage"] for r in scored]),
        "judge_off_hallucinations": sum(1 for r in scored if r["judge"]["off_hallucination"]),
        "judge_on_hallucinations": sum(1 for r in scored if r["judge"]["on_hallucination"]),
        "judge_errors": sum(1 for r in rows if isinstance(r.get("judge"), dict)
                            and "error" in r["judge"]),
    }


def write_report(rows, summary, out_md, mode):
    lines = [
        "# Gold-standard memory eval — results",
        "",
        f"Mode: `{mode}` · Cases: {summary['cases']}",
        "",
        "| case | category | injected/keyword coverage | judge OFF → ON |",
        "|---|---|---|---|",
    ]
    for r in rows:
        j = r.get("judge") or {}
        if "off_coverage" in j:
            score = f"{j['off_coverage']:.2f} → {j['on_coverage']:.2f}"
        elif "keyword_coverage" in r:
            score = f"kw {r['keyword_coverage']['off']:.2f} → {r['keyword_coverage']['on']:.2f}"
        else:
            score = f"injected {r.get('injected_keyfact_coverage', 0):.2f}"
        lines.append(f"| {r['id']} | {r['category']} | {score} | "
                     f"{len(r.get('sources_injected', []))} sources |")
    lines += ["", "## Summary", "", "```json",
              json.dumps(summary, indent=2), "```", ""]
    Path(out_md).parent.mkdir(parents=True, exist_ok=True)
    Path(out_md).write_text("\n".join(lines), encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser(description=(__doc__ or "Gold memory eval").splitlines()[0])
    ap.add_argument("--cases", default=str(DEFAULT_CASES))
    ap.add_argument("--storage", default=str(DEFAULT_STORAGE))
    ap.add_argument("--mode", choices=("dry", "paired"), default="dry")
    ap.add_argument("--allow-remote", action="store_true",
                    help="Permit paired eval to send data to the configured remote HTTPS endpoint.")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--offset", type=int, default=0)
    ap.add_argument("--out-json", default=None)
    ap.add_argument("--out-md", default=None)
    args = ap.parse_args(argv)

    cases = load_cases(args.cases)
    if args.offset:
        cases = cases[args.offset:]
    if args.limit:
        cases = cases[:args.limit]

    client = None
    if args.mode == "paired":
        try:
            client = ModelClient(allow_remote=args.allow_remote)
            ok, _ = client.probe()
        except ValueError as exc:
            print(f"BLOCKED: {exc}", file=sys.stderr)
            return 3
        except OSError:
            print("BLOCKED: paired eval could not use the configured model endpoint.",
                  file=sys.stderr)
            return 3
        if not ok:
            print("BLOCKED: the requested model is not listed by the endpoint.",
                  file=sys.stderr)
            return 3

    from memory import TheLibraryMemory
    memory = TheLibraryMemory(storage_dir=args.storage)

    rows = []
    for i, case in enumerate(cases, 1):
        try:
            row = (run_case_dry(case, memory) if args.mode == "dry"
                   else run_case_paired(case, memory, client))
        except Exception as exc:
            row = {"id": case["id"], "category": case["category"],
                   "error": str(exc)[:400]}
        rows.append(row)
        shown = row.get('judge')
        if not isinstance(shown, dict) or 'off_coverage' not in shown:
            shown = row.get('keyword_coverage', row.get('injected_keyfact_coverage', row.get('error')))
        print(f"[{i}/{len(cases)}] {case['id']}: {shown}", file=sys.stderr)
        if args.out_json:  # incremental: a killed batch still leaves partials
            Path(args.out_json).parent.mkdir(parents=True, exist_ok=True)
            Path(args.out_json).write_text(json.dumps(
                {"mode": args.mode, "summary": summarize(rows), "cases": rows},
                indent=2), encoding="utf-8")

    summary = summarize(rows)
    if args.out_json:
        Path(args.out_json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out_json).write_text(json.dumps(
            {"mode": args.mode, "summary": summary, "cases": rows},
            indent=2), encoding="utf-8")
    if args.out_md:
        write_report(rows, summary, args.out_md, args.mode)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
