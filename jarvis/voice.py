"""Voz do Jarvis (opcional).

O app funciona sem isso. Para ativar a fala/escuta, instale:

    pip install pyttsx3 SpeechRecognition pyaudio

Depois ligue "Falar respostas" nas configurações ou use o botão de microfone.
"""

from __future__ import annotations

import logging
import os
import queue
import re
import threading
import time
from pathlib import Path
from typing import Optional

from .config import Config, app_data_dir

_tts_queue: "queue.Queue[tuple[str, str] | None] | None" = None
_lock = threading.Lock()


def plain_text(text: str) -> str:
    """Tira markdown/links/emoji de formatação para a voz não ler 'asterisco asterisco'."""
    text = re.sub(r"```.*?```", " ", text or "", flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+", " link ", text)
    text = re.sub(r"[*_#>~|]+", " ", text)
    text = re.sub(r"^\s*[-•]\s+", "", text, flags=re.M)
    return re.sub(r"\s+", " ", text).strip()


def tts_available() -> bool:
    try:
        import pyttsx3  # noqa: F401

        return True
    except Exception:
        return False


def stt_available() -> bool:
    try:
        import speech_recognition  # noqa: F401
        import pyaudio  # noqa: F401

        return True
    except Exception:
        return False


def fish_available() -> bool:
    """O Fish Audio só precisa da biblioteca requests (já obrigatória no app)."""
    try:
        import requests  # noqa: F401

        return True
    except Exception:
        return False


def _play_audio(path: Path) -> None:
    """Reproduz o MP3 gerado com pygame.mixer."""
    try:
        import pygame

        if not pygame.mixer.get_init():
            pygame.mixer.init()
        pygame.mixer.music.load(str(path))
        pygame.mixer.music.play()
        while pygame.mixer.music.get_busy():
            time.sleep(0.1)
        pygame.mixer.music.unload()
    except Exception:
        logging.warning("Não foi possível reproduzir o áudio TTS.", exc_info=True)
    finally:
        # Antes os .mp3 se acumulavam para sempre em %APPDATA%\\Jarvis\\voz.
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def speak_fish(text: str, config: Config) -> bool:
    """Sintetiza a fala com a API do Fish Audio e reproduz o resultado."""
    api_key = (getattr(config, "fish_audio_api_key", "") or os.getenv("FISH_AUDIO_API_KEY") or "").strip()
    if not api_key or not fish_available():
        return False

    payload: dict[str, object] = {
        "text": text,
        "format": "mp3",
        "normalize": True,
        "language": (config.voice_language or "pt-BR").split("-")[0],
    }
    reference_id = (getattr(config, "fish_audio_reference_id", "") or "").strip()
    if reference_id:
        payload["reference_id"] = reference_id
    model = (getattr(config, "fish_audio_model", "") or "s2.1-pro-free").strip() or "s2.1-pro-free"

    try:
        import requests

        response = requests.post(
            "https://api.fish.audio/v1/tts",
            headers={
                "Authorization": f"Bearer {api_key}",
                "model": model,
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=45,
        )
        response.raise_for_status()
        audio = response.content
        if not audio:
            return False
        directory = app_data_dir() / "voz"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"jarvis_{int(time.time() * 1000)}.mp3"
        path.write_bytes(audio)
        threading.Thread(target=_play_audio, args=(path,), daemon=True).start()
        return True
    except Exception as exc:
        # Nunca registra a chave, só o tipo do erro.
        logging.warning("Fish Audio TTS falhou: %s", type(exc).__name__)
        return False


def speak(text: str, language: str = "pt-BR", config: Config | None = None) -> bool:
    """Fala o texto em um thread separado. Retorna False se nenhuma voz estiver disponível."""
    text = plain_text(text)
    if not text:
        return False

    engine = (getattr(config, "tts_engine", "windows") if config else "windows") or "windows"
    if engine == "fish":
        return speak_fish(text, config)  # type: ignore[arg-type]
    if tts_available():
        return _speak_windows(text, language)
    # Fallback: se o Windows não tiver pyttsx3, tenta o Fish Audio configurado.
    if config and (getattr(config, "fish_audio_api_key", "") or os.getenv("FISH_AUDIO_API_KEY")):
        return speak_fish(text, config)
    return False


def voice_ready(config: Config | None = None) -> bool:
    """Indica se existe um motor de voz utilizável com a configuração atual.

    Respeita o motor escolhido: para Fish Audio exige chave (config ou variável
    de ambiente); para Windows exige pyttsx3 instalado.
    """
    engine = (getattr(config, "tts_engine", "windows") if config else "windows") or "windows"
    if engine == "fish":
        key = (getattr(config, "fish_audio_api_key", "") or os.getenv("FISH_AUDIO_API_KEY") or "").strip()
        return bool(key) and fish_available()
    return tts_available()


def _tts_worker(jobs: "queue.Queue[tuple[str, str] | None]") -> None:
    """Thread única que cria e usa o engine do pyttsx3.

    O SAPI5 (COM) não aceita ser usado por threads diferentes: com uma thread nova por
    fala, a segunda fala costumava ficar muda ou travar o runAndWait().
    """
    engine = None
    while True:
        job = jobs.get()
        if job is None:
            return
        text, language = job
        try:
            import pyttsx3

            if engine is None:
                engine = pyttsx3.init()
                engine.setProperty("rate", 180)
                for voice in engine.getProperty("voices"):
                    if language.split("-")[0] in str(getattr(voice, "id", "")) or "portugu" in str(
                        getattr(voice, "name", "")
                    ).lower():
                        engine.setProperty("voice", voice.id)
                        break
            engine.say(text)
            engine.runAndWait()
        except Exception:
            logging.warning("pyttsx3 falhou; o engine será recriado na próxima fala.", exc_info=True)
            engine = None


def _speak_windows(text: str, language: str = "pt-BR") -> bool:
    """Voz local do Windows via pyttsx3 (fila + thread dedicada)."""
    global _tts_queue
    with _lock:
        if _tts_queue is None:
            _tts_queue = queue.Queue()
            threading.Thread(target=_tts_worker, args=(_tts_queue,), daemon=True, name="JarvisTTS").start()
        _tts_queue.put((text, language))
    return True


def listen(language: str = "pt-BR", timeout: int = 6) -> Optional[str]:
    """Escuta o microfone e devolve o texto reconhecido (ou None)."""
    if not stt_available():
        return None
    try:
        import speech_recognition as sr

        recognizer = sr.Recognizer()
        with sr.Microphone() as source:
            recognizer.adjust_for_ambient_noise(source, duration=0.4)
            audio = recognizer.listen(source, timeout=timeout, phrase_time_limit=15)
        return recognizer.recognize_google(audio, language=language)
    except Exception:
        return None
