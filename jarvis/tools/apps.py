"""Ferramentas para abrir/fechar aplicativos e janelas no Windows."""

from __future__ import annotations

import ctypes
import json
import os
import re
import shlex
import shutil
import subprocess
import time
import unicodedata
from ctypes import byref, wintypes
from difflib import get_close_matches
from pathlib import Path

from .base import schema, tool

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
WM_CLOSE = 0x0010

# Aplicativos conhecidos -> como iniciar (executável, protocolo ou caminho).
# Chaves sem acento e em minúsculas (o nome é normalizado antes da busca).
ALIASES: dict[str, str] = {
    # Bloco de notas e editores
    "notepad": "notepad.exe",
    "notas": "notepad.exe",
    "bloco de notas": "notepad.exe",
    "bloco": "notepad.exe",
    "wordpad": "wordpad.exe",
    "write": "wordpad.exe",
    "texto": "notepad.exe",
    "notepad++": "notepad++.exe",
    "notepad ++": "notepad++.exe",
    "sublime": "sublime_text.exe",
    "sublime text": "sublime_text.exe",
    # Calculadora
    "calculadora": "calc.exe",
    "calc": "calc.exe",
    "calculator": "calc.exe",
    "calculadora cientifica": "calc.exe",
    # Imagem, captura e mídia
    "paint": "mspaint.exe",
    "pintura": "mspaint.exe",
    "mspaint": "mspaint.exe",
    "ferramenta de captura": "ms-screenclip:",
    "captura de tela": "ms-screenclip:",
    "snipping tool": "ms-screenclip:",
    "snipping": "ms-screenclip:",
    "player": "wmplayer.exe",
    "windows media player": "wmplayer.exe",
    "media player": "wmplayer.exe",
    "filmes e tv": "mswindowsvideo:",
    "filmes": "mswindowsvideo:",
    "videos": "mswindowsvideo:",
    "musica": "mswindowsmusic:",
    "groove": "mswindowsmusic:",
    # Explorador e sistema
    "explorer": "explorer.exe",
    "explorador": "explorer.exe",
    "explorador de arquivos": "explorer.exe",
    "arquivos": "explorer.exe",
    "file explorer": "explorer.exe",
    "meu computador": "explorer.exe",
    "gerenciador de tarefas": "taskmgr.exe",
    "task manager": "taskmgr.exe",
    "configuracoes": "ms-settings:",
    "settings": "ms-settings:",
    "painel de controle": "control.exe",
    "control panel": "control.exe",
    "gerenciador de dispositivos": "devmgmt.msc",
    "device manager": "devmgmt.msc",
    "servicos": "services.msc",
    "services": "services.msc",
    "visualizador de eventos": "eventvwr.msc",
    "event viewer": "eventvwr.msc",
    "monitor de recursos": "resmon.exe",
    "resource monitor": "resmon.exe",
    "limpeza de disco": "cleanmgr.exe",
    "disk cleanup": "cleanmgr.exe",
    "propriedades do sistema": "sysdm.cpl",
    # Navegadores
    "chrome": "chrome.exe",
    "google chrome": "chrome.exe",
    "edge": "msedge.exe",
    "microsoft edge": "msedge.exe",
    "firefox": "firefox.exe",
    "mozilla firefox": "firefox.exe",
    "brave": "brave.exe",
    "opera": "opera.exe",
    "vivaldi": "vivaldi.exe",
    "navegador": "@default_browser",
    "browser": "@default_browser",
    "ms edge": "msedge.exe",
    "msedge": "msedge.exe",
    "windows explorer": "explorer.exe",
    "windows store": "ms-windows-store:",
    "whatsapp desktop": "whatsapp:",
    "spotify desktop": "spotify:",
    # Office
    "word": "winword.exe",
    "microsoft word": "winword.exe",
    "excel": "excel.exe",
    "microsoft excel": "excel.exe",
    "powerpoint": "powerpnt.exe",
    "microsoft powerpoint": "powerpnt.exe",
    "outlook": "outlook.exe",
    "onenote": "onenote.exe",
    "access": "msaccess.exe",
    "publisher": "mspublisher.exe",
    "email": "@default_mail",
    "e-mail": "@default_mail",
    # Desenvolvimento
    "vscode": "code.exe",
    "vs code": "code.exe",
    "visual studio code": "code.exe",
    "code": "code.exe",
    "visual studio": "devenv.exe",
    "cmd": "cmd.exe",
    "prompt": "cmd.exe",
    "prompt de comando": "cmd.exe",
    "terminal": "wt.exe",
    "windows terminal": "wt.exe",
    "powershell": "powershell.exe",
    "pwsh": "pwsh.exe",
    # Windows / Store
    "camera": "microsoft.windows.camera:",
    "webcam": "microsoft.windows.camera:",
    "loja": "ms-windows-store:",
    "store": "ms-windows-store:",
    "microsoft store": "ms-windows-store:",
    "fotos": "ms-photos:",
    "photos": "ms-photos:",
    "relogio": "ms-clock:",
    "clock": "ms-clock:",
    "alarme": "ms-clock:",
    "alarm": "ms-clock:",
    "mapas": "bingmaps:",
    "maps": "bingmaps:",
    "clima": "bingweather:",
    "tempo": "bingweather:",
    "weather": "bingweather:",
    "xbox": "xbox:",
    "onedrive": "onedrive.exe",
    # Comunicação e jogos
    "spotify": "spotify:",
    "whatsapp": "whatsapp:",
    "telegram": "tg:",
    "teams": "msteams:",
    "microsoft teams": "msteams:",
    "discord": "discord.exe",
    "steam": "steam://open/main",
    "epic games": "com.epicgames.launcher:",
    "epic": "com.epicgames.launcher:",
    "zoom": "zoom.exe",
}

