"""Ponte com a parte nativa Android do Jarvis.

Duas vias complementarys:
1. ``page._invoke_method`` → controlador ``JarvisNative`` (Dart) → MethodChannel
   ``jarvis/native`` (MainActivity.kt). É síncrona e devolve JSON: usada para
   escanear apps instalados (com pacote, rótulo e componente de lançamento),
   abrir apps pelo componente exato e abrir telas de Permissões.
2. ``page.launch_url("jarvis://bridge?action=...")`` → JarvisBridgeActivity.
   Usada como fallback quando o canal síncrono não está disponível.

Fora do Android (testes/desktop) todas as operações são inofensivas.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

logger = logging.getLogger(__name__)


def _guess_android() -> bool:
    """Heurística leve: rodando no build Android do Flet."""
    try:
        if Path("/system/build.prop").exists():
            return True
        import sys  # noqa: PLC0415

        return "android" in sys.platform
    except Exception:
        return False


_IS_ANDROID = _guess_android()
_native_control: Any = None


def is_android() -> bool:
    """True quando rodando no build Android do Flet."""
    return _IS_ANDROID


def set_native_control(control: Any) -> None:
    """Registra o controle Flet ``JarvisNative`` criado pela interface."""
    global _native_control
    _native_control = control


def native_available() -> bool:
    """True se o controle nativo síncrono estiver conectado ao Android."""
    control = _native_control
    page = getattr(control, "page", None) if control is not None else None
    return bool(page is not None and getattr(page, "_invoke_method", None))


def invoke_native(
    method: str,
    arguments: dict[str, str] | None = None,
    wait_timeout: float = 8.0,
) -> dict[str, Any] | None:
    """Chama um método do MethodChannel nativo e devolve o JSON parseado.

    Bloqueia a thread atual esperando a resposta (não chame no event loop do
    asyncio; use ``asyncio.to_thread``).
    """
    control = _native_control
    page = getattr(control, "page", None) if control is not None else None
    invoke = getattr(page, "_invoke_method", None)
    control_id = getattr(control, "id", None)
    if invoke is None or not control_id:
        return None
    try:
        raw = invoke(
            method,
            arguments or {},
            control_id=control_id,
            wait_for_result=True,
            wait_timeout=wait_timeout,
        )
        if not raw:
            return None
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except Exception:
        logger.debug("Falha ao chamar MethodChannel nativo %s", method, exc_info=True)
        return None


def bridge_url(
    action: str,
    package: str | None = None,
    params: dict[str, str | int] | None = None,
) -> str:
    """Monta a URL jarvis://bridge para a ponte nativa de fallback."""
    values: dict[str, str | int] = {"action": action}
    if package:
        values["package"] = package
    if params:
        values.update(params)
    return f"jarvis://bridge?{urlencode(values)}"


def launch_bridge(
    action: str,
    package: str | None = None,
    page: Any = None,
    params: dict[str, str | int] | None = None,
) -> bool:
    """Chama a ponte nativa via page.launch_url. Retorna True se enviou."""
    if page is None:
        # Ferramentas chamam launch_bridge sem page; usa a página registrada no runtime.
        try:
            from .runtime import runtime  # noqa: PLC0415

            page = runtime.page
        except Exception:
            return False
    if page is None or getattr(page, "launch_url", None) is None:
        return False
    url = bridge_url(action, package, params)
    # Tenta primeiro com _blank (abre fora do app), depois sem (fallback do Flet).
    for web_window_name in ("_blank", None):
        try:
            args = {"url": url}
            if web_window_name:
                args["web_window_name"] = web_window_name
            page.launch_url(**args)
            return True
        except Exception:
            logger.debug("Falha ao chamar ponte nativa %s (%s)", action, web_window_name, exc_info=True)
    return False


def _data_dir() -> Path | None:
    """Diretório de dados privado do app (mesmo filesDir do Kotlin)."""
    for env in ("JARVIS_MOBILE_ROOT", "FLET_APP_STORAGE_DATA", "ANDROID_APP_PATH"):
        value = os.getenv(env)
        if value:
            return Path(value)
    if _IS_ANDROID:
        return Path("/data/user/0/com.jarvis.app/files")
    return None


def installed_apps_path() -> Path | None:
    """Caminho do installed_apps.json gravado pelo scan nativo."""
    base = _data_dir()
    return (base / "installed_apps.json") if base is not None else None


def _full_apps_path() -> Path | None:
    base = _data_dir()
    return (base / "installed_apps_full.json") if base is not None else None


def read_installed_apps() -> dict[str, str]:
    """Lê {pacote: nome amigável} do scan nativo (ou vazio)."""
    path = installed_apps_path()
    if path is None or not path.exists():
        return {}
    try:
        data: dict[str, str] = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or " = " not in line:
                continue
            pkg, _, label = line.partition(" = ")
            pkg, label = pkg.strip(), label.strip()
            if pkg and label:
                data[pkg] = label
        return data
    except Exception:
        logger.debug("Falha ao ler installed_apps.json", exc_info=True)
        return {}


