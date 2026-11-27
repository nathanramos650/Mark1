"""Ferramentas do sistema: informações, comandos, captura de tela, mídia e energia."""

from __future__ import annotations

import ctypes
import os
import platform
import re
import subprocess
import threading
import time
import unicodedata
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

from .base import schema, tool

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _ps(script: str, timeout: int = 60, stdin_text: str | None = None) -> tuple[int, str, str]:
    """Executa um script PowerShell e devolve (código, stdout, stderr)."""
    preamble = (
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
        "[Console]::InputEncoding=[Text.Encoding]::UTF8; "
        "$ErrorActionPreference='Stop'; "
    )
    try:
        completed = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                preamble + script,
            ],
            input=stdin_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        return 124, "", "O comando excedeu o tempo limite."
    except Exception as exc:
        return 1, "", str(exc)
    return completed.returncode, (completed.stdout or "").strip(), (completed.stderr or "").strip()


def _fmt_datetime(moment: datetime) -> str:
    weekdays = [
        "segunda-feira",
        "terça-feira",
        "quarta-feira",
        "quinta-feira",
        "sexta-feira",
        "sábado",
        "domingo",
    ]
    return f"{moment:%d/%m/%Y %H:%M} ({weekdays[moment.weekday()]})"


@tool(
    "get_datetime",
    "Retorna a data e hora atuais do computador.",
    schema({}),
    label="Data e hora",
)
def get_datetime() -> dict:
    now = datetime.now()
    return {
        "ok": True,
        "message": f"Agora: {_fmt_datetime(now)}",
        "display": f"{now:%d/%m/%Y %H:%M}",
    }


@tool(
    "get_system_info",
    "Mostra informações do computador: data/hora, usuário, Windows, CPU, "
    "memória, disco livre e bateria.",
    schema({}),
    label="Informações do PC",
)
def get_system_info() -> dict:
    lines = [f"Data e hora: {_fmt_datetime(datetime.now())}"]
    lines.append(f"Usuário: {os.getenv('USERNAME', '?')}")
    lines.append(f"Computador: {platform.node()}")
    lines.append(f"Sistema: {platform.system()} {platform.release()} ({platform.version()})")
    lines.append(f"Processador: {platform.processor() or 'desconhecido'}")

    try:
        import psutil

        cpu = psutil.cpu_percent(interval=0.3)
        memory = psutil.virtual_memory()
        lines.append(f"CPU em uso: {cpu:.0f}%")
        lines.append(f"Memória: {memory.used / 1e9:.1f} GB de {memory.total / 1e9:.1f} GB ({memory.percent:.0f}%)")
        battery = psutil.sensors_battery()
        if battery is not None:
            state = "carregando" if battery.power_plugged else "na bateria"
            lines.append(f"Bateria: {battery.percent:.0f}% ({state})")
    except Exception:
        pass

    try:
        import shutil

        free = shutil.disk_usage(Path.home())
        lines.append(f"Disco livre (C:): {free.free / 1e9:.1f} GB de {free.total / 1e9:.1f} GB")
    except Exception:
        pass

    return {
        "ok": True,
        "message": "\n".join(lines),
        "display": "Informações do computador",
    }


@tool(
    "run_command",
    "Executa um comando no PowerShell do Windows. Use para tarefas que "
    "nenhuma outra ferramenta cobre (ex: listar processos, criar zip, consultar rede).",
    schema(
        {
            "command": {
                "type": "string",
                "description": "Comando PowerShell completo a executar.",
            }
        },
        ["command"],
    ),
    requires_approval=True,
    label="Executar comando",
)
def run_command(command: str) -> dict:
    script = (command or "").strip()
    if not script:
        return {"ok": False, "message": "Nenhum comando informado.", "display": "Comando vazio"}

    code, out, err = _ps(script, timeout=120)
    if code == 124:
        return {"ok": False, "message": "O comando demorou mais de 2 minutos e foi interrompido.", "display": "Tempo esgotado"}

    if code != 0:
        detail = (err or out or "sem detalhes").strip()
        return {
            "ok": False,
            "message": f"O comando falhou (código {code}):\n{detail[:3000]}",
            "display": "Comando falhou",
        }

    output = out or "(comando executado sem saída)"
    return {
        "ok": True,
        "message": f"Saída do comando:\n{output[:4000]}",
        "display": "Comando executado",
    }