# Palavras extras para localizar o processo/janela ao fechar um app.
_PROCESS_HINTS: dict[str, tuple[str, ...]] = {
    "notepad": ("bloco de notas", "notepad"),
    "notas": ("bloco de notas", "notepad"),
    "bloco de notas": ("bloco de notas", "notepad"),
    "calc": ("calculadora", "calculator"),
    "calculadora": ("calculadora", "calculator"),
    "paint": ("paint", "pintura"),
    "mspaint": ("paint", "pintura"),
    "explorer": ("explorer", "explorador"),
    "explorador": ("explorer", "explorador"),
    "explorador de arquivos": ("explorer", "explorador"),
    "loja": ("loja", "store", "windowsstore"),
    "store": ("loja", "store", "windowsstore"),
    "configuracoes": ("configura", "settings"),
    "settings": ("configura", "settings"),
    "fotos": ("fotos", "photos"),
    "photos": ("fotos", "photos"),
    "camera": ("camera",),
    "relogio": ("relogio", "clock", "alarm"),
    "clock": ("relogio", "clock", "alarm"),
    "alarme": ("relogio", "clock", "alarm"),
    "email": ("outlook", "olk", "thunderbird"),
    "outlook": ("outlook",),
    "navegador": ("chrome", "msedge", "edge", "firefox", "brave", "opera", "vivaldi"),
    "browser": ("chrome", "msedge", "edge", "firefox", "brave", "opera", "vivaldi"),
    "terminal": ("terminal", "windowsterminal", "wt"),
    "cmd": ("prompt", "cmd"),
    "powershell": ("powershell",),
    "code": ("visual studio code", "code"),
    "vscode": ("visual studio code", "code"),
    "word": ("word", "winword"),
    "excel": ("excel",),
    "powerpoint": ("powerpoint",),
    "player": ("media player", "player", "wmplayer"),
    "spotify": ("spotify",),
    "discord": ("discord",),
    "steam": ("steam",),
    "teams": ("teams",),
    "whatsapp": ("whatsapp",),
    "telegram": ("telegram",),
    "zoom": ("zoom",),
    "onedrive": ("onedrive",),
}

_PROTECTED_PROCESSES = {
    "system",
    "idle",
    "registry",
    "smss",
    "csrss",
    "wininit",
    "services",
    "lsass",
    "winlogon",
    "dwm",
    "svchost",
    "fontdrvhost",
    "sihost",
    "explorer",
    "searchhost",
    "shellexperiencehost",
    "startmenuexperiencehost",
    "applicationframehost",
    "textinputhost",
}

_JUNK_WORDS = (
    "uninstall",
    "desinstalar",
    "readme",
    "help",
    "ajuda",
    "website",
    "site",
    "release notes",
    "support",
    "suporte",
    "documentation",
    "documentacao",
    "license",
    "licenca",
)

