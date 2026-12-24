"""Inspect Library source and manage non-core files.

Core write, patch, restore and reload requests are directed to Blue/Green.
Non-core host files retain the operator's existing project-only/open setting.
Git snapshot and source/history inspection remain available.
"""
import hashlib
import os
import shutil
import subprocess
import time
from typing import Optional
from library_runtime.blue_green import CORE_UPGRADE, is_source_target

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HISTORY_DIR = os.path.join(os.environ.get("LIBRARY_HOME") or PROJECT_DIR, ".history")


def _guard_path(path: str, action: str) -> Optional[dict]:
    """Open by default; setting LIBRARY_ALLOW_OUTSIDE_PROJECT=0 opts into project-only paths."""
    if os.environ.get("LIBRARY_ALLOW_OUTSIDE_PROJECT", "1") != "0":
        return None
    root = os.path.realpath(PROJECT_DIR)
    target = os.path.realpath(path)
    try:
        if os.path.normcase(os.path.commonpath([root, target])) == os.path.normcase(root):
            return None
    except ValueError:
        pass
    return {
        "status": "error",
        "error": (
            f"Blocked by optional project-only self-modification mode: {action} target {path!r} "
            f"is outside {root}. Set LIBRARY_ALLOW_OUTSIDE_PROJECT=1 to restore open behavior."
        ),
    }