@tool(
    "take_screenshot",
    "Tira uma captura de tela e salva como PNG na pasta Imagens\\Jarvis.",
    schema(
        {
            "filename": {
                "type": "string",
                "description": "Nome do arquivo (opcional).",
            }
        }
    ),
    label="Captura de tela",
)
def take_screenshot(filename: str = "") -> dict:
    from .files import _ensure_writable, _safe_name, resolve_folder

    folder = resolve_folder("imagens") / "Jarvis"
    folder.mkdir(parents=True, exist_ok=True)
    name = _safe_name(filename or f"captura_{datetime.now():%Y%m%d_%H%M%S}")
    if not name.lower().endswith(".png"):
        name += ".png"
    path = folder / name
    _ensure_writable(path)

    escaped = str(path).replace("'", "''")
    script = r"""
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
try {
  Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; public static class JarvisDpi { [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr value); }'
} catch {}
try { [JarvisDpi]::SetProcessDpiAwarenessContext([IntPtr](-4)) | Out-Null } catch {}
$bounds = [System.Windows.Forms.SystemInformation]::VirtualScreen
$bmp = New-Object System.Drawing.Bitmap $bounds.Width, $bounds.Height
$graphics = [System.Drawing.Graphics]::FromImage($bmp)
$graphics.CopyFromScreen($bounds.Left, $bounds.Top, 0, 0, $bounds.Size)
$bmp.Save('__PATH__', [System.Drawing.Imaging.ImageFormat]::Png)
$graphics.Dispose()
$bmp.Dispose()
Write-Output 'OK'
""".replace("__PATH__", escaped)
    code, out, err = _ps(script, timeout=40)
    if code != 0 or not path.exists():
        return {
            "ok": False,
            "message": f"Não consegui capturar a tela: {err or out}",
            "display": "Falha na captura",
        }
    return {
        "ok": True,
        "message": f"Captura salva em {path}",
        "path": str(path),
        "display": "Captura de tela salva",
    }


@tool(
    "clipboard_set",
    "Copia um texto para a área de transferência.",
    schema({"text": {"type": "string", "description": "Texto a copiar."}}, ["text"]),
    label="Copiar texto",
)
def clipboard_set(text: str) -> dict:
    code, out, err = _ps("$t=[Console]::In.ReadToEnd(); Set-Clipboard -Value $t; 'OK'", stdin_text=text or "")
    if code != 0:
        return {"ok": False, "message": f"Erro ao copiar: {err}", "display": "Falha ao copiar"}
    return {"ok": True, "message": "Texto copiado para a área de transferência.", "display": "Texto copiado"}


@tool(
    "clipboard_get",
    "Lê o conteúdo atual da área de transferência (texto, arquivos ou imagem).",
    schema({}),
    label="Ler área de transferência",
)
def clipboard_get() -> dict:
    script = r"""
$out = @()
try {
  $text = Get-Clipboard -TextFormatType Text -Raw -ErrorAction Stop
  if ($text) { $out += $text }
} catch {}
if ($out.Count -eq 0) {
  try {
    $files = Get-Clipboard -Format FileDropList -ErrorAction Stop
    if ($files) { $out += ('Arquivos: ' + (($files | ForEach-Object { $_.FullName }) -join '; ')) }
  } catch {}
}
if ($out.Count -eq 0) {
  try {
    $image = Get-Clipboard -Format Image -ErrorAction Stop
    if ($image) { $out += ('Imagem copiada: ' + $image.Width + 'x' + $image.Height) }
  } catch {}
}
if ($out.Count -eq 0) { 'VAZIO' } else { $out -join "`n" }
"""
    code, out, err = _ps(script)
    if code != 0:
        return {"ok": False, "message": f"Erro ao ler: {err or out}", "display": "Falha ao ler"}
    text = (out or "").strip()
    if not text or text == "VAZIO":
        return {
            "ok": True,
            "message": "A área de transferência está vazia ou contém um formato não suportado.",
            "display": "Área de transferência vazia",
        }
    text = text[:8000]
    return {
        "ok": True,
        "message": f"Conteúdo da área de transferência:\n{text}",
        "display": "Área de transferência lida",
    }


