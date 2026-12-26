"""Voz para Android: síntese (Fish Audio ou TTS público) e transcrição (Whisper)."""

from __future__ import annotations

import logging
import re
import time
from pathlib import Path
from urllib.parse import quote

import requests

from jarvis.config import Config

from .paths import _ensure_dirs, voice_dir

_UA = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/124 Mobile Safari/537.36 Jarvis/1.0"


def plain_text(text: str) -> str:
    """Remove markdown/links para a voz não ler 'asterisco asterisco'."""
    text = re.sub(r"```.*?```", " ", text or "", flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+", " link ", text)
    text = re.sub(r"[*_#>~|]+", " ", text)
    text = re.sub(r"^\s*[-•]\s+", "", text, flags=re.M)
    return re.sub(r"\s+", " ", text).strip()


def _cleanup() -> None:
    """Evita acúmulo de mp3 no celular (mantém os 8 mais recentes)."""
    directory = voice_dir()
    try:
        files = sorted(directory.glob("jarvis_*.mp3"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in files[8:]:
            old.unlink(missing_ok=True)
    except OSError:
        pass


def synthesize(text: str, config: Config | None = None) -> Path | None:
    """Gera um mp3 e devolve o caminho (a interface reproduz com ft.Audio)."""
    clean = plain_text(text)
    if not clean:
        return None
    _ensure_dirs()
    cfg = config or Config.load()
    audio = b""

    api_key = (getattr(cfg, "fish_audio_api_key", "") or "").strip()
    if api_key:
        payload = {
            "text": clean[:2000],
            "format": "mp3",
            "normalize": True,
            "language": (cfg.voice_language or "pt-BR").split("-")[0],
        }
        reference = (getattr(cfg, "fish_audio_reference_id", "") or "").strip()
        if reference:
            payload["reference_id"] = reference
        model = (getattr(cfg, "fish_audio_model", "") or "s2.1-pro-free").strip() or "s2.1-pro-free"
        try:
            response = requests.post(
                "https://api.fish.audio/v1/tts",
                headers={"Authorization": f"Bearer {api_key}", "model": model, "Content-Type": "application/json"},
                json=payload,
                timeout=45,
            )
            response.raise_for_status()
            audio = response.content
        except Exception as exc:
            logging.warning("Fish Audio TTS falhou no celular: %s", type(exc).__name__)
    else:
        # Fallback sem chave: TTS público do Google (aceita textos curtos).
        try:
            response = requests.get(
                "https://translate.google.com/translate_tts"
                f"?ie=UTF-8&client=tw-ob&tl=pt&q={quote(clean[:180])}",
                headers={"User-Agent": _UA},
                timeout=30,
            )
            response.raise_for_status()
            audio = response.content
        except Exception as exc:
            logging.warning("TTS público falhou: %s", type(exc).__name__)

    if not audio:
        return None
    path = voice_dir() / f"jarvis_{int(time.time() * 1000)}.mp3"
    try:
        path.write_bytes(audio)
    except OSError:
        return None
    _cleanup()
    return path


def _transcription_model(provider: dict) -> str:
    """Groq não tem 'whisper-1'; OpenAI usa 'whisper-1'."""
    base = (provider.get("base_url") or "").lower()
    if "groq" in base:
        return "whisper-large-v3-turbo"  # o Groq não tem "whisper-1"
    return "whisper-1"


def _stt_candidates(cfg: Config) -> list[tuple[str, str, str]]:
    """Provedores com chave que realmente oferecem /audio/transcriptions (OpenAI e Groq)."""
    candidates: list[tuple[str, str, str]] = []
    active = cfg.active()
    base = (active.get("base_url") or "").rstrip("/")
    key = (active.get("api_key") or "").strip()
    lowered = base.lower()
    if active.get("kind") == "openai" and key and ("openai.com" in lowered or "groq" in lowered):
        candidates.append((base, key, _transcription_model(active)))
    for provider_id, stt_base in (
        ("openai", "https://api.openai.com/v1"),
        ("groq", "https://api.groq.com/openai/v1"),
    ):
        entry = cfg.providers.get(provider_id) or {}
        saved_key = (entry.get("api_key") or "").strip()
        if saved_key:
            candidates.append((stt_base, saved_key, _transcription_model({"base_url": stt_base})))
    seen: set[str] = set()
    unique: list[tuple[str, str, str]] = []
    for item in candidates:
        if item[0] not in seen:
            seen.add(item[0])
            unique.append(item)
    return unique


def transcription_supported(config: Config | None = None) -> bool:
    """Só OpenAI e Groq (com chave configurada) fazem transcrição de voz."""
    cfg = config or Config.load()
    return bool(_stt_candidates(cfg))


def transcribe(audio_path: str | Path, config: Config | None = None) -> str:
    """Transcreve o áudio em provedores compatíveis com /audio/transcriptions.

    OpenRouter e outros agregadores normalmente não fazem STT. Quando o provedor
    ativo não suporta, tenta OpenAI e Groq se houver chave salva no app.
    """
    path = Path(audio_path)
    if not path.exists():
        return ""

    cfg = config or Config.load()
    candidates = _stt_candidates(cfg)

    for base, key, model in candidates:
        try:
            with path.open("rb") as handle:
                response = requests.post(
                    base + "/audio/transcriptions",
                    headers={"Authorization": f"Bearer {key}"},
                    files={"file": (path.name, handle, "audio/m4a")},
                    data={"model": model, "language": "pt"},
                    timeout=60,
                )
            if response.status_code >= 400:
                logging.warning("STT em %s falhou: HTTP %s", base, response.status_code)
                continue
            text = str((response.json() or {}).get("text") or "").strip()
            if text:
                return text
        except Exception as exc:
            logging.warning("STT em %s falhou: %s", base, type(exc).__name__)
    return ""