_URI_SCHEME = re.compile(r"^([a-zA-Z][a-zA-Z0-9+.\-]*):")
_WINDOWS_PATH = re.compile(r"^[a-zA-Z]:[\\/]")
_DOMAIN = re.compile(r"^[\w\-]+(\.[\w\-]+)+([/?#].*)?$")
_DOMAIN_TLDS = {
    "com",
    "br",
    "net",
    "org",
    "io",
    "dev",
    "app",
    "tv",
    "me",
    "co",
    "info",
    "edu",
    "gov",
    "xyz",
    "ai",
    "gg",
    "online",
    "site",
    "store",
    "cloud",
    "tech",
}

_shortcut_cache: tuple[float, list[Path]] = (0.0, [])
_start_apps_cache: tuple[float, list[dict[str, str]]] = (0.0, [])
_app_paths_cache: tuple[float, dict[str, str]] = (0.0, {})


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", text.lower()).strip()


def _clean_label(text: str) -> str:
    """Remove caracteres de controle/ícones privados que aparecem em alguns apps."""
    cleaned = []
    for ch in text or "":
        code = ord(ch)
        if 0xE000 <= code <= 0xF8FF or code >= 0xF0000:
            continue
        if ch.isprintable() or ch == " ":
            cleaned.append(ch)
    return re.sub(r"\s+", " ", "".join(cleaned)).strip()


def _is_junk(name: str) -> bool:
    return any(word in name for word in _JUNK_WORDS)


def _clean_query(text: str) -> str:
    """Limpa espaços, aspas e pontuação final que o modelo às vezes adiciona."""
    value = (text or "").strip().strip('"').strip("'").strip()
    if value and not Path(value).exists():
        trimmed = value.rstrip(".,;:!?")
        if trimmed:
            value = trimmed
    return value


def _shortcut_roots() -> list[Path]:
    roots: list[Path] = []
    for env in ("APPDATA", "ProgramData"):
        base = os.getenv(env)
        if base:
            roots.append(Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    home = Path.home()
    roots.append(home / "Desktop")
    public = os.getenv("PUBLIC")
    if public:
        roots.append(Path(public) / "Desktop")
    return roots


def _shortcuts() -> list[Path]:
    global _shortcut_cache
    now = time.time()
    if _shortcut_cache[1] and now - _shortcut_cache[0] < 300:
        return _shortcut_cache[1]
    links: list[Path] = []
    for root in _shortcut_roots():
        if not root.exists():
            continue
        try:
            links.extend(root.rglob("*.lnk"))
        except OSError:
            continue
    _shortcut_cache = (now, links)
    return links


def _match_score(target: str, candidate: str) -> int:
    """Pontua o quão bem o nome buscado casa com o nome do atalho/app."""
    if not target or not candidate:
        return 0
    if target == candidate:
        return 100
    pattern = r"(?<![a-z0-9])" + re.escape(target) + r"(?![a-z0-9])"
    if re.search(pattern, candidate):
        return 85
    if target in candidate:
        return 55
    if candidate in target:
        return 45
    return 0


def _find_shortcut(name: str) -> Path | None:
    target = _normalize(name)
    if not target:
        return None
    best: Path | None = None
    best_score = 0
    for link in _shortcuts():
        stem = _normalize(link.stem)
        if not stem or _is_junk(stem):
            continue
        score = _match_score(target, stem)
        if score == 100:
            return link
        if score > best_score:
            best_score = score
            best = link
    return best if best_score >= 60 else None


def _start_apps() -> list[dict[str, str]]:
    """Lista de apps do menu iniciar (inclui apps da Microsoft Store)."""
    global _start_apps_cache
    now = time.time()
    if _start_apps_cache[1] and now - _start_apps_cache[0] < 600:
        return _start_apps_cache[1]

    script = (
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
        "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress"
    )
    apps: list[dict[str, str]] = []
    try:
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=45,
            creationflags=CREATE_NO_WINDOW,
        )
        raw = (completed.stdout or "").strip()
        if raw:
            data = json.loads(raw)
            if isinstance(data, dict):
                data = [data]
            for item in data:
                name = _clean_label(str(item.get("Name") or ""))
                app_id = str(item.get("AppID") or "").strip()
                if name and app_id and not _is_junk(_normalize(name)):
                    apps.append({"name": name, "app_id": app_id})
    except Exception:
        apps = []

    _start_apps_cache = (now, apps)
    return apps


