"""Persistent free-model inventory. Only the worker runs audits, between jobs."""
from copy import deepcopy
import json
import os
from pathlib import Path
import threading
import time
from .assignments import assign, eligible
from .bench import measure
from .discovery import scan
from .provider_http import generate, ProviderError

HISTORY = ("tested", "ms", "passes", "observed", "error", "retry", "uses", "last_used")

# X5 root-cause fix (2026-12-18): Studio's /v1 lane can stall (holds a request
# open 300s+ while the GPU idles), and an uncapped measure() hung the whole
# catalog audit inside the worker — starving idle initiative so the librarian
# "did nothing". Every measure now runs in a daemon thread joined for at most
# LIBRARY_MEASURE_TIMEOUT_S (45s). A timeout marks the model errored with a
# 2h retry backoff, so a stalled provider is skipped instead of blocking.
_MEASURE_CAP_S = float(os.getenv("LIBRARY_MEASURE_TIMEOUT_S", "45"))


def _measure_capped(row):
    holder = {}

    def _run():
        try:
            holder["res"] = measure(row)
        except Exception as exc:  # noqa: BLE001 — measure() catches its own; belt and braces
            holder["res"] = {"tested": int(time.time()), "observed": {}, "passes": [],
                             "error": f"measure crashed: {type(exc).__name__}",
                             "retry": int(time.time()) + 7200}

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    t.join(_MEASURE_CAP_S)
    if t.is_alive():
        return {"tested": int(time.time()), "observed": {}, "passes": [],
                "error": f"measure timed out after {_MEASURE_CAP_S:.0f}s (stalled lane)",
                "retry": int(time.time()) + 7200,
                "ms": int(_MEASURE_CAP_S * 1000)}
    return holder["res"]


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
        # Assignment freshness follows the daily model-check cadence (R2):
        # catalog assignments stay visible for 24h after a check, not 2h.
        data["assignments"] = {k: m for k, m in data["assignments"].items()
                               if eligible(data["models"].get(m, {}), k) and data["checked"] > time.time()-86400}
        # Standing free-tier floor: code and reasoning keep the good Nvidia
        # rotation models even when no tested catalog candidate exists for
        # them. Values are stored as catalog tokens (provider/model) so
        # consult() and the catalog UI can resolve them; a bare id falls
        # back to itself when no row carries that model.
        from .assignments import DEFAULTS
        tokens = {r.get("model"): token for token, r in data["models"].items()
                  if isinstance(r.get("model"), str)}
        for role, model in DEFAULTS.items():
            data["assignments"].setdefault(role, tokens.get(model, model))
        # R2 visibility: Operator's Nvidia rotation family and its live state,
        # so the operator can read what the Librarian is rotating across.
        rotation = {token: {"model": r.get("model"), "state": r.get("state"),
                            "tested": r.get("tested"), "passes": r.get("passes", []),
                            "remaining": r.get("remaining"), "uses": r.get("uses", 0),
                            "last_used": r.get("last_used"), "error": r.get("error", ""),
                            "position": r.get("rotation_position")}
                    for token, r in data["models"].items() if r.get("rotating")}
        data["rotation"] = {"models": rotation,
                            "assigned": {role: token for role, token in data["assignments"].items()
                                         if token in rotation}}
        return data

    def daily_due(self):
        """R2 floor (Operator, 2026-12-17): a model check is due at least once
        every 24h even while idle work is paused, and library errors pull it
        sooner via note_error(). The `next` floor keeps a failing provider
        from spinning the worker between attempts."""
        with self.lock:
            return (time.time() - self.data.get("checked", 0) >= 86400
                    and time.time() >= self.data["next"])

    def note_error(self, reason):
        """R2 error trigger: a library error (degraded chat, provider
        failure) pulls the next model check forward so the Librarian
        re-checks what is actually available within ~2 minutes. Never fatal."""
        try:
            with self.lock:
                self.data.setdefault("errors", {})["operator"] = str(reason)[:200]
                self.data["next"] = min(self.data.get("next") or int(time.time()),
                                        int(time.time()) + 120)
                self.save()
        except Exception:
            pass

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
            row.update(_measure_capped(row))
            self.spend(models, row)
            count += 1
        picked = {r: k for r, k in old["assignments"].items() if eligible(models.get(k, {}), r)}
        # Standing free-tier floor (Operator, 2026-12-17): code and reasoning keep
        # the Nvidia rotation defaults unless the Librarian assigns a tested
        # candidate. Stored as catalog tokens so consult() can resolve them.
        from .assignments import standing_floor
        for role, token in standing_floor(models).items():
            picked.setdefault(role, token)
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
