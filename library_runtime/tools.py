"""Run a specialist's concrete action. Preserve evidence and distinguish failed outcomes."""
import subprocess
import sys
from urllib.parse import urlencode
from urllib.request import urlopen
from xml.etree import ElementTree
from .models import ROOT


def papers(query):
    url = "https://export.arxiv.org/api/query?" + urlencode({
        "search_query": 'all:"' + query.strip('"') + '"' , "sortBy": "submittedDate", "sortOrder": "descending",
        "max_results": 5})
    with urlopen(url, timeout=20) as stream:
        feed = ElementTree.fromstring(stream.read())
    hits = [{key: " ".join(e.findtext("{*}" + key, "").split())[:850]
             for key in ("id", "title", "published", "summary")} for e in feed.findall("{*}entry")]
    return {"url": url, "results": hits} if hits else {"error": "No matching papers", "url": url}


def execute(book, theme, role, name, args):
    lib = book.lib
    if not isinstance(args, dict):
        raise ValueError("Tool args must be an object")
    if name == "appearance":
        if role != "coding":
            raise ValueError("Assign appearance work to coding")
        return theme.stage(args)
    if name == "papers":
        return papers(args["query"])
    if name == "trial":
        from .isolation import trial
        return trial(args["code"])
    if name == "assessment":
        if role != "reviewer" or not args.get("finding"):
            raise ValueError("Only the reviewer can submit an assessment")
        return {"finding": args["finding"]}
    if name == "consolidate":
        return lib.consolidate_memory()
    if name == "archive_cold":
        return lib.prune_memory(dry_run=False)
    if name == "evaluate":
        run = subprocess.run([sys.executable, "retrieval_eval.py", "--storage", lib.memory.storage_dir], capture_output=True,
                             text=True, timeout=120, cwd=ROOT)
        return {"exit_code": run.returncode, "stdout": run.stdout[-3000:], "stderr": run.stderr[-500:]}
    if name == "mesh":
        from .mesh import delegate
        return delegate(args["target"], args["task"])
    if name == "hotload":
        from .plugins import install
        return install(lib, args["panel_id"], args["code"])
    panel = lib.panel_registry.get(name)
    if panel:
        if name in ("research", "coding", "systems", "archivist", "reviewer"):
            return {"error": "Choose a concrete tool instead of a specialist name"}
        return panel.execute(args, context={"caller": role, "entry_id": book.entry.id})
    result = lib.gateway.execute("library_core", name, args)
    if name == "web_search" and result.get("results") == []:
        return {"error": result.get("summary", "Search returned nothing")}
    return result


def success(data):
    if not isinstance(data, dict) or not data:
        return False
    if data.get("error") or data.get("status") in ("error", "failed", "timeout", "offline"):
        return False
    if data.get("exit_code", 0) != 0 or data.get("ok") is False:
        return False
    return "data" not in data or not isinstance(data["data"], dict) or success(data["data"])