def _find_start_app(name: str) -> dict[str, str] | None:
    target = _normalize(name)
    if not target:
        return None
    best: dict[str, str] | None = None
    best_score = 0
    for app in _start_apps():
        norm = _normalize(app["name"])
        if norm == target:
            return app
        score = _match_score(target, norm)
        if score > best_score:
            best_score = score
            best = app
    return best if best_score >= 60 else None


def _launch_start_app(app: dict[str, str]) -> None:
    subprocess.Popen(
        ["explorer.exe", "shell:AppsFolder\\" + app["app_id"]],
        close_fds=True,
    )


def _app_paths() -> dict[str, str]:
    """Mapa exe -> caminho usando o registro App Paths (Chrome, Office, etc.)."""
    global _app_paths_cache
    now = time.time()
    if _app_paths_cache[1] and now - _app_paths_cache[0] < 600:
        return _app_paths_cache[1]

    mapping: dict[str, str] = {}
    try:
        import winreg

        subkeys = (
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths",
            r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths",
        )
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for subkey in subkeys:
                try:
                    root = winreg.OpenKey(hive, subkey)
                except OSError:
                    continue
                with root:
                    index = 0
                    while True:
                        try:
                            exe = winreg.EnumKey(root, index)
                        except OSError:
                            break
                        index += 1
                        try:
                            with winreg.OpenKey(root, exe) as entry:
                                try:
                                    value = winreg.QueryValueEx(entry, "")[0]
                                except OSError:
                                    value = ""
                        except OSError:
                            continue
                        if not value:
                            continue
                        value = str(value).strip().strip('"')
                        if value:
                            mapping[exe.lower()] = value
    except Exception:
        mapping = {}

    _app_paths_cache = (now, mapping)
    return mapping


def _app_path(name: str) -> str | None:
    key = _normalize(name)
    if not key:
        return None
    mapping = _app_paths()
    candidates = [key]
    if not key.endswith(".exe"):
        candidates.append(key + ".exe")
    for candidate in candidates:
        value = mapping.get(candidate)
        if value:
            path = Path(value)
            if path.exists():
                return str(path)
    return None


def _is_uri(target: str) -> bool:
    if _WINDOWS_PATH.match(target):
        return False
    return bool(_URI_SCHEME.match(target))


def _protocol_registered(uri: str) -> bool:
    scheme = uri.split(":", 1)[0].lower()
    if scheme in ("http", "https", "file"):
        return True
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, scheme):
            return True
    except Exception:
        return False


def _command_exe(command: str) -> str | None:
    command = (command or "").strip()
    if not command:
        return None
    if command.startswith('"'):
        end = command.find('"', 1)
        if end > 0:
            command = command[1:end]
    else:
        match = re.match(r"^(.+?\.exe)\b", command, re.IGNORECASE)
        if match:
            command = match.group(1)
        else:
            command = command.split()[0]
    path = Path(os.path.expandvars(command))
    return str(path) if path.exists() else None


def _user_choice_exe(assoc: str) -> str | None:
    try:
        import winreg

        key_path = (
            r"Software\Microsoft\Windows\Shell\Associations"
            rf"\UrlAssociations\{assoc}\UserChoice"
        )
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            prog_id = str(winreg.QueryValueEx(key, "ProgId")[0])
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, prog_id + r"\shell\open\command") as key:
            command = str(winreg.QueryValueEx(key, None)[0])
        return _command_exe(command)
    except Exception:
        return None


def _default_browser() -> str | None:
    exe = _user_choice_exe("http")
    if exe:
        return exe
    for name in ("msedge.exe", "chrome.exe", "firefox.exe"):
        exe = shutil.which(name) or _app_path(name)
        if exe:
            return exe
    return None


def _which(target: str) -> str | None:
    for candidate in (target, target + ".exe"):
        exe = shutil.which(candidate)
        if exe:
            return exe
    return None


def _split_arguments(arguments: str) -> list[str]:
    text = (arguments or "").strip()
    if not text:
        return []
    try:
        parts = shlex.split(text, posix=False)
    except ValueError:
        parts = text.split()
    cleaned: list[str] = []
    for part in parts:
        if len(part) >= 2 and part[0] == part[-1] and part[0] in "\"'":
            part = part[1:-1]
        cleaned.append(part)
    return cleaned