def read_app_components() -> dict[str, dict[str, str]]:
    """Lê {pacote: {label, activity, component}} gravado pelo scan nativo."""
    path = _full_apps_path()
    if path is None or not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        logger.debug("Falha ao ler installed_apps_full.json", exc_info=True)
        return {}


def read_app_component(package: str) -> str:
    """Devolve o componente de lançamento (pkg/classe) salvo no scan."""
    return str(read_app_components().get(package, {}).get("component") or "")


def scan_installed_apps(page: Any = None) -> list[dict[str, str]] | None:
    """Escaneia apps instalados via ponte nativa (jarvis://bridge?action=scan).

    A JarvisBridgeActivity grava o installed_apps.json de forma assíncrona, então
    aguarda até 5 segundos tentando ler o arquivo após disparar o scan.
    Devolve None quando não foi possível completar.
    """
    import time as _time

    # Tenta o canal nativo síncrono primeiro (se houver controle registrado).
    response = invoke_native("scan", wait_timeout=5.0)
    if response and response.get("ok"):
        apps = [
            {
                "package": str(item.get("package") or ""),
                "label": str(item.get("label") or item.get("package") or ""),
                "activity": str(item.get("activity") or ""),
                "component": str(item.get("component") or ""),
            }
            for item in (response.get("apps") or [])
            if isinstance(item, dict) and item.get("package")
        ]
        _save_scanned_apps(apps)
        return apps

    # Fallback: dispara via URL bridge e espera o arquivo ser gravado.
    if not launch_bridge("scan", page=page):
        return None

    path = installed_apps_path()
    if path is None:
        return None
    deadline = _time.monotonic() + 8.0
    while _time.monotonic() < deadline:
        if path and path.exists():
            break
        _time.sleep(0.5)

    if path and path.exists():
        # Lê o arquivo gravado e normaliza para lista.
        apps_map = read_installed_apps()
        if apps_map:
            apps = [
                {
                    "package": pkg,
                    "label": label,
                    "activity": "",
                    "component": read_app_component(pkg) or "",
                }
                for pkg, label in apps_map.items()
            ]
            _save_scanned_apps(apps)
            return apps
    return None


def _save_scanned_apps(apps: list[dict[str, str]]) -> None:
    base = _data_dir()
    if base is None:
        return
    try:
        base.mkdir(parents=True, exist_ok=True)
        full = {item["package"]: item for item in apps}
        (base / "installed_apps_full.json").write_text(
            json.dumps(full, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        lines = ["# Apps instalados no celular (scan nativo)", "# Formato: pacote = nome amigável", ""]
        lines.extend(f"{item['package']} = {item['label']}" for item in apps)
        (base / "installed_apps.json").write_text("\n".join(lines), encoding="utf-8")
    except OSError:
        logger.debug("Falha ao gravar catálogo de apps escaneados", exc_info=True)


def native_open_app(package: str, page: Any = None) -> bool:
    """Abre o app pela ponte nativa (componente salvo no scan ou pacote direto)."""
    return launch_bridge("open", package, page=page)


def native_open_settings(package: str = "com.jarvis.app", page: Any = None) -> bool:
    return launch_bridge("settings", package=package, page=page)


def start_foreground_service(page: Any = None) -> bool:
    """Mantém o Jarvis vivo em segundo plano (serviço em primeiro plano)."""
    return launch_bridge("start_service", page=page)


def stop_foreground_service(page: Any = None) -> bool:
    return launch_bridge("stop_service", page=page)


def schedule_alarm(seconds: int, message: str, page: Any = None) -> bool:
    """Agenda um lembrete nativo que dispara mesmo em segundo plano."""
    return launch_bridge(
        "alarm",
        page=page,
        params={"seconds": max(1, min(int(seconds), 86400)), "message": message[:300]},
    )


def open_app_settings(package: str = "com.jarvis.app", page: Any = None) -> bool:
    """Abre a tela de Permissões do sistema para o pacote informado."""
    return native_open_settings(package, page=page)


def find_camera_package(apps: dict[str, str] | None = None) -> str | None:
    """Localiza o pacote da câmera no catálogo escaneado."""
    apps = read_installed_apps() if apps is None else apps
    for package, label in apps.items():
        text = f"{package} {label}".lower()
        if "camera" in text or "câmera" in text:
            return package
    return None


__all__ = [
    "is_android", "set_native_control", "native_available", "invoke_native",
    "bridge_url", "launch_bridge", "installed_apps_path", "read_installed_apps",
    "read_app_components", "read_app_component", "scan_installed_apps",
    "native_open_app", "native_open_settings", "start_foreground_service",
    "stop_foreground_service", "schedule_alarm", "open_app_settings",
    "find_camera_package",
]
