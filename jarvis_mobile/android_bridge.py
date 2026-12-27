"""Ponte com a Activity nativa Android do Jarvis.

Usa ``page.launch_url("jarvis://bridge?action=...")`` para falar com a
``JarvisBridgeActivity`` (Kotlin) injetada via template customizado de build
(``android_template/``). Funciona sem MethodChannel, sem Play Store e sem
``QUERY_ALL_PACKAGES``.

No Android:
- ``action=open&package=<pkg>``     abre o app pelo pacote real (resolve a
  câmera de qualquer fabricante e apps fora do catálogo fixo).
- ``action=scan``                   escaneia apps instalados (MAIN/LAUNCHER)
  e grava ``installed_apps.json`` no ``filesDir`` do app.
- ``action=settings&package=<pkg>`` abre a tela de Permissões do sistema.
- ``action=start_service`` / ``stop_service`` inicia/para o serviço em
  primeiro plano (mantém o Jarvis vivo em segundo plano).
- ``action=alarm&seconds=N&message=...`` agenda um lembrete nativo no
  AlarmManager, que dispara mesmo com o app em segundo plano ou tela bloqueada.

Fora do Android (testes/desktop) todas as operações são inofensivas.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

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


def is_android() -> bool:
    """True quando rodando no build Android do Flet."""
    return _IS_ANDROID


def bridge_url(
    action: str,
    package: str | None = None,
    params: dict[str, str | int] | None = None,
) -> str:
    """Monta a URL jarvis://bridge para a ponte nativa."""
    from urllib.parse import urlencode

    values: dict[str, str | int] = {"action": action}
    if package:
        values["package"] = package
    if params:
        values.update(params)
    return f"jarvis://bridge?{urlencode(values)}"


def installed_apps_path() -> Path | None:
    """Caminho do installed_apps.json gravado pela ponte nativa (filesDir)."""
    if not _IS_ANDROID:
        return None
    # filesDir do app: /data/user/0/com.jarvis.app/files (mesmo UID do Python).
    candidates = [
        Path("/data/user/0/com.jarvis.app/files/installed_apps.json"),
    ]
    # Em testes/desktop com JARVIS_MOBILE_ROOT, permite sobrescrever.
    root = os.getenv("JARVIS_MOBILE_ROOT")
    if root:
        candidates.insert(0, Path(root) / "installed_apps.json")
    for candidate in candidates:
        if candidate.exists():
            return candidate
    # Retorna o caminho padrão mesmo que ainda não exista, para gravar depois.
    return candidates[0]


def read_installed_apps() -> dict[str, str]:
    """Lê {pacote: nome amigável} do installed_apps.json (ou vazio)."""
    path = installed_apps_path()
    if path is None or not path.exists():
        return {}
    try:
        data: dict[str, str] = {}
        raw = path.read_text(encoding="utf-8")
        for line in raw.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or " = " not in line:
                continue
            pkg, _, label = line.partition(" = ")
            pkg = pkg.strip()
            label = label.strip()
            if pkg and label:
                data[pkg] = label
        return data
    except Exception:
        logger.debug("Falha ao ler installed_apps.json", exc_info=True)
        return {}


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
    try:
        page.launch_url(bridge_url(action, package, params), web_window_name="_blank")
        return True
    except Exception:
        logger.debug("Falha ao chamar ponte nativa %s", action, exc_info=True)
        return False


def start_foreground_service(page: Any = None) -> bool:
    """Mantém o Jarvis vivo em segundo plano (serviço em primeiro plano)."""
    return launch_bridge("start_service", page=page)


def stop_foreground_service(page: Any = None) -> bool:
    return launch_bridge("stop_service", page=page)


def open_app_settings(package: str = "com.jarvis.app", page: Any = None) -> bool:
    """Abre a tela de Permissões do sistema para o pacote informado."""
    return launch_bridge("settings", package=package, page=page)


def schedule_alarm(seconds: int, message: str, page: Any = None) -> bool:
    """Agenda um lembrete nativo que dispara mesmo em segundo plano."""
    return launch_bridge(
        "alarm",
        page=page,
        params={"seconds": max(1, min(int(seconds), 86400)), "message": message[:300]},
    )


def find_camera_package(apps: dict[str, str] | None = None) -> str | None:
    """Localiza o pacote da câmera no catálogo escaneado."""
    apps = read_installed_apps() if apps is None else apps
    for package, label in apps.items():
        text = f"{package} {label}".lower()
        if "camera" in text or "câmera" in text:
            return package
    return None


__all__ = [
    "bridge_url",
    "installed_apps_path",
    "read_installed_apps",
    "launch_bridge",
    "start_foreground_service",
    "stop_foreground_service",
    "open_app_settings",
    "schedule_alarm",
    "is_android",
    "find_camera_package",
]