def _launch(target: str, arguments: str = "") -> subprocess.Popen | None:
    """Inicia um alvo resolvido. Devolve o processo quando dá para verificar."""
    args = _split_arguments(arguments)

    if _is_uri(target):
        if not _protocol_registered(target):
            raise OSError(
                f"nenhum aplicativo está registrado para o protocolo '{target.split(':', 1)[0]}'"
            )
        os.startfile(target)  # type: ignore[attr-defined]
        return None

    path = Path(os.path.expandvars(target)).expanduser()
    if not path.exists():
        raise FileNotFoundError(f"'{target}' não existe neste computador")

    suffix = path.suffix.lower()
    if suffix in (".lnk", ".url"):
        if args:
            os.startfile(str(path), arguments=arguments)  # type: ignore[attr-defined]
        else:
            os.startfile(str(path))  # type: ignore[attr-defined]
        return None
    if suffix in (".cmd", ".bat"):
        return subprocess.Popen(
            [str(path), *args],
            close_fds=True,
            creationflags=CREATE_NO_WINDOW,
        )
    if suffix == ".ps1":
        return subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(path), *args],
            close_fds=True,
            creationflags=CREATE_NO_WINDOW,
        )
    if args:
        return subprocess.Popen([str(path), *args], close_fds=True)
    os.startfile(str(path))  # type: ignore[attr-defined]
    return None


def _resolve(name: str) -> tuple[str, object] | None:
    """Resolve um nome para ('path', caminho), ('uri', uri) ou ('startapp', app)."""
    raw = _clean_query(name)
    if not raw:
        return None

    key = _normalize(raw)
    alias = ALIASES.get(key)

    if alias == "@default_browser":
        exe = _default_browser()
        return ("path", exe) if exe else None
    if alias == "@default_mail":
        return ("uri", "mailto:") if _protocol_registered("mailto:") else None

    candidates: list[str] = []
    if alias and not alias.startswith("@"):
        candidates.append(alias)
    candidates.append(raw)

    # Endereço sem esquema (ex: "youtube.com") -> abre no navegador
    if _DOMAIN.match(raw) and not Path(raw).exists():
        host = re.split(r"[/?#]", raw, maxsplit=1)[0]
        if host.rsplit(".", 1)[-1].lower() in _DOMAIN_TLDS:
            return ("uri", "https://" + raw)

    for candidate in candidates:
        path = Path(os.path.expandvars(candidate)).expanduser()
        if path.exists():
            return ("path", str(path))
        if _is_uri(candidate):
            if _protocol_registered(candidate):
                return ("uri", candidate)
            continue
        exe = _which(candidate)
        if exe:
            return ("path", exe)
        app_path = _app_path(candidate)
        if app_path:
            return ("path", app_path)
        shortcut = _find_shortcut(candidate)
        if shortcut:
            return ("path", str(shortcut))

    for query in (raw, alias or ""):
        if query and not query.startswith("@") and not _is_uri(query):
            start_app = _find_start_app(query)
            if start_app:
                return ("startapp", start_app)
    return None


def _suggestions(name: str, limit: int = 8) -> str:
    pool: set[str] = set()
    for app in _start_apps():
        pool.add(app["name"])
    for link in _shortcuts():
        if not _is_junk(_normalize(link.stem)):
            pool.add(_clean_label(link.stem))
    ordered = sorted(pool, key=str.lower)
    matches = get_close_matches(name, ordered, n=limit, cutoff=0.6)
    return "; ".join(matches)


@tool(
    "open_app",
    "Abre um aplicativo instalado no computador (Chrome, Word, Bloco de Notas, "
    "calculadora, Spotify, etc.), uma pasta ou uma URL no navegador padrão. "
    "Use nomes simples como 'chrome', 'word', 'notepad', 'spotify'.",
    schema(
        {
            "app_name": {
                "type": "string",
                "description": "Nome do aplicativo, pasta ou URL. Ex: 'chrome', 'word', 'notepad'.",
            },
            "arguments": {
                "type": "string",
                "description": "Argumentos extras de linha de comando (opcional).",
            },
        },
        ["app_name"],
    ),
    label="Abrir aplicativo",
)
def open_app(app_name: str, arguments: str = "") -> dict:
    name = _clean_query(app_name)
    if not name:
        return {"ok": False, "message": "Informe o nome do aplicativo.", "display": "Nenhum app informado"}

    resolved = _resolve(name)
    if resolved is None:
        hint = _suggestions(name)
        message = f"Não encontrei o aplicativo '{name}'. Use list_installed_apps para ver os nomes disponíveis."
        if hint:
            message += f" Talvez você quis dizer: {hint}."
        return {
            "ok": False,
            "message": message,
            "display": f"App não encontrado: {name}",
        }

    kind, value = resolved
    try:
        if kind == "startapp":
            app = value  # type: ignore[assignment]
            _launch_start_app(app)
            opened = app["name"]
        else:
            process = _launch(str(value), arguments)
            if process is not None:
                time.sleep(0.35)
                code = process.poll()
                if code not in (None, 0):
                    return {
                        "ok": False,
                        "message": (
                            f"'{name}' foi iniciado mas encerrou com código {code}. "
                            "Confira se o aplicativo está instalado corretamente."
                        ),
                        "display": f"Falha ao abrir {name}",
                    }
            opened = Path(str(value)).stem if str(value) else name
    except Exception as exc:
        return {
            "ok": False,
            "message": f"Não consegui abrir '{name}': {exc}",
            "display": f"Falha ao abrir {name}",
        }

    return {
        "ok": True,
        "message": f"'{opened}' foi aberto com sucesso.",
        "display": f"Abrindo {opened}",
    }


