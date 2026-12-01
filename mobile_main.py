"""Ponto de entrada para o build Android: flet build apk --module-name mobile_main."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

# Importante: configurar ANTES de importar qualquer módulo do Jarvis.
os.environ["JARVIS_MOBILE"] = "1"


def _mobile_data_dir() -> Path:
    """Escolhe um diretório realmente gravável dentro do app no Android."""
    candidates: list[Path] = []
    for name in ("ANDROID_APP_PATH", "HOME", "TMPDIR", "TEMP"):
        value = os.getenv(name)
        if value:
            candidates.append(Path(value) / "JarvisMobile")
    candidates += [
        Path("/data/user/0/com.jarvis.app/files/JarvisMobile"),
        Path(tempfile.gettempdir()) / "JarvisMobile",
    ]
    for candidate in candidates:
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            probe = candidate / ".write_test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            return candidate
        except OSError:
            continue
    return Path(tempfile.gettempdir()) / "JarvisMobile"


os.environ["APPDATA"] = str(_mobile_data_dir())

import flet as ft  # noqa: E402

from jarvis_mobile import defaults_apply  # noqa: E402

defaults_apply.apply()  # chave Fish Audio e outros padrões injetados no build

from jarvis_mobile.app import main  # noqa: E402

__all__ = ["main"]

if __name__ == "__main__":
    assets = Path(__file__).resolve().parent / "assets"
    ft.app(target=main, assets_dir=str(assets) if assets.is_dir() else None)