# ---------------------------------------------------------------------------
# Áudio e mídia (SendInput + Core Audio, sem dependências extras)
# ---------------------------------------------------------------------------

def _normalize_action(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"[\s\-/]+", "_", text.lower()).strip("_")


_MEDIA_ACTIONS = {
    "play_pause": "play_pause",
    "playpause": "play_pause",
    "play": "play_pause",
    "pause": "play_pause",
    "tocar": "play_pause",
    "pausar": "play_pause",
    "retomar": "play_pause",
    "toggle": "play_pause",
    "next": "next",
    "proxima": "next",
    "proximo": "next",
    "avancar": "next",
    "skip": "next",
    "proxima_faixa": "next",
    "previous": "previous",
    "prev": "previous",
    "anterior": "previous",
    "voltar": "previous",
    "faixa_anterior": "previous",
    "stop": "stop",
    "parar": "stop",
    "mute": "mute",
    "mudo": "mute",
    "silenciar": "mute",
    "silencio": "mute",
    "unmute": "unmute",
    "dessilenciar": "unmute",
    "ativar_som": "unmute",
    "toggle_mute": "toggle_mute",
    "alternar_mudo": "toggle_mute",
    "volume_up": "volume_up",
    "aumentar_volume": "volume_up",
    "subir_volume": "volume_up",
    "volume_mais": "volume_up",
    "volume_down": "volume_down",
    "diminuir_volume": "volume_down",
    "abaixar_volume": "volume_down",
    "volume_menos": "volume_down",
    "volume_set": "volume_set",
    "set_volume": "volume_set",
    "definir_volume": "volume_set",
    "ajustar_volume": "volume_set",
    "status": "status",
    "info": "status",
    "volume": "status",
}

_VK_MEDIA = {
    "play_pause": 0xB3,
    "next": 0xB0,
    "previous": 0xB1,
    "stop": 0xB2,
    "mute": 0xAD,
    "volume_up": 0xAF,
    "volume_down": 0xAE,
}

_MEDIA_LABELS = {
    "play_pause": "Reproduzir/Pausar",
    "next": "Próxima faixa",
    "previous": "Faixa anterior",
    "stop": "Parar",
    "mute": "Mudo ativado",
    "unmute": "Som ativado",
    "toggle_mute": "Mudo alternado",
    "volume_up": "Volume aumentado",
    "volume_down": "Volume diminuído",
    "volume_set": "Volume definido",
    "status": "Status do volume",
}

_KEYEVENTF_EXTENDEDKEY = 0x0001
_KEYEVENTF_KEYUP = 0x0002
_INPUT_KEYBOARD = 1


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [
        ("ki", _KEYBDINPUT),
        ("mi", _MOUSEINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _INPUTUNION)]


def _send_media_key(vk: int) -> bool:
    """Envia uma tecla de mídia como tecla estendida (mais compatível)."""
    if os.name != "nt":
        return False
    try:
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        strokes = (_INPUT * 2)()
        for index, flags in enumerate(
            (_KEYEVENTF_EXTENDEDKEY, _KEYEVENTF_EXTENDEDKEY | _KEYEVENTF_KEYUP)
        ):
            strokes[index].type = _INPUT_KEYBOARD
            strokes[index].union.ki.wVk = vk
            strokes[index].union.ki.wScan = 0
            strokes[index].union.ki.dwFlags = flags
            strokes[index].union.ki.time = 0
            strokes[index].union.ki.dwExtraInfo = 0
        sent = user32.SendInput(2, ctypes.byref(strokes), ctypes.sizeof(_INPUT))
        return sent == 2
    except Exception:
        return False


