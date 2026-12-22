"""The Letterbox panel — letters are folios (library_runtime/letters.py).

Actions:
- status            mailbox counts + latest letter (desk badge data)
- list              every letter (optionally include archived)
- send              drop a letter in the box + side-channel delivery
- - read              mark one letter read
+ - view              open a letter as a folio page
- reply             ONE Librarian reply covering the letters you choose —
                    letter_ids or thread_id pick the set; group=true is the
                    option to answer every unread letter at once
- archive           deepen the archive (ids, or everything past the age)
- morning           compose / deliver the Librarian's morning letter
"""
from typing import Any, Dict, Optional

from library_parts.panel_base import BasePanel

from library_runtime import letters


class LettersPanel(BasePanel):
    def __init__(self, memory=None, gateway=None):
        super().__init__(
            panel_id="letters",
            name="Letterbox Panel",
            description="The magic mailbox: letters are folios. Threads, grouped "
                        "Librarian replies, a deepening archive that never deletes, "
                        "and the dawn morning letter.",
            capabilities=["letter_send", "letter_list", "letter_view",
                          "letter_reply", "letter_archive", "morning_letter"],
        )
        self.memory = memory
        self.gateway = gateway
        # TheLibrary facade, set at startup (needed for the brain chain).
        self.lib = None

    def execute(self, input_data: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        action = str(input_data.get("action", "list")).strip().lower()

        if action == "status":
            return self._ok("status", letters.summary())

        if action == "list":
            data = letters.list_letters(bool(input_data.get("include_archived")))
            return self._ok("list", data)

        if action == "send":
            body = str(input_data.get("body") or "").strip()
            if not body:
                return self._err("send", "A letter needs a body.")
            letter = letters.create(
                sender=str(input_data.get("sender") or input_data.get("from") or "Operator"),
                to=str(input_data.get("to") or "Librarian"),
                body=body,
                subject=str(input_data.get("subject") or ""),
                thread_id=input_data.get("thread_id"),
                reply_to=input_data.get("reply_to"),
                letter_type=str(input_data.get("letter_type") or "note"),
                deliver_at=input_data.get("deliver_at"),
            )
            channels = input_data.get("channels")
            if channels is None:
                channels = ["mesh"]
            letters.deliver(letter, channels=channels)
            return self._ok("send", {"letter": letter, "delivered": letter["delivered"]})

        if action == "view":
            letter_id = str(input_data.get("letter_id") or input_data.get("id") or "")
            letters.mark_read(letter_id)  # opening a letter marks it read
            letter = letters.load(letter_id)
            if letter is None:
                return self._err("view", f"No letter {letter_id}")
            return self._ok("view", {"letter": letter})
        if action == "read":
            letter_id = str(input_data.get("letter_id") or input_data.get("id") or "")
            result = letters.mark_read(letter_id)
            if "error" in result:
                return self._err("read", result["error"])
            letter = letters.load(letter_id)
            if letter is None:
                return self._err("read", f"No letter {letter_id}")
            return self._ok("view", {"letter": letter})

        if action == "reply":
            letter_ids = input_data.get("letter_ids")
            if letter_ids is not None and not isinstance(letter_ids, list):
                letter_ids = [str(letter_ids)]
            result = letters.compose_group_reply(
                self.lib,
                letter_ids=letter_ids,
                thread_id=input_data.get("thread_id"),
                manual=input_data.get("body") or input_data.get("reply"),
                group=bool(input_data.get("group")),
            )
            if "error" in result:
                return self._err("reply", result["error"], extra={"letter_ids": result.get("letter_ids")})
            return self._ok("reply", {"reply": result["reply"], "replied_to": result["replied_to"],
                                      "count": result["count"]})

        if action == "archive":
            ids = input_data.get("letter_ids") or input_data.get("ids")
            if isinstance(ids, str):
                ids = [ids] if ids != "all" else None
            result = letters.archive(ids=ids, all_stale=bool(input_data.get("all_stale") or ids is None))
            return self._ok("archive", result)

        if action == "morning":
            mode = str(input_data.get("mode") or "status").strip().lower()
            if mode == "compose":
                result = letters.morning_compose(self.lib)
                if "error" in result:
                    return self._err("morning", result["error"])
                return self._ok("morning", result)
            if mode == "deliver":
                return self._ok("morning", letters.morning_deliver())
            state = letters.summary()
            return self._ok("morning", {"mode": "status", **state})

        if action == "daily":
            from library_runtime import daily_letter
            mode = str(input_data.get("mode") or "status").strip().lower()
            if mode == "compose":
                result = daily_letter.compose(None, lib=self.lib,
                                              force=bool(input_data.get("force")))
                if "error" in result:
                    return self._err("daily", result["error"])
                return self._ok("daily", result)
            if mode == "deliver":
                return self._ok("daily", daily_letter.deliver_due())
            return self._ok("daily", {"mode": "status", **daily_letter.status(None)})

        return self._err(action, f"Unknown letters action '{action}'.")

    # -- helpers --------------------------------------------------------------
    def _ok(self, action: str, data: Dict[str, Any]) -> Dict[str, Any]:
        return {"origin": "letters", "status": "success", "action": action,
                "data": data,
                "functioning": f"Letters Panel ran '{action}' over library/letters/."}

    def _err(self, action: str, message: str, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        data = {"error": message, **(extra or {})}
        return {"origin": "letters", "status": "error", "action": action,
                "data": data, "functioning": f"Letters Panel '{action}' returned an error."}