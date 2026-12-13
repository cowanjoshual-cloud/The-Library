"""Rehearse a source release, then explicitly select it for a future launch."""
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import stat
import subprocess
import tempfile
import threading
import time

from .upgrade_sandbox import RehearsalError, rehearse, write_driver


SOURCE_ROOT = Path(__file__).resolve().parents[1]
STATE_DIR = ".blue-green"
EDITABLE_DIRS = {"library_runtime", "library_parts", "live_panels", "tests", "desk", "config", "deploy", "evals"}
EDITABLE_SUFFIXES = {".py", ".js", ".css", ".html", ".json", ".md", ".sh", ".service", ".txt", ".spec"}
ID = re.compile(r"[a-f0-9]{64}")
MAX_FILES = 800
MAX_BYTES = 12 << 20
MAX_CHANGED = 200 << 10
RECEIPT_SECONDS = 1800
CORE_UPGRADE = "Core source changes require a separate Blue/Green rehearsal and explicit promotion."
_LOCK = threading.RLock()
_ADMISSION = threading.Lock()


class UpgradeError(ValueError):
    pass


def _path(name):
    if (not isinstance(name, str) or not name or "\x00" in name or "\\" in name
            or any(ord(c) < 32 for c in name) or name.startswith("/")
            or any(p in ("", ".", "..") for p in name.split("/"))):
        raise UpgradeError("Expected a project-relative source path")
    return PurePosixPath(name)


def _editable(name):
    target = _path(name)
    if (target.parts[0].startswith(".") or (len(target.parts) > 1 and target.parts[0] not in EDITABLE_DIRS)
            or any(p.startswith(".") or p == "__pycache__" for p in target.parts)
            or target.suffix not in EDITABLE_SUFFIXES):
        raise UpgradeError(f"Not a supported source path: {name}")
    return target


def is_source_target(path):
    """Guard self-modifier source writes, not generic host access."""
    roots = (SOURCE_ROOT, Path(os.environ.get("LIBRARY_BLUE_ROOT", str(SOURCE_ROOT))).resolve())
    volatile = (Path(os.environ.get("LIBRARY_HOME") or roots[1]).resolve() / "library" / STATE_DIR)
    lexical = Path(os.path.abspath(path))
    for candidate in (lexical, lexical.resolve()):
        if candidate.is_relative_to(volatile):
            return True
        for root in roots:
            if candidate.is_relative_to(root):
                relative = candidate.relative_to(root)
                if not relative.parts or relative.parts[0] not in ("library", "sessions", ".history"):
                    return True
    return False


def _git(root, *args):
    try:
        return subprocess.run(["git", "-c", "core.fsmonitor=false", "-C", str(root), *args],
                              capture_output=True, check=True, timeout=15).stdout
    except (OSError, subprocess.SubprocessError):
        raise UpgradeError("Could not verify the Blue source checkout with Git") from None


def _read_file(root, name):
    path = root / _path(name)
    if not path.is_file() or path.resolve() != path or path.stat().st_size > MAX_BYTES:
        raise UpgradeError(f"Source is not a regular in-tree file: {name}")
    info = path.stat()
    mode = 0o755 if info.st_mode & stat.S_IXUSR else 0o644
    return mode, path.read_bytes()


def _read_git(root):
    head = _git(root, "rev-parse", "--verify", "HEAD").decode().strip()
    items = _git(root, "ls-tree", "--full-tree", "-r", "-z", head).split(b"\0")
    if len(items) > MAX_FILES + 1 or len(items) < 2:
        raise UpgradeError("Blue tracked source size is unsupported")
    files, size = {}, 0
    for item in filter(None, items):
        prefix, raw = item.split(b"\t", 1)
        mode, kind, obj = prefix.decode().split()
        name = raw.decode()
        if kind != "blob" or mode not in ("100644", "100755"):
            raise UpgradeError(f"Unsupported tracked source object: {name}")
        bits, body = _read_file(root, name)
        size += len(body)
        if size > MAX_BYTES:
            raise UpgradeError("Blue tracked source is too large for rehearsal")
        raw = b"blob " + str(len(body)).encode() + b"\0" + body
        digest = hashlib.new("sha1" if len(obj) == 40 else "sha256", raw).hexdigest()
        if digest != obj or bits != int(mode, 8) & 0o777:
            raise UpgradeError(f"Blue has tracked changes; stage a clean baseline first: {name}")
        files[name] = (bits, body)
    if _git(root, "rev-parse", "--verify", "HEAD").decode().strip() != head:
        raise UpgradeError("Blue revision moved while capturing source. Retry.")
    return head, files


def _manifest(files):
    return {name: [mode, hashlib.sha256(body).hexdigest()] for name, (mode, body) in files.items()}


