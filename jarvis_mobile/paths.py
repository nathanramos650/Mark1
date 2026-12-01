"""Caminhos do Android (armazenamento compartilhado) e do espaço privado do app.

Em desktop, defina JARVIS_MOBILE_ROOT para apontar para uma pasta de teste.
"""

from __future__ import annotations

import os
import re
import unicodedata
from pathlib import Path

# Pastas do armazenamento compartilhado, relativas à raiz externa.
_ALIASES: dict[str, str] = {
    "downloads": "Download",
    "baixados": "Download",
    "documentos": "Documents",
    "imagens": "DCIM/Camera",
    "fotos": "DCIM/Camera",
    "camera": "DCIM/Camera",
    "pictures": "Pictures",
    "musicas": "Music",
    "músicas": "Music",
    "musica": "Music",
    "música": "Music",
    "videos": "Movies",
    "vídeos": "Movies",
    "filmes": "Movies",
    "app": "",
    "privado": "",
}

_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", text.lower()).strip()


def external_root() -> Path:
    """Raiz do armazenamento compartilhado (/storage/emulated/0 no Android)."""
    override = os.getenv("JARVIS_MOBILE_ROOT")
    if override:
        return Path(override).expanduser()
    return Path(os.getenv("EXTERNAL_STORAGE") or "/storage/emulated/0")


def private_root() -> Path:
    """Pasta privada do app (sempre gravável, não aparece na Galeria).

    no Android ``Path.home()`` costuma ser ``/`` (não gravável). Escolhe a
    primeira candidata gravável para voz, lixeira, memória e updates.
    """
    candidates: list[Path] = []
    for name in ("ANDROID_APP_PATH", "APPDATA", "HOME"):
        value = os.getenv(name)
        if value:
            candidates.append(Path(value) / "Jarvis")
    candidates += [
        Path("/data/user/0/com.jarvis.app/files/Jarvis"),
        Path.home() / "Jarvis",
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
    return candidates[-1]


def data_dir() -> Path:
    return private_root() / "dados"


def voice_dir() -> Path:
    return private_root() / "voz"


def trash_dir() -> Path:
    return private_root() / "lixeira"


def _ensure_dirs() -> None:
    for path in (data_dir(), voice_dir(), trash_dir()):
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass


def default_folder() -> Path:
    documents = external_root() / "Documents"
    if documents.exists() or external_root().exists():
        return documents
    return private_root()


def resolve_folder(folder: str | None) -> Path:
    raw = (folder or "").strip().strip('"')
    if not raw:
        return default_folder()
    key = _normalize(raw)
    if key in ("app", "privado", "home", "casa", "usuario", "perfil"):
        return private_root()
    if key in _ALIASES:
        target = _ALIASES[key]
        return private_root() if not target else external_root() / Path(target)

    expanded = os.path.expandvars(raw)
    path = Path(expanded).expanduser()
    if path.is_absolute() or re.match(r"^[a-zA-Z]:[\\/]", expanded) or expanded.startswith(("\\\\", "/", "~", "%")):
        return path

    parts = [p for p in re.split(r"[\\/]+", expanded) if p]
    if parts:
        alias = _ALIASES.get(_normalize(parts[0]))
        if alias is not None:
            base = private_root() if not alias else external_root() / Path(alias)
            return base.joinpath(*parts[1:])
    return default_folder().joinpath(*parts)


def resolve_file(path: str) -> Path:
    raw = (path or "").strip().strip('"')
    if not raw:
        raise ValueError("Informe o caminho do arquivo.")
    return resolve_folder(raw)


def safe_name(name: str) -> str:
    clean = _INVALID.sub("", name or "").strip().strip(".")
    return re.sub(r"\s+", " ", clean)[:120] or "arquivo"


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    for index in range(2, 500):
        candidate = path.with_name(f"{path.stem} ({index}){path.suffix}")
        if not candidate.exists():
            return candidate
    return path


def human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


__all__ = [
    "external_root", "private_root", "data_dir", "voice_dir", "trash_dir",
    "_ensure_dirs", "default_folder", "resolve_folder", "resolve_file",
    "safe_name", "unique_path", "human_size",
]
