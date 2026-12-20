"""Ingest every Unsloth Studio session into the Library.

Dumps all chat_threads/chat_messages from ~/.unsloth/studio/studio.db into
readable per-thread markdown files under library/sessions/studio/ plus an
index.json, then indexes the files into the DocumentRAG so memory recall
and library_search can reach them. Read-only against studio.db.

Usage: python scripts/ingest_studio_sessions.py [--db PATH] [--root LIBRARY_ROOT]
"""
import argparse, json, os, re, sqlite3, time


def extract_text(content_json):
    try:
        parts = json.loads(content_json)
        return " ".join(p.get("text", "") for p in parts
                        if isinstance(p, dict) and p.get("type") == "text")
    except Exception:
        return str(content_json)


def ts(v):
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(float(v) / 1000))
    except Exception:
        return str(v)


def ingest(db, root):
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    out = os.path.join(root, "library", "sessions", "studio")
    os.makedirs(out, exist_ok=True)
    threads = con.execute(
        "select id,title,model_id,created_at,updated_at from chat_threads "
        "order by updated_at desc").fetchall()
    msgs = {}
    for tid, role, cj, cat in con.execute(
            "select thread_id,role,content_json,created_at from chat_messages "
            "order by created_at"):
        msgs.setdefault(tid, []).append((cat, role, extract_text(cj)))
    index, n_msgs = [], 0
    for tid, title, model, created, updated in threads:
        safe = re.sub(r"[^A-Za-z0-9_-]+", "_", str(title))[:50] or tid[:8]
        fn = f"{ts(updated).replace(':', '').replace(' ', '_')}_{safe}.md"
        lines = [f"# Studio session: {title}", f"- thread: {tid}",
                 f"- model: {model or '?'}", f"- updated: {ts(updated)}", ""]
        for cat, role, text in msgs.get(tid, []):
            lines.append(f"## {role} ({ts(cat)})\n\n{text}\n")
        open(os.path.join(out, fn), "w").write("\n".join(lines))
        index.append({"file": fn, "title": title,
                      "messages": len(msgs.get(tid, [])), "updated": ts(updated)})
        n_msgs += len(msgs.get(tid, []))
    json.dump(index, open(os.path.join(out, "index.json"), "w"), indent=1)
    print(f"Wrote {len(index)} threads ({n_msgs} messages) to {out}")
    return out


def index_into_rag(out, root):
    try:
        import sys
        sys.path.insert(0, root)
        os.environ.setdefault("LIBRARY_HOME", root)
        from document_rag import DocumentRAG
        rag = DocumentRAG(project_root=root, storage_dir=os.path.join(root, "library"))
        n = 0
        for f in sorted(os.listdir(out)):
            if f.endswith(".md"):
                rag.index_file(os.path.join(out, f))
                n += 1
        print(f"Indexed {n} session files into DocumentRAG")
    except Exception as e:
        print(f"RAG indexing skipped ({e}) — files are on disk and searchable via library_search")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.path.expanduser("~/.unsloth/studio/studio.db"))
    ap.add_argument("--root", default=os.environ.get("LIBRARY_HOME")
                    or os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    a = ap.parse_args()
    out = ingest(a.db, a.root)
    index_into_rag(out, a.root)