def _digest(manifest):
    return hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _json(path):
    try:
        with path.open(encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError
        return data
    except (OSError, ValueError):
        raise UpgradeError(f"Invalid upgrade record: {path.name}") from None


def _selection(state):
    path = state / "selection.json"
    value = _json(path) if path.exists() else {"generation": 0, "selected": None, "previous": None}
    if (set(value) != {"generation", "selected", "previous"} or type(value["generation"]) is not int
            or value["generation"] < 0 or any(v is not None and (not isinstance(v, str) or not ID.fullmatch(v))
                                           for v in (value["selected"], value["previous"]))):
        raise UpgradeError("Invalid Blue/Green selection")
    return value


def _atomic_json(path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as f:
        temp = Path(f.name)
        try:
            json.dump(value, f, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


@contextmanager
def _selection_lock(state):
    """Serialize promotion/rollback, including offline rollback from the launcher."""
    try:
        import fcntl
    except ImportError:
        raise UpgradeError("Selecting a retained release requires the supported Linux launcher") from None
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (state / "selection.lock").open("a", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def _release_files(state, release):
    if not isinstance(release, str) or not ID.fullmatch(release):
        raise UpgradeError("Invalid release ID")
    directory = state / "releases" / release
    source = directory / "source"
    if source.resolve() != source:
        raise UpgradeError("Release source must not be a symlink")
    expected = _json(directory / "manifest.json")
    if len(expected) > MAX_FILES or _digest(expected) != release:
        raise UpgradeError("Release manifest does not match its ID")
    paths = [p for p in source.rglob("*") if not p.is_dir() or p.is_symlink()]
    if {p.relative_to(source).as_posix() for p in paths} != set(expected):
        raise UpgradeError("Staged release file set changed")
    files, size = {}, 0
    for name in expected:
        files[name] = _read_file(source, name)
        size += len(files[name][1])
        if size > MAX_BYTES:
            raise UpgradeError("Staged release source is too large")
    if expected != _manifest(files):
        raise UpgradeError("Staged release bytes changed")
    return source, files


def selected_source(blue, home):
    """Called by the stable launcher on a deliberate next start."""
    state = Path(home).resolve() / "library" / STATE_DIR
    choice = _selection(state)["selected"]
    if not choice:
        return Path(blue).resolve()
    return _release_files(state, choice)[0]


def _write_tree(root, files):
    for name, (mode, body) in files.items():
        dest = root / _path(name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(body)
        dest.chmod(mode)


def _changes(files, changes):
    if not isinstance(changes, list) or not 1 <= len(changes) <= 16:
        raise UpgradeError("Supply one to sixteen source edits")
    result, edited, size = dict(files), set(), 0
    for edit in changes:
        if not isinstance(edit, dict) or set(edit) not in ({"path", "content"}, {"path", "old", "new"}):
            raise UpgradeError("Supply each path with content, or with an exact old/new replacement")
        name = _editable(edit["path"]).as_posix()
        if name in edited:
            raise UpgradeError(f"Duplicate edit: {name}")
        edited.add(name)
        mode, old = files.get(name, (0o644, b""))
        if name in files:
            # These actions edit source text; binary replacement isn't an alternate write path.
            try:
                previous = old.decode()
            except UnicodeError:
                raise UpgradeError(f"Not a text source file: {name}") from None
        else:
            previous = ""
        if "content" in edit:
            text = edit["content"]
        else:
            before, after = edit["old"], edit["new"]
            if (not isinstance(before, str) or not before or not isinstance(after, str)
                    or previous.count(before) != 1):
                raise UpgradeError(f"Exact replacement in {name} must match once")
            text = previous.replace(before, after, 1)
        if not isinstance(text, str):
            raise UpgradeError(f"Expected text for {name}")
        new = text.encode()
        size += len(new)
        if size > MAX_CHANGED:
            raise UpgradeError("Source edits are too large")
        result[name] = mode, new
    if files == result or len(result) > MAX_FILES or sum(len(b) for _, b in result.values()) > MAX_BYTES:
        raise UpgradeError("Candidate must change source and stay within the rehearsal size limit")
    return result, sorted(edited)


@dataclass(frozen=True)
class _Receipt:
    baseline: str
    selection: dict
    candidate: str
    files: dict
    expires: float


class UpgradeManager:
    """Receipts are private process state, never parsed from user-supplied attestations."""
    def __init__(self, source, storage):
        self.root = Path(source).resolve()
        self.state = Path(storage).resolve() / STATE_DIR
        self._receipts = {}

    def _baseline(self):
        if self.root.parent.parent == self.state / "releases" and self.root.name == "source":
            release = self.root.parent.name
            _, files = _release_files(self.state, release)
            return release, files
        ref, files = _read_git(self.root)
        # Include the actual commit plus exact file modes and bytes.
        return ref + ":" + _digest(_manifest(files)), files

    def _prune(self):
        for token, plan in list(self._receipts.items()):
            if time.monotonic() >= plan.expires:
                self._receipts.pop(token, None)

    def prepare(self, edits):
        if not _ADMISSION.acquire(blocking=False):
            raise UpgradeError("A Green rehearsal is already running")
        try:
            return self._prepare(edits)
        finally:
            _ADMISSION.release()

    def _prepare(self, edits):
        with _LOCK:
            self._prune()
            baseline, files = self._baseline()
            selection = _selection(self.state)
            candidate, changed = _changes(files, edits)
        with tempfile.TemporaryDirectory(prefix="library-green-") as tmp:
            stage = Path(tmp)
            source = stage / "candidate"
            _write_tree(source, candidate)
            # A patch can't make itself pass by deleting or weakening previous tests.
            tests = stage / "baseline-tests"
            original = {n.removeprefix("tests/"): data for n, data in files.items() if n.startswith("tests/")}
            if not original:
                raise UpgradeError("Blue baseline has no regression tests")
            _write_tree(tests, original)
            driver = stage / "driver.py"
            write_driver(driver)
            rehearse(source, driver, tests, changed_tests=any(n.startswith("tests/") for n in changed))
        with _LOCK:
            if self._baseline()[0] != baseline or _selection(self.state) != selection:
                raise UpgradeError("Blue or the release selection changed during rehearsal; rehearse again")
            self._prune()
            while len(self._receipts) >= 4:
                self._receipts.pop(next(iter(self._receipts)))
            token = secrets.token_urlsafe(32)
            digest = _digest(_manifest(candidate))
            self._receipts[token] = _Receipt(baseline, selection, digest, candidate, time.monotonic() + RECEIPT_SECONDS)
        return {"status": "success", "receipt": token, "candidate": digest, "paths": changed,
                "result": "Green boot and regression checks passed; Blue was not changed."}

    def _stage_release(self, plan):
        releases = self.state / "releases"
        releases.mkdir(mode=0o700, parents=True, exist_ok=True)
        final = releases / plan.candidate
        if not final.exists():
            with tempfile.TemporaryDirectory(prefix=".stage-", dir=releases) as tmp:
                temp = Path(tmp)
                _write_tree(temp / "source", plan.files)
                _atomic_json(temp / "manifest.json", _manifest(plan.files))
                os.replace(temp, final)
        _release_files(self.state, plan.candidate)

    def promote(self, token):
        with _LOCK:
            self._prune()
            plan = self._receipts.pop(token, None)
        if plan is None:
            raise UpgradeError("No current passing rehearsal for that receipt")
        with _selection_lock(self.state):
            choice = _selection(self.state)
            if self._baseline()[0] != plan.baseline or choice != plan.selection:
                raise UpgradeError("Tested baseline or release selection changed; rehearse again")
            if _digest(_manifest(plan.files)) != plan.candidate:
                raise UpgradeError("Tested candidate no longer matches its content")
            self._stage_release(plan)
            if self._baseline()[0] != plan.baseline or _selection(self.state) != choice:
                raise UpgradeError("Tested baseline or release selection changed; rehearse again")
            selection = {"generation": choice["generation"] + 1, "selected": plan.candidate,
                         "previous": choice["selected"]}
            _atomic_json(self.state / "selection.json", selection)
        return {"status": "success", "release": plan.candidate,
                "result": "Green selected for the next supported launch. The running process was not changed."}

    def rollback(self):
        with _selection_lock(self.state):
            choice = _selection(self.state)
            if choice["generation"] == 0:
                raise UpgradeError("No staged selection to roll back")
            if choice["previous"] is not None:
                _release_files(self.state, choice["previous"])
            restored = {"generation": choice["generation"] + 1, "selected": choice["previous"],
                        "previous": choice["selected"]}
            _atomic_json(self.state / "selection.json", restored)
        return {"status": "success", **restored,
                "result": "Previous source selected for the next launch; no running process was restarted."}

    def status(self):
        active = self.root.parent.name if self.root.parent.parent == self.state / "releases" else "blue"
        return {"status": "success", "running": active, **_selection(self.state)}


def run_action(manager, action, args):
    try:
        if action == "status" and not args:
            return manager.status()
        if action == "rehearse" and set(args) == {"changes"}:
            return manager.prepare(args["changes"])
        if action == "promote" and set(args) == {"receipt"} and isinstance(args["receipt"], str):
            return manager.promote(args["receipt"])
        if action == "rollback" and not args:
            return manager.rollback()
        raise UpgradeError("Use status, rehearse {changes}, promote {receipt}, or rollback")
    except (UpgradeError, RehearsalError) as exc:
        return {"status": "error", "error": str(exc)}
    except (OSError, UnicodeError, ValueError):
        return {"status": "error", "error": "Could not verify or stage upgrade state; no new selection was made"}
