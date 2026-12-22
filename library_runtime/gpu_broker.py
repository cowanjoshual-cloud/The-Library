"""GPU broker — the arbiter in front of local model studio (upgrade item 5).

Design (Operator, 2026-12-13): the Librarian brain holds a resident profile
(``brain-q8-me``); media panels (image/video/audio generation) take EXCLUSIVE
leases on the GPU. Leases are evict-is-routable: a lease can evict the
resident brain (Studio swaps the loaded model), and eviction routes back —
when the lease releases, the brain profile is the default tenant again.

The lease signal PAUSES the job queue instead of letting deadlines expire
(3600s deadline vs long generations — paused ≠ failed): the Desk asks the
broker for its active lease each loop and extends open job deadlines by the
granted pause time.

Identity attestation on every model load: quant, context, chat-template
hash, per-shard GGUF sha256 (computed in a background thread, cached by
size+mtime), and resident-since. Studio is the source of truth for what is
loaded; the broker never starts or stops a model — it arbitrates and records.

State persists to ``library/gpu_broker.json`` (LIBRARY_HOME like JobStore).
Stdlib only; one lock; the Studio probe degrades to ``unreachable``.
"""
import hashlib
import json
import os
import threading
import time
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]

BRAIN_PROFILE_DEFAULT = "brain-q8-me"
LEASE_TTL_DEFAULT = 3600.0
HASH_CHUNK = 8 * 1024 * 1024
_FINGERPRINT_BYTES = 4 * 1024 * 1024


def _env_float(name, default):
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def studio_base():
    """Studio root from the compat base URL (…/v1 stripped), like local_studio.py."""
    base = (os.getenv("LIBRARY_OPENAI_COMPATIBLE_BASE_URL") or "").rstrip("/")
    return base.removesuffix("/v1") if base else ""


def _studio(path, timeout=3):
    """One Studio GET → parsed JSON, or None when Studio is unreachable."""
    base = studio_base()
    if not base:
        return None
    try:
        with urlopen(base + path, timeout=timeout) as response:
            return json.load(response)
    except (OSError, ValueError):
        return None


# /v1/models measures 8-15s on this host while Studio is busy (2026-12-17:
# 14.6s, 9.2s, then 0.08s warm), and attest()/status() both paid for it on
# every call. One TTL-cached listing serves repeat callers; the fast endpoints
# (/v1/status, /api/inference/status — ~0.02s measured) carry the loaded
# model's identity, so the slow catalog is only fetched when a DIFFERENT model
# must be attested.
_LISTING_TTL_S = float(os.getenv("LIBRARY_GPU_LISTING_TTL_S", "120"))
_listing_cache = {"at": 0.0, "data": None}


def _model_listing():
    """Cached Studio /v1/models listing (never raises; {} when unreachable)."""
    now = time.time()
    cached = _listing_cache["data"]
    if cached is not None and (now - _listing_cache["at"]) < _LISTING_TTL_S:
        return cached
    listing = _studio("/v1/models", timeout=10) or {}
    if listing:
        _listing_cache["data"] = listing
        _listing_cache["at"] = now
    return listing


