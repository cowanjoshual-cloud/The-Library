import json
import os
import uuid
import datetime
import hashlib
import re
from typing import List, Dict, Any, Optional
from library_runtime.memory import TheLibraryMemory

class Session:
    def __init__(self, name: str, memory_web: TheLibraryMemory):
        self.id = str(uuid.uuid4())
        self.name = name
        self.memory = memory_web
        self.history: List[Dict[str, str]] = [] # List of turns {"role": "...", "content": "..."}
        self.entry_ids: List[str] = [] # List of LibraryEntry IDs associated with this session

    def add_turn(self, role: str, content: str, entry_id: Optional[str] = None):
        self.history.append({"role": role, "content": content})
        if entry_id and entry_id not in self.entry_ids:
            self.entry_ids.append(entry_id)

    def get_recent_history(self, max_turns: int = 4) -> List[Dict[str, str]]:
        """Returns the most recent N conversation turns to keep downstream prompts compact."""
        return self.history[-max_turns:] if self.history else []

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "history": self.history,
            "entry_ids": self.entry_ids,
            "updated_at": datetime.datetime.now().isoformat()
        }

    def to_markdown(self) -> str:
        md = []
        md.append(f"# 📖 Session Log: {self.name}\n")
        md.append(f"- **Session ID:** `{self.id}`")
        md.append(f"- **Total Turns:** {len(self.history)}")
        md.append(f"- **Associated Library Folios:** {len(self.entry_ids)}\n")
        md.append("## Folio References\n")
        if self.entry_ids:
            for eid in self.entry_ids:
                md.append(f"- 📄 [Folio: {eid}](../library/entries/{eid}.md)")
        else:
            md.append("*No completed folios yet recorded in this session.*")
        md.append("\n## Conversation Transcript\n")
        for turn in self.history:
            role_badge = "👤 User" if turn["role"] == "user" else "📚 The Library"
            md.append(f"### {role_badge}\n{turn['content']}\n")
        return "\n".join(md)


class SessionManager:
    """Handles creation and persistence of sessions in both JSON and Markdown."""
    def __init__(self, memory_web: TheLibraryMemory):
        self.memory = memory_web
        self.sessions: Dict[str, Session] = {} # ID -> Session
        project_home = os.path.dirname(os.path.abspath(memory_web.storage_dir))
        self.base_path = os.path.join(project_home, "sessions")
        os.makedirs(self.base_path, exist_ok=True)

    @staticmethod
    def _safe_stem(name: str) -> str:
        """Create a stable, filesystem-safe stem without path separators."""
        label = re.sub(r"[^A-Za-z0-9._-]+", "_", (name or "session")).strip("._-")[:64]
        label = label or "session"
        digest = hashlib.sha256((name or "session").encode("utf-8")).hexdigest()[:10]
        return f"{label}_{digest}"

    def create_session(self, name: str) -> Session:
        new_session = Session(name, self.memory)
        self.sessions[new_session.id] = new_session
        return new_session

    def save_session(self, session_id: str):
        session = self.sessions.get(session_id)
        if session:
            # 1. Save JSON safely via atomic write (unique tmp per write so
            #    concurrent savers in this process cannot collide).
            stem = self._safe_stem(session.name)
            json_filename = f"{stem}.json"
            json_path = os.path.join(self.base_path, json_filename)
            tmp_json_path = f"{json_path}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
            with open(tmp_json_path, 'w', encoding='utf-8') as f:
                json.dump(session.to_dict(), f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_json_path, json_path)

            # 2. Save Human-Readable Markdown
            md_filename = f"{stem}.md"
            md_path = os.path.join(self.base_path, md_filename)
            tmp_md_path = f"{md_path}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
            with open(tmp_md_path, 'w', encoding='utf-8') as f:
                f.write(session.to_markdown())
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_md_path, md_path)

            return json_path
        return None

    def load_session(self, name: str) -> Optional[Session]:
        filename = f"{self._safe_stem(name)}.json"
        path = os.path.join(self.base_path, filename)
        if not os.path.exists(path):
            legacy_name = f"{name.replace(' ', '_')}.json"
            legacy_path = os.path.realpath(os.path.join(self.base_path, legacy_name))
            root = os.path.realpath(self.base_path)
            try:
                if os.path.commonpath([root, legacy_path]) == root:
                    path = legacy_path
            except ValueError:
                pass
        if os.path.isfile(path) and not os.path.islink(path):
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                new_session = Session(data["name"], self.memory)
                new_session.id = data["id"]
                new_session.history = data.get("history", [])
                new_session.entry_ids = data.get("entry_ids", [])
                self.sessions[new_session.id] = new_session
                return new_session
            except Exception as e:
                print(f" [SessionManager] Warning loading session {name}: {e}. Reinitializing.")
                return None
        return None
