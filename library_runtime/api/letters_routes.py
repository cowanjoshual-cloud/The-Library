"""The Letterbox: letters are folios, threads, grouped replies.

Split out of the api.py monolith on 2026-12-24; bodies verbatim.
"""
from fastapi.responses import JSONResponse

from ..letters import compose_group_reply
from ..letters import list_letters, load as load_letter, mark_read as mark_letter_read


def mount(app, ctx):
    lib = ctx.lib

    # -------- The Letterbox: letters are folios, threads, grouped replies ----

    @app.get("/api/letters")
    def letters_list(include_archived: int = 0):
        try:
            return list_letters(include_archived=bool(include_archived))
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, 500)

    @app.get("/api/letters/{letter_id}")
    def letters_one(letter_id: str):
        letter = load_letter(letter_id)
        if letter is None:
            return JSONResponse({"error": f"No letter {letter_id}"}, 404)
        return letter

    @app.post("/api/letters/read")
    def letters_read(data: dict):
        letter_id = str(data.get("letter_id") or data.get("id") or "")
        letter = mark_letter_read(letter_id)
        if "error" in letter:
            return JSONResponse(letter, 404)
        return letter

    @app.post("/api/letters/send")
    def letters_send(data: dict):
        from ..letters import create, deliver
        body = str(data.get("body") or "").strip()
        if not body:
            return JSONResponse({"error": "A letter needs a body."}, 400)
        letter = create(
            sender=str(data.get("sender") or data.get("from") or "Operator"),
            to=str(data.get("to") or "Librarian"),
            body=body,
            subject=str(data.get("subject") or ""),
            thread_id=data.get("thread_id"),
            reply_to=data.get("reply_to"),
            letter_type=str(data.get("letter_type") or "note"),
            deliver_at=data.get("deliver_at"),
        )
        channels = data.get("channels")
        deliver(letter, channels=channels if isinstance(channels, list) else ["mesh"])
        return letter

    @app.post("/api/letters/reply")
    def letters_reply(data: dict):
        letter_ids = data.get("letter_ids")
        if isinstance(letter_ids, str):
            letter_ids = [letter_ids]
        result = compose_group_reply(lib, letter_ids=letter_ids,
                                     thread_id=data.get("thread_id"),
                                     manual=data.get("body") or data.get("reply"),
                                     group=bool(data.get("group")))
        if "error" in result:
            return JSONResponse(result, 502)
        return result

    @app.post("/api/letters/archive")
    def letters_archive(data: dict):
        from ..letters import archive as archive_letters
        raw_ids = data.get("letter_ids") or ([data.get("letter_id")] if data.get("letter_id") else []) or ([data.get("id")] if data.get("id") else [])
        ids = [str(i) for i in (raw_ids if isinstance(raw_ids, list) else [raw_ids]) if i]
        if not ids:
            return JSONResponse({"error": "letter_id or letter_ids required"}, 400)
        return archive_letters(ids=ids)

    @app.post("/api/letters/restore")
    def letters_restore(data: dict):
        from ..letters import restore as restore_letters
        raw_ids = data.get("letter_ids") or ([data.get("letter_id")] if data.get("letter_id") else []) or ([data.get("id")] if data.get("id") else [])
        ids = [str(i) for i in (raw_ids if isinstance(raw_ids, list) else [raw_ids]) if i]
        if not ids:
            return JSONResponse({"error": "letter_id or letter_ids required"}, 400)
        return restore_letters(ids=ids)
