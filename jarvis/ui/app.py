"""Janela principal do Jarvis (chat + navegação)."""

from __future__ import annotations

import asyncio
import base64
import logging
import queue
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import flet as ft

from .. import updater
from ..config import Config
from ..core.agent import Agent
from ..core.llm import LLMError
from ..core.sessions import load_sessions, new_session, save_sessions, title_from
from ..version import VERSION
from ..voice import listen, speak, stt_available
from . import theme
from .nucleo_holografico import HologramRenderer
from .settings import SettingsView
from .style import dot, field

SUGGESTIONS = [
    ("Abrir o Chrome", "Abra o Chrome", ft.Icons.OPEN_IN_BROWSER_ROUNDED),
    (
        "Criar um documento",
        "Crie um documento no Word com uma lista de tarefas para amanhã",
        ft.Icons.DESCRIPTION_ROUNDED,
    ),
    (
        "Organizar arquivos",
        "Liste os arquivos da minha pasta Downloads",
        ft.Icons.FOLDER_OPEN_ROUNDED,
    ),
    (
        "O que você pode fazer?",
        "O que você consegue fazer no meu computador?",
        ft.Icons.AUTO_AWESOME_ROUNDED,
    ),
]


def _brand_mark(size: int) -> ft.Container:
    """Marca estática usada onde o núcleo pygame não está presente."""
    return ft.Container(
        width=size,
        height=size,
        border_radius=size / 2,
        gradient=ft.LinearGradient(
            colors=[theme.YELLOW, "#FF9E18"],
            begin=ft.alignment.top_left,
            end=ft.alignment.bottom_right,
        ),
        border=ft.border.all(1, theme.alpha("#FFF6D2", 0.5)),
        alignment=ft.alignment.center,
        content=ft.Icon(ft.Icons.BOLT_ROUNDED, size=size * 0.52, color="#241502"),
        shadow=[ft.BoxShadow(blur_radius=size * 0.5, color=theme.alpha(theme.YELLOW, 0.4))],
    )


