from typing import Dict, Any
import os


import datetime
import re
import subprocess


class HostTools:
    def _do_text_analyze(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Analyzes basic text statistics."""
        text = params.get("text", "")
        sentence_count = len(re.findall(r'[.!?]+', text))
        return {
            "char_count": len(text),
            "word_count": len(text.split()),
            "sentence_count": sentence_count,
            "preview": text[:80] + ("..." if len(text) > 80 else "")
        }

    def _do_file_search(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Searches files in the workspace matching a query substring or regex."""
        query = params.get("query", "").strip()
        path = params.get("path", "").strip()
        if not query:
            return {"error": "Missing 'query' parameter"}
        base_dir = self._BASE_DIR
        target_dir, err = self.resolve_path(path) if path else (base_dir, None)
        if err:
            return err
        matches = []
        for root, dirs, files in os.walk(target_dir):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d != "__pycache__" and d != "build" and d != "dist"]
            for f in files:
                if f.endswith((".pyc", ".png", ".jpg", ".bin", ".iso", ".zip", ".tar", ".gz")):
                    continue
                file_path = os.path.join(root, f)
                try:
                    with open(file_path, "r", encoding="utf-8", errors="ignore") as fh:
                        for lineno, line in enumerate(fh, 1):
                            if query.lower() in line.lower():
                                rel = os.path.relpath(file_path, base_dir)
                                matches.append({"file": rel, "line": lineno, "content": line.strip()[:180]})
                                if len(matches) >= 50:
                                    break
                except Exception:
                    pass
                if len(matches) >= 50:
                    break
            if len(matches) >= 50:
                break
        return {"query": query, "count": len(matches), "matches": matches}

    def _do_file_delete(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Delete a file under the current access mode."""
        path = params.get("path", "").strip()
        if not path:
            return {"error": "Missing 'path' parameter"}
        base_dir = self._BASE_DIR
        target, err = self.resolve_path(path)
        if err:
            return err
        if target == base_dir and not self.open_access:
            return {"error": "Refusing to delete the workspace root"}
        if not os.path.exists(target):
            return {"error": f"File not found: {path}"}
        try:
            if os.path.isdir(target):
                import shutil
                shutil.rmtree(target)
            else:
                os.remove(target)
            return {"status": "success", "deleted": path}
        except Exception as e:
            return {"error": str(e)}

    def _do_file_info(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Retrieves detailed file metadata."""
        path = params.get("path", "").strip()
        if not path:
            return {"error": "Missing 'path' parameter"}
        target, err = self.resolve_path(path)
        if err:
            return err
        if not os.path.exists(target):
            return {"error": f"Path not found: {path}"}
        st = os.stat(target)
        is_dir = os.path.isdir(target)
        return {
            "path": path,
            "is_directory": is_dir,
            "size_bytes": st.st_size if not is_dir else None,
            "modified": datetime.datetime.fromtimestamp(st.st_mtime).isoformat(),
            "created": datetime.datetime.fromtimestamp(st.st_ctime).isoformat()
        }

    def _do_system_info(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Gathers system vitals, hardware resources, and environment status."""
        import platform, shutil
        info = {
            "os": f"{platform.system()} {platform.release()}",
            "machine": platform.machine(),
            "python_version": platform.python_version(),
            "cpu_count": os.cpu_count() or 1,
            "timestamp": datetime.datetime.now().isoformat()
        }
        # Disk usage
        try:
            du = shutil.disk_usage(self._BASE_DIR)
            info["disk"] = {
                "total_gb": round(du.total / (1024**3), 2),
                "used_gb": round(du.used / (1024**3), 2),
                "free_gb": round(du.free / (1024**3), 2),
                "percent_used": round((du.used / du.total) * 100, 1)
            }
        except Exception:
            pass
        # Memory info from /proc/meminfo if available (Linux)
        try:
            if os.path.exists("/proc/meminfo"):
                mem = {}
                with open("/proc/meminfo") as f:
                    for line in f:
                        parts = line.split(":")
                        if len(parts) == 2:
                            k = parts[0].strip()
                            v = parts[1].strip().split()[0]
                            mem[k] = int(v)
                total_kb = mem.get("MemTotal", 0)
                avail_kb = mem.get("MemAvailable", 0)
                used_kb = total_kb - avail_kb
                info["memory"] = {
                    "total_mb": round(total_kb / 1024, 1),
                    "used_mb": round(used_kb / 1024, 1),
                    "available_mb": round(avail_kb / 1024, 1),
                    "percent_used": round((used_kb / total_kb) * 100, 1) if total_kb else 0
                }
        except Exception:
            pass
        # Load avg
        try:
            if hasattr(os, "getloadavg"):
                info["load_avg"] = [round(x, 2) for x in os.getloadavg()]
        except Exception:
            pass
        return info

    def _do_process_list(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Lists active running processes with resource metrics."""
        limit = int(params.get("limit", 20))
        try:
            proc = subprocess.run(
                ["ps", "-eo", "pid,user,%cpu,%mem,comm", "--sort=-%cpu"],
                capture_output=True, text=True, timeout=5
            )
            lines = proc.stdout.strip().splitlines()
            processes = []
            if len(lines) > 1:
                for line in lines[1:limit+1]:
                    parts = line.split(None, 4)
                    if len(parts) >= 5:
                        processes.append({
                            "pid": int(parts[0]) if parts[0].isdigit() else parts[0],
                            "user": parts[1],
                            "cpu_percent": float(parts[2]) if parts[2].replace('.', '', 1).isdigit() else 0.0,
                            "mem_percent": float(parts[3]) if parts[3].replace('.', '', 1).isdigit() else 0.0,
                            "command": parts[4]
                        })
            return {"count": len(processes), "processes": processes}
        except Exception as e:
            return {"error": str(e)}

    # Services the Library itself depends on: a model-chosen kill of these
    # (e.g. Unsloth's llama-server) would take the Librarian down with it.
    _PROTECTED_CMDLINE = ("llama-server", "unsloth", "ollama serve",
                         "uvicorn gui:app", "the-library", "hermes-mesh")

    def _pid_protected(self, pid_int: int) -> bool:
        if pid_int <= 1 or pid_int == os.getpid():
            return True
        extra = os.environ.get("LIBRARY_PROTECTED_PIDS", "")
        if pid_int in {int(x) for x in extra.replace(",", " ").split() if x.strip().isdigit()}:
            return True
        # Ancestors of this process (session manager / supervisor chain).
        pid = os.getpid()
        for _ in range(16):
            try:
                with open(f"/proc/{pid}/stat", encoding="utf-8") as fh:
                    ppid = int(fh.read().rsplit(") ", 1)[-1].split()[1])
            except Exception:
                break
            if ppid <= 1:
                break
            if ppid == pid_int:
                return True
            pid = ppid
        try:
            with open(f"/proc/{pid_int}/cmdline", "rb") as fh:
                cmdline = fh.read().decode("utf-8", "ignore").lower()
        except Exception:
            return False
        return any(marker in cmdline for marker in self._PROTECTED_CMDLINE)

    def _do_process_kill(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Safely terminates a user process by PID."""
        pid = params.get("pid")
        if not pid or not str(pid).isdigit():
            return {"error": "Invalid or missing PID"}
        pid_int = int(pid)
        if self._pid_protected(pid_int):
            return {"error": "Protected process cannot be killed"}
        try:
            os.kill(pid_int, 15) # SIGTERM
            return {"status": "success", "pid": pid_int, "signal": "SIGTERM"}
        except Exception as e:
            return {"error": str(e)}

    def _do_screen_info(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Checks display environment and available screen resolution."""
        disp = os.environ.get("DISPLAY")
        wayland = os.environ.get("WAYLAND_DISPLAY")
        info = {
            "display": disp or "None",
            "wayland": wayland or "None",
            "has_gui_session": bool(disp or wayland)
        }
        try:
            proc = subprocess.run(["xrandr", "--current"], capture_output=True, text=True, timeout=3)
            if proc.returncode == 0:
                modes = re.findall(r'(\d+x\d+)\s+(\d+\.\d+)\*', proc.stdout)
                if modes:
                    info["resolution"] = modes[0][0]
                    info["refresh_rate"] = modes[0][1]
        except Exception:
            pass
        return info

    def _do_terminal_execute(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Run a command as the host account (argv when simple, shell only
        when the command actually uses shell syntax — see safe_command)."""
        from library_runtime.safe_command import run_command, clamp_timeout
        cmd = params.get("command") or params.get("cmd") or ""
        timeout = clamp_timeout(params.get("timeout", 30))
        cwd = params.get("cwd") or self._BASE_DIR
        try:
            proc = run_command(cmd, timeout=timeout, cwd=cwd)
            return {
                "command": cmd,
                "stdout": proc.stdout,
                "stderr": proc.stderr,
                "exit_code": proc.returncode,
                "status": "success" if proc.returncode == 0 else "error"
            }
        except subprocess.TimeoutExpired:
            return {"command": cmd, "error": "Command timed out", "status": "timeout"}
        except Exception as e:
            return {"command": cmd, "error": str(e), "status": "error"}
