from typing import Dict, Any
import os
import sys


import subprocess
import time


class FileTools:
    def _do_code_execute(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Run Python with the host account. Use trial for isolated calculations."""
        code = params.get("code") or params.get("script") or ""
        timeout = params.get("timeout", 10)
        if not code.strip():
            return {"error": "Missing 'code' parameter"}

        start_time = time.time()
        try:
            # Execute python in isolated subprocess
            proc = subprocess.run(
                [sys.executable, "-c", code],
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=self._BASE_DIR
            )
            duration = round(time.time() - start_time, 3)

            return {
                "status": "success" if proc.returncode == 0 else "error",
                "exit_code": proc.returncode,
                "stdout": proc.stdout.strip(),
                "stderr": proc.stderr.strip(),
                "duration_seconds": duration
            }
        except subprocess.TimeoutExpired:
            return {
                "status": "timeout",
                "exit_code": -1,
                "error": f"Code execution timed out after {timeout} seconds.",
                "duration_seconds": timeout
            }
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def _do_file_list(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Lists files and directories safely within the workspace."""
        rel_path = params.get("path", "").strip()
        base_dir = self._BASE_DIR
        target_path, err = self.resolve_path(rel_path) if rel_path else (base_dir, None)
        if err:
            return err
        if not os.path.exists(target_path):
            return {"error": f"Directory not found: {rel_path}"}
        if not os.path.isdir(target_path):
            return {"error": f"Path is not a directory: {rel_path}"}

        items = []
        for name in sorted(os.listdir(target_path)):
            if name.startswith(".git") or name == "__pycache__":
                continue
            item_path = os.path.join(target_path, name)
            is_dir = os.path.isdir(item_path)
            size = os.path.getsize(item_path) if not is_dir else None
            items.append({
                "name": name,
                "type": "directory" if is_dir else "file",
                "size_bytes": size
            })

        return {
            "path": target_path.replace(base_dir, "").lstrip("/") or ".",
            "items": items,
            "total_count": len(items)
        }

    def _do_file_read(self, params: Dict[str, Any]) -> Dict[str, Any]:
        path = params.get("path")
        if not path:
            return {"error": "Missing 'path' parameter"}
        abs_path, err = self.resolve_path(path)
        if err:
            return err
        if not os.path.exists(abs_path):
            return {"error": f"File not found: {path}"}
        with open(abs_path, 'r', encoding='utf-8') as f:
            return {"path": abs_path, "data": f.read()}

    def _do_file_write(self, params: Dict[str, Any]) -> Dict[str, Any]:
        path = params.get("path")
        content = params.get("content", "")
        if not path:
            return {"error": "Missing 'path' parameter"}
        abs_path, err = self.resolve_path(path)
        if err:
            return err
        os.makedirs(os.path.dirname(abs_path), exist_ok=True)
        with open(abs_path, 'w', encoding='utf-8') as f:
            f.write(content)
        return {"status": "success", "path": path, "bytes_written": len(content)}
