"""Interface Flet do Jarvis para Android."""

from __future__ import annotations

import asyncio
import functools
import logging
import threading
import traceback
from pathlib import Path
from typing import Any

import flet as ft

from jarvis import updater
from jarvis.config import Config, PROVIDERS_BY_ID
from jarvis.core.agent import Agent
from jarvis.version import VERSION
from jarvis.core.llm import LLMError, chat, list_models, test_connection
from jarvis.ui import theme
from jarvis.core.sessions import load_sessions, new_session, save_sessions, title_from

from . import paths
from .android_bridge import (
    find_camera_package, launch_bridge, native_open_app, open_app_settings,
    read_installed_apps, scan_installed_apps, set_native_control,
    start_foreground_service, stop_foreground_service,
)
from .nucleo import create_nucleo
from .policy import known_apps
from .prompt import system_prompt
from .runtime import runtime
from .tools import MobileToolkit, register_camera_path
from .voice import synthesize, transcribe, transcription_supported

Icons = ft.Icons
Colors = ft.Colors
logger = logging.getLogger(__name__)


class _JarvisNative(ft.Control):
    """Controle invisível que expõe o MethodChannel nativo ao Flet (Android)."""

    def _get_control_name(self) -> str:
        return "JarvisNative"

# Modelos para tentar automaticamente quando o principal devolve HTTP 429.
_FALLBACK_SUGGESTIONS = (
    "nvidia/nemotron-3.5-lightning:free",
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
    "google/gemma-4-26b-a4b-it:free",
    "openai/gpt-4o-mini",
    "google/gemini-2.0-flash",
)


def _friendly_error(message: str) -> str:
    lowered = message.lower()
    if "429" in message or "rate limit" in lowered:
        return (
            "O provedor atingiu o limite de requisições (HTTP 429). "
            "Aguarde alguns segundos ou escolha outro modelo em Ajustes."
        )
    if "timeout" in lowered or "demorou demais" in lowered:
        return "O modelo demorou demais para responder. Tente novamente."
    return f"Não consegui completar: {message}"


