"""Tela de configurações: provedores, API keys, modelo e preferências."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from typing import Callable

import flet as ft

from .. import updater
from ..config import PROVIDERS, PROVIDERS_BY_ID, Config, app_data_dir
from ..core.llm import list_models, test_connection
from ..version import VERSION
from ..voice import stt_available, tts_available, voice_ready
from . import theme
from .style import card, dropdown, field, section_title

Toast = Callable[[str, bool], None]


class SettingsView:
    def __init__(
        self,
        page: ft.Page,
        config: Config,
        toast: Toast,
        on_saved: Callable[[], None],
        on_close: Callable[[], None],
        on_preferences_saved: Callable[[], None] | None = None,
    ):
        self.page = page
        self.config = config
        self.toast = toast
        self.on_saved = on_saved
        self.on_close = on_close
        self.on_preferences_saved = on_preferences_saved
        self.provider_id = config.active_provider
        self._build()
        if self.provider_id == "openrouter":
            # Carrega a lista real de modelos da OpenRouter em segundo plano.
            self.page.run_task(self._fetch_models, True)

    # ------------------------------------------------------------------
    def _build(self) -> None:
        self.provider_dropdown = dropdown(
            label="Provedor de IA",
            value=self.provider_id,
            width=300,
            options=[ft.dropdown.Option(p["id"], text=p["name"]) for p in PROVIDERS],
            on_change=self._on_provider_change,
        )

        self.hint = ft.Text("", size=11.5, color=theme.MUTED)
        self.key_field = field(
            label="API key",
            hint_text="cole a chave aqui",
            password=True,
            can_reveal_password=True,
            width=380,
        )
        self.model_field = dropdown(
            label="Modelo",
            editable=True,
            width=300,
            options=[],
        )
        self.base_url_field = field(label="URL base da API", width=380)
        self.test_status = ft.Text("", size=12, color=theme.MUTED, selectable=True)
        self.models_status = ft.Text("", size=11.5, color=theme.MUTED, selectable=True)
        self.fetch_models_btn = ft.TextButton(
            "Buscar modelos",
            icon=ft.Icons.CLOUD_DOWNLOAD_ROUNDED,
            tooltip="Consultar a lista de modelos disponíveis no provedor",
            on_click=lambda e: self.page.run_task(self._fetch_models, False),
            style=ft.ButtonStyle(color=theme.CYAN),
        )

        self.provider_form = ft.Column(spacing=12)
        self._fill_provider_form()

        # ---------------- preferências ----------------
        self.name_field = field(
            label="Seu nome",
            hint_text="Como o Jarvis deve te chamar",
            width=280,
            max_length=40,
        )

        self.temperature = ft.Slider(
            min=0,
            max=1,
            divisions=20,
            value=float(self.config.temperature if self.config.temperature is not None else 0.4),
            active_color=theme.ACCENT,
            thumb_color=theme.CYAN,
            width=260,
        )
        self.temperature_label = ft.Text(
            f"{float(self.config.temperature if self.config.temperature is not None else 0.4):.2f}",
            size=12,
            color=theme.MUTED,
            width=40,
        )
        self.temperature.on_change = lambda e: self._update_temperature_label()

        self.max_steps = ft.Slider(
            min=1,
            max=30,
            divisions=29,
            value=float(self.config.max_steps or 12),
            active_color=theme.ACCENT,
            thumb_color=theme.CYAN,
            width=200,
        )
        self.max_steps_label = ft.Text(
            str(int(self.config.max_steps or 12)),
            size=12,
            color=theme.MUTED,
            width=28,
        )
        self.max_steps.on_change = lambda e: self._update_max_steps_label()

        self.voice_language_field = field(
            label="Idioma da voz (ex: pt-BR)",
            value=self.config.voice_language or "pt-BR",
            width=240,
        )

        self.tts_engine = dropdown(
            label="Motor de voz",
            value=self.config.tts_engine or "windows",
            width=300,
            options=[
                ft.dropdown.Option("windows", text="Windows (pyttsx3)"),
                ft.dropdown.Option("fish", text="Fish Audio (online)"),
            ],
        )
        self.fish_key_field = field(
            label="API key Fish Audio",
            hint_text="sk-fish-...",
            password=True,
            can_reveal_password=True,
            value=self.config.fish_audio_api_key or "",
            width=380,
        )
        self.fish_reference_field = field(
            label="Reference ID da voz",
            hint_text="ID do modelo de voz no Fish Audio",
            value=self.config.fish_audio_reference_id or "",
            width=380,
        )
        self.fish_model_field = field(
            label="Modelo Fish Audio",
            value=self.config.fish_audio_model or "s2.1-pro-free",
            width=300,
        )

        self.confirm_switch = ft.Switch(
            value=bool(self.config.confirm_actions),
            active_color=theme.ACCENT,
        )
        self.speak_switch = ft.Switch(
            value=bool(self.config.speak_replies),
            active_color=theme.ACCENT,
            disabled=not voice_ready(self.config),
        )

        self.saved_status = ft.Text("", size=12, color=theme.GREEN)
        self.prefs_status = ft.Text("", size=11.5, color=theme.GREEN)
        self.save_prefs_btn = ft.FilledButton(
            "Salvar preferências",
            icon=ft.Icons.SAVE_ROUNDED,
            on_click=lambda e: self._save_preferences(),
            style=ft.ButtonStyle(
                bgcolor=theme.SURFACE_2,
                color=theme.TEXT,
                shape=ft.RoundedRectangleBorder(radius=10),
                padding=ft.padding.symmetric(horizontal=18, vertical=12),
            ),
        )

        # ---------------- atualizações (GitHub) ----------------
        self.update_repo_field = field(
            label="Repositório GitHub (usuario/projeto)",
            value=self.config.github_repo or "nathanramos650/Mark1",
            width=380,
        )
        self.update_token_field = field(
            label="Token GitHub (repositório privado)",
            hint_text="token de acesso fino com permissão de leitura",
            value=self.config.github_token or "",
            password=True,
            can_reveal_password=True,
            width=380,
        )
        self.update_switch = ft.Switch(
            value=bool(self.config.update_enabled),
            active_color=theme.ACCENT,
        )
        self.update_start_switch = ft.Switch(
            value=bool(self.config.update_check_on_start),
            active_color=theme.ACCENT,
        )
        self.update_status = ft.Text("", size=11.5, color=theme.MUTED, selectable=True)
        self.check_update_btn = ft.FilledButton(
            "Verificar agora",
            icon=ft.Icons.UPDATE_ROUNDED,
            on_click=lambda e: self.page.run_task(self._check_update),
            style=ft.ButtonStyle(
                bgcolor=theme.SURFACE_2,
                color=theme.TEXT,
                shape=ft.RoundedRectangleBorder(radius=10),
                padding=ft.padding.symmetric(horizontal=18, vertical=12),
            ),
        )
        self.install_update_btn = ft.FilledButton(
            "Baixar e instalar",
            icon=ft.Icons.DOWNLOAD_ROUNDED,
            visible=False,
            on_click=lambda e: self.page.run_task(self._install_update),
            style=ft.ButtonStyle(
                bgcolor=theme.ACCENT,
                color="#FFFFFF",
                shape=ft.RoundedRectangleBorder(radius=10),
                padding=ft.padding.symmetric(horizontal=18, vertical=12),
            ),
        )
        self._update_info: updater.UpdateInfo | None = None

        # ---------------- layout ----------------
        header = ft.Row(
            [
                ft.IconButton(
                    ft.Icons.ARROW_BACK_ROUNDED,
                    icon_color=theme.TEXT_SOFT,
                    tooltip="Voltar ao chat",
                    on_click=lambda e: self.on_close(),
                ),
                ft.Container(
                    width=34,
                    height=34,
                    border_radius=17,
                    gradient=ft.LinearGradient(colors=[theme.YELLOW, "#FF9E18"]),
                    border=ft.border.all(1, theme.alpha("#FFF6D2", 0.5)),
                    alignment=ft.alignment.center,
                    content=ft.Icon(ft.Icons.BOLT_ROUNDED, size=18, color="#241502"),
                    shadow=[ft.BoxShadow(blur_radius=16, color=theme.alpha(theme.YELLOW, 0.4))],
                ),
                ft.Column(
                    [
                        ft.Text(
                            "Configurações",
                            size=20,
                            weight=ft.FontWeight.W_700,
                            color=theme.TEXT,
                            style=ft.TextStyle(letter_spacing=1.5),
                        ),
                        ft.Text(
                            "CONEXÃO · MODELOS · PREFERÊNCIAS",
                            size=8.5,
                            color=theme.MUTED,
                            weight=ft.FontWeight.W_500,
                            style=ft.TextStyle(letter_spacing=2),
                        ),
                    ],
                    spacing=2,
                    tight=True,
                ),
            ],
            spacing=10,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

        provider_card = card(
            ft.Column(
                [
                    section_title(
                        "Modelo de IA",
                        "Escolha o provedor, cole sua API key e selecione o modelo.",
                    ),
                    ft.Divider(height=1, color=theme.BORDER_SOFT),
                    self.provider_dropdown,
                    self.hint,
                    self.provider_form,
                    ft.Row(
                        [
                            self.fetch_models_btn,
                            ft.FilledButton(
                                "Testar conexão",
                                icon=ft.Icons.WIFI_TETHERING_ROUNDED,
                                on_click=self._test_connection,
                                style=ft.ButtonStyle(
                                    bgcolor=theme.SURFACE_2,
                                    color=theme.TEXT,
                                    shape=ft.RoundedRectangleBorder(radius=10),
                                    padding=ft.padding.symmetric(horizontal=18, vertical=14),
                                ),
                            ),
                            ft.FilledButton(
                                "Salvar e usar",
                                icon=ft.Icons.CHECK_ROUNDED,
                                on_click=self._save,
                                style=ft.ButtonStyle(
                                    bgcolor=theme.ACCENT,
                                    color="#FFFFFF",
                                    shape=ft.RoundedRectangleBorder(radius=10),
                                    padding=ft.padding.symmetric(horizontal=20, vertical=14),
                                ),
                            ),
                        ],
                        spacing=10,
                        wrap=True,
                    ),
                    self.models_status,
                    self.test_status,
                    self.saved_status,
                ],
                spacing=12,
            )
        )

        prefs_card = card(
            ft.Column(
                [
                    section_title("Preferências", "Como o Jarvis se comporta no dia a dia."),
                    ft.Divider(height=1, color=theme.BORDER_SOFT),
                    self.name_field,
                    ft.Row(
                        [
                            ft.Text("Criatividade (temperatura)", size=12.5, color=theme.TEXT_SOFT),
                            self.temperature,
                            self.temperature_label,
                        ],
                        spacing=10,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Row(
                        [
                            ft.Text("Passos máximos por tarefa", size=12.5, color=theme.TEXT_SOFT),
                            self.max_steps,
                            self.max_steps_label,
                        ],
                        spacing=10,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    self.voice_language_field,
                    self.tts_engine,
                    self.fish_key_field,
                    self.fish_reference_field,
                    self.fish_model_field,
                    ft.Row(
                        [
                            ft.Column(
                                [
                                    ft.Text("Pedir confirmação", size=12.5, color=theme.TEXT_SOFT),
                                    ft.Text(
                                        "Antes de apagar arquivos, rodar comandos ou desligar o PC.",
                                        size=11,
                                        color=theme.MUTED,
                                    ),
                                ],
                                spacing=1,
                                tight=True,
                                expand=True,
                            ),
                            self.confirm_switch,
                        ],
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Row(
                        [
                            ft.Column(
                                [
                                    ft.Text("Falar respostas (voz)", size=12.5, color=theme.TEXT_SOFT),
                                    ft.Text(
                                        "Motor local: instale pyttsx3. Online: configure Fish Audio abaixo."
                                        if not tts_available()
                                        else "Usa o motor selecionado acima.",
                                        size=11,
                                        color=theme.MUTED,
                                    ),
                                ],
                                spacing=1,
                                tight=True,
                                expand=True,
                            ),
                            self.speak_switch,
                        ],
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Text(
                        "Microfone: "
                        + ("disponível" if stt_available() else "instale SpeechRecognition e pyaudio para usar"),
                        size=11,
                        color=theme.GREEN if stt_available() else theme.DIM,
                    ),
                    ft.Row([self.save_prefs_btn, self.prefs_status], spacing=12),
                ],
                spacing=14,
            )
        )

        update_card = card(
            ft.Column(
                [
                    section_title(
                        "Atualizações (GitHub)",
                        "A cada push, o GitHub gera uma release com o exe e o APK. "
                        "Em repositório privado, informe um token de leitura.",
                    ),
                    ft.Divider(height=1, color=theme.BORDER_SOFT),
                    self.update_repo_field,
                    self.update_token_field,
                    ft.Row(
                        [
                            ft.Column(
                                [ft.Text("Verificar ao abrir", size=12.5, color=theme.TEXT_SOFT)],
                                expand=True,
                                spacing=1,
                                tight=True,
                            ),
                            self.update_start_switch,
                        ],
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Row(
                        [
                            ft.Column(
                                [ft.Text("Atualizações ativadas", size=12.5, color=theme.TEXT_SOFT)],
                                expand=True,
                                spacing=1,
                                tight=True,
                            ),
                            self.update_switch,
                        ],
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Row(
                        [self.check_update_btn, self.install_update_btn],
                        spacing=10,
                        wrap=True,
                    ),
                    self.update_status,
                    ft.Text(
                        f"Versão instalada: {VERSION}. O token fica salvo apenas neste computador "
                        "e nunca é enviado ao modelo.",
                        size=11,
                        color=theme.MUTED,
                    ),
                ],
                spacing=12,
            )
        )

        about_card = card(
            ft.Column(
                [
                    section_title("Sobre", "Jarvis 1.0 — assistente pessoal de IA para Windows."),
                    ft.Text(
                        f"Configurações e conversas ficam em: {app_data_dir()}",
                        size=11.5,
                        color=theme.MUTED,
                        selectable=True,
                    ),
                    ft.Row(
                        [
                            ft.TextButton(
                                "Abrir pasta de dados",
                                icon=ft.Icons.FOLDER_OPEN_ROUNDED,
                                on_click=lambda e: os.startfile(str(app_data_dir())),  # type: ignore[attr-defined]
                            ),
                        ]
                    ),
                ],
                spacing=8,
            ),
            bgcolor=theme.SIDEBAR,
        )

        self.root = ft.Container(
            expand=True,
            padding=ft.padding.symmetric(horizontal=40, vertical=24),
            content=ft.Column(
                [
                    header,
                    ft.Column(
                        [provider_card, prefs_card, update_card, about_card],
                        spacing=16,
                        width=420,
                        scroll=ft.ScrollMode.AUTO,
                        expand=True,
                    ),
                ],
                spacing=16,
                expand=True,
            ),
        )

        self._load_values()
        self._load_preferences()

    # ------------------------------------------------------------------
    def _load_preferences(self) -> None:
        """Preenche os campos com o que já está salvo no config.json."""
        self.name_field.value = self.config.user_name or ""
        temperature = float(self.config.temperature if self.config.temperature is not None else 0.4)
        self.temperature.value = temperature
        self.temperature_label.value = f"{temperature:.2f}"
        max_steps = int(self.config.max_steps or 12)
        self.max_steps.value = float(max_steps)
        self.max_steps_label.value = str(max_steps)
        self.voice_language_field.value = self.config.voice_language or "pt-BR"
        self.tts_engine.value = self.config.tts_engine or "windows"
        self.fish_key_field.value = self.config.fish_audio_api_key or ""
        self.fish_reference_field.value = self.config.fish_audio_reference_id or ""
        self.fish_model_field.value = self.config.fish_audio_model or "s2.1-pro-free"
        self.confirm_switch.value = bool(self.config.confirm_actions)
        self.speak_switch.value = bool(self.config.speak_replies)
        self.speak_switch.disabled = not voice_ready(self.config)
        self.update_repo_field.value = self.config.github_repo or "nathanramos650/Mark1"
        self.update_token_field.value = self.config.github_token or ""
        self.update_switch.value = bool(self.config.update_enabled)
        self.update_start_switch.value = bool(self.config.update_check_on_start)

    # ------------------------------------------------------------------
    def _load_values(self) -> None:
        meta = PROVIDERS_BY_ID.get(self.provider_id, PROVIDERS[0])
        entry = self.config.provider(self.provider_id)
        self.key_field.value = entry.get("api_key", "")
        self.key_field.hint_text = (
            f"cole sua chave ({meta['env']})" if meta.get("env") else "não precisa para modelos locais"
        )
        self.base_url_field.value = entry.get("base_url") or meta["base_url"]
        models = list(meta.get("models") or [])
        current = entry.get("model") or (models[0] if models else "")
        if current and current not in models:
            models.insert(0, current)
        self.model_field.options = [ft.dropdown.Option(m) for m in models]
        self.model_field.value = current
        self.hint.value = meta.get("hint", "")
        self.test_status.value = ""

        self._fill_provider_form()

    def _fill_provider_form(self) -> None:
        meta = PROVIDERS_BY_ID.get(self.provider_id, PROVIDERS[0])
        rows: list[ft.Control] = [self.model_field, self.base_url_field, self.key_field]

        links: list[ft.Control] = []
        key_url = meta.get("key_url")
        if key_url and meta.get("needs_key"):
            links.append(
                ft.TextButton(
                    f"Obter API key ({meta['name']})",
                    icon=ft.Icons.KEY_ROUNDED,
                    url=key_url,
                    style=ft.ButtonStyle(color=theme.CYAN),
                )
            )
        if meta.get("needs_key") is False:
            links.append(
                ft.Text(
                    (
                        "OpenCode: sem chave. Deixe o servidor rodando e use 'Buscar modelos'."
                        if self.provider_id == "opencode"
                        else "Modelo local: não precisa de chave. Só deixe o servidor rodando."
                    ),
                    size=11.5,
                    color=theme.GREEN,
                )
            )
        if links:
            rows.append(ft.Row(links, spacing=6, wrap=True))

        self.provider_form.controls = rows
        try:
            self.page.update()
        except Exception:
            pass

    # ------------------------------------------------------------------
    def _on_provider_change(self, e: ft.ControlEvent) -> None:
        self._stash_fields()
        self.provider_id = self.provider_dropdown.value or "openai"
        self._load_values()
        if self.provider_id in ("openrouter", "ollama", "lmstudio", "opencode"):
            self.page.run_task(self._fetch_models, True)

    def _stash_fields(self) -> None:
        """Guarda o que foi digitado no provedor atual antes de trocar."""
        self.config.set_provider_field(self.provider_id, "api_key", (self.key_field.value or "").strip())
        self.config.set_provider_field(self.provider_id, "base_url", (self.base_url_field.value or "").strip())
        self.config.set_provider_field(self.provider_id, "model", (self.model_field.value or "").strip())

    def _update_temperature_label(self) -> None:
        value = float(self.temperature.value if self.temperature.value is not None else 0.4)
        self.temperature_label.value = f"{value:.2f}"
        try:
            self.page.update()
        except Exception:
            pass

    def _update_max_steps_label(self) -> None:
        self.max_steps_label.value = str(int(self.max_steps.value or 12))
        try:
            self.page.update()
        except Exception:
            pass

    # ------------------------------------------------------------------
    def _collect_provider(self) -> dict:
        meta = PROVIDERS_BY_ID.get(self.provider_id, PROVIDERS[0])
        return {
            "id": self.provider_id,
            "name": meta["name"],
            "kind": meta["kind"],
            "needs_key": meta.get("needs_key", True),
            "base_url": (self.base_url_field.value or "").strip() or meta["base_url"],
            "model": (self.model_field.value or "").strip(),
            "api_key": (self.key_field.value or "").strip(),
        }

    async def _test_connection(self, e: ft.ControlEvent) -> None:
        provider = self._collect_provider()
        if not provider["model"] and provider["kind"] != "opencode":
            self._set_test_status("Escolha um modelo antes de testar.", theme.YELLOW)
            return
        if provider["needs_key"] and not provider["api_key"]:
            self._set_test_status("Informe a API key para testar.", theme.YELLOW)
            return
        self._set_test_status("Testando conexão...", theme.MUTED)
        try:
            message = await asyncio.to_thread(test_connection, provider)
            self._set_test_status(message, theme.GREEN)
        except Exception as exc:
            self._set_test_status(f"Falha: {exc}", theme.RED)

    def _set_test_status(self, text: str, color: str) -> None:
        self.test_status.value = text
        self.test_status.color = color
        try:
            self.page.update()
        except Exception:
            pass

    async def _fetch_models(self, silent: bool = False) -> None:
        """Busca os modelos reais disponíveis no provedor e preenche o dropdown."""
        self.fetch_models_btn.disabled = True
        if not silent:
            self._set_models_status("Buscando modelos...", theme.MUTED)
        try:
            self.page.update()
        except Exception:
            pass

        try:
            provider = self._collect_provider()
            models = await asyncio.to_thread(list_models, provider)
        except Exception as exc:
            if not silent:
                self._set_models_status(f"Falha: {exc}", theme.RED)
            return
        finally:
            self.fetch_models_btn.disabled = False
            try:
                self.page.update()
            except Exception:
                pass

        current = (self.model_field.value or "").strip()
        options: list[ft.dropdown.Option] = []
        if current and current not in models:
            options.append(ft.dropdown.Option(current, text=f"{current} (atual)"))
        options.extend(ft.dropdown.Option(model) for model in models)
        self.model_field.options = options
        if not self.model_field.value and models:
            self.model_field.value = models[0]
        self._set_models_status(
            f"{len(models)} modelos disponíveis. Você também pode digitar qualquer ID de modelo.",
            theme.GREEN,
        )

    def _set_models_status(self, text: str, color: str) -> None:
        self.models_status.value = text
        self.models_status.color = color
        try:
            self.page.update()
        except Exception:
            pass

    # ------------------------------------------------------------------
    def _save_preferences(self, notify: bool = True, callback: bool = True) -> None:
        """Salva nome, comportamento e voz sem exigir configuração de modelo."""
        self.config.user_name = (self.name_field.value or "").strip()[:40]
        try:
            self.config.temperature = float(self.temperature.value if self.temperature.value is not None else 0.4)
        except (TypeError, ValueError):
            self.config.temperature = 0.4
        try:
            self.config.max_steps = max(1, min(30, int(self.max_steps.value or 12)))
        except (TypeError, ValueError):
            self.config.max_steps = 12
        self.config.voice_language = (self.voice_language_field.value or "").strip() or "pt-BR"
        self.config.tts_engine = (self.tts_engine.value or "windows").strip()
        self.config.fish_audio_api_key = (self.fish_key_field.value or "").strip()
        self.config.fish_audio_reference_id = (self.fish_reference_field.value or "").strip()
        self.config.fish_audio_model = (self.fish_model_field.value or "").strip() or "s2.1-pro-free"
        self.config.confirm_actions = bool(self.confirm_switch.value)
        self.config.speak_replies = bool(self.speak_switch.value)
        self.config.github_repo = (self.update_repo_field.value or "").strip() or "nathanramos650/Mark1"
        self.config.github_token = (self.update_token_field.value or "").strip()
        self.config.update_enabled = bool(self.update_switch.value)
        self.config.update_check_on_start = bool(self.update_start_switch.value)
        self.config.save()

        message = f"Preferências salvas ✓  {self.config.user_name}" if self.config.user_name else "Preferências salvas ✓"
        self.prefs_status.value = message
        self.prefs_status.color = theme.GREEN
        self.saved_status.value = "Configurações salvas ✓"
        self.saved_status.color = theme.GREEN
        try:
            self.page.update()
        except Exception:
            pass
        if notify:
            self.toast("Preferências salvas.")
        if callback and self.on_preferences_saved:
            self.on_preferences_saved()

    async def _check_update(self, e: ft.ControlEvent | None = None) -> None:
        """Consulta a última release do GitHub (inclusive em repositório privado)."""
        self._save_preferences(notify=False, callback=False)
        self.check_update_btn.disabled = True
        self.install_update_btn.visible = False
        self.update_status.value = "Consultando o GitHub..."
        self.update_status.color = theme.MUTED
        self._safe_update()
        try:
            info = await asyncio.to_thread(updater.check, self.config.github_repo, self.config.github_token)
            self._update_info = info
            newer = updater.is_newer(info.version, VERSION)
            if newer:
                self.update_status.value = (
                    f"Versão {info.version} disponível (instalada: {VERSION}). "
                    + (info.notes[:180] if info.notes else "")
                )
                self.update_status.color = theme.GREEN
                self.install_update_btn.visible = bool(self.config.update_enabled)
            else:
                self.update_status.value = f"Você já está na versão mais recente ({VERSION})."
                self.update_status.color = theme.MUTED
        except updater.UpdateError as exc:
            self._update_info = None
            self.update_status.value = str(exc)
            self.update_status.color = theme.RED
        except Exception as exc:
            self._update_info = None
            self.update_status.value = f"Falha ao verificar: {type(exc).__name__}"
            self.update_status.color = theme.RED
        finally:
            self.check_update_btn.disabled = False
            self._safe_update()

    async def _install_update(self, e: ft.ControlEvent | None = None) -> None:
        info = self._update_info
        if info is None:
            await self._check_update()
            info = self._update_info
        if info is None or not updater.is_newer(info.version, VERSION):
            return
        self.install_update_btn.disabled = True
        self.update_status.value = "Baixando a nova versão..."
        self._safe_update()
        try:
            target = app_data_dir() / "updates" / "Jarvis.exe"
            await asyncio.to_thread(updater.download, info, "Jarvis.exe", self.config.github_token, target)
            executable = Path(sys.executable).resolve()
            if executable.name.lower() != "jarvis.exe":
                self.update_status.value = f"Versão {info.version} baixada. Rode o Jarvis.exe para aplicar."
                self.update_status.color = theme.GREEN
                return
            script = app_data_dir() / "aplicar_atualizacao.bat"
            # O .exe pode demorar a ser liberado pelo Windows depois do taskkill; o script
            # antigo tentava mover uma vez só e, se falhasse, reabria a versão ANTIGA em silêncio.
            script.write_text(
                "@echo off\nchcp 65001 >nul\nset tries=0\n"
                "timeout /t 2 /nobreak >nul\n"
                f'taskkill /IM "{executable.name}" /F >nul 2>&1\n'
                ":retry\n"
                f'move /Y "{target}" "{executable}" >nul 2>&1\n'
                "if not errorlevel 1 goto done\n"
                "set /a tries+=1\n"
                "if %tries% geq 20 goto fail\n"
                "timeout /t 1 /nobreak >nul\n"
                "goto retry\n"
                ":fail\n"
                f'echo Nao foi possivel aplicar a atualizacao. Arquivo novo em: {target} > "%~dp0atualizacao_falhou.txt"\n'
                ":done\n"
                f'start "" "{executable}"\n',
                encoding="utf-8",
            )
            os.startfile(str(script))  # type: ignore[attr-defined]
            self.toast("A atualização será aplicada ao reiniciar o Jarvis.")
        except Exception as exc:
            self.update_status.value = f"Não consegui instalar: {type(exc).__name__}: {exc}"
            self.update_status.color = theme.RED
        finally:
            self.install_update_btn.disabled = False
            self._safe_update()

    def _safe_update(self) -> None:
        try:
            self.page.update()
        except Exception:
            pass

    def _save(self, e: ft.ControlEvent | None = None) -> None:
        provider = self._collect_provider()
        if not provider["model"]:
            self.toast("Escolha um modelo antes de salvar.", True)
            return
        if provider["needs_key"] and not provider["api_key"]:
            self.toast("Adicione a API key do provedor (ou use um modelo local).", True)
            return

        self.config.set_provider_field(self.provider_id, "api_key", provider["api_key"])
        self.config.set_provider_field(self.provider_id, "base_url", provider["base_url"])
        self.config.set_provider_field(self.provider_id, "model", provider["model"])
        self.config.active_provider = self.provider_id
        self.config.first_run_done = True

        self._save_preferences(notify=False, callback=False)
        self.on_saved()
        self.toast("Configurações salvas. Pronto para conversar!")
