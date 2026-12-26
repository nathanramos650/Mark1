"""Ponte entre as ferramentas e a interface Flet (sem importar Flet aqui).

A interface preenche este objeto ao iniciar; as ferramentas chamam os callbacks
de forma protegida, para funcionar também em testes sem Android.
"""

from __future__ import annotations

from typing import Any, Callable

from .paths import _ensure_dirs


class Runtime:
    def __init__(self) -> None:
        self.page: Any = None
        self.audio: Any = None
        self.recorder: Any = None
        self.geolocator: Any = None
        self.permission_handler: Any = None
        self.speak_fn: Callable[[str], bool] | None = None
        self.launch_fn: Callable[[str], bool] | None = None
        self.notify_fn: Callable[[str], None] | None = None
        self.location_fn: Callable[[], dict[str, Any] | None] | None = None

    def speak(self, text: str) -> bool:
        if self.speak_fn is None:
            return False
        try:
            return bool(self.speak_fn(text))
        except Exception:
            return False

    def launch(self, url: str) -> bool:
        if self.launch_fn is None:
            return False
        try:
            # Antes devolvia True sempre, mesmo quando o callback respondia False.
            return bool(self.launch_fn(url))
        except Exception:
            return False

    def notify(self, message: str) -> None:
        if self.notify_fn is not None:
            try:
                self.notify_fn(message)
            except Exception:
                pass

    def location(self) -> dict[str, Any] | None:
        if self.location_fn is not None:
            try:
                return self.location_fn()
            except Exception:
                return None
        if self.geolocator is None:
            return None
        try:
            position = self.geolocator.get_current_position()
            return {
                "latitude": getattr(position, "latitude", None),
                "longitude": getattr(position, "longitude", None),
                "accuracy": getattr(position, "accuracy", None),
            }
        except Exception:
            return None

    def prepare(self) -> None:
        _ensure_dirs()


runtime = Runtime()
