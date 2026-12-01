"""Aplica os padrões injetados no build ao config.json do celular.

Arquivo separado de ``defaults.py`` porque este último é sobrescrito pelo
gerar_apk.bat com a chave Fish Audio configurada no desktop.
"""

from __future__ import annotations

from . import defaults


def apply() -> None:
    key = (getattr(defaults, "FISH_AUDIO_API_KEY", "") or "").strip()
    if not key:
        return
    try:
        from jarvis.config import Config

        config = Config.load()
        if (config.fish_audio_api_key or "").strip() != key:
            config.fish_audio_api_key = key
            config.tts_engine = "fish"
            config.save()
    except Exception:
        pass
