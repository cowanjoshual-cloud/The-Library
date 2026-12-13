"""Mirror only accepted appearance fields to private room clients."""
import asyncio
import json
import os
import re
from pathlib import Path


def appearance():
    path = os.getenv("LIBRARY_APPEARANCE_FILE")
    if not path:
        return {}
    try:
        data = json.loads(Path(path).expanduser().read_text())
        if not isinstance(data, dict):
            return {}
        colors = {k: v for k, v in data.items() if k in {"accent", "panel", "background", "text"}
                  and isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v)}
        if type(data.get("chatSize")) is int and 8 <= data["chatSize"] <= 96:
            colors["chatSize"] = str(data["chatSize"])
        return colors
    except (OSError, ValueError):
        return {}


async def follow(room):
    last = appearance()
    while True:
        await asyncio.sleep(1)
        current = appearance()
        if current != last:
            await room.broadcast({"type": "room_appearance", "appearance": current})
            last = current
