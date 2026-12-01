"""Núcleo holográfico do Jarvis para Android.

O núcleo do desktop usa pygame + numpy, que não entram no APK. Aqui o visual é
feito com controles nativos do Flet e a animação acontece no próprio Flutter
(animate_rotation/animate_scale), com poucos envios por segundo. Isso evita o
travamento que ocorria ao reenviar 12 quadros/segundo pelo socket do Flet.
"""

from __future__ import annotations

import asyncio
import logging
import math
from typing import Any

import flet as ft

def create_nucleo(page: ft.Page, size: int = 150, fps: int = 12):
    """Prefere o renderizador do desktop; cai para o núcleo nativo se falhar."""
    try:
        from .nucleo_desktop import DesktopNucleo

        return DesktopNucleo(page, size, fps)
    except Exception as exc:
        logging.info("Núcleo pygame indisponível; usando núcleo nativo: %s", exc)
        return NucleoVisual(page, size, fps)


# Mesma paleta do núcleo do desktop (jarvis/ui/theme.py).
_PALETTE: dict[str, tuple[str, str, str]] = {
    "idle": ("#38E1F0", "#2F81F7", "#0B1526"),
    "processing": ("#FBBF24", "#F08A24", "#101E34"),
    "responding": ("#3DDC97", "#12855A", "#0B1526"),
}


