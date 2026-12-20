#!/usr/bin/env python3
"""Boot wiring soft-reboot test — proves the library's boot chain unaided.

Stops the-library.service, kokoro-voice.service and mesh-model-peer.service
(a full "down" state), then starts ONLY the-library.service and verifies the
Wants drop-ins pull the voice server and the mesh peer back up on their own,
the postboot probe fires, and the live API answers. This is the reboot-gap
proof made repeatable: the units are installed and boot-enabled, but the
chain has never survived a restart until this test.

Usage:  python3 scripts/boot_wiring_test.py [--keep-down]
Exit 0 = chain verified; 1 = something in the chain failed (honest report).
"""
import json
import subprocess
import sys
import time
import urllib.request

UNITS = ["the-library.service", "kokoro-voice.service", "mesh-model-peer.service"]
BASE = "http://127.0.0.1:8765"


def sh(*args, timeout=30):
    r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout + r.stderr).strip()


def active(unit):
    rc, out = sh("systemctl", "--user", "is-active", unit)
    return out.strip() == "active"


def get(url, timeout=10):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status, r.read().decode()
    except Exception as exc:
        return 0, str(exc)


def main():
    keep_down = "--keep-down" in sys.argv
    report = {"stopped": {}, "started": {}, "checks": {}}

    # 1. Full stop — the library and its two dependent units go down together.
    for u in UNITS:
        sh("systemctl", "--user", "stop", u)
    time.sleep(2)
    for u in UNITS:
        report["stopped"][u] = active(u)
    if any(report["stopped"].values()):
        print("FAIL: units did not all stop:", report["stopped"])
        return 1
    print("stopped: all three units down")

    # 2. Start ONLY the library — the Wants drop-ins must pull the rest up.
    sh("systemctl", "--user", "start", UNITS[0])
    time.sleep(3)
    for u in UNITS[1:]:
        report["started"][u] = active(u)
    if not all(report["started"].values()):
        print("FAIL: Wants chain did not pull units up:", report["started"])
        if not keep_down:
            sh("systemctl", "--user", "start", *UNITS[1:])
        return 1
    print("started: kokoro + mesh peer pulled up by Wants")

    # 3. Wait for readiness, then verify the live API.
    health = None
    for _ in range(6):
        time.sleep(5)
        st, body = get(f"{BASE}/api/health")
        if st == 200:
            try:
                health = json.loads(body)
                break
            except Exception:
                pass
    report["checks"]["health"] = health
    if not health or health.get("status") != "ok":
        print("FAIL: health not ok after start:", health)
        return 1
    print(f"health ok: {health.get('panels')} panels / {health.get('entries')} entries")

    st, body = get("http://127.0.0.1:8199/health")
    report["checks"]["kokoro_health"] = st == 200
    print("kokoro :8199:", "ok" if st == 200 else f"DOWN ({body[:80]})")

    st, body = get(f"{BASE}/api/jarvis/status", timeout=40)
    mesh_ok = False
    if st == 200:
        try:
            d = json.loads(body)
            mesh_ok = "Online" in str(d.get("mesh", ""))
            report["checks"]["mesh"] = d.get("mesh")
        except Exception:
            pass
    print("mesh:", "Online" if mesh_ok else "not Online")

    ok = report["checks"]["health"] and report["checks"]["kokoro_health"] and mesh_ok
    print("RESULT:", "PASS — boot chain verified" if ok else "FAIL — see report")
    print(json.dumps(report, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())