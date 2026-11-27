"""Histórico de conversas persistido em JSON."""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from datetime import datetime

from ..config import app_data_dir

MAX_SESSIONS = 60


def _path():
    return app_data_dir() / "sessions.json"


def load_sessions() -> list[dict]:
    path = _path()
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    sessions = data.get("sessions") if isinstance(data, dict) else None
    if not isinstance(sessions, list):
        return []
    valid = []
    for item in sessions:
        if not isinstance(item, dict) or "id" not in item:
            continue
        item.setdefault("title", "Conversa")
        item.setdefault("messages", [])
        item.setdefault("display", [])
        item.setdefault("created", datetime.now().isoformat(timespec="seconds"))
        item.setdefault("updated", item["created"])
        valid.append(item)
    return valid[:MAX_SESSIONS]


def save_sessions(sessions: list[dict]) -> None:
    path = _path()
    payload = json.dumps({"sessions": sessions[:MAX_SESSIONS]}, ensure_ascii=False, indent=2)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".sessions-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def new_session() -> dict:
    now = datetime.now().isoformat(timespec="seconds")
    return {
        "id": uuid.uuid4().hex[:12],
        "title": "Nova conversa",
        "created": now,
        "updated": now,
        "messages": [],
        "display": [],
    }


def title_from(text: str) -> str:
    clean = " ".join((text or "").split())
    if not clean:
        return "Nova conversa"
    return clean[:48] + ("..." if len(clean) > 48 else "")