class ToolChip:
    """Linha discreta que mostra uma ferramenta em execução/concluída."""

    def __init__(self, label: str, detail: str, width: int):
        self.icon = ft.Icon(ft.Icons.BOLT_ROUNDED, size=13, color=theme.CYAN)
        self.label = ft.Text(label, size=11.5, color=theme.TEXT_SOFT, weight=ft.FontWeight.W_500)
        self.detail = ft.Text(
            detail or "executando...",
            size=11,
            color=theme.DIM,
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
            expand=True,
        )
        self.badge = ft.Container(
            width=22,
            height=22,
            border_radius=6,
            bgcolor=theme.alpha(theme.CYAN, 0.1),
            alignment=ft.alignment.center,
            content=self.icon,
        )
        self.container = ft.Container(
            width=width,
            padding=ft.padding.symmetric(horizontal=10, vertical=6),
            bgcolor=theme.alpha(theme.SURFACE, 0.85),
            border=ft.border.all(1, theme.alpha(theme.CYAN, 0.14)),
            border_radius=9,
            content=ft.Row([self.badge, self.label, self.detail], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        )

    def finish(self, ok: bool, summary: str) -> None:
        self.icon.name = ft.Icons.CHECK_CIRCLE_ROUNDED if ok else ft.Icons.ERROR_OUTLINE_ROUNDED
        self.icon.color = theme.GREEN if ok else theme.RED
        self.badge.bgcolor = theme.alpha(theme.GREEN if ok else theme.RED, 0.12)
        self.detail.value = summary or ("concluído" if ok else "falhou")
        self.detail.color = theme.MUTED if ok else theme.RED


class JarvisApp:
    def __init__(self, page: ft.Page):
        self.page = page
        self.config = Config.load()
        self.sessions = load_sessions()
        if self.sessions:
            self.current = self.sessions[0]
        else:
            self.current = new_session()
            self.sessions = [self.current]

        self.busy = False
        self.events: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue()
        self.settings_view: SettingsView | None = None
        self._chips: dict[str, list[ToolChip]] = {}
        self._dialog: ft.AlertDialog | None = None
        self._cancel_event: threading.Event | None = None
        # Uma única tarefa (_pump) envia as atualizações ao Flet. Antes o holograma
        # e a fila de eventos chamavam page.update() ao mesmo tempo e disputavam
        # o lock interno do Flet; a resposta final ficava presa na tela.
        self._ui_dirty_controls: dict[int, ft.Control] = {}
        self._ui_dirty_page = False
        self._ui_last_flush = 0.0
        self._ui_fail_logged = 0.0
        self._request_started: float | None = None
        # 560 px a 8 fps derruba o PNG grande de ~410 KB para ~250 KB e o
        # tráfego pelo socket local de ~8 MB/s para ~2,5 MB/s.
        self.hologram = HologramRenderer(560, 8)
        self.page.on_close = lambda e: self.hologram.stop()

        self._setup_page()
        self._build()
        self.hologram.start()
        self._render_session()
        self._refresh_history()
        self._update_header()
        self.page.update()

        if not self.config.is_ready():
            self._open_settings(first_run=True)

        self.page.run_task(self._pump)
        self.page.run_task(self._pump_hologram)
        self.page.run_task(self._check_updates_startup)

    def _request_ui_update(self, *controls: ft.Control) -> None:
        """Agenda uma atualização; quem envia é _pump, no máximo a cada 0,12 s.

        page.update() é síncrono no Flet e espera o cliente confirmar. Com o
        holograma e a fila de eventos atualizando ao mesmo tempo, a resposta
        final podia ficar presa e a tela permanecia em "Pensando...".
        """
        if controls:
            for control in controls:
                self._ui_dirty_controls[id(control)] = control
        else:
            self._ui_dirty_page = True

    async def _check_updates_startup(self) -> None:
        """Avisa se houver versão nova (repositório privado usa token)."""
        config = self.config
        if not config.update_enabled or not config.update_check_on_start or not config.github_token:
            return
        try:
            info = await asyncio.to_thread(updater.check, config.github_repo, config.github_token)
            config.last_update_check = datetime.now().isoformat(timespec="seconds")
            if updater.is_newer(info.version, VERSION):
                self.toast(f"Versão {info.version} disponível! Abra Configurações para atualizar.")
        except Exception:
            pass

    async def _pump_hologram(self) -> None:
        """Entrega os quadros do núcleo para as imagens do Flet.

        Só reenvia quando há quadro NOVO e atualiza apenas as duas imagens (antes era
        page.update() da tela inteira ~14x por segundo, mesmo sem nada mudar).
        """
        last_id = -1
        try:
            while True:
                try:
                    minimized = bool(self.page.window.minimized)
                except Exception:
                    minimized = False
                if minimized:
                    self.hologram.pause()
                    await asyncio.sleep(0.5)
                    continue
                self.hologram.resume()

                frame_id = self.hologram.frame_id
                frame = self.hologram.frame
                small = self.hologram.frame_small
                if frame and frame_id != last_id:
                    last_id = frame_id
                    self.holo_big.src_base64 = base64.b64encode(frame).decode("ascii")
                    if small:
                        self.holo_small.src_base64 = base64.b64encode(small).decode("ascii")
                    # Não chama update() direto: _pump agrupa e envia tudo de uma vez.
                    self._request_ui_update(self.holo_big, self.holo_small)
                await asyncio.sleep(0.12)
        except asyncio.CancelledError:
            return

    # ------------------------------------------------------------------
    # Construção da interface
    # ------------------------------------------------------------------
    def _setup_page(self) -> None:
        page = self.page
        page.title = "Jarvis"
        page.theme_mode = ft.ThemeMode.DARK
        page.bgcolor = theme.BG
        page.padding = 0
        page.on_keyboard_event = self._on_key
        try:
            icon_path = Path(__file__).resolve().parents[2] / "jarvis_logo.png"
            if icon_path.exists():
                page.window.icon = str(icon_path)
        except Exception:
            pass
        try:
            page.theme = ft.Theme(font_family="Segoe UI")
            page.window.width = 1500
            page.window.height = 820
            page.window.min_width = 1200
            page.window.min_height = 620
        except Exception:
            pass

    def _build(self) -> None:
        # ---------------- cabeçalho ----------------
        self.header_model = ft.Text("—", size=11, color=theme.MUTED)
        self.header_dot = dot(theme.RED, 6)
        self.spinner = ft.ProgressRing(width=13, height=13, stroke_width=2, color=theme.CYAN, visible=False)
        self.status_text = ft.Text("", size=11.5, color=theme.MUTED)
        self.regen_btn = ft.IconButton(
            ft.Icons.REPLAY_ROUNDED,
            icon_size=17,
            icon_color=theme.CYAN,
            tooltip="Regenerar resposta",
            disabled=True,
            on_click=lambda e: self._regenerate(),
        )

        header = ft.Container(
            padding=ft.padding.symmetric(horizontal=18, vertical=12),
            gradient=ft.LinearGradient(
                begin=ft.alignment.top_left,
                end=ft.alignment.bottom_right,
                colors=[theme.PANEL, "#050A12"],
            ),
            border=ft.border.only(bottom=ft.BorderSide(1, theme.alpha(theme.CYAN, 0.12))),
            content=ft.Row(
                [
                    ft.Row(
                        [
                            _brand_mark(28),
                            ft.Column(
                                [
                                    ft.Text(
                                        "JARVIS",
                                        size=14,
                                        weight=ft.FontWeight.W_700,
                                        color=theme.TEXT,
                                        style=ft.TextStyle(letter_spacing=4),
                                    ),
                                    ft.Row([self.header_dot, self.header_model], spacing=6),
                                ],
                                spacing=1,
                                tight=True,
                            ),
                        ],
                        spacing=11,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Row(
                        [
                            self.spinner,
                            self.status_text,
                            self.regen_btn,
                            ft.IconButton(
                                ft.Icons.SETTINGS_OUTLINED,
                                icon_size=18,
                                icon_color=theme.MUTED,
                                tooltip="Configurações",
                                on_click=lambda e: self._open_settings(),
                            ),
                        ],
                        spacing=6,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                ],
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

        # ---------------- chat ----------------
        self.chat_list = ft.Column(spacing=14, scroll=ft.ScrollMode.AUTO, auto_scroll=True, expand=True)
        self.chat_area = ft.Container(
            expand=True,
            padding=ft.padding.symmetric(horizontal=18, vertical=18),
            content=self.chat_list,
        )

        # ---------------- entrada ----------------
        self.input_field = field(
            hint_text="Peça qualquer coisa ao Jarvis...",
            multiline=True,
            min_lines=1,
            max_lines=6,
            shift_enter=True,
            autofocus=True,
            filled=False,
            border=ft.InputBorder.NONE,
            content_padding=ft.padding.symmetric(horizontal=8, vertical=10),
            on_submit=lambda e: self._send(),
            on_focus=lambda e: self._glow_input(True),
            on_blur=lambda e: self._glow_input(False),
            expand=True,
        )
        self.send_btn = ft.Container(
            width=42,
            height=42,
            border_radius=12,
            gradient=ft.LinearGradient(
                begin=ft.alignment.top_left,
                end=ft.alignment.bottom_right,
                colors=[theme.ACCENT, theme.CYAN],
            ),
            shadow=[
                ft.BoxShadow(
                    blur_radius=20,
                    color=theme.alpha(theme.CYAN, 0.35),
                )
            ],
            alignment=ft.alignment.center,
            ink=True,
            on_click=lambda e: self._send(),
            tooltip="Enviar",
            content=ft.Icon(ft.Icons.ARROW_UPWARD_ROUNDED, size=20, color="#04121F"),
        )
        self.mic_btn = ft.Container(
            width=42,
            height=42,
            border_radius=12,
            bgcolor=theme.SURFACE_2,
            border=ft.border.all(1, theme.alpha(theme.CYAN, 0.16)),
            alignment=ft.alignment.center,
            ink=True,
            on_click=self._on_mic,
            tooltip="Falar com o Jarvis",
            content=ft.Icon(ft.Icons.MIC_NONE_ROUNDED, size=19, color=theme.MUTED if not stt_available() else theme.CYAN),
        )
        self.stop_btn = ft.Container(
            width=42,
            height=42,
            border_radius=12,
            gradient=ft.LinearGradient(
                begin=ft.alignment.top_left,
                end=ft.alignment.bottom_right,
                colors=["#B8324A", "#F87171"],
            ),
            shadow=[
                ft.BoxShadow(
                    blur_radius=18,
                    color=theme.alpha(theme.RED, 0.35),
                )
            ],
            alignment=ft.alignment.center,
            ink=True,
            on_click=lambda e: self._stop(),
            tooltip="Parar resposta (Esc)",
            visible=False,
            content=ft.Icon(ft.Icons.STOP_ROUNDED, size=18, color="#FFFFFF"),
        )

        self.input_shell = ft.Container(
            border_radius=18,
            padding=1,
            gradient=self._input_gradient(False),
            shadow=[
                ft.BoxShadow(
                    blur_radius=24,
                    color=theme.alpha(theme.CYAN, 0.12),
                )
            ],
            content=ft.Container(
                bgcolor=theme.INPUT_BG,
                border_radius=17,
                padding=ft.padding.only(left=10, right=7, top=7, bottom=7),
                content=ft.Row(
                    [self.input_field, self.mic_btn, self.send_btn, self.stop_btn],
                    spacing=7,
                    vertical_alignment=ft.CrossAxisAlignment.END,
                ),
            ),
        )

        input_hint = ft.Row(
            [
                ft.Text(
                    "ENTER ENVIA",
                    size=8.5,
                    color=theme.DIM,
                    weight=ft.FontWeight.W_500,
                    style=ft.TextStyle(letter_spacing=1.2),
                ),
                ft.Container(width=3, height=3, border_radius=2, bgcolor=theme.alpha(theme.CYAN, 0.5)),
                ft.Text(
                    "SHIFT + ENTER NOVA LINHA",
                    size=8.5,
                    color=theme.DIM,
                    weight=ft.FontWeight.W_500,
                    style=ft.TextStyle(letter_spacing=1.2),
                ),
                ft.Container(width=3, height=3, border_radius=2, bgcolor=theme.alpha(theme.CYAN, 0.5)),
                ft.Text(
                    "ESC PARA PARAR",
                    size=8.5,
                    color=theme.DIM,
                    weight=ft.FontWeight.W_500,
                    style=ft.TextStyle(letter_spacing=1.2),
                ),
            ],
            spacing=9,
            alignment=ft.MainAxisAlignment.CENTER,
        )

        input_bar = ft.Container(
            padding=ft.padding.only(left=14, right=14, top=6, bottom=14),
            content=ft.Column([self.input_shell, input_hint], spacing=8),
        )

        self.chat_page = ft.Column(
            [header, self.chat_area, input_bar],
            expand=True,
            spacing=0,
        )

        # ---------------- barra lateral ----------------
        self.history_list = ft.ListView(expand=True, spacing=2, padding=0)

        logo = ft.Row(
            [
                _brand_mark(40),
                ft.Column(
                    [
                        ft.Text(
                            "JARVIS",
                            size=16,
                            weight=ft.FontWeight.W_700,
                            color=theme.TEXT,
                            style=ft.TextStyle(letter_spacing=2.5),
                        ),
                        ft.Row(
                            [
                                dot(theme.CYAN, 4),
                                ft.Text(
                                    "SISTEMA NEURAL",
                                    size=8.5,
                                    color=theme.DIM,
                                    weight=ft.FontWeight.W_500,
                                    style=ft.TextStyle(letter_spacing=1.6),
                                ),
                            ],
                            spacing=5,
                        ),
                    ],
                    spacing=2,
                    tight=True,
                ),
            ],
            spacing=12,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

        new_chat = ft.Container(
            padding=ft.padding.symmetric(horizontal=12, vertical=11),
            border_radius=10,
            gradient=ft.LinearGradient(
                begin=ft.alignment.top_left,
                end=ft.alignment.bottom_right,
                colors=[theme.ACCENT, theme.CYAN],
            ),
            shadow=[
                ft.BoxShadow(
                    blur_radius=18,
                    color=theme.alpha(theme.CYAN, 0.25),
                )
            ],
            ink=True,
            on_click=lambda e: self._new_chat(),
            content=ft.Row(
                [
                    ft.Icon(ft.Icons.ADD_ROUNDED, size=17, color="#04121F"),
                    ft.Text(
                        "Nova conversa",
                        size=12.5,
                        weight=ft.FontWeight.W_700,
                        color="#04121F",
                    ),
                ],
                spacing=7,
            ),
        )

        self.holo_big = ft.Image(
            width=700,
            height=700,
            fit=ft.ImageFit.CONTAIN,
        )
        self.holo_small = ft.Image(
            width=150,
            height=150,
            fit=ft.ImageFit.CONTAIN,
        )
        self.core_status = ft.Text(
            "REPOUSO",
            size=8.5,
            color=theme.YELLOW,
            weight=ft.FontWeight.W_600,
            style=ft.TextStyle(letter_spacing=1.8),
        )
        core_dock = ft.Container(
            margin=ft.margin.only(top=14, bottom=4),
            padding=ft.padding.symmetric(horizontal=12, vertical=10),
            border=ft.border.all(1, theme.alpha(theme.YELLOW, 0.18)),
            border_radius=12,
            bgcolor=theme.alpha(theme.YELLOW, 0.04),
            ink=True,
            tooltip="Clique para reabrir o núcleo holográfico",
            on_click=lambda e: self.hologram.start(),
            content=ft.Column(
                [
                    self.holo_small,
                    ft.Row(
                        [dot(theme.YELLOW, 7), self.core_status],
                        spacing=8,
                        alignment=ft.MainAxisAlignment.CENTER,
                    ),
                    ft.Text(
                        "NÚCLEO HOLOGRÁFICO",
                        size=8,
                        color=theme.DIM,
                        weight=ft.FontWeight.W_500,
                        style=ft.TextStyle(letter_spacing=1.6),
                    ),
                ],
                spacing=4,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

        footer = ft.Column(
            [
                ft.Container(
                    padding=ft.padding.symmetric(horizontal=10, vertical=9),
                    border_radius=9,
                    ink=True,
                    on_click=lambda e: self._open_settings(),
                    content=ft.Row(
                        [
                            ft.Icon(ft.Icons.TUNE_ROUNDED, size=16, color=theme.MUTED),
                            ft.Text("Configurações", size=12, color=theme.TEXT_SOFT),
                        ],
                        spacing=9,
                    ),
                ),
                ft.Container(height=1, bgcolor=theme.alpha(theme.BORDER_SOFT, 0.8)),
                ft.Container(
                    padding=ft.padding.only(left=10, right=4, top=2),
                    content=ft.Row(
                        [
                            ft.Row(
                                [
                                    dot(theme.GREEN, 5),
                                    ft.Text(
                                        "SISTEMA ONLINE",
                                        size=8.5,
                                        color=theme.MUTED,
                                        weight=ft.FontWeight.W_500,
                                        style=ft.TextStyle(letter_spacing=1.4),
                                    ),
                                ],
                                spacing=6,
                            ),
                            ft.Text("v1.0", size=8.5, color=theme.DIM),
                        ],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    ),
                ),
            ],
            spacing=8,
        )

        self.sidebar = ft.Container(
            width=264,
            gradient=ft.LinearGradient(
                begin=ft.alignment.top_left,
                end=ft.alignment.bottom_left,
                colors=["#08101D", "#050A13"],
            ),
            border=ft.border.only(right=ft.BorderSide(1, theme.alpha(theme.CYAN, 0.08))),
            padding=ft.padding.only(left=16, right=12, top=18, bottom=12),
            content=ft.Column(
                [
                    ft.Container(content=logo, padding=ft.padding.only(left=4, bottom=18)),
                    new_chat,
                    core_dock,
                    ft.Container(
                        content=ft.Row(
                            [
                                ft.Text(
                                    "CONVERSAS",
                                    size=9,
                                    color=theme.DIM,
                                    weight=ft.FontWeight.W_600,
                                    style=ft.TextStyle(letter_spacing=1.8),
                                ),
                                ft.Container(height=1, bgcolor=theme.alpha(theme.CYAN, 0.14), expand=True),
                            ],
                            spacing=10,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                        padding=ft.padding.only(left=10, right=6, top=18, bottom=6),
                    ),
                    self.history_list,
                    ft.Container(height=1, bgcolor=theme.BORDER_SOFT, margin=ft.margin.only(bottom=8)),
                    footer,
                ],
                spacing=4,
                expand=True,
            ),
        )

        stage_caption = ft.Text(
            "NÚCLEO HOLOGRÁFICO · SEMPRE ATIVO",
            size=9,
            color=theme.YELLOW,
            weight=ft.FontWeight.W_500,
            style=ft.TextStyle(letter_spacing=2.2),
        )
        stage = ft.Container(
            expand=True,
            alignment=ft.alignment.center,
            gradient=ft.RadialGradient(
                colors=[
                    theme.alpha(theme.YELLOW, 0.05),
                    theme.alpha(theme.ACCENT, 0.02),
                    theme.alpha(theme.BG, 0),
                ],
                stops=[0.0, 0.55, 1.0],
                center=ft.alignment.center,
                radius=0.75,
            ),
            content=ft.Column(
                [self.holo_big, stage_caption],
                spacing=0,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

        self.body_holder = ft.Container(
            width=460,
            bgcolor=theme.alpha(theme.PANEL, 0.8),
            border=ft.border.only(left=ft.BorderSide(1, theme.alpha(theme.CYAN, 0.08))),
            content=self.chat_page,
        )

        window = ft.Row([self.sidebar, stage, self.body_holder], expand=True, spacing=0)

        self.root = ft.Container(
            expand=True,
            gradient=ft.RadialGradient(
                colors=["#0A1D2E", "#050B16", "#03060C"],
                stops=[0.0, 0.55, 1.0],
                center=ft.alignment.top_right,
                radius=1.15,
            ),
            content=window,
        )
        self.page.add(self.root)

    # ------------------------------------------------------------------
    # Atalhos de UI
    # ------------------------------------------------------------------
    def _input_gradient(self, focused: bool) -> ft.LinearGradient:
        if focused:
            colors = [
                theme.alpha(theme.CYAN, 0.85),
                theme.alpha(theme.ARC, 0.6),
                theme.alpha(theme.CYAN, 0.35),
            ]
        else:
            colors = [
                theme.alpha(theme.CYAN, 0.38),
                theme.alpha(theme.ACCENT, 0.3),
                theme.alpha(theme.CYAN, 0.14),
            ]
        return ft.LinearGradient(
            begin=ft.alignment.top_left,
            end=ft.alignment.bottom_right,
            colors=colors,
        )

    def _glow_input(self, focused: bool) -> None:
        self.input_shell.gradient = self._input_gradient(focused)
        self.input_shell.shadow = [
            ft.BoxShadow(
                blur_radius=30 if focused else 20,
                color=theme.alpha(theme.CYAN, 0.2 if focused else 0.08),
            )
        ]
        self._request_ui_update()

    def _chip_hover(self, e: ft.ControlEvent) -> None:
        hovered = str(getattr(e, "data", "")).lower() == "true"
        tile = e.control
        tile.bgcolor = theme.alpha(theme.CYAN, 0.1) if hovered else theme.alpha(theme.SURFACE, 0.7)
        tile.border = ft.border.all(1, theme.alpha(theme.CYAN, 0.55 if hovered else 0.18))
        self._request_ui_update(tile)

    def _set_core_mode(self, mode: str) -> None:
        """Sincroniza o núcleo pygame e o status do painel lateral."""
        labels = {
            "idle": "REPOUSO",
            "processing": "PROCESSANDO",
            "responding": "RESPONDENDO",
        }
        self.hologram.set_state(mode)
        self.core_status.value = labels.get(mode, "REPOUSO")
        self._request_ui_update()

    async def _feed_hologram(self, text: str) -> None:
        """Simula o fluxo de tokens para pulsar o núcleo durante a resposta."""
        for index in range(min(len(text), 240)):
            self.hologram.feed(0.35 + 0.5 * ((index % 7) / 7))
            await asyncio.sleep(0.01)

    async def _respond_then_idle(self) -> None:
        await asyncio.sleep(3)
        if not self.busy:
            self._set_core_mode("idle")

    def _width(self, ratio: float, minimum: int, maximum: int) -> int:
        available = (self.body_holder.width or 460) - 44
        return int(max(minimum, min(maximum, available * ratio)))

    def toast(self, message: str, error: bool = False) -> None:
        snack = ft.SnackBar(
            content=ft.Text(
                message,
                size=12.5,
                color="#FECACA" if error else theme.TEXT,
            ),
            bgcolor="#3A1420" if error else theme.SURFACE_2,
            duration=4200,
        )
        try:
            self.page.open(snack)
        except Exception:
            pass

    def _update_header(self) -> None:
        provider = self.config.active()
        model = provider.get("model") or "sem modelo"
        self.header_model.value = f"{provider.get('name', '—')} · {model}"
        self.header_dot.bgcolor = theme.GREEN if self.config.is_ready() else theme.RED
        self._request_ui_update()

    def _set_busy_ui(self) -> None:
        self.input_field.disabled = self.busy
        self.mic_btn.opacity = 0.4 if self.busy else 1
        self.send_btn.opacity = 0.45 if self.busy else 1
        self.send_btn.visible = not self.busy
        self.stop_btn.visible = self.busy
        self.stop_btn.disabled = False
        self._update_regenerate()
        self._request_ui_update()

    def _update_regenerate(self) -> None:
        display = self.current.get("display") or []
        available = bool(display) and display[-1].get("role") == "assistant"
        enabled = available and not self.busy
        self.regen_btn.disabled = not enabled
        self.regen_btn.icon_color = theme.CYAN if enabled else theme.DIM

    def _on_key(self, e: ft.KeyboardEvent) -> None:
        key = (e.key or "").lower()
        if key in ("escape", "esc"):
            if self.busy:
                self._stop()
            return
        if e.ctrl and not e.alt and not e.meta:
            if key in ("l", "k"):
                try:
                    self.input_field.focus()
                except Exception:
                    pass
            elif key == "n" and not self.busy:
                self._new_chat()

    def _stop(self) -> None:
        if not self.busy or self._cancel_event is None:
            return
        self._cancel_event.set()
        self.stop_btn.disabled = True
        self.status_text.value = "Cancelando..."
        self._request_ui_update()

    def _regenerate(self) -> None:
        if self.busy:
            self.toast("Aguarde a resposta atual terminar.", True)
            return
        display = self.current.get("display") or []
        if not display or display[-1].get("role") != "assistant":
            self.toast("Não há resposta para regenerar.", True)
            return

        last_user_index = -1
        for index in range(len(display) - 1, -1, -1):
            if display[index].get("role") == "user":
                last_user_index = index
                break
        if last_user_index < 0:
            self.toast("Não encontrei a pergunta original.", True)
            return
        if any(item.get("role") == "tool" for item in display[last_user_index + 1 :]):
            self.toast("Essa resposta usou ferramentas; não vou repetir as ações.", True)
            return

        text = str(display[last_user_index].get("text") or "").strip()
        if not text:
            self.toast("Não encontrei a pergunta original.", True)
            return

        messages = self.current.setdefault("messages", [])
        while display and display[-1].get("role") == "assistant":
            display.pop()
        while messages and messages[-1].get("role") == "assistant":
            messages.pop()

        self._save_sessions()
        self._render_session()
        self._show_chat()
        self._start_agent(text, add_user=False)

    # ------------------------------------------------------------------
    # Mensagens
    # ------------------------------------------------------------------
    def _user_row(self, text: str) -> ft.Control:
        width = self._width(0.72, 180, 340)
        return ft.Row(
            [
                ft.Container(
                    width=width,
                    gradient=ft.LinearGradient(
                        begin=ft.alignment.top_left,
                        end=ft.alignment.bottom_right,
                        colors=["#2C7BF0", "#1B62C9"],
                    ),
                    border=ft.border.all(1, theme.alpha(theme.CYAN, 0.22)),
                    border_radius=ft.border_radius.only(top_left=16, top_right=16, bottom_left=16, bottom_right=4),
                    shadow=[
                        ft.BoxShadow(
                            blur_radius=18,
                            color=theme.alpha(theme.ACCENT, 0.25),
                            offset=ft.Offset(0, 6),
                        )
                    ],
                    padding=ft.padding.symmetric(horizontal=16, vertical=11),
                    content=ft.Text(text, size=13.5, color="#FFFFFF", selectable=True),
                )
            ],
            alignment=ft.MainAxisAlignment.END,
        )

    def _assistant_row(self, text: str) -> ft.Control:
        width = self._width(0.9, 260, 410)
        markdown = ft.Markdown(
            value=text,
            selectable=True,
            extension_set=getattr(ft.MarkdownExtensionSet, "GITHUB_WEB", None),
        )
        avatar = _brand_mark(30)
        bubble = ft.Container(
            width=width,
            bgcolor=theme.alpha(theme.SURFACE, 0.92),
            border=ft.border.all(1, theme.alpha(theme.CYAN, 0.14)),
            border_radius=ft.border_radius.only(top_left=4, top_right=14, bottom_left=14, bottom_right=14),
            padding=ft.padding.symmetric(horizontal=17, vertical=13),
            shadow=[
                ft.BoxShadow(
                    blur_radius=20,
                    color=theme.alpha("#000000", 0.3),
                    offset=ft.Offset(0, 8),
                )
            ],
            content=ft.Column(
                [
                    ft.Row(
                        [
                            ft.Text(
                                "JARVIS",
                                size=8.5,
                                color=theme.CYAN,
                                weight=ft.FontWeight.W_600,
                                style=ft.TextStyle(letter_spacing=2),
                            ),
                            ft.Container(height=1, expand=True, bgcolor=theme.alpha(theme.CYAN, 0.12)),
                        ],
                        spacing=8,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    markdown,
                ],
                spacing=7,
                tight=True,
            ),
        )
        return ft.Row(
            [avatar, bubble],
            spacing=10,
            vertical_alignment=ft.CrossAxisAlignment.START,
            alignment=ft.MainAxisAlignment.START,
        )

    def _error_row(self, text: str) -> ft.Control:
        return ft.Row(
            [
                ft.Container(
                    width=self._width(0.9, 260, 410),
                    bgcolor="#2A1520",
                    border=ft.border.all(1, theme.alpha(theme.RED, 0.35)),
                    border_radius=12,
                    padding=ft.padding.symmetric(horizontal=16, vertical=12),
                    content=ft.Row(
                        [
                            ft.Icon(ft.Icons.ERROR_OUTLINE_ROUNDED, size=17, color=theme.RED),
                            ft.Text(text, size=12.5, color="#FCA5A5", selectable=True, expand=True),
                        ],
                        spacing=10,
                        vertical_alignment=ft.CrossAxisAlignment.START,
                    ),
                )
            ],
            alignment=ft.MainAxisAlignment.START,
        )

    def _welcome(self) -> ft.Control:
        ready = self.config.is_ready()
        chips = []
        for label, prompt, icon in SUGGESTIONS:
            chips.append(
                ft.Container(
                    padding=ft.padding.symmetric(horizontal=12, vertical=9),
                    border=ft.border.all(1, theme.alpha(theme.CYAN, 0.18)),
                    border_radius=10,
                    bgcolor=theme.alpha(theme.SURFACE, 0.7),
                    ink=True,
                    on_click=lambda e, p=prompt: self._quick(p),
                    on_hover=self._chip_hover,
                    content=ft.Row(
                        [
                            ft.Icon(icon, size=14, color=theme.CYAN),
                            ft.Text(label, size=11.5, color=theme.TEXT_SOFT),
                        ],
                        spacing=8,
                        tight=True,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                )
            )
        if not ready:
            chips.insert(
                0,
                ft.Container(
                    padding=ft.padding.symmetric(horizontal=12, vertical=9),
                    border=ft.border.all(1, theme.alpha(theme.CYAN, 0.4)),
                    border_radius=10,
                    gradient=ft.LinearGradient(
                        begin=ft.alignment.top_left,
                        end=ft.alignment.bottom_right,
                        colors=[theme.ACCENT, theme.CYAN],
                    ),
                    ink=True,
                    on_click=lambda e: self._open_settings(first_run=True),
                    content=ft.Row(
                        [
                            ft.Icon(ft.Icons.TUNE_ROUNDED, size=14, color="#04121F"),
                            ft.Text(
                                "Configurar meu modelo de IA",
                                size=11.5,
                                color="#04121F",
                                weight=ft.FontWeight.W_700,
                            ),
                        ],
                        spacing=8,
                        tight=True,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                ),
            )

        user_name = (self.config.user_name or "").strip()
        subtitle = (
            f"OLÁ, {user_name[:24].upper()} · CONTROLE TOTAL DO WINDOWS"
            if user_name
            else "ASSISTENTE PESSOAL · CONTROLE TOTAL DO WINDOWS"
        )

        caption = ft.Row(
            [
                dot(theme.GREEN, 5),
                ft.Text(
                    "NÚCLEO OPERACIONAL ONLINE",
                    size=8.5,
                    color=theme.MUTED,
                    weight=ft.FontWeight.W_500,
                    style=ft.TextStyle(letter_spacing=2.4),
                ),
            ],
            spacing=7,
            alignment=ft.MainAxisAlignment.CENTER,
        )

        return ft.Container(
            padding=ft.padding.only(top=18, left=12, right=12, bottom=12),
            alignment=ft.alignment.top_center,
            content=ft.Column(
                [
                    _brand_mark(48),
                    caption,
                    ft.Container(height=4),
                    ft.Text(
                        "JARVIS",
                        size=26,
                        weight=ft.FontWeight.W_700,
                        color=theme.TEXT,
                        text_align=ft.TextAlign.CENTER,
                        style=ft.TextStyle(letter_spacing=9),
                    ),
                    ft.Text(
                        subtitle,
                        size=9.5,
                        color=theme.CYAN,
                        weight=ft.FontWeight.W_500,
                        text_align=ft.TextAlign.CENTER,
                        style=ft.TextStyle(letter_spacing=2.2),
                    ),
                    ft.Text(
                        "Posso abrir aplicativos, criar documentos, organizar arquivos, "
                        "pesquisar na internet e muito mais.",
                        size=12.5,
                        color=theme.MUTED,
                        text_align=ft.TextAlign.CENTER,
                        width=400,
                    ),
                    ft.Container(height=2),
                    ft.Row(chips, wrap=True, alignment=ft.MainAxisAlignment.CENTER, spacing=8, run_spacing=8, width=400),
                    ft.Text(
                        "Configure uma API key ou um modelo local para começar."
                        if not ready
                        else "",
                        size=11,
                        color=theme.YELLOW,
                    ),
                ],
                spacing=9,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

    def _render_session(self) -> None:
        self.chat_list.controls.clear()
        display = self.current.get("display") or []
        self._update_regenerate()
        if not self.busy:
            self._set_core_mode("idle")
        if not display:
            self.chat_list.controls.append(self._welcome())
            return
        for entry in display:
            role = entry.get("role")
            if role == "user":
                self.chat_list.controls.append(self._user_row(entry.get("text", "")))
            elif role == "assistant":
                if entry.get("text"):
                    self.chat_list.controls.append(self._assistant_row(entry.get("text", "")))
            elif role == "tool":
                chip = ToolChip(entry.get("label", "ferramenta"), "", self._width(0.9, 260, 410))
                chip.finish(bool(entry.get("ok", True)), entry.get("summary", ""))
                self.chat_list.controls.append(chip.container)
        self._request_ui_update()

    def _refresh_history(self) -> None:
        self.history_list.controls.clear()
        for session in sorted(self.sessions, key=lambda s: s.get("updated", ""), reverse=True)[:40]:
            active = session.get("id") == self.current.get("id")
            tile = ft.Container(
                padding=ft.padding.only(left=10, right=2, top=6, bottom=6),
                border_radius=8,
                bgcolor=theme.alpha(theme.CYAN, 0.08) if active else None,
                border=ft.border.only(left=ft.BorderSide(2, theme.CYAN)) if active else None,
                ink=True,
                on_click=lambda e, s=session: self._load_session(s),
                content=ft.Row(
                    [
                        ft.Icon(
                            ft.Icons.CHAT_BUBBLE_OUTLINE_ROUNDED,
                            size=14,
                            color=theme.CYAN if active else theme.DIM,
                        ),
                        ft.Text(
                            session.get("title", "Conversa"),
                            size=12,
                            color=theme.TEXT if active else theme.MUTED,
                            max_lines=1,
                            overflow=ft.TextOverflow.ELLIPSIS,
                            expand=True,
                        ),
                        ft.IconButton(
                            ft.Icons.CLOSE_ROUNDED,
                            icon_size=12,
                            icon_color=theme.DIM,
                            tooltip="Apagar conversa",
                            on_click=lambda e, s=session: self._delete_session(s),
                            style=ft.ButtonStyle(padding=ft.padding.all(4)),
                        ),
                    ],
                    spacing=7,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            )
            self.history_list.controls.append(tile)
        self._request_ui_update()

    # ------------------------------------------------------------------
    # Ações
    # ------------------------------------------------------------------
    def _quick(self, prompt: str) -> None:
        self.input_field.value = prompt
        self._send()

    def _new_chat(self) -> None:
        if self.busy:
            self.toast("Aguarde a resposta atual terminar.", True)
            return
        self.current = new_session()
        self.sessions.insert(0, self.current)
        self._save_sessions()
        self._render_session()
        self._refresh_history()
        self._show_chat()
        try:
            self.input_field.focus()
        except Exception:
            pass

    def _load_session(self, session: dict) -> None:
        if self.busy:
            self.toast("Aguarde a resposta atual terminar.", True)
            return
        self.current = session
        self._render_session()
        self._refresh_history()
        self._show_chat()

    def _delete_session(self, session: dict) -> None:
        if self.busy:
            self.toast("Aguarde a resposta atual terminar.", True)
            return
        self.sessions = [s for s in self.sessions if s.get("id") != session.get("id")]
        if not self.sessions:
            self.sessions = [new_session()]
        if self.current.get("id") == session.get("id"):
            self.current = self.sessions[0]
            self._render_session()
        self._save_sessions()
        self._refresh_history()
        self.toast("Conversa apagada.")

    def _show_chat(self) -> None:
        self.body_holder.content = self.chat_page
        self._request_ui_update()

    def _open_settings(self, first_run: bool = False) -> None:
        self.settings_view = SettingsView(
            page=self.page,
            config=self.config,
            toast=self.toast,
            on_saved=self._on_config_saved,
            on_close=self._show_chat,
            on_preferences_saved=self._on_preferences_saved,
        )
        self.body_holder.content = self.settings_view.root
        self._request_ui_update()
        if first_run and not self.config.is_ready():
            self.toast("Cole sua API key (ou use o Ollama local) e clique em Salvar e usar.")

    def _on_config_saved(self) -> None:
        self._update_header()
        self._render_session()
        self._show_chat()

    def _on_preferences_saved(self) -> None:
        """Atualiza a interface sem sair da tela de configurações."""
        self._update_header()
        self._render_session()

    def _save_sessions(self) -> None:
        try:
            save_sessions(self.sessions)
        except Exception:
            pass

    def _touch_session(self) -> None:
        self.current["updated"] = datetime.now().isoformat(timespec="seconds")
        self.sessions.sort(key=lambda s: s.get("updated", ""), reverse=True)
        self._save_sessions()
        self._refresh_history()

    # ------------------------------------------------------------------
    # Envio e agente
    # ------------------------------------------------------------------
    def _send(self) -> None:
        if self.busy:
            return
        text = (self.input_field.value or "").strip()
        if not text:
            return
        if not self.config.is_ready():
            self.toast("Configure uma API key (ou um modelo local) primeiro.", True)
            self._open_settings(first_run=True)
            return

        self.input_field.value = ""
        self._start_agent(text, add_user=True)

    def _start_agent(self, text: str, add_user: bool = True) -> None:
        if add_user:
            was_empty = not self.current.get("display")
            self.current.setdefault("display", []).append({"role": "user", "text": text})
            if not self.current.get("messages"):
                self.current["title"] = title_from(text)
            if was_empty:
                self.chat_list.controls.clear()
            self.chat_list.controls.append(self._user_row(text))
    
        self.busy = True
        self._cancel_event = threading.Event()
        self._set_busy_ui()
        self._set_core_mode("processing")
        self.spinner.visible = True
        self.status_text.value = "Pensando..."
        self._save_sessions()
        self._refresh_history()
        self._request_ui_update()
        self._request_started = time.monotonic()
        self.page.run_task(self._watchdog)

        threading.Thread(target=self._run_agent, args=(text,), daemon=True).start()

    async def _watchdog(self) -> None:
        """Depois de 45 s sem resposta, mostra que ainda está aguardando."""
        started = self._request_started
        if started is None:
            return
        while self.busy and self._request_started == started:
            await asyncio.sleep(1)
            if not self.busy or self._request_started != started:
                return
            elapsed = int(time.monotonic() - started)
            if elapsed >= 45:
                self.status_text.value = (
                    f"Ainda aguardando... {elapsed}s (cancelar para interromper)"
                )
                self.spinner.visible = True
                self._request_ui_update()

    def _run_agent(self, text: str) -> None:
        cancel_event = self._cancel_event

        def cancelled() -> bool:
            return bool(cancel_event and cancel_event.is_set())

        try:
            agent = Agent(
                config=self.config,
                emit=lambda kind, payload: self.events.put((kind, payload)),
                confirm=self._ask_confirmation,
                cancelled=cancelled,
            )
            answer = agent.run(self.current.setdefault("messages", []), text)
            if agent.cancelled:
                self.events.put(("cancelled", {}))
            else:
                self.events.put(("final", {"text": answer}))
        except LLMError as exc:
            self.events.put(("error", {"text": str(exc)}))
        except Exception as exc:
            logging.exception("Falha inesperada no agente")
            self.events.put(("error", {"text": f"Erro inesperado: {type(exc).__name__}: {exc}"}))

    def _ask_confirmation(self, title: str, detail: str) -> bool:
        box = {"event": threading.Event(), "answer": False}
        self.events.put(("confirm", {"title": title, "detail": detail, "box": box}))
        deadline = time.monotonic() + 300
        while not box["event"].wait(timeout=0.2):
            if self._cancel_event is not None and self._cancel_event.is_set():
                return False
            if time.monotonic() >= deadline:
                break
        return bool(box["answer"])

    # ------------------------------------------------------------------
    # Fila de eventos (thread do agente -> interface)
    # ------------------------------------------------------------------
    async def _pump(self) -> None:
        """Processa eventos e é a ÚNICA tarefa que envia updates ao Flet."""
        try:
            while True:
                while True:
                    try:
                        kind, payload = self.events.get_nowait()
                    except queue.Empty:
                        break
                    try:
                        self._handle_event(kind, payload)
                    except Exception:
                        logging.exception("Erro ao processar evento %s", kind)

                now = time.monotonic()
                if (
                    self._ui_dirty_page or self._ui_dirty_controls
                ) and now - self._ui_last_flush >= 0.12:
                    self._ui_last_flush = now
                    full = self._ui_dirty_page
                    targets = list(self._ui_dirty_controls.values())
                    self._ui_dirty_page = False
                    self._ui_dirty_controls.clear()
                    try:
                        if full:
                            self.page.update()
                        elif targets:
                            self.page.update(*targets)
                    except Exception:
                        # Não repete o log a cada quadro se o cliente desconectou.
                        if now - self._ui_fail_logged > 10:
                            self._ui_fail_logged = now
                            logging.warning("Falha ao atualizar a interface", exc_info=True)
                await asyncio.sleep(0.05)
        except asyncio.CancelledError:
            return

    def _handle_event(self, kind: str, payload: dict[str, Any]) -> None:
        if kind == "status":
            self.status_text.value = payload.get("text", "")
            self.spinner.visible = True
        elif kind == "tool_start":
            label = payload.get("label", "ferramenta")
            chip = ToolChip(label, payload.get("detail", ""), self._width(0.9, 260, 410))
            self._chips.setdefault(payload.get("name", ""), []).append(chip)
            self.chat_list.controls.append(chip.container)
        elif kind == "tool_end":
            chips = self._chips.get(payload.get("name", ""), [])
            if chips:
                chips.pop().finish(bool(payload.get("ok")), payload.get("summary", ""))
            if not payload.get("ok"):
                logging.warning("Ferramenta falhou: %s — %s", payload.get("name"), payload.get("summary"))
            self.current.setdefault("display", []).append(
                {
                    "role": "tool",
                    "name": payload.get("name", ""),
                    "label": payload.get("label", "ferramenta"),
                    "ok": bool(payload.get("ok")),
                    "summary": payload.get("summary", ""),
                }
            )
            self._save_sessions()
        elif kind == "confirm":
            self._show_confirmation(payload)
        elif kind == "cancelled":
            self._cancelled()
        elif kind == "final":
            self._finish(payload.get("text", ""))
        elif kind == "error":
            self._fail(payload.get("text", "Erro desconhecido."))
        # status/tool_start/tool_end só mudam controles; sem isso o evento
        # processado nunca chegava à tela (o update agora é feito só por _pump).
        self._request_ui_update()

    def _cancelled(self) -> None:
        """Limpa o estado visual quando o usuário interrompe uma tarefa."""
        for pending in self._chips.values():
            while pending:
                pending.pop().finish(False, "cancelada")
        self._chips.clear()
        self.busy = False
        self._request_started = None
        self._cancel_event = None
        self.spinner.visible = False
        self.status_text.value = ""
        self._set_busy_ui()
        self._set_core_mode("idle")
        self._close_dialog()
        self.toast("Tarefa cancelada.")

    def _finish(self, text: str) -> None:
        self.current.setdefault("display", []).append({"role": "assistant", "text": text})
        self.chat_list.controls.append(self._assistant_row(text))
        self.busy = False
        self._request_started = None
        self.spinner.visible = False
        self.status_text.value = ""
        self._set_busy_ui()
        self._set_core_mode("responding")
        self.page.run_task(self._feed_hologram, text)
        self.page.run_task(self._respond_then_idle)
        self._touch_session()
        if self.config.speak_replies:
            # speak() faz rede (Fish Audio) e bloqueava o event loop antes do
            # page.update() da resposta, deixando a tela em "Pensando...".
            self.page.run_task(self._speak_async, text)

    async def _speak_async(self, text: str) -> None:
        try:
            await asyncio.to_thread(speak, text, self.config.voice_language, self.config)
        except Exception:
            logging.warning("Falha ao falar a resposta", exc_info=True)

    def _fail(self, text: str) -> None:
        self.chat_list.controls.append(self._error_row(text))
        self.busy = False
        self._request_started = None
        self.spinner.visible = False
        self.status_text.value = ""
        self._set_busy_ui()
        self._set_core_mode("idle")
        self._touch_session()

    # ------------------------------------------------------------------
    # Confirmação e voz
    # ------------------------------------------------------------------
    def _show_confirmation(self, payload: dict[str, Any]) -> None:
        box = payload.get("box") or {}
        detail = payload.get("detail", "")

        def resolve(answer: bool) -> None:
            box["answer"] = answer
            if box.get("event"):
                box["event"].set()
            self._close_dialog()

        dialog = ft.AlertDialog(
            modal=True,
            bgcolor=theme.SURFACE,
            title=ft.Text(payload.get("title", "Confirmar ação"), size=16, weight=ft.FontWeight.W_600, color=theme.TEXT),
            content=ft.Container(
                width=520,
                content=ft.Column(
                    [
                        ft.Text(
                            "O Jarvis precisa da sua permissão para executar esta ação.",
                            size=12,
                            color=theme.MUTED,
                        ),
                        ft.Container(
                            bgcolor=theme.INPUT_BG,
                            border_radius=10,
                            padding=ft.padding.all(12),
                            content=ft.Column(
                                [
                                    ft.Text(
                                        detail,
                                        size=11.5,
                                        color=theme.TEXT_SOFT,
                                        selectable=True,
                                        font_family="Consolas",
                                    )
                                ],
                                scroll=ft.ScrollMode.AUTO,
                                height=170,
                            ),
                        ),
                    ],
                    spacing=10,
                    tight=True,
                ),
            ),
            actions=[
                ft.TextButton("Cancelar", on_click=lambda e: resolve(False)),
                ft.FilledButton(
                    "Permitir",
                    on_click=lambda e: resolve(True),
                    style=ft.ButtonStyle(bgcolor=theme.ACCENT, color="#FFFFFF"),
                ),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        self._dialog = dialog
        try:
            self.page.open(dialog)
        except Exception:
            try:
                self.page.dialog = dialog
                dialog.open = True
                self.page.update()
            except Exception:
                pass

    def _close_dialog(self) -> None:
        if self._dialog is None:
            return
        try:
            self.page.close(self._dialog)
        except Exception:
            try:
                self._dialog.open = False
                self.page.update()
            except Exception:
                pass
        self._dialog = None

    async def _on_mic(self, e: ft.ControlEvent) -> None:
        if self.busy:
            return
        if not stt_available():
            self.toast("Voz não instalada. Rode: pip install SpeechRecognition pyaudio", True)
            return
        self.toast("Ouvindo... fale agora.")
        text = await asyncio.to_thread(listen, self.config.voice_language)
        if text:
            self.input_field.value = text
            self._send()
        else:
            self.toast("Não consegui entender o áudio.", True)


def main(page: ft.Page) -> None:
    JarvisApp(page)


def run() -> None:
    ft.app(target=main)


if __name__ == "__main__":
    run()
