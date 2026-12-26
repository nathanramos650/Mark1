"""Atualizações automáticas via GitHub (funciona com repositório privado).

O app consulta a API com um token de acesso, lê a última release e baixa o
artefato da plataforma. O token nunca é registrado em log nem enviado ao modelo.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import requests

API = "https://api.github.com"
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


class UpdateError(Exception):
    """Erro amigável mostrado na interface."""


@dataclass
class UpdateInfo:
    version: str
    notes: str
    page_url: str
    published_at: str
    tag: str = ""
    assets: dict[str, str] = field(default_factory=dict)
    sha256: dict[str, str] = field(default_factory=dict)

    def asset_for(self, platform: str) -> str | None:
        wanted = platform_asset(platform)
        return wanted if wanted in self.assets else None


def _headers(token: str) -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "Jarvis-Updater/1.0",
    }
    if (token or "").strip():  # repositório público não precisa de token
        headers["Authorization"] = f"Bearer {token.strip()}"
    return headers


def _request(
    url: str, token: str, *, accept: str | None = None, timeout: int = 30, stream: bool = False
) -> requests.Response:
    headers = _headers(token)
    if accept:
        headers["Accept"] = accept
    try:
        response = requests.get(url, headers=headers, timeout=timeout, stream=stream)
    except requests.exceptions.RequestException as exc:
        raise UpdateError(f"Não foi possível conectar ao GitHub: {type(exc).__name__}") from exc
    if response.status_code in (401, 403):
        if not (token or "").strip():
            raise UpdateError(
                "O GitHub recusou: o repositório é privado ou o limite de consultas sem token foi atingido. "
                "Informe um token nas configurações ou tente mais tarde."
            )
        raise UpdateError("Token do GitHub inválido ou sem permissão para este repositório privado.")
    if response.status_code == 404:
        raise UpdateError(
            "Nenhuma release encontrada. Faça um push para gerar a primeira "
            "(se o repositório for privado, informe um token)."
        )
    if response.status_code >= 400:
        raise UpdateError(f"GitHub respondeu HTTP {response.status_code}.")
    return response


def check(repo: str, token: str) -> UpdateInfo:
    """Busca a última release do repositório (privado ou público)."""
    repo = (repo or "").strip().strip("/")
    token = (token or "").strip()
    if not _REPO_RE.match(repo):
        raise UpdateError("Repositório inválido. Use o formato usuario/projeto.")

    try:
        data = _request(f"{API}/repos/{repo}/releases/latest", token, timeout=30).json()
    except ValueError as exc:
        raise UpdateError("O GitHub devolveu uma resposta inválida.") from exc
    if not isinstance(data, dict):
        raise UpdateError("O GitHub devolveu uma resposta inválida.")

    tag = str(data.get("tag_name") or "")
    assets = {
        str(item.get("name") or ""): str(item.get("url") or "")
        for item in (data.get("assets") or [])
        if isinstance(item, dict) and item.get("name")
    }
    info = UpdateInfo(
        version=tag.lstrip("vV").strip() or "0",
        notes=str(data.get("body") or "").strip(),
        page_url=str(data.get("html_url") or f"https://github.com/{repo}/releases"),
        published_at=str(data.get("published_at") or ""),
        tag=tag,
        assets=assets,
    )

    # update.json (quando publicado) traz notas e hashes SHA256 dos artefatos.
    manifest_url = assets.get("update.json")
    if manifest_url:
        try:
            meta = _request(manifest_url, token, accept="application/vnd.github.raw", timeout=30).json()
        except (ValueError, UpdateError):
            meta = None
        if isinstance(meta, dict):
            info.notes = str(meta.get("notes") or info.notes)
            info.version = str(meta.get("version") or info.version).lstrip("vV")
            hashes = meta.get("sha256")
            if isinstance(hashes, dict):
                info.sha256 = {str(k): str(v) for k, v in hashes.items()}
    return info


def _numbers(text: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", str(text or ""))) or (0,)


def is_newer(latest: str, current: str) -> bool:
    """Compara versões como 1.2.3 (aceita v1.2 ou datas no identificador)."""
    a, b = _numbers(latest), _numbers(current)
    size = max(len(a), len(b))
    return a + (0,) * (size - len(a)) > b + (0,) * (size - len(b))


def platform_asset(platform: str | None = None) -> str:
    import os
    name = str(platform or os.name).lower()
    return "JarvisMobile.apk" if name in ("android", "apk") else "Jarvis.exe"


def download(
    info: UpdateInfo,
    asset_name: str,
    token: str,
    destination: Path,
    progress: Callable[[int, int], None] | None = None,
) -> Path:
    """Baixa e valida o SHA256 (quando o manifesto o fornece)."""
    url = info.assets.get(asset_name)
    if not url:
        raise UpdateError(f"A release não contém o arquivo {asset_name}.")
    response = _request(url, token, accept="application/octet-stream", timeout=180, stream=True)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    total = 0
    expected = info.sha256.get(asset_name, "").lower().replace("sha256:", "")
    if not expected:
        # Antes o download seguia sem nenhuma verificação quando o update.json faltava
        # ou não listava o arquivo; agora só instala o que tem hash conhecido.
        response.close()
        raise UpdateError(
            f"A release não traz o hash SHA256 de {asset_name} (update.json ausente ou incompleto). "
            "Por segurança a atualização não foi instalada."
        )
    tmp = destination.with_suffix(destination.suffix + ".part")
    try:
        with tmp.open("wb") as handle:
            for chunk in response.iter_content(65536):
                if not chunk:
                    continue
                handle.write(chunk)
                digest.update(chunk)
                total += len(chunk)
                if progress:
                    progress(total, int(response.headers.get("Content-Length") or 0))
        if expected and digest.hexdigest().lower() != expected:
            raise UpdateError("O arquivo baixado não passou na verificação de integridade.")
        tmp.replace(destination)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    return destination


__all__ = ["UpdateError", "UpdateInfo", "check", "download", "is_newer", "platform_asset"]