def _fallback_key(vk: int) -> None:
    try:
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, _KEYEVENTF_KEYUP, 0)
    except Exception:
        pass


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _guid(text: str) -> _GUID:
    import uuid

    value = uuid.UUID(text)
    result = _GUID()
    result.Data1 = value.time_low
    result.Data2 = value.time_mid
    result.Data3 = value.time_hi_version
    result.Data4[:] = value.bytes[8:]
    return result


_CLSID_MMDEVICE_ENUMERATOR = _guid("BCDE0395-E52F-467C-8E3D-C4579291692E")
_IID_IMMDEVICE_ENUMERATOR = _guid("A95664D2-9614-4F35-A746-DE8DB63617E6")
_IID_IAUDIO_ENDPOINT_VOLUME = _guid("5CDF2C82-841E-4546-9722-0CF74078229A")


class _IUnknown(ctypes.Structure):
    pass


_IUnknown._fields_ = [("lpVtbl", ctypes.POINTER(ctypes.c_void_p))]


def _com_call(obj, index: int, restype, argtypes, *args):
    address = ctypes.cast(obj.contents.lpVtbl, ctypes.POINTER(ctypes.c_void_p))[index]
    function = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(address)
    return function(obj, *args)


class _AudioVolume:
    """Controla o volume padrão do Windows via Core Audio (COM)."""

    def __init__(self) -> None:
        self._pointers: list = []
        self._volume = None
        self._coinit = False

    def open(self) -> bool:
        if os.name != "nt":
            return False
        try:
            ole32 = ctypes.WinDLL("ole32")
            ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
            ole32.CoInitializeEx.restype = ctypes.c_long
            ole32.CoCreateInstance.argtypes = [
                ctypes.POINTER(_GUID),
                ctypes.c_void_p,
                wintypes.DWORD,
                ctypes.POINTER(_GUID),
                ctypes.POINTER(ctypes.c_void_p),
            ]
            ole32.CoCreateInstance.restype = ctypes.c_long

            hr = ole32.CoInitializeEx(None, 0)
            self._coinit = hr in (0, 1)

            enumerator_ptr = ctypes.c_void_p()
            hr = ole32.CoCreateInstance(
                ctypes.byref(_CLSID_MMDEVICE_ENUMERATOR),
                None,
                1,
                ctypes.byref(_IID_IMMDEVICE_ENUMERATOR),
                ctypes.byref(enumerator_ptr),
            )
            if hr not in (0, 1) or not enumerator_ptr:
                raise OSError("não foi possível abrir o mixer do Windows")
            enumerator = ctypes.cast(enumerator_ptr, ctypes.POINTER(_IUnknown))
            self._pointers.append(enumerator)

            device_ptr = ctypes.c_void_p()
            hr = _com_call(
                enumerator,
                4,
                ctypes.c_long,
                [ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)],
                0,
                1,
                ctypes.byref(device_ptr),
            )
            if hr not in (0, 1) or not device_ptr:
                raise OSError("nenhum dispositivo de saída de áudio encontrado")
            device = ctypes.cast(device_ptr, ctypes.POINTER(_IUnknown))
            self._pointers.append(device)

            volume_ptr = ctypes.c_void_p()
            hr = _com_call(
                device,
                3,
                ctypes.c_long,
                [
                    ctypes.POINTER(_GUID),
                    wintypes.DWORD,
                    ctypes.c_void_p,
                    ctypes.POINTER(ctypes.c_void_p),
                ],
                ctypes.byref(_IID_IAUDIO_ENDPOINT_VOLUME),
                23,
                None,
                ctypes.byref(volume_ptr),
            )
            if hr not in (0, 1) or not volume_ptr:
                raise OSError("controle de volume indisponível")
            volume = ctypes.cast(volume_ptr, ctypes.POINTER(_IUnknown))
            self._pointers.append(volume)
            self._volume = volume
            return True
        except Exception:
            self.close()
            return False

    def close(self) -> None:
        for pointer in reversed(self._pointers):
            try:
                _com_call(pointer, 2, ctypes.c_ulong, [])
            except Exception:
                pass
        self._pointers.clear()
        self._volume = None
        if self._coinit:
            try:
                ctypes.WinDLL("ole32").CoUninitialize()
            except Exception:
                pass
            self._coinit = False

    def state(self) -> tuple[int, bool] | None:
        if self._volume is None:
            return None
        try:
            level = ctypes.c_float()
            hr = _com_call(
                self._volume,
                9,
                ctypes.c_long,
                [ctypes.POINTER(ctypes.c_float)],
                ctypes.byref(level),
            )
            if hr != 0:
                return None
            muted = wintypes.BOOL()
            hr = _com_call(
                self._volume,
                15,
                ctypes.c_long,
                [ctypes.POINTER(wintypes.BOOL)],
                ctypes.byref(muted),
            )
            percent = max(0, min(100, int(round(level.value * 100))))
            return percent, bool(muted.value) if hr == 0 else False
        except Exception:
            return None

    def set_level(self, percent: int) -> bool:
        if self._volume is None:
            return False
        try:
            scalar = max(0.0, min(1.0, percent / 100.0))
            hr = _com_call(
                self._volume,
                7,
                ctypes.c_long,
                [ctypes.c_float, ctypes.POINTER(_GUID)],
                ctypes.c_float(scalar),
                None,
            )
            return hr == 0
        except Exception:
            return False

    def step(self, up: bool, times: int) -> bool:
        if self._volume is None:
            return False
        index = 17 if up else 18
        ok = True
        try:
            for _ in range(max(1, min(times, 50))):
                hr = _com_call(
                    self._volume,
                    index,
                    ctypes.c_long,
                    [ctypes.POINTER(_GUID)],
                    None,
                )
                ok = ok and hr == 0
                time.sleep(0.04)
        except Exception:
            return False
        return ok

    def set_mute(self, mute: bool) -> bool:
        if self._volume is None:
            return False
        try:
            hr = _com_call(
                self._volume,
                14,
                ctypes.c_long,
                [wintypes.BOOL, ctypes.POINTER(_GUID)],
                wintypes.BOOL(1 if mute else 0),
                None,
            )
            return hr == 0
        except Exception:
            return False


