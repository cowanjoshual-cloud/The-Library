"""Persistent free-model inventory. Only the worker runs audits, between jobs."""
from copy import deepcopy
import json
from pathlib import Path
import threading
import time
from .assignments import assign, eligible
from .bench import measure
from .discovery import scan
from .provider_http import generate, ProviderError

HISTORY = ("tested", "ms", "passes", "observed", "error", "retry", "uses", "last_used")


class Catalog:
    def __init__(self, lib):
        self.lib = lib
        self.path = Path(lib.memory.storage_dir) / "providers.json"
        self.lock = threading.RLock()
        self.data = dict(models={}, assignments={}, checked=0, next=0, errors={}, reason="Pending tests")
        if self.path.exists():
            try:
                self.data.update(json.loads(self.path.read_text()))
            except (OSError, ValueError):
                pass

    def snapshot(self):
        with self.lock:
            data = deepcopy(self.data)
        data["assignments"] = {k: m for k, m in data["assignments"].items()
                               if eligible(data["models"].get(m, {}), k) and data["checked"] > time.time()-7200}
        # Standing free-tier floor: code and reasoning keep the good Google
        # model even when no tested catalog candidate exists for them.
        from .assignments import DEFAULTS
        for role, model in DEFAULTS.items():
            data["assignments"].setdefault(role, model)
        return data

    def save(self):
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(self.data, indent=2, sort_keys=True))
        temp.replace(self.path)

    def due(self):
        return time.time() >= self.data["next"]

    def audit(self, interrupted=lambda: False, batch=4):
        now = int(time.time())
        models, errors = scan()
        old = self.snapshot()
        for token, row in old["models"].items():
            if token in models:
                models[token].update({k: row[k] for k in HISTORY if k in row})
            elif row["provider"] in errors:
                models[token] = dict(row, state="stale")
        pending = sorted([(k, r) for k, r in models.items() if r["state"] == "candidate"
                          and r.get("remaining", 1) > 0 and (r.get("tested", 0) < now - 43200 or r.get("error"))
                          and r.get("retry", 0) <= now], key=lambda p: p[1].get("tested", 0))
        count = 0
        for token, row in pending[:batch]:
            if interrupted():
                break
            if row.get("remaining", 1) <= 0:
                continue
            if count:
                time.sleep(3.2)
            row.update(measure(row))
            self.spend(models, row)
            count += 1
        picked = {r: k for r, k in old["assignments"].items() if eligible(models.get(k, {}), r)}
        # Standing free-tier floor (Josh, 2026-12-17): code and reasoning keep
        # the good Google model unless the Librarian assigns a tested candidate.
        from .assignments import DEFAULTS
        for role, model in DEFAULTS.items():
            picked.setdefault(role, model)
        reason = old["reason"]
        redo = count or not picked or picked != old["assignments"] or old.get("deferred") or any(
            (r.get("remaining", 1) <= 0) != (old["models"].get(k, {}).get("remaining", 1) <= 0)
            for k, r in models.items())
        deferred = False
        if redo:
            if interrupted():
                deferred = True
            else:
                try:
                    picked, reason = assign(self.lib, models)
                except Exception as e:
                    deferred = True
                    errors["selection"] = type(e).__name__
        later = 120 if deferred else (600 if count < len(pending) else 3600)
        with self.lock:
            self.data = dict(models=models, errors=errors, assignments=picked, checked=now,
                             reason=reason, deferred=deferred, next=int(time.time()) + later)
            self.save()
        return self.snapshot()

    @staticmethod
    def spend(rows, row):
        for other in rows.values():
            if other["provider"] == row["provider"] and "remaining" in other:
                other["remaining"] = max(0, other["remaining"] - 1)

    def consult(self, role, token, instruction):
        with self.lock:
            row = self.data["models"].get(token, {})
            if not eligible(row, role) or self.snapshot()["assignments"].get(role) != token:
                raise ProviderError("Assignment expired")
            self.spend(self.data["models"], row)
            row.update(uses=row.get("uses", 0)+1, last_used=int(time.time()))
            self.save()
        limits = {}
        try:
            return generate(row, instruction, limits)
        except Exception as e:
            with self.lock:
                row.update(retry=getattr(e, "until", int(time.time())+900),
                           error=str(e) if isinstance(e, ProviderError) else type(e).__name__)
                self.data["next"] = min(self.data["next"], int(time.time()) + 60)
            raise
        finally:
            with self.lock:
                row["observed"].update(limits)
                self.save()