def _gguf_files(model):
    """Shard GGUF files for a model id from the HF cache (mmproj excluded).
    Only the NEWEST snapshot directory counts — stale snapshots of the same
    model must not drag dead shards into the attestation."""
    slug = "models--" + model.replace("/", "--")
    root = Path(os.path.expanduser(os.getenv("HF_HOME", "~/.cache/huggingface"))) \
        / "hub" / slug / "snapshots"
    try:
        snapshots = sorted((p for p in root.glob("*") if p.is_dir()),
                           key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return []
    quant = (os.getenv("LIBRARY_QUANT") or "").lower()
    for snap in snapshots:
        try:
            files = sorted(p for p in snap.glob("*.gguf")
                           if "mmproj" not in p.name.lower())
        except OSError:
            continue
        if not files:
            continue
        if quant:
            matched = [p for p in files if quant.lower() in p.name.lower()]
            if matched:
                return matched
        return files
    return []


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(HASH_CHUNK)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _fingerprint(paths):
    """Fast identity when the cache path is unknown: size + head/tail hash."""
    digest = hashlib.sha256()
    total = 0
    for path in paths:
        try:
            size = path.stat().st_size
        except OSError:
            continue
        total += size
        try:
            with open(path, "rb") as fh:
                digest.update(fh.read(_FINGERPRINT_BYTES))
                if size > _FINGERPRINT_BYTES:
                    fh.seek(max(0, size - _FINGERPRINT_BYTES))
                    digest.update(fh.read(_FINGERPRINT_BYTES))
        except OSError:
            continue
    return {"files": [{"file": str(p), "bytes": p.stat().st_size if p.exists() else 0}
                      for p in paths], "total_bytes": total,
            "sha256_head_tail": digest.hexdigest(), "hash": "fingerprint"}


class GpuBroker:
    def __init__(self, path=None):
        if path is None:
            base = os.environ.get("LIBRARY_HOME") or str(ROOT)
            path = os.path.join(base, "library", "gpu_broker.json")
        self.path = Path(path)
        self.lock = threading.RLock()
        self._hash_thread = None
        self._state = {"lease": None, "history": [], "brain": {},
                       "attestations": {}, "hashes": {}, "grant": time.time()}
        self._load()

    # -- persistence ---------------------------------------------------------

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                for key in ("lease", "history", "brain", "attestations",
                            "hashes", "grant"):
                    if key in data:
                        self._state[key] = data[key]
        except (OSError, ValueError):
            pass  # absent or corrupt state starts clean; never fatal

    def _save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self._state, fh, indent=1)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
        except OSError:
            pass  # state is a convenience; the live object stays authoritative

    def _event(self, event, **fields):
        entry = {"event": event, "at": time.time(), **fields}
        self._state["history"].append(entry)
        del self._state["history"][:-100]  # bounded: last 100 transitions
        return entry

    # -- configuration ---------------------------------------------------------

    @property
    def enabled(self):
        return os.getenv("LIBRARY_GPU_BROKER", "1") != "0"

    def brain_profile(self):
        return os.getenv("LIBRARY_GPU_BRAIN_PROFILE", BRAIN_PROFILE_DEFAULT)

    def brain_model(self):
        return os.getenv("LIBRARY_LIBRARIAN_MODEL") or ""

    def lease_ttl(self):
        return _env_float("LIBRARY_GPU_LEASE_TTL", LEASE_TTL_DEFAULT)

    # -- leases ----------------------------------------------------------------

    def active_lease(self):
        """The live lease, or None. An expired lease is released in place
        (history records the eviction) so every reader sees one truth."""
        with self.lock:
            lease = self._state.get("lease")
            if not lease:
                return None
            if float(lease.get("expires", 0)) > time.time():
                return dict(lease)
            self._state["lease"] = None
            self._event("lease_expired", holder=lease.get("holder"),
                        model=lease.get("model"))
            self._save()
            return None

    def acquire(self, holder, ttl=None, model=None, force=False):
        """Exclusive lease for a media panel. Same holder renews; another
        live holder denies unless force (evict — eviction is routable: the
        brain profile routes back on release)."""
        holder = str(holder or "").strip()
        if not holder:
            return {"granted": False, "error": "A lease needs a holder."}
        ttl = float(ttl) if ttl else self.lease_ttl()
        now = time.time()
        with self.lock:
            current = self.active_lease()
            brain_model = self.brain_model()
            if current and current.get("holder") != holder:
                if not force:
                    return {"granted": False, "reason": "held",
                            "holder": current.get("holder"),
                            "expires": current.get("expires")}
                self._event("evicted", holder=current.get("holder"),
                            model=current.get("model"), by=holder)
            if current is None and not force:
                # Eviction of the resident brain is recorded: the lease takes
                # the GPU, and release routes back to the brain profile.
                studio = _studio("/v1/status") or {}
                loaded = studio.get("loaded") or []
                if brain_model and brain_model in loaded:
                    self._event("lease_takes_gpu", evicted_resident=brain_model,
                                holder=holder)
            lease = {"holder": holder, "model": model or "",
                     "acquired": now, "expires": now + ttl, "ttl": ttl}
            self._state["lease"] = lease
            self._state["grant"] = now
            if not current or current.get("holder") != holder:
                self._event("lease_acquired", holder=holder, model=model,
                            ttl=ttl, renewed=bool(current))
            self._save()
            if model:
                self.attest(model)  # attestation on every model load
            return {"granted": True, "lease": dict(lease)}

    def release(self, holder=None):
        """Release the active lease (or one specific holder). Eviction routes
        back: the brain profile is the default tenant again."""
        with self.lock:
            lease = self.active_lease()
            if not lease:
                return {"released": None}
            if holder and lease.get("holder") != str(holder):
                return {"released": None, "reason": "holder_mismatch",
                        "holder": lease.get("holder")}
            self._state["lease"] = None
            self._event("lease_released", holder=lease.get("holder"),
                        model=lease.get("model"), routes_to=self.brain_profile())
            self._save()
            return {"released": lease}

    def renew(self, holder, ttl=None):
        with self.lock:
            lease = self.active_lease()
            if not lease or lease.get("holder") != str(holder):
                return {"renewed": False, "reason": "no_active_lease_for_holder",
                        "holder": lease.get("holder") if lease else None}
            ttl = float(ttl) if ttl else self.lease_ttl()
            lease["expires"] = time.time() + ttl
            lease["ttl"] = ttl
            self._state["grant"] = time.time()
            self._event("lease_renewed", holder=holder, expires=lease["expires"])
            self._save()
            return {"renewed": True, "lease": dict(lease)}

    # -- queue pause signal ------------------------------------------------------

    def pause_grant(self):
        """Seconds of NEW exclusive-lease pause since the last grant. The Desk
        calls this every loop and extends open job deadlines by the result:
        a long generation pauses the queue instead of expiring it. Paused ≠
        failed."""
        now = time.time()
        with self.lock:
            lease = self.active_lease()
            if not lease:
                self._state["grant"] = now
                return 0.0
            last = float(self._state.get("grant") or now)
            elapsed = max(0.0, now - last)
            self._state["grant"] = now
            return elapsed

    # -- identity attestation ---------------------------------------------------

    def _hash_files(self, model, files):
        """Background sha256 of every shard, cached by size+mtime. A 38GB Q8
        takes minutes; the state says 'computing' until it lands."""
        cached = self._state["hashes"].get(model) or {}
        stamp = {str(p): (p.stat().st_size, int(p.stat().st_mtime))
                 for p in files if p.exists()}
        if (cached.get("status") == "done"
                and {f["file"]: [f["bytes"], f["mtime"]] for f in cached.get("files", [])}
                == {k: [v[0], v[1]] for k, v in stamp.items()}):
            return cached
        self._state["hashes"][model] = {"status": "computing", "files": [
            {"file": str(p), "bytes": s, "mtime": m, "sha256": None}
            for p, (s, m) in sorted(stamp.items())]}
        self._save()

        def work():
            result = {"status": "done", "files": []}
            for p, (size, mtime) in sorted(stamp.items()):
                try:
                    digest = _sha256_file(Path(p))
                    result["files"].append({"file": p, "bytes": size,
                                            "mtime": mtime, "sha256": digest})
                except OSError:
                    result["files"].append({"file": p, "bytes": size,
                                            "mtime": mtime, "sha256": None,
                                            "error": "unreadable"})
            with self.lock:
                self._state["hashes"][model] = result
                self._save()

        self._hash_thread = threading.Thread(
            name="gpu-broker-hash-" + model.split("/")[-1], target=work, daemon=True)
        self._hash_thread.start()
        return self._state["hashes"][model]

    def join_hashes(self, timeout=600):
        """Block until a running background hash finishes (tests, impatient
        callers)."""
        thread = self._hash_thread
        if thread and thread.is_alive():
            thread.join(timeout)
        return self._hash_thread is None or not self._hash_thread.is_alive()

    def attest(self, model=None):
        """Identity attestation for a model load: what Studio says is loaded,
        the chat-template hash, the shard identity, and resident-since."""
        studio = _studio("/v1/status") or {}
        # Follow-loaded: with no pinned brain model, attest whatever Studio
        # currently has loaded/serving rather than an empty env name — but
        # never promote a diffusion/generation model to "brain" (explicit
        # attest(model=...) for a media model still records its identity).
        _loaded_chat = ([] if studio.get("is_diffusion") else
                        (studio.get("loaded") or studio.get("serving") or []))
        model = (model or self.brain_model()
                 or (_loaded_chat or [""])[0]
                 or (None if studio.get("is_diffusion") else studio.get("active_model"))
                 or "")
        # The loaded model's identity comes from the fast /v1/status snapshot
        # already read above (~0.02s); /v1/models (8-15s under load, 2026-12-17)
        # is only fetched for a model that is not the loaded one. The snapshot
        # carries quant/context for the live Studio build, but a field it omits
        # is backfilled from the TTL-cached listing so attestation never loses
        # identity data (and the cached listing costs nothing on repeat calls).
        known = list(studio.get("loaded") or studio.get("serving") or [])
        row = {"quant": studio.get("gguf_variant"),
               "context_length": studio.get("context_length")}
        need_listing = (not model or model not in known
                        or row["quant"] is None or row["context_length"] is None)
        if need_listing:
            listed = next((m for m in _model_listing().get("data", [])
                           if m.get("id") == model), None)
            if listed:
                row["quant"] = listed.get("quant") or row["quant"]
                row["context_length"] = listed.get("context_length") or row["context_length"]
        loaded = model in (studio.get("loaded") or [])
        template = studio.get("chat_template") or ""
        now = time.time()
        with self.lock:
            brain = self._state.setdefault("brain", {})
            if loaded:
                if not brain.get("resident_since"):
                    brain["resident_since"] = now
                brain["model"], brain["profile"] = model, self.brain_profile()
                brain["last_seen_loaded"] = now
            brain["loaded_now"] = list(studio.get("loaded") or [])
            att = self._state["attestations"].setdefault(model, {})
            att.update({
                "model": model,
                "quant": row.get("quant") or studio.get("gguf_variant"),
                "context_length": row.get("context_length"),
                "loaded": loaded,
                "template_sha256": hashlib.sha256(template.encode()).hexdigest()[:32]
                if template else None,
                "template_chars": len(template),
                "attested_at": now,
            })
            if loaded and not att.get("resident_since"):
                att["resident_since"] = now
            files = _gguf_files(model) if model else []
            if files:
                att["hash"] = self._hash_files(model, files)
            elif not att.get("hash"):
                att["hash"] = {"status": "unresolved",
                               "note": "no GGUF files found in the HF cache"}
            self._save()
            return json.loads(json.dumps(att))  # deep copy for the caller

    def hash_status(self, model=None):
        model = model or self.brain_model()
        with self.lock:
            return self._state["hashes"].get(model)

    # -- views -------------------------------------------------------------------

    def brief(self):
        """Small status for the Desk status poll (no Studio round-trip)."""
        with self.lock:
            lease = self.active_lease()
            brain = dict(self._state.get("brain") or {})
            hashes = self._state["hashes"].get(self.brain_model()) or {}
            return {"enabled": self.enabled, "profile": self.brain_profile(),
                    "lease": lease, "resident_since": brain.get("resident_since"),
                    "loaded_now": brain.get("loaded_now") or [],
                    "hash_status": hashes.get("status")}

    def status(self):
        """Broker state + a live Studio snapshot (degrades to unreachable)."""
        brief = self.brief()
        studio = _studio("/v1/status")
        listing = _model_listing()  # TTL-cached: /v1/models is 8-15s under load
        active = _studio("/api/inference/active-generations", timeout=2)
        with self.lock:
            return {
                "broker": brief,
                "lease": brief["lease"],
                "brain": {**brief, "profile": self.brain_profile(),
                          "model": self.brain_model()},
                "history": self._state["history"][-20:],
                "attestations": json.loads(json.dumps(self._state["attestations"])),
                "hashes": json.loads(json.dumps(self._state["hashes"])),
                "studio": {
                    "reachable": studio is not None,
                    "loaded": (studio or {}).get("loaded"),
                    "gguf_variant": (studio or {}).get("gguf_variant"),
                    "active_model": (studio or {}).get("active_model"),
                    "active_generations": (active or {}).get("count"),
                    "models": [m.get("id") for m in (listing or {}).get("data", [])],
                },
            }


_broker = None
_broker_lock = threading.Lock()


def get():
    """The process-wide broker singleton (panel, Desk and routes share it)."""
    global _broker
    with _broker_lock:
        if _broker is None:
            _broker = GpuBroker()
        return _broker