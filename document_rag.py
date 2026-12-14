"""Incremental, source-aware document retrieval for The Library."""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import sqlite3
import threading
import time
import zipfile
from contextlib import contextmanager
from xml.etree import ElementTree

_TEXT_SUFFIXES = {
    ".md", ".markdown", ".txt", ".rst", ".py", ".json", ".yaml", ".yml",
    ".toml", ".ini", ".cfg", ".csv", ".tsv", ".html", ".htm", ".js",
    ".ts", ".tsx", ".jsx", ".sh", ".bash", ".bat", ".ps1", ".sql", ".xml",
    ".css", ".scss", ".java", ".c", ".h", ".cpp", ".hpp", ".go", ".rs",
    ".rb", ".php", ".swift", ".kt", ".kts", ".rules", ".ex", ".exs", ".log", ".conf", ".properties",
}
_SKIP_DIRS = {".git", ".blue-green", ".history", "__pycache__", ".pytest_cache", "node_modules",
              ".venv", "venv", ".gradle", ".kotlin", ".mesh-local", ".firebase", "build", "dist", "site-packages", "target"}
_DEFAULT_MAX_BYTES = 8 * 1024 * 1024


class DocumentRAG:
    """Persistent SQLite index with incremental refresh and source provenance."""

    def __init__(self, project_root: str, storage_dir: str, roots=None, embed_fn=None):
        # embed_fn: injectable dense embedder for hybrid rerank (item 8b);
        # None resolves the env-configured singleton at search time.
        self.project_root = os.path.realpath(os.path.abspath(project_root))
        self.storage_dir = os.path.abspath(storage_dir)
        os.makedirs(self.storage_dir, exist_ok=True)
        self.db_path = os.path.join(self.storage_dir, "document_rag.sqlite3")
        self.config_path = os.path.join(self.storage_dir, "document_sources.json")
        storage_root = os.path.realpath(self.storage_dir)
        try:
            storage_in_project = os.path.commonpath([self.project_root, storage_root]) == self.project_root
        except ValueError:
            storage_in_project = False
        self.base_roots = [self.project_root] if storage_in_project else [self.project_root, storage_root]
        configured = [p for p in os.environ.get("LIBRARY_DOCUMENT_ROOTS", "").split(os.pathsep) if p.strip()]
        self.roots = list(dict.fromkeys(
            self.base_roots
            + [self._canonical(p) for p in (roots or [])]
            + self._load_saved_roots()
            + [self._canonical(p) for p in configured]
        ))
        self._lock = threading.RLock()
        self._embed_fn = embed_fn
        self._fts_available = False
        self._last_validation = 0.0
        self._initialize()

    @staticmethod
    def _canonical(path):
        return os.path.realpath(os.path.abspath(os.path.expanduser(str(path))))

    def _load_saved_roots(self):
        try:
            with open(self.config_path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            return [self._canonical(p) for p in raw.get("roots", []) if isinstance(p, str)]
        except (OSError, ValueError, TypeError):
            return []

    def _save_roots(self):
        tmp = self.config_path + ".tmp"
        data = {"roots": [p for p in self.roots if p not in self.base_roots]}
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.config_path)

    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    @contextmanager
    def _db(self):
        db = self._connect()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _initialize(self):
        with self._lock, self._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS documents(
                path TEXT PRIMARY KEY, title TEXT NOT NULL, mtime_ns INTEGER NOT NULL,
                size INTEGER NOT NULL, digest TEXT NOT NULL, indexed_at REAL NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS chunks(
                id INTEGER PRIMARY KEY, path TEXT NOT NULL, ordinal INTEGER NOT NULL,
                title TEXT NOT NULL, body TEXT NOT NULL, UNIQUE(path, ordinal))""")
            db.execute("CREATE INDEX IF NOT EXISTS idx_chunks_path ON chunks(path)")
            try:
                db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(title, body, path UNINDEXED, tokenize='unicode61')")
                self._fts_available = True
            except sqlite3.OperationalError:
                self._fts_available = False

    def list_roots(self):
        return [{"path": p, "base": p in self.base_roots} for p in self.roots]

    def add_root(self, path: str):
        root = self._canonical(path)
        if not os.path.exists(root):
            return {"status": "error", "error": f"Document source does not exist: {root}"}
        if root not in self.roots:
            self.roots.append(root)
            self._save_roots()
        return {"status": "success", "root": root, "roots": self.list_roots()}

    def remove_root(self, path: str):
        root = self._canonical(path)
        if root in self.base_roots:
            return {"status": "error", "error": "Project and Library data are permanent base sources."}
        if root not in self.roots:
            return {"status": "error", "error": f"Document source is not configured: {root}"}
        self.roots = [p for p in self.roots if p != root]
        self._save_roots()
        self._drop_root(root)
        return {"status": "success", "removed": root, "roots": self.list_roots()}

    def _inside(self, root, path):
        try:
            return os.path.normcase(os.path.commonpath([root, path])) == os.path.normcase(root)
        except ValueError:
            return False

    def _drop_root(self, root):
        with self._lock, self._db() as db:
            candidates = [r["path"] for r in db.execute("SELECT path FROM documents")]
        for path in candidates:
            covered = any(os.path.exists(other) and self._inside(other, path) for other in self.roots)
            if self._inside(root, path) and not covered:
                self._drop_path(path)

    def index_path(self, path: str, add_root=False):
        target = self._canonical(path)
        if not os.path.exists(target):
            return {"status": "error", "error": f"Path does not exist: {target}"}
        if os.path.isdir(target):
            if add_root:
                added = self.add_root(target)
                if added["status"] != "success":
                    return added
            return {"status": "success", **self.refresh([target])}
        changed = self.index_file(target, force=True)
        return {"status": "success" if changed else "error",
                "path": target, "indexed": bool(changed)}

    @staticmethod
    def _read_text(path, raw):
        suffix = os.path.splitext(path)[1].lower()
        if suffix == ".pdf":
            try:
                from pypdf import PdfReader
                reader = PdfReader(io.BytesIO(raw))
                return "\n\n".join(p.extract_text() or "" for p in reader.pages)
            except Exception:
                return ""
        if suffix == ".docx":
            try:
                with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                    root = ElementTree.fromstring(archive.read("word/document.xml"))
                ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
                return "\n".join("".join(node.itertext()) for node in root.findall(".//w:p", ns))
            except Exception:
                return ""
        text = raw.decode("utf-8-sig", errors="replace")
        if "\ufffd" in text[:2000] and text[:2000].count("\ufffd") > 8:
            return ""
        return text

    @staticmethod
    def _chunks(text, size=1800, overlap=240):
        text = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
        chunks, current = [], ""
        for para in paragraphs:
            while len(para) > size:
                piece, para = para[:size], para[size - overlap:]
                if current:
                    chunks.append(current)
                    current = ""
                chunks.append(piece)
            if current and len(current) + len(para) + 2 > size:
                chunks.append(current)
                current = (current[-overlap:] + "\n" + para).strip()
            else:
                current = (current + "\n\n" + para).strip()
        if current:
            chunks.append(current)
        return chunks

    @staticmethod
    def _title(path, text):
        for line in text.splitlines()[:30]:
            match = re.match(r"^\s{0,3}#{1,6}\s+(.+)", line)
            if match:
                return match.group(1).strip()[:240]
        return os.path.basename(path)

    def index_file(self, path: str, force=False):
        if os.path.basename(path).lower() in {"google-services.json", "local.properties"}:
            return False
        path = self._canonical(path)
        suffix = os.path.splitext(path)[1].lower()
        if suffix not in _TEXT_SUFFIXES and suffix not in {".pdf", ".docx"}:
            return False
        try:
            stat = os.stat(path)
            max_bytes = int(os.environ.get("LIBRARY_RAG_MAX_FILE_BYTES", _DEFAULT_MAX_BYTES))
            if not os.path.isfile(path) or stat.st_size > max_bytes:
                return False
            with open(path, "rb") as fh:
                raw = fh.read()
            digest = hashlib.sha256(raw).hexdigest()
            with self._lock, self._db() as db:
                old = db.execute("SELECT mtime_ns,size,digest FROM documents WHERE path=?", (path,)).fetchone()
                if old and not force and old["mtime_ns"] == stat.st_mtime_ns and old["size"] == stat.st_size:
                    return False
                if old and not force and old["digest"] == digest:
                    db.execute("UPDATE documents SET mtime_ns=?,size=?,indexed_at=? WHERE path=?",
                               (stat.st_mtime_ns, stat.st_size, time.time(), path))
                    return False
                content = self._read_text(path, raw).strip()
                title = self._title(path, content)
                chunks = self._chunks(content)
                if self._fts_available:
                    old_ids = [r[0] for r in db.execute("SELECT id FROM chunks WHERE path=?", (path,))]
                    db.executemany("DELETE FROM chunks_fts WHERE rowid=?", [(i,) for i in old_ids])
                db.execute("DELETE FROM chunks WHERE path=?", (path,))
                db.execute("DELETE FROM documents WHERE path=?", (path,))
                if not chunks:
                    return True
                db.execute("INSERT INTO documents(path,title,mtime_ns,size,digest,indexed_at) VALUES(?,?,?,?,?,?)",
                           (path, title, stat.st_mtime_ns, stat.st_size, digest, time.time()))
                for ordinal, body in enumerate(chunks):
                    cur = db.execute("INSERT INTO chunks(path,ordinal,title,body) VALUES(?,?,?,?)",
                                     (path, ordinal, title, body))
                    if self._fts_available:
                        db.execute("INSERT INTO chunks_fts(rowid,title,body,path) VALUES(?,?,?,?)",
                                   (cur.lastrowid, title, body, path))
                return True
        except (OSError, sqlite3.Error, ValueError):
            return False

    def refresh(self, roots=None):
        """Incrementally index files and remove stale rows under supplied or configured roots."""
        indexed = skipped = errors = removed = 0
        active_roots = [self._canonical(p) for p in (self.roots if roots is None else roots)]
        for root in active_roots:
            if os.path.isfile(root):
                changed = self.index_file(root)
                indexed += int(changed)
                skipped += int(not changed)
                continue
            if not os.path.isdir(root):
                errors += 1
                continue
            seen = set()
            for current, dirs, files in os.walk(root, followlinks=False):
                dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
                for filename in files:
                    if filename.lower() in {"google-services.json", "local.properties"}:
                        continue
                    # Runtime snapshots duplicate old passages and leak unreviewed jobs into new requests.
                    if current == self.storage_dir and filename in ("jobs.json", "graph_state.json", "appearance.json"):
                        continue
                    if current == os.path.join(self.storage_dir, "soul"):
                        continue
                    if current == os.path.join(self.storage_dir, "entries"):
                        if filename.endswith(".json"):
                            continue
                        if filename.endswith(".md"):
                            try:
                                with open(os.path.join(current, filename), encoding="utf-8") as source:
                                    if re.search(r"\| \*\*Status\*\* \| `(?:FAILED|IN PROGRESS)`", source.read(1200)):
                                        continue
                            except OSError:
                                continue
                    path = os.path.realpath(os.path.join(current, filename))
                    suffix = os.path.splitext(filename)[1].lower()
                    if suffix not in _TEXT_SUFFIXES and suffix not in {".pdf", ".docx"}:
                        continue
                    seen.add(path)
                    try:
                        changed = self.index_file(path)
                        indexed += int(changed)
                        skipped += int(not changed)
                    except Exception:
                        errors += 1
            with self._lock, self._db() as db:
                existing = [r["path"] for r in db.execute("SELECT path FROM documents")]
            for old_path in existing:
                if self._inside(root, old_path) and old_path not in seen:
                    covered_elsewhere = any(
                        other != root and os.path.exists(other) and self._inside(other, old_path)
                        for other in active_roots
                    )
                    if not covered_elsewhere:
                        self._drop_path(old_path)
                        removed += 1
        self._last_validation = time.time()
        return {"indexed": indexed, "unchanged_or_skipped": skipped,
                "removed": removed, "errors": errors, "roots": active_roots}

    def _drop_path(self, path):
        path = self._canonical(path)
        with self._lock, self._db() as db:
            ids = [r[0] for r in db.execute("SELECT id FROM chunks WHERE path=?", (path,))]
            if self._fts_available:
                db.executemany("DELETE FROM chunks_fts WHERE rowid=?", [(i,) for i in ids])
            db.execute("DELETE FROM chunks WHERE path=?", (path,))
            db.execute("DELETE FROM documents WHERE path=?", (path,))

    def _hybrid_rerank(self, query, hits, limit):
        """Dense-rerank an FTS/LIKE candidate pool (lexical order in).

        The lexical lane already enforced minimum token matches; embeddings
        only reorder within the pool (lexical-weighted RRF, item 8b). With
        no embedding endpoint reachable, ``hits`` keeps its lexical order.
        """
        pool = hits[:max(limit, min(limit * 4, 50))]
        if len(pool) > 1:
            from library_runtime.hybrid_retrieval import rerank_hybrid
            texts = [f"{h['title']}\n{h['text']}" for h in pool]
            # Contextual headers (item 8b): embed anchor+text, not raw chunk.
            from library_runtime.contextual_headers import embed_texts_with_headers, headers_for, store_for
            _hdrs = headers_for(pool, texts, "document",
                                store=store_for(self.storage_dir),
                                generate_fn=getattr(self, "_contextual_header_fn", None))
            texts = embed_texts_with_headers(texts, _hdrs)
            pool = rerank_hybrid(query, pool, texts, embed_fn=self._embed_fn)
        return pool[:limit]

    def search(self, query: str, top_k=8, exclude_entry_id=None):
        # Background refresh may already have indexed this unfinished request.
        excluded = tuple(
            os.path.realpath(os.path.join(self.storage_dir, "entries", f"{exclude_entry_id}.{ext}"))
            if exclude_entry_id else "" for ext in ("md", "json")
        )
        tokens = list(dict.fromkeys(re.findall(r"[\w]{2,}", (query or "").lower())))[:24]
        if not tokens:
            return []
        minimum_matches = 1 if len(tokens) == 1 else 2
        # Validate indexed files at a bounded interval; the background worker
        # refreshes full roots after each completed prompt.
        interval = max(1.0, float(os.environ.get("LIBRARY_RAG_VALIDATE_INTERVAL_SEC", "60")))
        if time.time() - self._last_validation >= interval:
            with self._lock, self._db() as db:
                rows = db.execute("SELECT path,mtime_ns,size FROM documents").fetchall()
            for row in rows:
                try:
                    stat = os.stat(row["path"])
                    if stat.st_mtime_ns != row["mtime_ns"] or stat.st_size != row["size"]:
                        self.index_file(row["path"])
                except FileNotFoundError:
                    self._drop_path(row["path"])
                except OSError:
                    continue
            self._last_validation = time.time()
        with self._lock, self._db() as db:
            if self._fts_available:
                match = " OR ".join('"' + token.replace('"', '""') + '"' for token in tokens)
                try:
                    rows = db.execute("""SELECT c.path,c.ordinal,c.title,c.body,bm25(chunks_fts,4.0,1.0) AS rank
                        FROM chunks_fts JOIN chunks c ON c.id=chunks_fts.rowid
                        WHERE chunks_fts MATCH ? AND c.path NOT IN (?, ?) ORDER BY rank LIMIT ?""",
                        (match, *excluded, max(50, min(500, int(top_k) * 10)))).fetchall()
                    rows = [
                        r for r in rows
                        if len(set(tokens) & set(re.findall(r"[\w]{2,}", (r["title"] + " " + r["body"]).lower()))) >= minimum_matches
                    ]
                    hits = [{"source": r["path"], "path": r["path"], "title": r["title"],
                             "chunk_index": r["ordinal"], "content": r["body"], "text": r["body"],
                             "score": round(-float(r["rank"]), 6)} for r in rows]
                    return self._hybrid_rerank(query, hits, max(1, min(int(top_k), 50)))
                except sqlite3.OperationalError:
                    pass
            clauses = " OR ".join("lower(body) LIKE ?" for _ in tokens)
            candidates = {}
            for row in db.execute(f"SELECT path,ordinal,title,body FROM chunks WHERE path NOT IN (?, ?) AND ({clauses})",
                                  (*excluded, *(f"%{t}%" for t in tokens))):
                body = row["body"].lower()
                score = sum(body.count(t) * (1.0 + len(t) / 12.0) for t in tokens)
                candidates[(row["path"], row["ordinal"])] = (score, row["title"], row["body"])
            ranked = [
                {"source": key[0], "path": key[0], "chunk_index": key[1],
                 "title": val[1], "content": val[2], "text": val[2], "score": round(val[0], 6)}
                for key, val in sorted(candidates.items(), key=lambda item: item[1][0], reverse=True)
                if len(set(tokens) & set(re.findall(r"[\w]{2,}", (val[1] + " " + val[2]).lower()))) >= minimum_matches
            ]
            return self._hybrid_rerank(query, ranked, max(1, min(int(top_k), 50)))

    def status(self):
        with self._lock, self._db() as db:
            docs = db.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
            chunks = db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        return {"documents": docs, "chunks": chunks, "fts5": self._fts_available,
                "database": self.db_path, "roots": self.list_roots()}