class JarvisApp:
    def __init__(self, page: ft.Page) -> None:
        self.page = page
        self.config = Config.load()
        self.session = self._load_session()
        self.history: list[dict[str, Any]] = self.session.get("messages", [])
        # Um evento de cancelamento POR execução: cancelar e enviar logo outra mensagem não
        # "ressuscita" o agente antigo.
        self._cancel_event = threading.Event()
        self.agent = self._new_agent(self._cancel_event)
        self.recording = False
        self.busy = False
        self._update_info: updater.UpdateInfo | None = None

        paths._ensure_dirs()
        self._configure_page()
        self._build_shared_controls()
        # Mesmo renderizador do desktop, com fallback nativo se pygame faltar.
        self.nucleo = create_nucleo(page, size=150, fps=12)
        page.on_app_lifecycle_state_change = self.nucleo.on_lifecycle
        self._build_chat_view()
        self._build_files_view()
        self._build_settings_view()
        self._wire_runtime()

    def _new_agent(self, cancel_event: threading.Event) -> Agent:
        return Agent(
            self.config,
            emit=lambda kind, payload: self._emit(kind, payload, cancel_event),
            confirm=lambda title, detail: True,
            cancelled=cancel_event.is_set,
            toolkit=MobileToolkit,
            prompt_fn=system_prompt,
        )

    # ------------------------------------------------------------------
    # Configuração e controles
    # ------------------------------------------------------------------
    def _configure_page(self) -> None:
        page = self.page
        page.title = "Jarvis"
        page.theme_mode = ft.ThemeMode.DARK
        page.padding = 0
        page.spacing = 0
        page.bgcolor = theme.BG
        page.theme = ft.Theme(
            font_family="Segoe UI",
            color_scheme_seed=theme.ACCENT,
        )

    def _load_session(self) -> dict:
        sessions = load_sessions()
        return sessions[0] if sessions else new_session()

    def _save_session(self) -> None:
        try:
            self.session["messages"] = self.history
            self.session["title"] = title_from(
                next((m["content"] for m in self.history if m.get("role") == "user"), "Conversa")
            )
            sessions = load_sessions()
            sessions = [s for s in sessions if s.get("id") != self.session["id"]]
            sessions.insert(0, self.session)
            save_sessions(sessions)
        except Exception:
            logging.debug("Falha ao salvar sessão", exc_info=True)

    def _build_shared_controls(self) -> None:
        self.status = ft.Text("", size=12, color=theme.MUTED)
        self.progress = ft.ProgressRing(
            width=16, height=16, stroke_width=2, visible=False, color=theme.CYAN
        )
        # Controles de plataforma são criados SOB DEMANDA: no Android, criar
        # AudioRecorder/Geolocator/PermissionHandler na inicialização pode
        # derrubar o app e deixar a tela preta.
        self.audio: ft.Audio | None = None
        self.recorder: ft.AudioRecorder | None = None
        self.geolocator: ft.Geolocator | None = None
        self.permissions: ft.PermissionHandler | None = None
        self.picker = ft.FilePicker(on_result=self._on_pick)
        self.page.overlay.append(self.picker)
        self.native = _JarvisNative()
        self.page.overlay.append(self.native)

    def _wire_runtime(self) -> None:
        runtime.page = self.page
        runtime.audio = self.audio
        runtime.recorder = self.recorder
        runtime.geolocator = self.geolocator
        runtime.permission_handler = self.permissions
        runtime.speak_fn = self.speak
        runtime.launch_fn = self._launch
        runtime.notify_fn = self.notify
        runtime.location_fn = self._get_location
        runtime.prepare()

    def _get_location(self) -> dict | None:
        try:
            if self.geolocator is None:
                self.geolocator = ft.Geolocator()
                self._attach(self.geolocator)  # sem isso o controle não existia no cliente
                runtime.geolocator = self.geolocator
            request = getattr(self.geolocator, "request_permission", None)
            if request is not None:
                try:
                    request()
                except Exception:
                    logger.info("Permissão de localização não concedida", exc_info=True)
            position = self.geolocator.get_current_position()
            return {
                "latitude": getattr(position, "latitude", None),
                "longitude": getattr(position, "longitude", None),
                "accuracy": getattr(position, "accuracy", None),
            }
        except Exception:
            logger.warning("Falha ao obter localização", exc_info=True)
            return None

    def _launch(self, url: str) -> bool:
        try:
            # No Flet 0.28.3, page.launch_url() sem web_window_name="_blank" usa
            # LaunchMode.platformDefault e abre http(s) no navegador INTERNO do app,
            # em vez de entregar o link ao app nativo (WhatsApp, YouTube, Maps...).
            # "_blank" força LaunchMode.externalApplication no Android.
            self.page.launch_url(url, web_window_name="_blank")
            return True
        except Exception:
            logger.warning("Falha ao abrir %s", url, exc_info=True)
            return False

    def notify(self, message: str) -> None:
        # show_snack_bar() não existe no Flet 0.28. page.open() é síncrona e
        # funciona mesmo quando chamada da thread do agente.
        try:
            self.page.open(ft.SnackBar(ft.Text(message)))
        except Exception:
            logging.debug("Falha ao mostrar aviso", exc_info=True)

    # ------------------------------------------------------------------
    # Chat
    # ------------------------------------------------------------------
    def _bubble(self, text: str, user: bool = False) -> ft.Container:
        radius = ft.border_radius.only(
            top_left=16 if user else 4,
            top_right=16 if not user else 4,
            bottom_left=16,
            bottom_right=16,
        )
        return ft.Container(
            content=ft.Text(text, size=14, color=theme.TEXT, selectable=True),
            bgcolor=theme.ACCENT if user else theme.alpha(theme.SURFACE, 0.92),
            border=None if user else ft.border.all(1, theme.BORDER_SOFT),
            border_radius=radius,
            padding=ft.padding.symmetric(horizontal=13, vertical=10),
            # Sem largura fixa: a antiga (82% da tela ao criar a bolha) cortava o texto ao
            # girar o celular, abrir o teclado ou usar tela dividida.
            margin=ft.margin.only(left=44 if user else 0, right=0 if user else 44),
            shadow=ft.BoxShadow(
                blur_radius=14,
                color=theme.alpha(theme.ACCENT if user else theme.CYAN, 0.14),
            ),
        )

    def _chip(self, text: str, ok: bool = True) -> ft.Container:
        return ft.Container(
            content=ft.Text(
                text, size=11, color=theme.GREEN if ok else theme.YELLOW
            ),
            bgcolor=theme.alpha(theme.SURFACE_2, 0.85),
            border=ft.border.all(1, theme.BORDER_SOFT),
            border_radius=10,
            padding=ft.padding.symmetric(horizontal=10, vertical=5),
            margin=ft.margin.only(left=40),
        )

    def _build_chat_view(self) -> None:
        self.chat = ft.ListView(
            expand=True, spacing=8,
            padding=ft.padding.symmetric(horizontal=10, vertical=12),
            auto_scroll=True,
        )
        self.input = ft.TextField(
            hint_text="Diga: Jarvis, cria uma pasta na Downloads...",
            hint_style=ft.TextStyle(color=theme.DIM),
            expand=True,
            multiline=True,
            min_lines=1,
            max_lines=4,
            on_submit=self.send,
            color=theme.TEXT,
            filled=True,
            fill_color=theme.INPUT_BG,
            border_color=theme.BORDER,
            focused_border_color=theme.CYAN,
            border_radius=14,
            text_style=ft.TextStyle(size=14),
        )
        icon_style = ft.ButtonStyle(color=theme.CYAN)
        self.mic_button = ft.IconButton(icon=Icons.MIC, tooltip="Falar", on_click=self.toggle_recording, style=icon_style)
        self.send_button = ft.IconButton(
            icon=Icons.SEND, tooltip="Enviar", on_click=self.send,
            style=ft.ButtonStyle(color=ft.Colors.WHITE, bgcolor=theme.ACCENT),
        )
        self.stop_button = ft.IconButton(
            icon=Icons.STOP, tooltip="Cancelar", on_click=self._stop,
            style=ft.ButtonStyle(color=ft.Colors.WHITE, bgcolor=theme.RED),
            visible=False,
        )
        attach = ft.IconButton(icon=Icons.ATTACH_FILE, tooltip="Anexar arquivo", on_click=self.pick_file, style=icon_style)
        image = ft.IconButton(icon=Icons.PHOTO_LIBRARY, tooltip="Escolher foto", on_click=self.pick_image, style=icon_style)
        camera = ft.IconButton(icon=Icons.CAMERA_ALT, tooltip="Abrir câmera", on_click=self.open_camera, style=icon_style)
        clear = ft.IconButton(icon=Icons.DELETE_SWEEP, tooltip="Limpar conversa", on_click=self.clear_chat, style=icon_style)

        header = ft.Container(
            padding=ft.padding.symmetric(horizontal=14, vertical=10),
            bgcolor=theme.alpha(theme.PANEL, 0.9),
            border=ft.border.only(bottom=ft.BorderSide(1, theme.BORDER_SOFT)),
            content=ft.Row(
                [
                    ft.Row(
                        [
                            ft.Container(width=8, height=8, border_radius=4, bgcolor=theme.CYAN),
                            ft.Text("JARVIS", size=15, color=theme.TEXT, weight=ft.FontWeight.W_700),
                            ft.Text("assistente", size=10, color=theme.DIM),
                        ],
                        spacing=8,
                    ),
                    clear,
                ],
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            ),
        )

        self.chat_view = ft.Column(
            [
                header,
                ft.Container(
                    padding=ft.padding.only(top=4, bottom=2),
                    content=ft.Row([self.nucleo.root], alignment=ft.MainAxisAlignment.CENTER),
                ),
                self.chat,
                ft.Row([self.status, self.progress], alignment=ft.MainAxisAlignment.CENTER),
                ft.Container(
                    padding=ft.padding.symmetric(horizontal=10, vertical=6),
                    content=ft.Row([self.input, self.mic_button, self.send_button, self.stop_button]),
                ),
                ft.Row([attach, image, camera], alignment=ft.MainAxisAlignment.CENTER),
            ],
            expand=True,
        )

        for message in self.history[-40:]:
            role = message.get("role")
            if role == "user":
                self.chat.controls.append(self._bubble(str(message.get("content", "")), user=True))
            elif role == "assistant" and message.get("content"):
                self.chat.controls.append(self._bubble(str(message["content"])))

        if not self.config.is_ready():
            self.chat.controls.append(
                ft.Container(
                    data="setup-hint",
                    content=ft.Column(
                        [
                            ft.Text(
                                "Configure o provedor e a API key em Ajustes para começar.",
                                size=12, color=theme.YELLOW,
                            ),
                            ft.ElevatedButton(
                                "Ir para Ajustes", on_click=self._go_settings,
                                style=ft.ButtonStyle(bgcolor=theme.ACCENT, color=ft.Colors.WHITE),
                            ),
                        ],
                        spacing=6,
                    ),
                    padding=14,
                    bgcolor=theme.alpha(theme.SURFACE_2, 0.8),
                    border=ft.border.all(1, theme.BORDER),
                    border_radius=12,
                )
            )

    async def send(self, event: ft.ControlEvent | None = None) -> None:
        text = (self.input.value or "").strip()
        if not text or self.busy:
            return
        if not self.config.is_ready():
            self.status.value = "Configure um provedor e uma API key em Ajustes primeiro."
            await self._update()
            return
        self.input.value = ""
        self.busy = True
        self.send_button.visible = False
        self.stop_button.visible = True
        self.chat.controls.append(self._bubble(text, user=True))
        await self._update()
        await self._respond(text)

    def _stop(self, event: ft.ControlEvent | None = None) -> None:
        """Libera a tela quando o modelo/rede demora (antes ficava preso em 'Pensando...')."""
        if not self.busy:
            return
        self._cancel_event.set()
        self.status.value = "Parando..."
        self.stop_button.disabled = True
        self.page.run_task(self._update)

    def _fallback_model(self) -> str:
        entry = self.config.providers.get(self.config.active_provider) or {}
        fallback = (entry.get("fallback_model") or "").strip()
        current = (entry.get("model") or "").strip()
        return fallback if fallback and fallback != current else ""

    def _alternative_providers(self) -> list[dict]:
        found: list[dict] = []
        for provider_id in ("google", "groq", "openai", "deepseek", "mistral"):
            if provider_id == self.config.active_provider:
                continue
            entry = self.config.providers.get(provider_id) or {}
            if not (entry.get("api_key") or "").strip():
                continue
            provider = self.config.provider(provider_id)
            if provider.get("model") or provider.get("kind") == "opencode":
                found.append(provider)
        return found

    async def _try_fallbacks(self, text: str) -> str:
        """Tenta outro modelo e depois outros provedores antes de desistir."""
        fallback = self._fallback_model()
        if fallback:
            entry = self.config.providers.setdefault(self.config.active_provider, {})
            original = entry.get("model")
            entry["model"] = fallback
            self.status.value = "Trocando de modelo..."
            await self._update()
            try:
                answer = await asyncio.to_thread(self.agent.run, self.history, text)
                if answer:
                    self.chat.controls.append(self._chip("Usei o modelo alternativo.", ok=True))
                    return answer
            except Exception:
                logging.debug("Fallback de modelo falhou", exc_info=True)
            finally:
                if original is None:
                    entry.pop("model", None)
                else:
                    entry["model"] = original

        for provider in self._alternative_providers():
            self.status.value = "Tentando outro provedor..."
            await self._update()
            try:
                reply = await asyncio.to_thread(
                    chat, provider, [{"role": "user", "content": text}], None
                )
                if reply.text.strip():
                    self.chat.controls.append(self._chip("Usei outro provedor.", ok=True))
                    return reply.text.strip()
            except Exception:
                logging.debug("Fallback de provedor falhou", exc_info=True)
        return ""

    async def _respond(self, text: str) -> None:
        self.status.value = "Pensando..."
        self.progress.visible = True
        self.nucleo.set_state("processing")
        await self._update()
        # O agente trabalha numa CÓPIA do histórico. Se o usuário cancelar, a thread antiga
        # pode terminar depois; assim ela nunca mexe no histórico de uma conversa nova.
        working = list(self.history)
        cancel_event = threading.Event()
        self._cancel_event = cancel_event
        self.agent = self._new_agent(cancel_event)
        task = asyncio.ensure_future(asyncio.to_thread(self.agent.run, working, text))
        task.add_done_callback(lambda t: None if t.cancelled() else t.exception())
        try:
            while not task.done():
                if cancel_event.is_set():
                    self.chat.controls.append(self._chip("Cancelado.", ok=False))
                    return
                await asyncio.sleep(0.2)
            try:
                answer = task.result()
            finally:
                self.history[:] = working
            if cancel_event.is_set():
                self.chat.controls.append(self._chip("Cancelado.", ok=False))
            elif not answer:
                self.chat.controls.append(self._chip("Tarefa cancelada.", ok=False))
            else:
                self.chat.controls.append(self._bubble(answer))
                self.nucleo.set_state("responding")
                self.nucleo.feed(1.0)
                self._save_session()
                if self.config.speak_replies:
                    await asyncio.to_thread(self.speak, answer)
        except LLMError as exc:
            message = str(exc)
            if "429" in message or "rate limit" in message.lower():
                self.chat.controls.append(
                    self._chip("Limite do modelo atingido. Tentando alternativas...", ok=True)
                )
                await self._update()
                answer = await self._try_fallbacks(text)
                if answer:
                    self.chat.controls.append(self._bubble(answer))
                    self._save_session()
                    if self.config.speak_replies:
                        await asyncio.to_thread(self.speak, answer)
                else:
                    self.chat.controls.append(self._chip(_friendly_error(message), ok=False))
            else:
                self.chat.controls.append(self._chip(_friendly_error(message), ok=False))
        except Exception as exc:
            self.chat.controls.append(
                self._chip(f"Erro: {type(exc).__name__}: {exc}", ok=False)
            )
            logger.warning("Falha no agente mobile", exc_info=True)
        finally:
            self.status.value = ""
            self.progress.visible = False
            self.busy = False
            self.send_button.visible = True
            self.stop_button.visible = False
            self.stop_button.disabled = False
            self.nucleo.set_state("idle")
            await self._update()

    def _emit(self, kind: str, payload: dict[str, Any], cancel_event: threading.Event | None = None) -> None:
        """Callback do Agent (roda na thread do agente)."""
        if cancel_event is not None and cancel_event.is_set():
            return  # execução cancelada: não escreve mais nada na tela
        async def apply() -> None:
            if kind == "status":
                self.status.value = str(payload.get("text") or "")
            elif kind == "tool_end":
                label = str(payload.get("label") or payload.get("name") or "ferramenta")
                ok = bool(payload.get("ok"))
                self.chat.controls.append(self._chip(f"{'✓' if ok else '✗'} {label}", ok=ok))
                self.nucleo.feed(0.9)
            await self._update()
        try:
            self.page.run_task(apply)
        except Exception:
            logger.debug("Falha ao agendar atualização de evento", exc_info=True)

    async def _update(self) -> None:
        # No Flet 0.28 não existe mais page.update_async(): a API é unificada em page.update().
        # O código antigo lançava AttributeError, engolido pelo except, e a tela NUNCA atualizava
        # (mensagens, status, botões). Agora o erro, se houver, vai para o log.
        try:
            self.page.update()
        except Exception:
            logger.warning("Falha ao atualizar a tela", exc_info=True)

    async def _invoke(self, control: Any, method: str, *args: Any, **kwargs: Any) -> Any:
        """Chama método de controle que espera resposta, sem travar o loop da interface.

        Usa a versão *_async quando o Flet oferece; senão roda a versão síncrona em thread.
        Chamar a síncrona direto dentro de um handler async bloqueia o loop e dá timeout.
        """
        method_async = getattr(control, f"{method}_async", None)
        if method_async is not None:
            return await method_async(*args, **kwargs)
        return await asyncio.to_thread(getattr(control, method), *args, **kwargs)

    def _attach(self, control: Any) -> None:
        """Adiciona um controle invisível à página e envia ao cliente ANTES de usá-lo."""
        self.page.overlay.append(control)
        self.page.update()

    async def clear_chat(self, event: ft.ControlEvent) -> None:
        self.history.clear()
        self.chat.controls.clear()
        self._save_session()
        await self._update()

    # ------------------------------------------------------------------
    # Voz, arquivos e câmera
    # ------------------------------------------------------------------
    async def toggle_recording(self, event: ft.ControlEvent) -> None:
        if self.busy:
            return
        if not self.recording:
            if self.recorder is None:
                self.recorder = ft.AudioRecorder(on_state_changed=self._on_recorder_state)
                self._attach(self.recorder)  # precisa existir no cliente antes de gravar
                runtime.recorder = self.recorder
            target = paths.voice_dir() / f"entrada_{int(asyncio.get_running_loop().time() * 1000)}.m4a"
            try:
                allowed = await self._invoke(self.recorder, "has_permission")
                if allowed is False:
                    self.status.value = "Permita o Microfone em Ajustes > Permissões."
                    await self._update()
                    return
                started = await self._invoke(self.recorder, "start_recording", output_path=str(target))
            except Exception:
                logger.warning("Falha ao iniciar gravação", exc_info=True)
                started = False
            if started:
                self.recording = True
                self.mic_button.icon = Icons.STOP
                self.status.value = "Ouvindo... fale 'Jarvis, comando'"
                await self._update()
            else:
                self.status.value = "Microfone indisponível. Verifique a permissão."
                await self._update()
            return

        path = None
        try:
            path = await self._invoke(self.recorder, "stop_recording")
        except Exception:
            logger.warning("Falha ao parar gravação", exc_info=True)
        self.recording = False
        self.mic_button.icon = Icons.MIC
        self.status.value = "Transcrevendo..."
        await self._update()
        if path and not transcription_supported(self.config):
            self.status.value = "Transcrição de voz precisa de OpenAI ou Groq com chave configurada."
            await self._update()
            return
        if path:
            text = await asyncio.to_thread(transcribe, path, self.config)
            if text:
                from .wake import strip_wake_word
                command, called = strip_wake_word(text)
                self.input.value = command or "Oi, Jarvis!"
                self.status.value = "Jarvis chamado!" if called else "Pronto para enviar"
                await self._update()
                if called:
                    await self.send()
                return
        self.status.value = (
            "Não consegui transcrever. Configure OpenAI ou Groq para voz, ou use o teclado."
        )
        await self._update()

    async def _on_recorder_state(self, event: ft.ControlEvent) -> None:
        pass

    def speak(self, text: str) -> bool:
        path = synthesize(text, self.config)
        if path is None:
            logger.warning("Speak: synthesize retornou None (sem áudio gerado)")
            return False

        if self.audio is None:
            self.audio = ft.Audio(autoplay=False, volume=1.0)
            runtime.audio = self.audio

        # No Android, o audioplayers precisa do prefixo file:// para arquivos locais.
        src = str(path)
        if is_android() and not src.startswith(("http://", "https://", "file://")):
            src = f"file://{src}"

        async def play() -> None:
            try:
                if self.audio not in self.page.overlay:
                    self._attach(self.audio)
                self.audio.src = src
                await self._update()
                self.audio.play()
                logger.info(f"Speak: reproduzindo áudio {src}")
            except Exception:
                logger.warning("Falha ao tocar a resposta", exc_info=True)
        try:
            self.page.run_task(play)
        except Exception:
            return False
        return True

    async def pick_file(self, event: ft.ControlEvent) -> None:
        self.picker.pick_files(dialog_title="Escolher arquivo", allow_multiple=False)

    async def pick_image(self, event: ft.ControlEvent) -> None:
        self.picker.pick_files(dialog_title="Escolher foto", file_type=ft.FilePickerFileType.IMAGE)

    def _on_pick(self, event: ft.FilePickerResultEvent) -> None:
        files = event.files or []
        if files and files[0].path:
            self.input.value = (self.input.value or "") + " " + files[0].path
            self.status.value = "Arquivo anexado"

            async def update() -> None:
                await self._update()
            try:
                self.page.run_task(update)
            except Exception:
                pass
            register_camera_path(files[0].path)

    async def open_camera(self, event: ft.ControlEvent) -> None:
        camera_package = find_camera_package()
        if camera_package and launch_bridge("open", package=camera_package, page=self.page):
            self.status.value = "Abrindo a câmera..."
        else:
            self._launch("intent:#Intent;action=android.media.action.IMAGE_CAPTURE;end")
            self.status.value = "Abra a Galeria (🖼) para anexar a foto tirada."
        await self._update()

    # ------------------------------------------------------------------
    # Estilos compartilhados (mesma paleta do desktop)
    # ------------------------------------------------------------------
    @staticmethod
    def _field(label: str, value: str = "", password: bool = False, **kwargs) -> ft.TextField:
        return ft.TextField(
            label=label, value=value, password=password, expand=True,
            color=theme.TEXT, filled=True, fill_color=theme.INPUT_BG,
            border_color=theme.BORDER, focused_border_color=theme.CYAN,
            border_radius=10, label_style=ft.TextStyle(color=theme.MUTED),
            **kwargs,
        )

    @staticmethod
    def _dropdown(label: str, value=None, options=None, **kwargs) -> ft.Dropdown:
        return ft.Dropdown(
            label=label, value=value, options=options or [], expand=True,
            color=theme.TEXT, filled=True, fill_color=theme.INPUT_BG,
            border_color=theme.BORDER, focused_border_color=theme.CYAN,
            border_radius=10, label_style=ft.TextStyle(color=theme.MUTED),
            **kwargs,
        )

    @staticmethod
    def _primary(text: str, icon=None, on_click=None) -> ft.ElevatedButton:
        return ft.ElevatedButton(
            text, icon=icon, on_click=on_click,
            style=ft.ButtonStyle(bgcolor=theme.ACCENT, color=ft.Colors.WHITE),
        )

    @staticmethod
    def _secondary(text: str, icon=None, on_click=None) -> ft.TextButton:
        return ft.TextButton(
            text, icon=icon, on_click=on_click,
            style=ft.ButtonStyle(color=theme.CYAN),
        )

    @staticmethod
    def _title(text: str, emoji: str = "") -> ft.Text:
        return ft.Text(
            f"{emoji} {text}".strip(), size=18, weight=ft.FontWeight.W_700,
            color=theme.TEXT,
        )

    # ------------------------------------------------------------------
    # Arquivos
    # ------------------------------------------------------------------
    def _build_files_view(self) -> None:
        self.folder_input = self._field("Pasta", "downloads")
        self.files_result = ft.Text("", size=13, selectable=True, color=theme.TEXT_SOFT)
        self.files_view = ft.Column(
            [
                self._title("Arquivos do celular", "📁"),
                ft.Row([self.folder_input, self._primary("Listar", Icons.LIST, self.list_folder)]),
                ft.Text(
                    "Pastas: downloads, documentos, imagens, musicas, videos, app",
                    size=11, color=theme.DIM,
                ),
                ft.Container(
                    content=self.files_result, expand=True, padding=14,
                    bgcolor=theme.alpha(theme.SURFACE, 0.9),
                    border=ft.border.all(1, theme.BORDER_SOFT),
                    border_radius=12,
                ),
            ],
            expand=True,
            spacing=10,
        )

    async def list_folder(self, event: ft.ControlEvent) -> None:
        result = await asyncio.to_thread(
            __import__("jarvis_mobile.tools", fromlist=["execute"]).execute,
            "list_files", {"folder": self.folder_input.value or "downloads"},
        )
        self.files_result.value = result.content if result.ok else f"Erro: {result.summary}"
        await self._update()

    # ------------------------------------------------------------------
    # Configurações
    # ------------------------------------------------------------------
    def _allowed_apps_rows(self) -> list[ft.Control]:
        """Monta as chaves de seleção a partir do scan nativo + catálogo fixo."""
        allowed = getattr(self.config, "mobile_allowed_apps", None)
        tokens = {paths._normalize(item) for item in (allowed or []) if isinstance(item, str)}
        self.app_switches = {}

        # Apps escaneados (com rótulo e componente reais) primeiro; depois o
        # catálogo fixo que ainda não apareceu, para não duplicar.
        scanned = read_installed_apps()
        apps_map: dict[str, str] = dict(scanned)
        for package, label in known_apps():
            if package not in apps_map:
                apps_map[package] = label

        rows: list[ft.Control] = []
        for package, label in sorted(apps_map.items(), key=lambda item: item[1].lower()):
            checked = (
                allowed is None
                or paths._normalize(package) in tokens
                or paths._normalize(label) in tokens
            )
            switch = ft.Switch(
                label=f"{label} ({package})" if package in scanned else label,
                value=checked,
                active_color=theme.ACCENT, active_track_color=theme.SURFACE_2,
            )
            self.app_switches[package] = switch
            rows.append(
                ft.Row(
                    [
                        switch,
                        ft.IconButton(
                            icon=Icons.SETTINGS_OUTLINED,
                            icon_size=16,
                            tooltip=f"Permissões do Android: {label}",
                            on_click=functools.partial(self._open_app_settings, package),
                        ),
                    ],
                    spacing=0,
                )
            )
        return rows

    def _refresh_allowed_apps(self) -> None:
        """Redesenha a lista de apps sem sair da tela de Ajustes."""
        if getattr(self, "apps_list", None) is None:
            return
        self.apps_list.controls = self._allowed_apps_rows()
        self.page.run_task(self._update)

    def _build_allowed_apps(self) -> ft.ExpansionTile:
        """Seleção de quais apps instalados o assistente tem permissão para abrir."""
        self.scan_status = ft.Text("", size=11, color=theme.MUTED)
        self.apps_list = ft.Column(self._allowed_apps_rows(), spacing=2)

        return ft.ExpansionTile(
            title=ft.Text(
                "Apps que o Jarvis pode abrir", size=14,
                weight=ft.FontWeight.W_600, color=theme.CYAN,
            ),
            subtitle=ft.Text(
                "Toque em 'Scanear apps' para listar os apps instalados no celular "
                "com o caminho de abertura, marque os liberados e toque em Salvar.",
                size=11, color=theme.DIM,
            ),
            controls=[
                ft.Column(
                    [
                        ft.Row(
                            [
                                self._secondary("Todos", on_click=self._select_all_apps),
                                self._secondary("Nenhum", on_click=self._select_no_apps),
                                self._secondary("Scanear apps", Icons.SEARCH, self._scan_apps),
                            ]
                        ),
                        self.scan_status,
                        self.apps_list,
                    ],
                    spacing=4,
                )
            ],
            tile_padding=ft.padding.symmetric(horizontal=8, vertical=4),
            controls_padding=ft.padding.symmetric(horizontal=8),
        )

    async def _open_app_settings(
        self, package: str = "com.jarvis.app", event: ft.ControlEvent | None = None
    ) -> None:
        """Abre a tela de Permissões do Android para o pacote informado."""
        ok = await asyncio.to_thread(open_app_settings, package, self.page)
        self.scan_status.value = (
            "Abrindo Permissões no Android..."
            if ok else "A ponte nativa só funciona no APK do Android."
        )
        await self._update()

    async def _scan_apps(self, event: ft.ControlEvent | None = None) -> None:
        """Escaneia os apps instalados pelo canal nativo e atualiza a lista na hora."""
        self.scan_status.value = "Escaneando apps instalados..."
        await self._update()
        try:
            apps = await asyncio.to_thread(scan_installed_apps, self.page)
            found = read_installed_apps() or {item["package"]: item["label"] for item in (apps or [])}
            if apps or found:
                self._refresh_allowed_apps()
                self.scan_status.value = (
                    f"{len(found)} app(s) encontrado(s) no celular. "
                    "Marque os que o Jarvis pode abrir e toque em Salvar."
                )
            else:
                self.scan_status.value = (
                    "Não foi possível escanear. Use o APK do Android e verifique "
                    "a conexão com a ponte nativa."
                )
        except Exception as exc:
            logger.warning("Falha ao escanear apps", exc_info=True)
            self.scan_status.value = f"Falha ao escanear: {exc}"
        await self._update()

    def _select_all_apps(self, event: ft.ControlEvent | None = None) -> None:
        for switch in self.app_switches.values():
            switch.value = True
        self.page.run_task(self._update)

    def _select_no_apps(self, event: ft.ControlEvent | None = None) -> None:
        for switch in self.app_switches.values():
            switch.value = False
        self.page.run_task(self._update)

    def _build_settings_view(self) -> None:
        provider = PROVIDERS_BY_ID.get(self.config.active_provider, {})
        entry = self.config.providers.get(self.config.active_provider, {})
        self.provider_dropdown = self._dropdown(
            "Provedor", self.config.active_provider,
            [ft.dropdown.Option(key, text=item["name"]) for key, item in PROVIDERS_BY_ID.items()],
            on_change=self._on_provider_change,
        )
        model_defaults = provider.get("models") or []
        current_model = entry.get("model") or (model_defaults[0] if model_defaults else "")
        model_options = [
            ft.dropdown.Option(name) for name in dict.fromkeys([current_model, *model_defaults]) if name
        ]
        self.model_dropdown = self._dropdown("Modelo", current_model or None, model_options)
        fallback_names = list(
            dict.fromkeys(
                [
                    *(model_defaults or []),
                    *(_FALLBACK_SUGGESTIONS if self.config.active_provider == "openrouter" else []),
                ]
            )
        )
        self.fallback_dropdown = self._dropdown(
            "Modelo alternativo (se der HTTP 429)",
            entry.get("fallback_model") or None,
            [ft.dropdown.Option(name) for name in fallback_names],
        )
        self.fetch_models_btn = self._secondary(
            "Buscar modelos", Icons.REFRESH, self.fetch_models
        )
        self.models_status = ft.Text("", size=11, color=theme.MUTED)
        self.key_input = self._field("API key", entry.get("api_key", ""), password=True)
        self.fish_input = self._field(
            "Fish Audio API key (voz)", self.config.fish_audio_api_key or "", password=True
        )
        self.speak_switch = ft.Switch(
            label="Falar respostas", value=bool(self.config.speak_replies),
            active_color=theme.ACCENT, active_track_color=theme.SURFACE_2,
        )
        self.foreground_switch = ft.Switch(
            label="Manter Jarvis em segundo plano",
            value=bool(getattr(self.config, "mobile_foreground_service", True)),
            active_color=theme.ACCENT, active_track_color=theme.SURFACE_2,
        )
        self.update_repo_field = self._field(
            "Repositório GitHub", self.config.github_repo or "nathanramos650/Mark1"
        )
        self.update_token_field = self._field(
            "Token GitHub (repo privado)", self.config.github_token or "", password=True
        )
        self.update_switch = ft.Switch(
            label="Atualizações ativadas", value=bool(self.config.update_enabled),
            active_color=theme.ACCENT, active_track_color=theme.SURFACE_2,
        )
        self.update_start_switch = ft.Switch(
            label="Verificar ao abrir", value=bool(self.config.update_check_on_start),
            active_color=theme.ACCENT, active_track_color=theme.SURFACE_2,
        )
        self.update_status = ft.Text("", size=12, color=theme.MUTED)
        self.settings_status = ft.Text("", size=12, color=theme.CYAN)
        divider = ft.Divider(height=1, color=theme.BORDER_SOFT)

        self.settings_view = ft.Column(
            [
                self._title("Configurações", "⚙️"),
                ft.Text(f"Versão instalada: {VERSION}", size=12, color=theme.MUTED),
                self.provider_dropdown,
                ft.Row([self.model_dropdown, self.fetch_models_btn]),
                self.models_status,
                self.key_input,
                self.fish_input,
                self.speak_switch,
                self.foreground_switch,
                divider,
                ft.Text("Atualizações via GitHub", size=14, weight=ft.FontWeight.W_600, color=theme.CYAN),
                self.update_repo_field,
                self.update_token_field,
                self.update_switch,
                self.update_start_switch,
                ft.Row([
                    self._primary("Verificar atualização", Icons.UPDATE, self.check_update),
                    self._primary("Baixar APK", Icons.DOWNLOAD, self.install_update),
                ]),
                self.update_status,
                divider,
                self._build_allowed_apps(),
                divider,
                ft.Row([
                    self._primary("Salvar", Icons.SAVE, self.save_settings),
                    self._secondary("Testar conexão", Icons.WIFI, self.test_connection),
                ]),
                ft.Row([
                    self._secondary("Pedir permissões", Icons.SECURITY, self.ask_permissions),
                    self._secondary(
                        "Permissões no Android", Icons.SETTINGS,
                        functools.partial(self._open_app_settings, "com.jarvis.app"),
                    ),
                ]),
                ft.Row([
                    self._secondary("Testar voz", Icons.VOLUME_UP, self.test_voice),
                ]),
                self.settings_status,
                ft.Text(
                    "Dica: permita Microfone, Localização, Notificações e Fotos; "
                    "para lembretes em segundo plano, desative a otimização de bateria do Jarvis.",
                    size=12, color=theme.DIM,
                ),
            ],
            expand=True,
            spacing=10,
            scroll=ft.ScrollMode.AUTO,
        )

    async def _on_provider_change(self, event: ft.ControlEvent) -> None:
        provider_id = self.provider_dropdown.value or "openai"
        entry = self.config.providers.get(provider_id, {})
        model_defaults = PROVIDERS_BY_ID.get(provider_id, {}).get("models") or []
        current = entry.get("model") or (model_defaults[0] if model_defaults else "")
        self.model_dropdown.options = [
            ft.dropdown.Option(name) for name in dict.fromkeys([current, *model_defaults]) if name
        ]
        self.model_dropdown.value = current or None
        fallback_names = list(
            dict.fromkeys(
                [
                    *model_defaults,
                    *(_FALLBACK_SUGGESTIONS if provider_id == "openrouter" else []),
                ]
            )
        )
        self.fallback_dropdown.options = [ft.dropdown.Option(name) for name in fallback_names]
        self.fallback_dropdown.value = entry.get("fallback_model") or None
        self.key_input.value = entry.get("api_key", "")
        self.models_status.value = "Toque em 'Buscar modelos' para ver a lista do provedor."
        await self._update()

    def _collect_provider(self) -> dict:
        provider_id = self.provider_dropdown.value or "openai"
        provider = self.config.provider(provider_id)
        provider["api_key"] = (self.key_input.value or "").strip()
        provider["model"] = (self.model_dropdown.value or "").strip()
        return provider

    async def fetch_models(self, event: ft.ControlEvent | None = None) -> None:
        await self.save_settings(None)
        self.fetch_models_btn.disabled = True
        self.models_status.value = "Buscando modelos..."
        await self._update()
        provider_id = self.provider_dropdown.value or "openai"
        try:
            models = await asyncio.to_thread(list_models, self._collect_provider())
        except Exception as exc:
            fallbacks = PROVIDERS_BY_ID.get(provider_id, {}).get("models") or []
            if fallbacks:
                self.model_dropdown.options = [ft.dropdown.Option(name) for name in fallbacks]
                if not self.model_dropdown.value:
                    self.model_dropdown.value = fallbacks[0]
            self.models_status.value = f"Falha ao buscar: {exc}. Usando modelos padrão."
        else:
            current = (self.model_dropdown.value or "").strip()
            options: list[ft.dropdown.Option] = []
            if current and current not in models:
                options.append(ft.dropdown.Option(current, text=f"{current} (atual)"))
            options.extend(ft.dropdown.Option(name) for name in models)
            self.model_dropdown.options = options
            if current and current in models:
                self.model_dropdown.value = current
            elif models:
                self.model_dropdown.value = models[0]
            self.models_status.value = f"{len(models)} modelo(s) disponível(is)."
        finally:
            self.fetch_models_btn.disabled = False
            await self._update()

    async def save_settings(self, event: ft.ControlEvent) -> None:
        provider_id = self.provider_dropdown.value or "openai"
        self.config.active_provider = provider_id
        entry = self.config.providers.setdefault(provider_id, {})
        entry["model"] = self.model_dropdown.value or PROVIDERS_BY_ID.get(provider_id, {}).get("models", [""])[0]
        entry["fallback_model"] = self.fallback_dropdown.value or ""
        entry["api_key"] = self.key_input.value or ""
        self.config.fish_audio_api_key = self.fish_input.value or ""
        self.config.speak_replies = bool(self.speak_switch.value)
        foreground_enabled = bool(self.foreground_switch.value)
        foreground_changed = (
            getattr(self.config, "mobile_foreground_service", True) != foreground_enabled
        )
        self.config.mobile_foreground_service = foreground_enabled
        self.config.github_repo = (self.update_repo_field.value or "").strip() or "nathanramos650/Mark1"
        self.config.github_token = (self.update_token_field.value or "").strip()
        self.config.update_enabled = bool(self.update_switch.value)
        self.config.update_check_on_start = bool(self.update_start_switch.value)
        self.config.mobile_allowed_apps = [
            package for package, switch in self.app_switches.items() if switch.value
        ]
        try:
            self.config.save()
            if foreground_changed:
                if foreground_enabled:
                    start_foreground_service(page=self.page)
                else:
                    stop_foreground_service(page=self.page)
            self.settings_status.value = (
                "Configurações salvas. "
                f"({len(self.config.mobile_allowed_apps)} app(s) permitido(s).)"
            )
            # Remove o aviso de configuração assim que o app fica pronto.
            for control in list(self.chat.controls):
                if getattr(control, "data", None) == "setup-hint":
                    self.chat.controls.remove(control)
        except Exception as exc:
            self.settings_status.value = f"Falha ao salvar: {exc}"
        await self._update()

    async def test_connection(self, event: ft.ControlEvent | None = None) -> None:
        await self.save_settings(None)
        self.settings_status.value = "Testando o modelo..."
        await self._update()
        try:
            result = await asyncio.to_thread(test_connection, self.config.active())
            self.settings_status.value = result
        except LLMError as exc:
            self.settings_status.value = str(exc)
        except Exception as exc:
            self.settings_status.value = f"Falha: {type(exc).__name__}: {exc}"
        await self._update()

    async def ask_permissions(self, event: ft.ControlEvent) -> None:
        try:
            if self.permissions is None:
                self.permissions = ft.PermissionHandler()
                self._attach(self.permissions)
            for name in (
                "MICROPHONE", "LOCATION", "PHOTOS", "NOTIFICATION",
                "IGNORE_BATTERY_OPTIMIZATIONS",
            ):
                permission = getattr(ft.PermissionType, name, None)
                if permission is None:
                    continue
                try:
                    await self._invoke(self.permissions, "request_permission", permission)
                except Exception:
                    logger.info("Permissão %s indisponível neste Android", name, exc_info=True)
            self.settings_status.value = "Permissões solicitadas."
        except Exception:
            logger.warning("Falha ao pedir permissões", exc_info=True)
            self.settings_status.value = "Abra Permissões no Android se precisar."
        await self._update()

    async def test_voice(self, event: ft.ControlEvent) -> None:
        ok = await asyncio.to_thread(self.speak, "Oi, eu sou o Jarvis. Tudo pronto!")
        self.settings_status.value = "Voz iniciada." if ok else "Configure a chave do Fish Audio ou verifique a internet."
        await self._update()

    # ------------------------------------------------------------------
    # Montagem final
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # Atualizações via GitHub
    # ------------------------------------------------------------------
    async def check_update(self, event: ft.ControlEvent | None = None) -> None:
        await self.save_settings(None)
        self.update_status.value = "Consultando o GitHub..."
        await self._update()
        try:
            info = await asyncio.to_thread(
                updater.check, self.config.github_repo, self.config.github_token
            )
            self._update_info = info
            if updater.is_newer(info.version, VERSION):
                self.update_status.value = f"Versão {info.version} disponível (instalada: {VERSION})."
                await self._show_update_dialog(info)
            else:
                self.update_status.value = f"Você já está na versão mais recente ({VERSION})."
        except updater.UpdateError as exc:
            self.update_status.value = str(exc)
        except Exception as exc:
            self.update_status.value = f"Falha ao verificar: {type(exc).__name__}"
        await self._update()

    async def _show_update_dialog(self, info: updater.UpdateInfo) -> None:
        notes = (info.notes or "Nova versão disponível.")[:600]

        def close(event: ft.ControlEvent) -> None:
            closer = getattr(self.page, "close", None)
            if callable(closer):
                closer(dialog)
            else:
                dialog.open = False
                self.page.run_task(self._update)

        def open_page(event: ft.ControlEvent) -> None:
            self._launch(info.page_url)

        dialog = ft.AlertDialog(
            modal=True,
            bgcolor=theme.SURFACE,
            title=ft.Text(f"Jarvis {info.version}", color=theme.CYAN, weight=ft.FontWeight.W_700),
            content=ft.Text(notes, selectable=True, color=theme.TEXT_SOFT),
            actions=[
                self._secondary("Abrir no GitHub", Icons.OPEN_IN_NEW, open_page),
                self._secondary("Fechar", Icons.CLOSE, close),
            ],
        )
        opener = getattr(self.page, "open", None)
        if callable(opener):
            opener(dialog)  # API atual do Flet 0.28
        else:
            self.page.dialog = dialog
            dialog.open = True
            await self._update()

    async def install_update(self, event: ft.ControlEvent | None = None) -> None:
        info = self._update_info
        if info is None:
            await self.check_update()
            info = self._update_info
        if info is None or not updater.is_newer(info.version, VERSION):
            return
        self.update_status.value = "Baixando o APK..."
        await self._update()
        try:
            # O instalador do Android não consegue abrir um arquivo da pasta PRIVADA do app (e
            # file:// é bloqueado). Salva em Download para o usuário tocar nele no app Arquivos.
            target = self._apk_destination()
            await asyncio.to_thread(
                updater.download, info, "JarvisMobile.apk", self.config.github_token, target
            )
            where = "Download" if target.parent.name == "Download" else str(target.parent)
            self.update_status.value = (
                f"APK baixado em {where}. Abra o app Arquivos, toque em JarvisMobile.apk "
                "e confirme a instalação (se pedir, permita instalar apps desta fonte)."
            )
        except Exception as exc:
            logger.warning("Falha ao baixar APK", exc_info=True)
            self.update_status.value = f"Não consegui baixar: {type(exc).__name__}: {exc}"
        await self._update()

    @staticmethod
    def _apk_destination() -> Path:
        shared = paths.external_root() / "Download"
        try:
            shared.mkdir(parents=True, exist_ok=True)
            probe = shared / ".jarvis_write_test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            return shared / "JarvisMobile.apk"
        except OSError:
            return paths.private_root() / "updates" / "JarvisMobile.apk"

    async def _check_updates_startup(self) -> None:
        config = self.config
        if not config.update_enabled or not config.update_check_on_start:
            return
        await self.check_update()

    def _show_view(self, key: str, index: int | None = None) -> None:
        self.content.content = self._views[key]
        if index is not None and getattr(self, "nav", None) is not None:
            self.nav.selected_index = index
        self.page.run_task(self._update)

    async def _go_settings(self, event: ft.ControlEvent | None = None) -> None:
        self._show_view("settings", 2)

    def build(self) -> None:
        self._views = {
            "chat": self.chat_view,
            "files": self.files_view,
            "settings": self.settings_view,
        }
        self.content = ft.Container(content=self.chat_view, expand=True)

        def navigate(event: ft.ControlEvent) -> None:
            index = event.control.selected_index
            self._show_view(["chat", "files", "settings"][index], index)

        self.nav = ft.NavigationBar(
            destinations=[
                ft.NavigationBarDestination(icon=Icons.CHAT, label="Chat"),
                ft.NavigationBarDestination(icon=Icons.FOLDER, label="Arquivos"),
                ft.NavigationBarDestination(icon=Icons.SETTINGS, label="Ajustes"),
            ],
            on_change=navigate,
            selected_index=0,
            bgcolor=theme.SIDEBAR,
            indicator_color=theme.alpha(theme.CYAN, 0.14),
        )
        # SafeArea: no Android 15 o app é desenhado por baixo da barra de status/gestos;
        # sem isso o título e a barra de navegação ficavam cobertos pelo sistema.
        self.page.add(
            ft.SafeArea(
                ft.Container(
                    content=ft.Column([self.content, self.nav], expand=True),
                    bgcolor=theme.BG,
                    expand=True,
                ),
                expand=True,
            )
        )
        # Agora o controle nativo tem id atribuído: registra a ponte síncrona.
        set_native_control(self.native)
        self.nucleo.start()
        self.page.run_task(self._check_updates_startup)
        # Mantém o Jarvis vivo em segundo plano quando o usuário abre outro app
        # ou bloqueia o celular (serviço em primeiro plano com notificação).
        if getattr(self.config, "mobile_foreground_service", True):
            start_foreground_service(page=self.page)


def main(page: ft.Page) -> None:
    try:
        JarvisApp(page).build()
    except Exception:
        details = traceback.format_exc()
        try:
            paths.data_dir().mkdir(parents=True, exist_ok=True)
            (paths.data_dir() / "erro_inicializacao.txt").write_text(details, encoding="utf-8")
        except Exception:
            pass
        page.add(
            ft.Text("Não foi possível iniciar o Jarvis", size=18, color=theme.RED),
            ft.Text(details[-1400:], size=11, selectable=True, color=theme.TEXT_SOFT),
        )


if __name__ == "__main__":
    ft.app(target=main)