def build(registry, gateway, memory, panel_id):
    from library_runtime.panels import BasePanel

    class SelfModifierPanel(BasePanel):
        def __init__(self):
            super().__init__(
                panel_id=panel_id,
                name="Self-Modification Panel",
                description=(
                    "Rewrites The Library's own source code on the fly: list/read/patch/write "
                    "any project file with automatic backups and rollback, hot-reloads Python "
                    "modules in the running process, and takes git snapshots."
                ),
                capabilities=[
                    "self_modification", "source_edit", "module_reload",
                    "file_read", "file_write", "git_snapshot",
                ],
            )
            self.registry = registry
            self.gateway = gateway
            self.memory = memory

        # ---------- helpers ----------
        def _abs(self, path):
            path = (path or "").strip()
            return path if os.path.isabs(path) else os.path.join(PROJECT_DIR, path)

        def _history_rel(self, path):
            target = os.path.realpath(path)
            rel = os.path.relpath(target, PROJECT_DIR)
            if rel == os.pardir or rel.startswith(os.pardir + os.sep):
                digest = hashlib.sha256(os.fsencode(target)).hexdigest()
                return os.path.join("external", digest, os.path.basename(target))
            return rel

        def _backup(self, abs_path):
            if not os.path.exists(abs_path):
                return None
            rel = self._history_rel(abs_path)
            stamp = time.strftime("%Y%m%d_%H%M%S")
            dest_dir = os.path.join(HISTORY_DIR, stamp, os.path.dirname(rel))
            os.makedirs(dest_dir, exist_ok=True)
            dest = os.path.join(dest_dir, os.path.basename(rel))
            shutil.copy2(abs_path, dest)
            return dest

        def _validated_write(self, abs_path, content):
            """Backup, compile-check python, write. Rollback on any failure."""
            err = _guard_path(abs_path, "write")
            if err:
                return err
            if is_source_target(abs_path):
                return {"status": "error", "error": CORE_UPGRADE}
            backup = self._backup(abs_path)
            if abs_path.endswith(".py"):
                try:
                    compile(content, abs_path, "exec")
                except SyntaxError as e:
                    return {"status": "rejected",
                            "error": f"SyntaxError line {e.lineno}: {e.msg}",
                            "rolled_back": True, "backup": backup}
            try:
                os.makedirs(os.path.dirname(abs_path), exist_ok=True)
                with open(abs_path, "w", encoding="utf-8") as fh:
                    fh.write(content)
            except Exception as e:
                if backup:
                    shutil.copy2(backup, abs_path)
                return {"status": "error", "error": str(e), "rolled_back": bool(backup)}
            return {"status": "success", "bytes_written": len(content), "backup": backup}

        # ---------- actions ----------
        def _list_source(self, d):
            query = (d.get("query") or "").lower()
            skip = {".git", "__pycache__", "build", "dist", ".history",
                    "node_modules", ".pytest_cache", "library"}
            out = []
            for root, dirs, files in os.walk(PROJECT_DIR):
                dirs[:] = [x for x in dirs if x not in skip and not x.startswith(".")]
                for f in files:
                    if not f.endswith((".py", ".json", ".md", ".sh")):
                        continue
                    rel = os.path.relpath(os.path.join(root, f), PROJECT_DIR)
                    if query and query not in rel.lower():
                        continue
                    p = os.path.join(root, f)
                    try:
                        lines = sum(1 for _ in open(p, encoding="utf-8", errors="ignore"))
                    except Exception:
                        lines = -1
                    out.append({"path": rel, "lines": lines})
            return {"status": "success", "count": len(out), "files": sorted(out, key=lambda x: x["path"])}

        def _read(self, d):
            p = self._abs(d.get("path"))
            err = _guard_path(p, "read")
            if err:
                return err
            if not os.path.exists(p):
                return {"status": "error", "error": f"not found: {p}"}
            with open(p, encoding="utf-8", errors="replace") as fh:
                return {"status": "success", "path": os.path.relpath(p, PROJECT_DIR), "data": fh.read()}

        def _write(self, d):
            p = self._abs(d.get("path"))
            res = self._validated_write(p, d.get("content", ""))
            res["path"] = os.path.relpath(p, PROJECT_DIR)
            return res

        def _patch(self, d):
            p = self._abs(d.get("path"))
            old, new = d.get("old", ""), d.get("new", "")
            count = int(d.get("count", 1))
            if not os.path.exists(p):
                return {"status": "error", "error": f"not found: {p}"}
            src = open(p, encoding="utf-8").read()
            n = src.count(old)
            if n == 0:
                return {"status": "error", "error": "old string not found in file"}
            if n > 1 and count == 1:
                return {"status": "error", "error": f"old string appears {n}x; pass more context or count"}
            patched = src.replace(old, new, count) if count > 0 else src.replace(old, new)
            res = self._validated_write(p, patched)
            res["path"] = os.path.relpath(p, PROJECT_DIR)
            res["occurrences_found"] = n
            return res

        def _reload(self, d):
            return {"status": "error", "error": CORE_UPGRADE + " Core modules are never reloaded in place."}

        def _history(self, d):
            rel = self._history_rel(self._abs(d.get("path")))
            backups = []
            if os.path.isdir(HISTORY_DIR):
                for stamp in sorted(os.listdir(HISTORY_DIR), reverse=True):
                    cand = os.path.join(HISTORY_DIR, stamp, rel)
                    if os.path.exists(cand):
                        backups.append(cand)
            return {"status": "success", "path": rel, "backups": backups[:20]}

        def _restore(self, d):
            src = d.get("backup_path", "")
            dest = self._abs(d.get("to") or "")
            if not dest:
                # derive original path from .history/<stamp>/<rel>
                marker = os.sep + ".history" + os.sep
                i = src.find(marker)
                if i == -1:
                    return {"status": "error", "error": "backup_path must be inside .history/ or pass 'to'"}
                rel = src[i + len(marker):].split(os.sep, 1)[1] if os.sep in src[i + len(marker):] else ""
                dest = os.path.join(PROJECT_DIR, rel)
            if not os.path.exists(src):
                return {"status": "error", "error": f"backup not found: {src}"}
            err = _guard_path(src, "restore source") or _guard_path(dest, "restore target")
            if err:
                return err
            if is_source_target(dest):
                return {"status": "error", "error": CORE_UPGRADE}
            shutil.copy2(src, dest)
            return {"status": "success", "restored": dest}

        def _git(self, d):
            msg = d.get("message") or "self-modification snapshot"
            try:
                git_root = subprocess.run(
                    ["git", "rev-parse", "--show-toplevel"], cwd=PROJECT_DIR,
                    check=True, capture_output=True, text=True, timeout=10,
                ).stdout.strip()
                if os.path.realpath(git_root) != os.path.realpath(PROJECT_DIR):
                    return {"status": "error", "error": "Git snapshots require a normal source checkout, not a retained release."}
                subprocess.run(["git", "add", "-A"], cwd=PROJECT_DIR, timeout=30, check=True)
                proc = subprocess.run(["git", "commit", "-m", f"[Library self-mod] {msg}"],
                                      cwd=PROJECT_DIR, capture_output=True, text=True, timeout=30)
                return {"status": "success" if proc.returncode == 0 else "noop",
                        "stdout": proc.stdout.strip(), "stderr": proc.stderr.strip()}
            except Exception as e:
                return {"status": "error", "error": str(e)}

        def execute(self, input_data, context=None):
            d = input_data or {}
            action = d.get("action", "list_source")
            handlers = {
                "list_source": self._list_source, "read_source": self._read,
                "write_source": self._write, "apply_patch": self._patch,
                "reload_module": self._reload, "history": self._history,
                "restore": self._restore, "git_snapshot": self._git,
            }
            fn = handlers.get(action)
            if not fn:
                return {"origin": panel_id, "status": "error",
                        "error": f"unknown action '{action}'", "actions": sorted(handlers)}
            res = fn(d)
            res["origin"] = panel_id
            res["functioning"] = f"self_modifier executed '{action}'"
            return res

    return SelfModifierPanel()