def _volume_state() -> tuple[int, bool] | None:
    audio = _AudioVolume()
    if not audio.open():
        return None
    try:
        return audio.state()
    finally:
        audio.close()


def _volume_summary(state: tuple[int, bool] | None) -> str:
    if state is None:
        return ""
    percent, muted = state
    return f" Volume atual: {percent}%" + (" (mudo)." if muted else ".")


@tool(
    "media_control",
    "Controla mídia e volume do Windows: play/pause, próximo, anterior, parar, "
    "mudo, aumentar/diminuir volume, definir volume em % e consultar o volume atual.",
    schema(
        {
            "action": {
                "type": "string",
                "description": (
                    "Ação: play_pause, next, prev, stop, mute, unmute, toggle_mute, "
                    "volume_up, volume_down, volume_set, status."
                ),
                "enum": [
                    "play_pause",
                    "next",
                    "prev",
                    "previous",
                    "stop",
                    "mute",
                    "unmute",
                    "toggle_mute",
                    "volume_up",
                    "volume_down",
                    "volume_set",
                    "status",
                ],
            },
            "times": {
                "type": "integer",
                "description": "Quantas vezes repetir o passo de volume (padrão 1).",
            },
            "level": {
                "type": "integer",
                "description": "Volume em porcentagem (0 a 100). Use apenas com volume_set.",
            },
        },
        ["action"],
    ),
    label="Controle de mídia",
)
def media_control(action: str, times: int = 1, level: int | None = None) -> dict:
    act = _MEDIA_ACTIONS.get(_normalize_action(action))
    if not act:
        valid = ", ".join(sorted(set(_MEDIA_ACTIONS.values())))
        return {
            "ok": False,
            "message": f"Ação '{action}' inválida. Use: {valid}.",
            "display": "Ação inválida",
        }

    repeat = max(1, min(int(times or 1), 50))

    if act == "status":
        state = _volume_state()
        if state is None:
            return {
                "ok": False,
                "message": "Não consegui ler o volume do Windows neste computador.",
                "display": "Volume indisponível",
            }
        percent, muted = state
        return {
            "ok": True,
            "message": f"Volume atual: {percent}%" + (" (mudo)." if muted else "."),
            "volume": percent,
            "muted": muted,
            "display": f"Volume: {percent}%",
        }

    if act in ("volume_up", "volume_down", "volume_set", "mute", "unmute", "toggle_mute"):
        audio = _AudioVolume()
        opened = audio.open()
        handled = False
        state: tuple[int, bool] | None = None
        try:
            if opened:
                if act == "volume_up":
                    handled = audio.step(True, repeat)
                elif act == "volume_down":
                    handled = audio.step(False, repeat)
                elif act == "volume_set":
                    if level is None:
                        return {
                            "ok": False,
                            "message": "Informe o nível desejado (level) entre 0 e 100.",
                            "display": "Volume não informado",
                        }
                    target = max(0, min(int(level), 100))
                    handled = audio.set_level(target)
                elif act == "mute":
                    handled = audio.set_mute(True)
                elif act == "unmute":
                    handled = audio.set_mute(False)
                elif act == "toggle_mute":
                    current = audio.state()
                    handled = bool(current) and audio.set_mute(not current[1])
                if handled:
                    state = audio.state()
        finally:
            audio.close()

        if handled:
            return {
                "ok": True,
                "message": _MEDIA_LABELS[act] + "." + _volume_summary(state),
                "volume": state[0] if state else None,
                "muted": state[1] if state else None,
                "display": f"Volume: {state[0]}%" if state else _MEDIA_LABELS[act],
            }

        # Sem Core Audio: usa as teclas de volume do Windows como reserva.
        if act in ("volume_up", "volume_down"):
            vk = _VK_MEDIA[act]
            for _ in range(repeat):
                if not _send_media_key(vk):
                    _fallback_key(vk)
                time.sleep(0.05)
            return {
                "ok": True,
                "message": _MEDIA_LABELS[act] + " (via teclas do sistema).",
                "display": _MEDIA_LABELS[act],
            }
        if act in ("mute", "unmute", "toggle_mute"):
            vk = _VK_MEDIA["mute"]
            if not _send_media_key(vk):
                _fallback_key(vk)
            return {
                "ok": True,
                "message": "Mudo alternado (via tecla do sistema).",
                "display": "Mudo alternado",
            }
        return {
            "ok": False,
            "message": "Não consegui ajustar o volume neste computador.",
            "display": "Falha no volume",
        }

    vk = _VK_MEDIA.get(act)
    if vk is None:
        return {
            "ok": False,
            "message": f"Ação '{action}' ainda não é suportada.",
            "display": "Ação não suportada",
        }
    for _ in range(repeat):
        if not _send_media_key(vk):
            _fallback_key(vk)
        time.sleep(0.06)
    return {
        "ok": True,
        "message": f"Ação de mídia executada: {_MEDIA_LABELS[act]}.",
        "display": _MEDIA_LABELS[act],
    }