@tool(
    "list_installed_apps",
    "Lista os aplicativos instalados que possuem atalho no menu iniciar. "
    "Use quando não souber o nome exato de um app.",
    schema(
        {
            "filter": {
                "type": "string",
                "description": "Texto para filtrar a lista (opcional).",
            }
        }
    ),
    label="Listar aplicativos",
)
def list_installed_apps(filter: str = "") -> dict:
    query = _normalize(filter)
    names: list[str] = []
    seen: set[str] = set()

    for app in _start_apps():
        label = app["name"].strip()
        key = label.lower()
        if key and key not in seen:
            seen.add(key)
            names.append(label)

    for link in _shortcuts():
        label = link.stem.strip()
        key = label.lower()
        if key and key not in seen:
            seen.add(key)
            names.append(label)

    filtered = []
    for label in names:
        low = _normalize(label)
        if not low or _is_junk(low):
            continue
        if query and query not in low:
            continue
        filtered.append(label)

    ordered = sorted(filtered, key=str.lower)
    if not ordered:
        return {
            "ok": True,
            "message": "Nenhum aplicativo encontrado com esse filtro.",
            "display": "Nenhum app encontrado",
        }
    listed = ordered[:150]
    return {
        "ok": True,
        "message": "Aplicativos encontrados: " + "; ".join(listed),
        "apps": listed,
        "display": f"{len(listed)} apps encontrados",
    }


def _app_keywords(name: str) -> set[str]:
    key = _normalize(name)
    keywords = {key} if key else set()
    alias = ALIASES.get(key)
    alias_stem = ""
    if alias and not alias.startswith("@") and not _is_uri(alias):
        alias_stem = _normalize(Path(alias).stem)
        keywords.add(alias_stem)
    for candidate in (key, alias_stem):
        if candidate:
            keywords.update(_PROCESS_HINTS.get(candidate, ()))
    return {word for word in keywords if word}


_UWP_WINDOW_CLASSES = {
    "ApplicationFrameWindow",
    "Windows.UI.Core.CoreWindow",
    "WinUIDesktopWin32WindowClass",
}
_EXPLORER_KEYS = {
    "explorer",
    "explorador",
    "explorador de arquivos",
    "arquivos",
    "file explorer",
    "windows explorer",
}


def _enumerate_windows() -> list[dict]:
    """Lista janelas visíveis de nível superior com título, classe e PID."""
    if os.name != "nt":
        return []
    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    windows: list[dict] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        title = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, title, length + 1)
        window_class = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, window_class, 256)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, byref(pid))
        windows.append(
            {
                "hwnd": hwnd,
                "pid": pid.value,
                "title": _normalize(title.value),
                "class": window_class.value,
            }
        )
        return True

    try:
        user32.EnumWindows(callback, 0)
    except Exception:
        return windows
    return windows


def _is_explorer_window(info: dict) -> bool:
    return info["class"] in ("CabinetWClass", "ExploreWClass")


