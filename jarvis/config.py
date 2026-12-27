"""Configuração persistente do Jarvis.

Tudo fica salvo em %APPDATA%\\Jarvis\\config.json, então o usuário pode
fechar e abrir o app sem perder chaves de API ou preferências.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

APP_NAME = "Jarvis"

# ---------------------------------------------------------------------------
# Catálogo de provedores
# ---------------------------------------------------------------------------
# kind:
#   "openai"    -> API compatível com /chat/completions (OpenAI, Groq, OpenRouter,
#                  DeepSeek, Mistral, Ollama, LM Studio, servidores locais...)
#   "anthropic" -> API de mensagens da Anthropic
#   "gemini"    -> generateContent do Google
#   "opencode"  -> API HTTP do OpenCode (/api/experimental/generate/text)
PROVIDERS: list[dict[str, Any]] = [
    {
        "id": "openai",
        "name": "OpenAI (ChatGPT)",
        "kind": "openai",
        "base_url": "https://api.openai.com/v1",
        "models": ["gpt-4o-mini", "gpt-4o", "gpt-4.1", "gpt-4.1-mini", "o4-mini"],
        "env": "OPENAI_API_KEY",
        "key_url": "https://platform.openai.com/api-keys",
        "needs_key": True,
        "hint": "Modelos rápidos e baratos. Precisa de API key.",
    },
    {
        "id": "anthropic",
        "name": "Anthropic (Claude)",
        "kind": "anthropic",
        "base_url": "https://api.anthropic.com/v1",
        "models": [
            "claude-sonnet-5-5",
            "claude-haiku-5-5",
            "claude-opus-5-5",
        ],
        "env": "ANTHROPIC_API_KEY",
        "key_url": "https://platform.claude.com/settings/keys",
        "needs_key": True,
        "hint": "Excelente em tarefas longas e uso de ferramentas.",
    },
    {
        "id": "google",
        "name": "Google Gemini",
        "kind": "gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "models": ["gemini-2.0-flash", "gemini-2.5-flash", "gemini-1.5-pro"],
        "env": "GEMINI_API_KEY",
        "key_url": "https://aistudio.google.com/app/apikey",
        "needs_key": True,
        "hint": "Tem plano gratuito generoso.",
    },
    {
        "id": "groq",
        "name": "Groq",
        "kind": "openai",
        "base_url": "https://api.groq.com/openai/v1",
        "models": ["llama-3.3-70b-versatile", "llama-3.1-8b-instant", "qwen/qwen3-32b"],
        "env": "GROQ_API_KEY",
        "key_url": "https://console.groq.com/keys",
        "needs_key": True,
        "hint": "Respostas muito rápidas, plano gratuito.",
    },
    {
        "id": "openrouter",
        "name": "OpenRouter",
        "kind": "openai",
        "base_url": "https://openrouter.ai/api/v1",
        "models": [
            "openai/gpt-4o-mini",
            "anthropic/claude-3.5-haiku",
            "google/gemini-2.0-flash-001",
            "meta-llama/llama-3.3-70b-instruct",
        ],
        "env": "OPENROUTER_API_KEY",
        "key_url": "https://openrouter.ai/keys",
        "needs_key": True,
        "hint": "Uma chave para centenas de modelos (inclusive grátis). Clique em 'Buscar modelos' para ver a lista atualizada.",
    },
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "kind": "openai",
        "base_url": "https://api.deepseek.com/v1",
        "models": ["deepseek-chat", "deepseek-reasoner"],
        "env": "DEEPSEEK_API_KEY",
        "key_url": "https://platform.deepseek.com/api_keys",
        "needs_key": True,
        "hint": "Muito barato, bom em código.",
    },
    {
        "id": "mistral",
        "name": "Mistral",
        "kind": "openai",
        "base_url": "https://api.mistral.ai/v1",
        "models": ["mistral-large-latest", "mistral-small-latest"],
        "env": "MISTRAL_API_KEY",
        "key_url": "https://console.mistral.ai/api-keys",
        "needs_key": True,
        "hint": "Modelos europeus, plano gratuito limitado.",
    },
    {
        "id": "ollama",
        "name": "Ollama (local, grátis)",
        "kind": "openai",
        "base_url": "http://localhost:11434/v1",
        "models": ["llama3.2", "qwen2.5", "mistral", "phi4"],
        "env": "",
        "key_url": "https://ollama.com/download",
        "needs_key": False,
        "hint": "Roda no seu PC, offline e sem custo. Instale o Ollama e baixe um modelo.",
    },
    {
        "id": "lmstudio",
        "name": "LM Studio (local)",
        "kind": "openai",
        "base_url": "http://localhost:1234/v1",
        "models": ["local-model"],
        "env": "",
        "key_url": "https://lmstudio.ai",
        "needs_key": False,
        "hint": "Use a aba 'Local Server' do LM Studio.",
    },
    {
        "id": "opencode",
        "name": "OpenCode (servidor local)",
        "kind": "opencode",
        "base_url": "",  # vazio = detectar automaticamente via `opencode service status`
        "models": [],
        "env": "",
        "key_url": "https://opencode.ai/docs/api",
        "needs_key": False,
        "hint": (
            "Usa os modelos já configurados no OpenCode, sem digitar chave. "
            "Deixe a URL em branco para detectar o servidor automaticamente e "
            "clique em 'Buscar modelos'."
        ),
    },
    {
        "id": "custom",
        "name": "Personalizado (compatível com OpenAI)",
        "kind": "openai",
        "base_url": "",
        "models": [],
        "env": "",
        "key_url": "",
        "needs_key": False,
        "hint": "Qualquer endpoint /chat/completions (vLLM, Together, etc).",
    },
]

PROVIDERS_BY_ID = {p["id"]: p for p in PROVIDERS}


def app_data_dir() -> Path:
    base = os.getenv("APPDATA") or str(Path.home())
    d = Path(base) / APP_NAME
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        import tempfile
        d = Path(tempfile.gettempdir()) / APP_NAME
        d.mkdir(parents=True, exist_ok=True)
    return d


def memory_path() -> Path:
    return app_data_dir() / "memoria.md"


def config_path() -> Path:
    return app_data_dir() / "config.json"


# ---------------------------------------------------------------------------
# Modelo de configuração
# ---------------------------------------------------------------------------


@dataclass
class Config:
    active_provider: str = "openai"
    providers: dict[str, dict[str, Any]] = field(default_factory=dict)
    user_name: str = ""
    temperature: float = 0.4
    max_steps: int = 12
    confirm_actions: bool = True
    speak_replies: bool = False
    voice_language: str = "pt-BR"
    tts_engine: str = "windows"
    fish_audio_api_key: str = ""
    fish_audio_reference_id: str = ""
    fish_audio_model: str = "s2.1-pro-free"
    first_run_done: bool = False

    # -- Android: lista de apps que o agente pode abrir (None = todos) -----
    mobile_allowed_apps: list[str] | None = None
    mobile_foreground_service: bool = True

    # -- atualizações via GitHub (repositório privado exige token) ----------
    github_repo: str = "nathanramos650/Mark1"
    github_token: str = ""
    update_enabled: bool = True
    update_check_on_start: bool = True
    last_update_check: str = ""

    # -- persistência -------------------------------------------------------
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    @classmethod
    def load(cls) -> "Config":
        cfg = cls()
        path = config_path()
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                raw = {}
            if isinstance(raw, dict):
                for key, value in raw.items():
                    if hasattr(cfg, key) and not key.startswith("_"):
                        setattr(cfg, key, value)
        # Garante que todos os provedores existam com os padrões
        for p in PROVIDERS:
            entry = cfg.providers.get(p["id"]) or {}
            entry.setdefault("api_key", "")
            entry.setdefault("base_url", p["base_url"])
            entry.setdefault("model", p["models"][0] if p["models"] else "")
            cfg.providers[p["id"]] = entry
        if cfg.active_provider not in cfg.providers:
            cfg.active_provider = "openai"
        return cfg

    def save(self) -> None:
        data = {
            "active_provider": self.active_provider,
            "providers": self.providers,
            "user_name": self.user_name,
            "temperature": self.temperature,
            "max_steps": self.max_steps,
            "confirm_actions": self.confirm_actions,
            "speak_replies": self.speak_replies,
            "voice_language": self.voice_language,
            "tts_engine": self.tts_engine,
            "fish_audio_api_key": self.fish_audio_api_key,
            "fish_audio_reference_id": self.fish_audio_reference_id,
            "fish_audio_model": self.fish_audio_model,
            "first_run_done": self.first_run_done,
            "mobile_allowed_apps": self.mobile_allowed_apps,
            "mobile_foreground_service": self.mobile_foreground_service,
            "github_repo": self.github_repo,
            "github_token": self.github_token,
            "update_enabled": self.update_enabled,
            "update_check_on_start": self.update_check_on_start,
            "last_update_check": self.last_update_check,
        }
        path = config_path()
        payload = json.dumps(data, ensure_ascii=False, indent=2)
        with self._lock:
            fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".config-", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(payload)
                os.replace(tmp_name, path)
            except Exception:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise

    # -- helpers ------------------------------------------------------------
    def provider(self, provider_id: str | None = None) -> dict[str, Any]:
        pid = provider_id or self.active_provider
        if pid not in PROVIDERS_BY_ID:
            pid = "openai"
        meta = PROVIDERS_BY_ID[pid]
        entry = dict(self.providers.get(pid, {}))
        entry["id"] = pid
        entry["name"] = meta["name"]
        entry["kind"] = meta["kind"]
        entry["needs_key"] = meta.get("needs_key", True)
        entry["env"] = meta.get("env", "")
        if not entry.get("base_url"):
            entry["base_url"] = meta["base_url"]
        if not entry.get("api_key") and meta.get("env"):
            entry["api_key"] = os.getenv(meta["env"], "")
        return entry

    def active(self) -> dict[str, Any]:
        return self.provider(self.active_provider)

    def is_ready(self) -> bool:
        p = self.active()
        if p.get("kind") == "opencode":
            # Sem modelo escolhido, o OpenCode usa o modelo padrão do servidor.
            return True
        if not p.get("model"):
            return False
        if not p.get("base_url"):
            return False
        if p.get("needs_key") and not p.get("api_key"):
            return False
        return True

    def set_provider_field(self, provider_id: str, key: str, value: Any) -> None:
        entry = self.providers.setdefault(provider_id, {})
        entry[key] = value
