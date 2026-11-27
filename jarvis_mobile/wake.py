"""Palavra de ativação: o usuário chama o Jarvis dizendo 'Jarvis, ...'."""

from __future__ import annotations

import re

# Aceita "Jarvis", "Ok Jarvis", "Ei Jarvis", "Fala Jarvis", "Jarviz" etc.
_START = re.compile(
    r"^\s*(?:(?:ok|hey|ei|fala|ouve|ou[çc]a|salve|e ai|e a[íi])\s+)?jarvi[sšz]?\b[\s,:;.!?\-]*",
    re.IGNORECASE,
)
_ANYWHERE = re.compile(r"\bjarvi[sšz]?\b[\s,:;.!?\-]*", re.IGNORECASE)


def strip_wake_word(text: str) -> tuple[str, bool]:
    """Remove a palavra de chamada e devolve (comando, foi_chamado)."""
    raw = (text or "").strip()
    if not raw:
        return "", False
    match = _START.match(raw)
    if match:
        return raw[match.end():].strip(), True
    match = _ANYWHERE.search(raw)
    if match:
        command = (raw[:match.start()] + " " + raw[match.end():]).strip()
        return command, True
    return raw, False


def was_called(text: str) -> bool:
    return strip_wake_word(text)[1]
