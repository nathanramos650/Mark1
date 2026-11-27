"""Interface Flet do Jarvis para Android."""

from __future__ import annotations

import asyncio
import logging
import traceback
from pathlib import Path
from typing import Any

import flet as ft

from jarvis import updater
from jarvis.config import Config, PROVIDERS_BY_ID
from jarvis.core.agent import Agent
from jarvis.version import VERSION
from jarvis.core.llm import LLMError
from jarvis.core.sessions import load_sessions, new_session, save_sessions, title_from

from . import paths
from .prompt import system_prompt
from .runtime import runtime
from .tools import MobileToolkit, register_camera_path
from .voice import synthesize, transcribe

Icons = ft.Icons
Colors = ft.Colors


class JarvisApp:
    def __init__(self, page: ft.Page) -> None:
        self.page = page
        self.config = Config.load()
        self.session = self._load_session()
        self.history: list[dict[str, Any]] = self.session.get("messages", [])
        self.agent = Agent(
            self.config,
            emit=self._emit,
            confirm=lambda title, detail: True,
            toolkit=MobileToolkit,
            prompt_fn=system_prompt,
        )
        self.recording = False
        self.busy = False
        self._update_info: updater.UpdateInfo | None = None

        paths._ensure_dirs()
        self._configure_page()
        self._build_shared_controls()
        self._build_chat_view()
        self._build_files_view()
        self._build_settings_view()
        self._wire_runtime()

    # ------------------------------------------------------------------
    # Configuração e controles
    # ------------------------------------------------------------------
    def _configure_page(self) -> None:
        page = self.page
        page.title = "Jarvis"
        page.theme_mode = ft.ThemeMode.DARK
        page.padding = 0
        page.spacing = 0
        page.bgcolor = "#0B1020"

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
        self.status = ft.Text("", size=12, color=Colors.GREY_400)
        self.progress = ft.ProgressRing(width=16, height=16, stroke_width=2, visible=False)
        # Controles de plataforma são criados SOB DEMANDA: no Android, criar
        # AudioRecorder/Geolocator/PermissionHandler na inicialização pode
        # derrubar o app e deixar a tela preta.
        self.audio: ft.Audio | None = None
        self.recorder: ft.AudioRecorder | None = None
        self.geolocator: ft.Geolocator | None = None
        self.permissions: ft.PermissionHandler | None = None
        self.picker = ft.FilePicker(on_result=self._on_pick)
        self.page.overlay.append(self.picker)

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
                self.page.overlay.append(self.geolocator)
            position = self.geolocator.get_current_position()
            return {
                "latitude": getattr(position, "latitude", None),
                "longitude": getattr(position, "longitude", None),
                "accuracy": getattr(position, "accuracy", None),
            }
        except Exception:
            return None

    def _launch(self, url: str) -> bool:
        try:
            self.page.launch_url(url)
            return True
        except Exception:
            return False

    def notify(self, message: str) -> None:
        async def show() -> None:
            self.page.show_snack_bar(ft.SnackBar(ft.Text(message)))
        try:
            self.page.run_task(show)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Chat
    # ------------------------------------------------------------------
    def _bubble(self, text: str, user: bool = False) -> ft.Container:
        color = "#1E3A5F" if user else "#16233A"
        return ft.Container(
            content=ft.Text(text, size=14, color=Colors.WHITE, selectable=True),
            bgcolor=color,
            border_radius=ft.border_radius.all(14),
            padding=12,
            margin=ft.margin.only(left=40 if user else 0, right=0 if user else 40),
            width=self.page.width * 0.82 if self.page.width else 320,
        )

    def _chip(self, text: str, ok: bool = True) -> ft.Container:
        return ft.Container(
            content=ft.Text(text, size=11, color=Colors.GREEN_200 if ok else Colors.ORANGE_200),
            bgcolor="#14243B",
            border_radius=ft.border_radius.all(10),
            padding=ft.padding.symmetric(horizontal=10, vertical=5),
            margin=ft.margin.only(left=40),
        )

    def _build_chat_view(self) -> None:
        self.chat = ft.ListView(expand=True, spacing=8, padding=12, auto_scroll=True)
        self.input = ft.TextField(
            hint_text="Diga: Jarvis, cria uma pasta na Downloads...",
            expand=True,
            multiline=True,
            min_lines=1,
            max_lines=4,
            on_submit=self.send,
            text_style=ft.TextStyle(size=14),
        )
        self.mic_button = ft.IconButton(icon=Icons.MIC, tooltip="Falar", on_click=self.toggle_recording)
        self.send_button = ft.IconButton(icon=Icons.SEND, tooltip="Enviar", on_click=self.send)
        attach = ft.IconButton(icon=Icons.ATTACH_FILE, tooltip="Anexar arquivo", on_click=self.pick_file)
        image = ft.IconButton(icon=Icons.PHOTO_LIBRARY, tooltip="Escolher foto", on_click=self.pick_image)
        camera = ft.IconButton(icon=Icons.CAMERA_ALT, tooltip="Abrir câmera", on_click=self.open_camera)
        clear = ft.IconButton(icon=Icons.DELETE_SWEEP, tooltip="Limpar conversa", on_click=self.clear_chat)

        self.chat_view = ft.Column(
            [
                ft.Row([ft.Text("🤖 Jarvis", size=18, weight=ft.FontWeight.BOLD), clear], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                self.chat,
                ft.Row([self.status, self.progress], alignment=ft.MainAxisAlignment.CENTER),
                ft.Row([self.input, self.mic_button, self.send_button]),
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

    async def send(self, event: ft.ControlEvent | None = None) -> None:
        text = (self.input.value or "").strip()
        if not text or self.busy:
            return
        self.input.value = ""
        self.busy = True
        self.send_button.disabled = True
        self.chat.controls.append(self._bubble(text, user=True))
        await self._update()
        await self._respond(text)

    async def _respond(self, text: str) -> None:
        self.status.value = "Pensando..."
        self.progress.visible = True
        await self._update()
        try:
            answer = await asyncio.to_thread(self.agent.run, self.history, text)
            if answer:
                self.chat.controls.append(self._bubble(answer))
            self._save_session()
            if answer and self.config.speak_replies:
                await asyncio.to_thread(self.speak, answer)
        except LLMError as exc:
            self.chat.controls.append(self._chip(f"Não consegui completar: {exc}", ok=False))
        except Exception as exc:
            self.chat.controls.append(self._chip(f"Não consegui completar: {type(exc).__name__}", ok=False))
            logging.warning("Falha no agente mobile", exc_info=True)
        finally:
            self.status.value = ""
            self.progress.visible = False
            self.busy = False
            self.send_button.disabled = False
            await self._update()

    def _emit(self, kind: str, payload: dict[str, Any]) -> None:
        """Callback do Agent (roda na thread do agente)."""
        async def apply() -> None:
            if kind == "status":
                self.status.value = str(payload.get("text") or "")
            elif kind == "tool_end":
                label = str(payload.get("label") or payload.get("name") or "ferramenta")
                ok = bool(payload.get("ok"))
                self.chat.controls.append(self._chip(f"{'✓' if ok else '✗'} {label}", ok=ok))
            await self._update()
        try:
            self.page.run_task(apply)
        except Exception:
            pass

    async def _update(self) -> None:
        try:
            await self.page.update_async()
        except Exception:
            pass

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
                self.page.overlay.append(self.recorder)
                runtime.recorder = self.recorder
            target = paths.voice_dir() / f"entrada_{int(asyncio.get_event_loop().time() * 1000)}.m4a"
            try:
                started = self.recorder.start_recording(output_path=str(target))
            except Exception:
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
            path = self.recorder.stop_recording()
        except Exception:
            pass
        self.recording = False
        self.mic_button.icon = Icons.MIC
        self.status.value = "Transcrevendo..."
        await self._update()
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
        self.status.value = "Não entendi o áudio. Tente digitar."
        await self._update()

    async def _on_recorder_state(self, event: ft.ControlEvent) -> None:
        pass

    def speak(self, text: str) -> bool:
        path = synthesize(text, self.config)
        if path is None:
            return False

        if self.audio is None:
            self.audio = ft.Audio(autoplay=False, volume=1.0)
            self.page.overlay.append(self.audio)
            runtime.audio = self.audio

        async def play() -> None:
            self.audio.src = str(path)
            await self._update()
            self.audio.play()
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
        self._launch("intent:#Intent;action=android.media.action.IMAGE_CAPTURE;end")
        self.status.value = "Abra a Galeria (🖼) para anexar a foto tirada."
        await self._update()

    # ------------------------------------------------------------------
    # Arquivos
    # ------------------------------------------------------------------
    def _build_files_view(self) -> None:
        self.folder_input = ft.TextField(label="Pasta", value="downloads", expand=True)
        self.files_result = ft.Text("", size=13, selectable=True)
        self.files_view = ft.Column(
            [
                ft.Text("📁 Arquivos do celular", size=18, weight=ft.FontWeight.BOLD),
                ft.Row([self.folder_input, ft.ElevatedButton("Listar", on_click=self.list_folder)]),
                ft.Text("Pastas: downloads, documentos, imagens, musicas, videos, app", size=11, color=Colors.GREY_400),
                ft.Container(content=self.files_result, expand=True, padding=10),
            ],
            expand=True,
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
    def _build_settings_view(self) -> None:
        provider = PROVIDERS_BY_ID.get(self.config.active_provider, {})
        entry = self.config.providers.get(self.config.active_provider, {})
        self.provider_dropdown = ft.Dropdown(
            label="Provedor",
            value=self.config.active_provider,
            options=[ft.dropdown.Option(key, text=item["name"]) for key, item in PROVIDERS_BY_ID.items()],
            on_change=self._on_provider_change,
            expand=True,
        )
        self.model_input = ft.TextField(label="Modelo", value=entry.get("model", ""), expand=True)
        self.key_input = ft.TextField(label="API key", value=entry.get("api_key", ""), password=True, expand=True)
        self.fish_input = ft.TextField(label="Fish Audio API key (voz)", value=self.config.fish_audio_api_key or "", password=True, expand=True)
        self.speak_switch = ft.Switch(label="Falar respostas", value=bool(self.config.speak_replies))
        self.update_repo_field = ft.TextField(
            label="Repositório GitHub", value=self.config.github_repo or "nathanramos650/Mark1", expand=True
        )
        self.update_token_field = ft.TextField(
            label="Token GitHub (repo privado)",
            value=self.config.github_token or "",
            password=True,
            expand=True,
        )
        self.update_switch = ft.Switch(label="Atualizações ativadas", value=bool(self.config.update_enabled))
        self.update_start_switch = ft.Switch(
            label="Verificar ao abrir", value=bool(self.config.update_check_on_start)
        )
        self.update_status = ft.Text("", size=12, color=Colors.GREY_400)
        self.settings_status = ft.Text("")

        self.settings_view = ft.Column(
            [
                ft.Text("⚙️ Configurações", size=18, weight=ft.FontWeight.BOLD),
                self.provider_dropdown,
                self.model_input,
                self.key_input,
                self.fish_input,
                self.speak_switch,
                ft.Divider(),
                ft.Text("Atualizações via GitHub", size=14, weight=ft.FontWeight.BOLD),
                self.update_repo_field,
                self.update_token_field,
                self.update_switch,
                self.update_start_switch,
                ft.Row([
                    ft.ElevatedButton("Verificar atualização", icon=Icons.UPDATE, on_click=self.check_update),
                    ft.ElevatedButton("Baixar APK", icon=Icons.DOWNLOAD, on_click=self.install_update),
                ]),
                self.update_status,
                ft.Divider(),
                ft.Row([
                    ft.ElevatedButton("Salvar", icon=Icons.SAVE, on_click=self.save_settings),
                    ft.TextButton("Permissões", icon=Icons.SECURITY, on_click=self.ask_permissions),
                    ft.TextButton("Testar voz", icon=Icons.VOLUME_UP, on_click=self.test_voice),
                ]),
                self.settings_status,
                ft.Text(
                    "Dica: no Android, permita Microfone, Localização e Fotos quando o sistema pedir.",
                    size=12, color=Colors.GREY_400,
                ),
            ],
            expand=True,
            scroll=ft.ScrollMode.AUTO,
        )

    async def _on_provider_change(self, event: ft.ControlEvent) -> None:
        entry = self.config.providers.get(self.provider_dropdown.value or "", {})
        self.model_input.value = entry.get("model", "")
        self.key_input.value = entry.get("api_key", "")
        await self._update()

    async def save_settings(self, event: ft.ControlEvent) -> None:
        provider_id = self.provider_dropdown.value or "openai"
        self.config.active_provider = provider_id
        entry = self.config.providers.setdefault(provider_id, {})
        entry["model"] = self.model_input.value or PROVIDERS_BY_ID.get(provider_id, {}).get("models", [""])[0]
        entry["api_key"] = self.key_input.value or ""
        self.config.fish_audio_api_key = self.fish_input.value or ""
        self.config.speak_replies = bool(self.speak_switch.value)
        self.config.github_repo = (self.update_repo_field.value or "").strip() or "nathanramos650/Mark1"
        self.config.github_token = (self.update_token_field.value or "").strip()
        self.config.update_enabled = bool(self.update_switch.value)
        self.config.update_check_on_start = bool(self.update_start_switch.value)
        try:
            self.config.save()
            self.settings_status.value = "Configurações salvas."
        except Exception as exc:
            self.settings_status.value = f"Falha ao salvar: {exc}"
        await self._update()

    async def ask_permissions(self, event: ft.ControlEvent) -> None:
        try:
            if self.permissions is None:
                self.permissions = ft.PermissionHandler()
                self.page.overlay.append(self.permissions)
            for permission in (
                getattr(ft.PermissionType, "MICROPHONE", None),
                getattr(ft.PermissionType, "LOCATION", None),
                getattr(ft.PermissionType, "PHOTOS", None),
            ):
                if permission is not None:
                    self.permissions.request_permission(permission)
            self.settings_status.value = "Permissões solicitadas."
        except Exception:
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
            dialog.open = False
            self.page.run_task(self._update)

        def open_page(event: ft.ControlEvent) -> None:
            self._launch(info.page_url)

        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text(f"Jarvis {info.version}"),
            content=ft.Text(notes, selectable=True),
            actions=[
                ft.TextButton("Abrir no GitHub", on_click=open_page),
                ft.TextButton("Fechar", on_click=close),
            ],
        )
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
            target = paths.private_root() / "updates" / "JarvisMobile.apk"
            await asyncio.to_thread(
                updater.download, info, "JarvisMobile.apk", self.config.github_token, target
            )
            self.update_status.value = "APK baixado. Confirme a instalação no celular."
            self._launch(target.as_uri())
        except Exception as exc:
            self.update_status.value = f"Não consegui baixar: {type(exc).__name__}: {exc}"
        await self._update()

    async def _check_updates_startup(self) -> None:
        config = self.config
        if not config.update_enabled or not config.update_check_on_start or not config.github_token:
            return
        await self.check_update()

    def build(self) -> None:
        views = {"chat": self.chat_view, "files": self.files_view, "settings": self.settings_view}
        self.content = ft.Container(content=self.chat_view, expand=True)

        def navigate(event: ft.ControlEvent) -> None:
            key = ["chat", "files", "settings"][event.control.selected_index]
            self.content.content = views[key]
            self.page.run_task(self._update)

        self.nav = ft.NavigationBar(
            destinations=[
                ft.NavigationBarDestination(icon=Icons.CHAT, label="Chat"),
                ft.NavigationBarDestination(icon=Icons.FOLDER, label="Arquivos"),
                ft.NavigationBarDestination(icon=Icons.SETTINGS, label="Ajustes"),
            ],
            on_change=navigate,
        )
        self.page.add(
            ft.Column([self.content, self.nav], expand=True)
        )
        self.page.run_task(self._check_updates_startup)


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
            ft.Text("Não foi possível iniciar o Jarvis", size=18, color=Colors.RED),
            ft.Text(details[-1400:], size=11, selectable=True),
        )


if __name__ == "__main__":
    ft.app(target=main)