@tool(
    "lock_screen",
    "Bloqueia a tela do computador (pede a senha para voltar).",
    schema({}),
    label="Bloquear tela",
)
def lock_screen() -> dict:
    try:
        ctypes.windll.user32.LockWorkStation()  # type: ignore[attr-defined]
    except Exception as exc:
        return {"ok": False, "message": f"Erro ao bloquear: {exc}", "display": "Falha ao bloquear"}
    return {"ok": True, "message": "Tela bloqueada.", "display": "Tela bloqueada"}


@tool(
    "shutdown_computer",
    "Desliga ou reinicia o computador. Sempre confirme com o usuário antes de usar.",
    schema(
        {
            "restart": {"type": "boolean", "description": "true para reiniciar, false para desligar."},
            "delay_seconds": {
                "type": "integer",
                "description": "Atraso em segundos (padrão 30, dá tempo de cancelar).",
            },
        }
    ),
    requires_approval=True,
    label="Desligar/Reiniciar PC",
)
def shutdown_computer(restart: bool = False, delay_seconds: int = 30) -> dict:
    delay = max(0, min(int(delay_seconds or 0), 3600))
    flag = "/r" if restart else "/s"
    code, out, err = _ps(f"shutdown {flag} /t {delay}", timeout=20)
    if code != 0:
        return {"ok": False, "message": f"Erro: {err or out}", "display": "Falha ao desligar"}
    action = "reiniciar" if restart else "desligar"
    return {
        "ok": True,
        "message": f"O computador vai {action} em {delay} segundos. Para cancelar, peça para cancelar o desligamento.",
        "display": f"{'Reiniciando' if restart else 'Desligando'} em {delay}s",
    }


