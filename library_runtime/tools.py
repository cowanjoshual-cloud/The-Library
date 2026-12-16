"""Run a specialist's concrete action. Preserve evidence and distinguish failed outcomes."""
from urllib.parse import urlencode
from urllib.request import urlopen
from xml.etree import ElementTree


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
    # _idempotency_key is Librarian bookkeeping (persisted in the folio's
    # tool_started step), never a tool argument: strict validators such as
    # appearance staging reject unknown keys.
    args = {k: v for k, v in args.items() if k != "_idempotency_key"}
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
        from .evaluation import evaluate
        return evaluate(lib)
    if name == "model_catalog":
        data = lib.catalog.snapshot()
        return {"assignments": data["assignments"], "tested": sum("tested" in r for r in data["models"].values()),
                "errors": data["errors"], "next": data["next"]}
    if name == "mesh":
        from .mesh import delegate
        return delegate(args["target"], args["task"])
    if name == "hotload":
        from .blue_green import CORE_UPGRADE
        if lib.panel_registry.is_core_panel(args["panel_id"]):
            return {"error": CORE_UPGRADE}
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
    if data.get("error") or data.get("status") in ("error", "failed", "timeout", "offline",
                                                  "not_implemented"):
        return False
    if data.get("exit_code", 0) != 0 or data.get("ok") is False:
        return False
    if "data" in data and isinstance(data["data"], dict) and data["data"]:
        return success(data["data"])
    # Unknown/empty success claims do not satisfy the accept gate: require
    # some concrete payload beyond a bare {"status": "success"}.
    if data.get("status") == "success" and len(data) <= 2 and "data" not in data \
            and not any(k in data for k in ("result", "results", "content", "output",
                                            "finding", "url", "path", "final_answer",
                                            "count", "entries", "jobs", "assignments")):
        return False
    return True