class NucleoVisual:
    """Anel holográfico animado, equivalente ao núcleo do desktop."""

    def __init__(self, page: ft.Page, size: int = 150, fps: int = 3) -> None:
        self.page = page
        self.size = size
        # Mesmo que chamem com fps=12, limitamos a 4 envios/s: o Flutter faz
        # a interpolação suave entre os valores enviados.
        self.interval = 1.0 / max(1, min(int(fps), 4))
        self.state = "idle"
        self._feed = 0.0
        self._step = 0
        self._running = False
        self._paused = False
        self._task: Any | None = None

        bright, mid, dark = _PALETTE[self.state]
        self.glow = ft.Container(
            width=size, height=size, border_radius=size // 2,
            gradient=ft.RadialGradient(
                colors=[ft.Colors.with_opacity(0.40, mid), dark, "#00000000"],
                radius=0.5,
            ),
            opacity=0.8,
            animate_opacity=ft.Animation(900, ft.AnimationCurve.EASE_IN_OUT),
        )
        self.ring_outer = self._ring(size, 0.94, 1.6, bright, 0.55, 1800)
        self.ring_mid = self._ring(size, 0.70, 2.2, mid, 0.75, 1400)
        self.ring_inner = self._ring(size, 0.46, 1.2, bright, 0.50, 1000)
        self.core = ft.Container(
            width=int(size * 0.30), height=int(size * 0.30), border_radius=999,
            gradient=ft.RadialGradient(colors=["#FFFFFF", bright, mid], radius=0.5),
            scale=ft.Scale(1.0),
            shadow=ft.BoxShadow(blur_radius=26, color=ft.Colors.with_opacity(0.55, bright)),
            animate_scale=ft.Animation(700, ft.AnimationCurve.EASE_IN_OUT),
        )

        # Partículas giram juntas como uma única camada: um controle a menos
        # por quadro e nenhum cálculo de posição durante a animação.
        self.dots: list[ft.Container] = []
        dot_controls: list[ft.Control] = []
        for index in range(10):
            diameter = 6 if index % 2 == 0 else 4
            angle = index * (2 * math.pi / 10)
            radius = size * 0.37
            dot = ft.Container(
                width=diameter, height=diameter, border_radius=999,
                bgcolor=bright if index % 3 else mid,
                offset=ft.Offset(math.cos(angle) * radius / diameter, math.sin(angle) * radius / diameter),
            )
            self.dots.append(dot)
            dot_controls.append(
                ft.Container(width=size, height=size, alignment=ft.alignment.center, content=dot)
            )
        self.dot_layer = ft.Stack(
            dot_controls,
            width=size, height=size,
            animate_rotation=ft.Animation(2600, ft.AnimationCurve.LINEAR),
        )

        def centered(child: ft.Control) -> ft.Control:
            return ft.Container(
                width=size, height=size, alignment=ft.alignment.center, content=child
            )

        children: list[ft.Control] = [
            centered(self.glow),
            centered(self.ring_outer),
            centered(self.dot_layer),
            centered(self.ring_mid),
            centered(self.ring_inner),
            centered(self.core),
        ]
        self.root = ft.Stack(children, width=size, height=size)

    @staticmethod
    def _ring(size: int, ratio: float, width: float, color: str, opacity: float, ms: int) -> ft.Container:
        return ft.Container(
            width=int(size * ratio), height=int(size * ratio), border_radius=999,
            border=ft.border.all(width, ft.Colors.with_opacity(opacity, color)),
            animate_rotation=ft.Animation(ms, ft.AnimationCurve.LINEAR),
        )

    # -- API pública ------------------------------------------------------
    def start(self) -> None:
        if self._running:
            return
        self._running = True
        # No Android o main(page) roda fora do event loop: create_task() falha.
        self._task = self.page.run_task(self._loop)

    def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            self._task = None

    def pause(self) -> None:
        self._paused = True

    def resume(self) -> None:
        self._paused = False

    def set_state(self, state: str) -> None:
        state = state if state in _PALETTE else "idle"
        if state == self.state:
            return
        self.state = state
        bright, mid, _ = _PALETTE[state]
        self.ring_outer.border = ft.border.all(1.6, ft.Colors.with_opacity(0.55, bright))
        self.ring_mid.border = ft.border.all(2.2, ft.Colors.with_opacity(0.75, mid))
        self.ring_inner.border = ft.border.all(1.2, ft.Colors.with_opacity(0.50, bright))
        self.core.gradient = ft.RadialGradient(colors=["#FFFFFF", bright, mid], radius=0.5)
        self.core.shadow = ft.BoxShadow(
            blur_radius=26, color=ft.Colors.with_opacity(0.55, bright)
        )
        for index, dot in enumerate(self.dots):
            dot.bgcolor = bright if index % 3 else mid
        self._push()

    def feed(self, amplitude: float = 0.8) -> None:
        self._feed = min(1.0, max(self._feed, float(amplitude)))

    def on_lifecycle(self, event: Any) -> None:
        state = str(getattr(event, "state", "") or "").upper()
        if any(word in state for word in ("PAUSE", "HIDE", "INACTIVE", "DETACH", "SUSPEND")):
            self.pause()
        elif any(word in state for word in ("RESUME", "SHOW", "RESTART", "ACTIVE")):
            self.resume()

    # -- Loop -------------------------------------------------------------
    async def _loop(self) -> None:
        try:
            while self._running:
                if self._paused:
                    await asyncio.sleep(0.4)
                    continue
                self._step += 1
                self._feed *= 0.82
                self.ring_outer.rotate = ft.Rotate(angle=self._step * 0.45)
                self.ring_mid.rotate = ft.Rotate(angle=-self._step * 0.75)
                self.ring_inner.rotate = ft.Rotate(angle=self._step * 1.05)
                self.dot_layer.rotate = ft.Rotate(angle=self._step * 0.32)
                self.core.scale = ft.Scale(scale=1.0 + 0.06 * math.sin(self._step * 0.9) + 0.16 * self._feed)
                self.glow.opacity = max(0.4, min(1.0, 0.68 + 0.16 * math.sin(self._step * 0.7) + 0.16 * self._feed))
                self._push()
                await asyncio.sleep(self.interval)
        except asyncio.CancelledError:
            return
        except Exception:
            logging.warning("Núcleo visual mobile falhou", exc_info=True)

    def _push(self) -> None:
        try:
            self.page.update(
                self.glow, self.ring_outer, self.ring_mid, self.ring_inner,
                self.dot_layer, self.core, *self.dots,
            )
        except Exception:
            # Cliente desconectado: não inunda o log a cada quadro.
            pass