@tool(
    "cancel_shutdown",
    "Cancela um desligamento ou reinício que já foi agendado.",
    schema({}),
    label="Cancelar desligamento",
)
def cancel_shutdown() -> dict:
    code, out, err = _ps("shutdown /a", timeout=15)
    if code != 0:
        detail = (err or out or "nenhum desligamento estava agendado").strip()
        return {
            "ok": False,
            "message": f"Não havia desligamento agendado para cancelar ({detail[:300]}).",
            "display": "Nada para cancelar",
        }
    return {
        "ok": True,
        "message": "Desligamento/reinício cancelado.",
        "display": "Desligamento cancelado",
    }


@tool(
    "set_brightness",
    "Ajusta o brilho da tela de notebooks e monitores compatíveis (0 a 100).",
    schema(
        {
            "level": {
                "type": "integer",
                "description": "Nível de brilho em porcentagem (0 a 100).",
            }
        },
        ["level"],
    ),
    label="Ajustar brilho",
)
def set_brightness(level: int = 50) -> dict:
    try:
        value = max(0, min(int(level), 100))
    except (TypeError, ValueError):
        return {"ok": False, "message": "Nível de brilho inválido.", "display": "Brilho inválido"}

    script = (
        "$monitors = Get-CimInstance -Namespace root/WMI "
        "-ClassName WmiMonitorBrightnessMethods -ErrorAction Stop; "
        "if (-not $monitors) { throw 'sem suporte a brilho' }; "
        f"$monitors | Invoke-CimMethod -MethodName WmiSetBrightness "
        f"-Arguments @{{Brightness=[byte]{value}; Timeout=1}} | Out-Null; "
        "'OK'"
    )
    code, out, err = _ps(script, timeout=30)
    if code != 0:
        return {
            "ok": False,
            "message": (
                "Este computador não permite ajustar o brilho por software "
                f"(monitor externo ou driver sem suporte). Detalhe: {(err or out)[:300]}"
            ),
            "display": "Brilho não suportado",
        }
    return {
        "ok": True,
        "message": f"Brilho ajustado para {value}%.",
        "display": f"Brilho: {value}%",
    }


@tool(
    "set_timer",
    "Cria um lembrete/temporizador. Depois do tempo, aparece uma janela de aviso do Jarvis.",
    schema(
        {
            "minutes": {"type": "number", "description": "Tempo em minutos (pode ser decimal)."},
            "message": {"type": "string", "description": "Mensagem do lembrete."},
        },
        ["minutes", "message"],
    ),
    label="Criar lembrete",
)
def set_timer(minutes: float, message: str) -> dict:
    try:
        total = float(minutes)
    except (TypeError, ValueError):
        return {"ok": False, "message": "Tempo inválido.", "display": "Tempo inválido"}
    if total <= 0 or total > 24 * 60:
        return {"ok": False, "message": "Escolha um tempo entre 1 minuto e 24 horas.", "display": "Tempo inválido"}

    text = (message or "Lembrete do Jarvis").strip()

    def worker() -> None:
        time.sleep(total * 60)
        try:
            ctypes.windll.user32.MessageBoxW(0, text, "Jarvis — Lembrete", 0x40)  # type: ignore[attr-defined]
            import winsound

            winsound.MessageBeep()
        except Exception:
            pass

    threading.Thread(target=worker, daemon=True).start()
    when = datetime.now().timestamp() + total * 60
    return {
        "ok": True,
        "message": f"Lembrete criado para {datetime.fromtimestamp(when):%H:%M}: {text}",
        "display": f"Lembrete em {total:g} min",
    }
