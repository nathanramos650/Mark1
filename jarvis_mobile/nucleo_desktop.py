"""Usa o MESMO renderizador do desktop (pygame + numpy) no Android.

Os PNGs gerados pelo HologramRenderer são enviados para um ft.Image via
src_base64. Se pygame/numpy não estiverem disponíveis no aparelho, o app cai
para o núcleo nativo em Flet (jarvis_mobile.nucleo.NucleoVisual).
"""

from __future__ import annotations

import asyncio
import base64
import logging
from typing import Any

import flet as ft

from jarvis.ui.nucleo_holografico import HologramRenderer


class DesktopNucleo:
    def __init__(self, page: ft.Page, size: int = 150, fps: int = 12) -> None:
        self.page = page
        self.renderer = HologramRenderer(size, min(int(fps), 12), headless=True)
        self.image = ft.Image(width=size, height=size, fit=ft.ImageFit.CONTAIN)
        self.root = self.image
        self._running = False
        self._paused = False
        self._task: Any | None = None

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self.renderer.start()
        self._task = self.page.run_task(self._loop)

    def stop(self) -> None:
        self._running = False
        self.renderer.stop()
        if self._task is not None:
            self._task.cancel()
            self._task = None

    def pause(self) -> None:
        self._paused = True
        self.renderer.pause()

    def resume(self) -> None:
        self._paused = False
        self.renderer.resume()

    def set_state(self, state: str) -> None:
        self.renderer.set_state(state)

    def feed(self, amplitude: float = 0.8) -> None:
        self.renderer.feed(amplitude)

    def on_lifecycle(self, event: Any) -> None:
        state = str(getattr(event, "state", "") or "").upper()
        if any(word in state for word in ("PAUSE", "HIDE", "INACTIVE", "DETACH", "SUSPEND")):
            self.pause()
        elif any(word in state for word in ("RESUME", "SHOW", "RESTART", "ACTIVE")):
            self.resume()

    async def _loop(self) -> None:
        last_id = -1
        try:
            while self._running:
                if self._paused:
                    await asyncio.sleep(0.4)
                    continue
                frame_id = self.renderer.frame_id
                frame = self.renderer.frame
                if frame and frame_id != last_id:
                    last_id = frame_id
                    self.image.src_base64 = base64.b64encode(frame).decode("ascii")
                    try:
                        self.page.update(self.image)
                    except Exception:
                        pass
                await asyncio.sleep(0.05)
        except asyncio.CancelledError:
            return
        except Exception:
            logging.warning("Núcleo desktop no celular falhou", exc_info=True)
