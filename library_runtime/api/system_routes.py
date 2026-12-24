"""System-surface routes: heartbeat, presence, continuity, daily letter,
mailbox tidy, route store, consolidation, network info, verification loop,
GPU broker.

Split out of the api.py monolith on 2026-12-24; bodies verbatim.
"""
from fastapi.responses import JSONResponse

from .. import presence


def mount(app, ctx):
    desk = ctx.desk

    # -------- The Librarian's heartbeat: state, interval, beat log ----------

    @app.get("/api/heartbeat")
    def heartbeat_status(limit: int = 20):
        return desk.heartbeat.status() | {"log": desk.heartbeat.recent(limit)}

    # -------- A3: presence lamp truth (state + why) --------------------------

    @app.get("/api/presence")
    def presence_status():
        return presence.snapshot(desk)

    # -------- A5: the Librarian's continuity file ----------------------------

    @app.get("/api/continuity")
    def continuity_status():
        return desk.heartbeat.continuity.summary()

    @app.post("/api/continuity/note")
    def continuity_note(data: dict):
        text = str(data.get("text") or "").strip()
        if not text:
            return JSONResponse({"error": "Empty note"}, 400)
        desk.heartbeat.continuity.note(text)
        return desk.heartbeat.continuity.summary()

    # -------- A6: the daily letter — one day-book digest per dawn -----------

    @app.get("/api/daily-letter")
    def daily_letter_status():
        from .. import daily_letter
        return daily_letter.status(desk)

    @app.post("/api/daily-letter")
    def daily_letter_compose(data: dict):
        from .. import daily_letter
        result = daily_letter.compose(desk, force=bool(data.get("force")))
        if "error" in result:
            return JSONResponse(result, 502)
        return result

    # -------- A9: the mailbox sweep — junk-mail janitor ----------------------

    @app.get("/api/mailbox-tidy")
    def mailbox_tidy_status():
        from .. import mailbox_tidy
        return mailbox_tidy.status(desk)

    @app.post("/api/mailbox-tidy")
    def mailbox_tidy_run(data: dict):
        from .. import mailbox_tidy
        result = mailbox_tidy.sweep(force=bool(data.get("force")))
        if result.get("skipped") == "too-few":
            return JSONResponse(result, 200)
        if "error" in result:
            return JSONResponse(result, 502)
        return result

    # -------- A7: nightly consolidation — the overnight pass -----------------

    # -------- RD-L3: route store + digests -----------------------------------

    @app.get("/api/routes")
    def route_status():
        from library_parts import route_store
        return route_store.digest_status()

    @app.post("/api/routes")
    def route_compile(data: dict):
        from library_parts import route_store
        result = route_store.compile_digests()
        if "error" in result:
            return JSONResponse(result, 502)
        return result

    @app.get("/api/consolidation")
    def consolidation_status():
        from .. import consolidation
        return consolidation.status()

    @app.post("/api/consolidation")
    def consolidation_run(data: dict):
        from .. import consolidation
        result = consolidation.run(desk, force=bool(data.get("force")))
        if "error" in result:
            return JSONResponse(result, 502)
        return result

    @app.get("/api/network/info")
    def network_info():
        import shutil
        import subprocess
        cli_ok = shutil.which("tailscale") is not None
        is_ts = False
        if cli_ok:
            try:
                proc = subprocess.run(
                    ["tailscale", "status", "--json"],
                    capture_output=True, text=True, timeout=2.5, check=False,
                )
                is_ts = proc.returncode == 0
            except Exception:
                is_ts = False
        return {"isTailscale": is_ts, "cliAvailable": cli_ok}

    # -------- A4: the verification loop — submitted work awaits a verdict ----

    @app.get("/api/verification")
    def verification_status():
        return desk.verification.summary()

    @app.post("/api/verification/submit")
    def verification_submit(data: dict):
        task = str(data.get("task") or "").strip()
        if not task:
            return JSONResponse({"error": "Empty task"}, 400)
        try:
            return desk.verification.submit(
                task, submitted_by=str(data.get("submitted_by") or "jarvis"),
                job_id=data.get("job_id"))
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, 400)

    @app.post("/api/verification/{vid}/decide")
    def verification_decide(vid: str, data: dict):
        verdict = str(data.get("verdict") or "").strip().lower()
        if verdict not in ("accepted", "rejected"):
            return JSONResponse({"error": "verdict must be 'accepted' or 'rejected'"}, 400)
        rec = desk.verification.get(vid)
        if rec is None:
            return JSONResponse({"error": "Unknown verification"}, 404)
        rationale = str(data.get("rationale") or "").strip()
        if not rationale:
            from ..verification import weigh
            _, rationale = weigh(desk, rec)
        try:
            return desk.verification.decide(
                vid, verdict, rationale, desk=desk,
                decided_by=str(data.get("decided_by") or "librarian"))
        except (KeyError, ValueError) as exc:
            return JSONResponse({"error": str(exc)}, 404)

    # -------- GPU broker: exclusive media leases in front of Studio ----------

    @app.get("/api/gpu/broker")
    def gpu_status():
        return desk.broker.status()

    @app.post("/api/gpu/broker")
    def gpu_action(data: dict):
        broker = desk.broker
        action = str(data.get("action") or "status").strip().lower()
        if action == "acquire":
            return broker.acquire(str(data.get("holder") or ""),
                                  ttl=data.get("ttl"), model=data.get("model"),
                                  force=bool(data.get("force")))
        if action == "release":
            return broker.release(data.get("holder"))
        if action == "renew":
            return broker.renew(str(data.get("holder") or ""), ttl=data.get("ttl"))
        if action == "attest":
            return broker.attest(data.get("model"))
        return broker.status()
