"""The GPU broker panel — the arbiter in front of local model studio.

Actions:
- status    broker state + live Studio snapshot (loaded models, leases)
- acquire   take an exclusive GPU lease (media panels; evict-is-routable)
- release   hand the GPU back — the brain profile routes back
- renew     extend the active lease
- attest    identity attestation for a model load (quant, template hash,
            shard sha256, resident-since)
"""
from typing import Any, Dict, Optional

from library_parts.panel_base import BasePanel

from library_runtime import gpu_broker


class GpuPanel(BasePanel):
    def __init__(self, memory=None, gateway=None, broker=None):
        super().__init__(
            panel_id="gpu",
            name="GPU Broker Panel",
            description="Arbiter in front of local model studio: the Librarian brain "
                        "holds a resident profile, media panels take exclusive "
                        "leases (evict-is-routable), the job queue pauses on a "
                        "lease instead of expiring, and every model load carries "
                        "an identity attestation.",
            capabilities=["gpu_status", "gpu_lease", "gpu_attest"],
        )
        self.memory = memory
        self.gateway = gateway
        self.broker = broker  # None → process singleton

    @property
    def arbiter(self):
        return self.broker if self.broker is not None else gpu_broker.get()

    def execute(self, input_data: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        action = str(input_data.get("action", "status")).strip().lower()
        broker = self.arbiter

        if action == "status":
            return self._ok("status", broker.status())

        if action == "acquire":
            holder = str(input_data.get("holder") or "").strip()
            if not holder:
                return self._err("acquire", "A lease needs a holder (the panel or role taking the GPU).")
            result = broker.acquire(holder, ttl=input_data.get("ttl"),
                                    model=input_data.get("model"),
                                    force=bool(input_data.get("force")))
            if result.get("granted"):
                return self._ok("acquire", result)
            return self._err("acquire", "Lease held by " + str(result.get("holder")),
                             extra=result)

        if action == "release":
            result = broker.release(input_data.get("holder"))
            if result.get("released"):
                return self._ok("release", result)
            return self._err("release", str(result.get("reason") or "No active lease"),
                             extra=result)

        if action == "renew":
            holder = str(input_data.get("holder") or "").strip()
            result = broker.renew(holder, ttl=input_data.get("ttl"))
            if result.get("renewed"):
                return self._ok("renew", result)
            return self._err("renew", str(result.get("reason") or "Not renewable"),
                             extra=result)

        if action == "attest":
            return self._ok("attest", broker.attest(input_data.get("model")))

        return self._err(action, "Unknown action. Actions: status, acquire, release, renew, attest.")

    def _ok(self, action: str, data: Dict[str, Any]) -> Dict[str, Any]:
        return {"status": "success", "action": action, "result": data}

    def _err(self, action: str, message: str, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        out = {"status": "error", "action": action, "error": message}
        if extra:
            out.update(extra)
        return out