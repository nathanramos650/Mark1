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


def _setup_logging() -> None:
    """Grava erros em APPDATA/Jarvis/jarvis_mobile.log.

    Antes qualquer falha era engolida (a interface usa try/except silenciosos) e não havia
    onde ver o motivo no celular.
    """
    import logging
    import sys

    try:
        folder = Path(os.environ["APPDATA"]) / "Jarvis"
        folder.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(
            filename=str(folder / "jarvis_mobile.log"),
            level=logging.INFO,
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
            encoding="utf-8",
            force=True,
        )
    except Exception:
        logging.basicConfig(level=logging.INFO, force=True)

    def _hook(exc_type, exc, tb):  # noqa: ANN001
        logging.critical("Erro não tratado", exc_info=(exc_type, exc, tb))

    sys.excepthook = _hook


_setup_logging()

import flet as ft  # noqa: E402

from jarvis_mobile import defaults_apply  # noqa: E402

defaults_apply.apply()  # chave Fish Audio e outros padrões injetados no build

from jarvis_mobile.app import main  # noqa: E402

__all__ = ["main"]

if __name__ == "__main__":
    assets = Path(__file__).resolve().parent / "assets"
    ft.app(target=main, assets_dir=str(assets) if assets.is_dir() else None)