def _close_windows(processes: list, keywords: set[str], explorer: bool = False) -> int:
    """Fecha janelas dos processos encontrados e janelas de apps da Store pelo título."""
    if os.name != "nt":
        return 0
    pids = {proc.pid for proc in processes}
    own_pid = os.getpid()
    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    closed = 0
    for info in _enumerate_windows():
        if info["pid"] == own_pid:
            continue
        by_pid = info["pid"] in pids
        by_title = (not pids or info["class"] in _UWP_WINDOW_CLASSES) and any(
            word in info["title"] for word in keywords
        )
        by_explorer = explorer and _is_explorer_window(info)
        if not (by_pid or by_title or by_explorer):
            continue
        try:
            user32.PostMessageW(info["hwnd"], WM_CLOSE, 0, 0)
            closed += 1
        except Exception:
            continue
    return closed


def _open_window_pids(processes: list) -> set[int]:
    pids = {proc.pid for proc in processes}
    return {info["pid"] for info in _enumerate_windows() if info["pid"] in pids}


def _matching_processes(keywords: set[str]) -> list:
    try:
        import psutil
    except Exception:
        return []

    found = []
    own_pid = os.getpid()
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            if proc.pid == own_pid:
                continue
            name = _normalize(proc.info.get("name") or "")
            if not name:
                continue
            stem = Path(name).stem
            if stem in _PROTECTED_PROCESSES:
                continue
            if any(word in stem or word in name for word in keywords):
                found.append(proc)
        except Exception:
            continue
    return found


@tool(
    "close_app",
    "Fecha um aplicativo aberto pelo nome do processo ou pelo título da janela.",
    schema(
        {
            "app_name": {
                "type": "string",
                "description": "Nome do processo ou parte do título da janela. Ex: 'chrome', 'notepad'.",
            }
        },
        ["app_name"],
    ),
    requires_approval=True,
    label="Fechar aplicativo",
)
def close_app(app_name: str) -> dict:
    name = _clean_query(app_name)
    if not name:
        return {"ok": False, "message": "Informe o nome do aplicativo.", "display": "Nenhum app informado"}

    keywords = _app_keywords(name)
    if not keywords:
        return {"ok": False, "message": "Nome de aplicativo inválido.", "display": "Nome inválido"}

    explorer = _normalize(name) in _EXPLORER_KEYS
    processes = _matching_processes(keywords)
    windows_closed = _close_windows(processes, keywords, explorer=explorer)

    if not processes and not windows_closed:
        return {
            "ok": False,
            "message": f"Nenhum processo ou janela aberto com o nome '{app_name}'.",
            "display": f"{app_name} não está aberto",
        }

    # Dá um tempo para o app fechar sozinho antes de forçar.
    deadline = time.time() + 2.0
    while processes and time.time() < deadline:
        processes = [proc for proc in processes if proc.is_running()]
        if not processes:
            break
        time.sleep(0.15)

    forced = 0
    skipped = 0
    if processes and _open_window_pids(processes):
        # Ainda há janela aberta (ex: diálogo "Salvar alterações?"):
        # não encerra à força para não perder o trabalho do usuário.
        skipped = len(processes)
    else:
        for proc in processes:
            try:
                proc.kill()
                forced += 1
            except Exception:
                continue

    details = []
    if windows_closed:
        details.append(f"{windows_closed} janela(s) fechada(s)")
    if forced:
        details.append(f"{forced} processo(s) encerrado(s)")
    if skipped:
        details.append(f"{skipped} processo(s) aguardando confirmação na tela")
    summary = " e ".join(details) or "ação concluída"

    return {
        "ok": True,
        "message": f"'{app_name}' fechado ({summary}).",
        "display": f"Fechando {app_name}",
    }


@tool(
    "open_folder",
    "Abre uma pasta no Explorador de Arquivos do Windows.",
    schema(
        {
            "path": {
                "type": "string",
                "description": "Caminho da pasta ou atalho: desktop, documentos, downloads, imagens.",
            }
        },
        ["path"],
    ),
    label="Abrir pasta",
)
def open_folder(path: str) -> dict:
    from .files import resolve_folder

    try:
        folder = resolve_folder(path)
    except Exception as exc:
        return {"ok": False, "message": str(exc), "display": "Pasta inválida"}

    if not folder.exists():
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except Exception:
            return {
                "ok": False,
                "message": f"A pasta não existe: {folder}",
                "display": "Pasta não encontrada",
            }

    try:
        subprocess.Popen(["explorer.exe", str(folder)], close_fds=True)
    except Exception as exc:
        return {"ok": False, "message": f"Erro ao abrir pasta: {exc}", "display": "Falha ao abrir pasta"}

    return {"ok": True, "message": f"Pasta aberta: {folder}", "display": f"Abrindo {folder.name}"}
