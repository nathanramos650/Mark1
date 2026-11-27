"""Ferramentas de internet: abrir sites, buscar, ler páginas e baixar arquivos."""

from __future__ import annotations

import html
import re
import webbrowser
from datetime import datetime
from pathlib import Path
from urllib.parse import quote_plus, urlparse

import requests

from .base import schema, tool
from .files import _human_size, _safe_name, resolve_folder

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 Jarvis/1.0"
)


def _normalize_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        raise ValueError("Informe uma URL.")
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", raw):
        if raw.startswith("localhost") or re.match(r"^\d+\.\d+\.\d+\.\d+", raw):
            raw = "http://" + raw
        else:
            raw = "https://" + raw
    return raw


@tool(
    "open_url",
    "Abre um site no navegador padrão.",
    schema(
        {
            "url": {
                "type": "string",
                "description": "Endereço do site. Ex: 'youtube.com', 'https://github.com'.",
            }
        },
        ["url"],
    ),
    label="Abrir site",
)
def open_url(url: str) -> dict:
    try:
        target = _normalize_url(url)
    except ValueError as exc:
        return {"ok": False, "message": str(exc), "display": "URL inválida"}

    try:
        webbrowser.open(target)
    except Exception as exc:
        return {"ok": False, "message": f"Não consegui abrir o navegador: {exc}", "display": "Falha ao abrir site"}

    return {"ok": True, "message": f"Abrindo {target} no navegador.", "display": f"Abrindo {urlparse(target).netloc}"}


@tool(
    "web_search",
    "Abre uma busca no Google no navegador padrão.",
    schema({"query": {"type": "string", "description": "Termo da busca."}}, ["query"]),
    label="Buscar na web",
)
def web_search(query: str) -> dict:
    term = (query or "").strip()
    if not term:
        return {"ok": False, "message": "Informe o que pesquisar.", "display": "Busca vazia"}
    url = "https://www.google.com/search?q=" + quote_plus(term)
    try:
        webbrowser.open(url)
    except Exception as exc:
        return {"ok": False, "message": f"Erro ao abrir a busca: {exc}", "display": "Falha na busca"}
    return {
        "ok": True,
        "message": f"Busca aberta no navegador para: {term}",
        "display": f"Buscando: {term}",
    }


def _html_to_text(raw: str) -> str:
    text = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", raw)
    text = re.sub(r"(?s)<!--.*?-->", " ", text)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</h\d>|</tr>", "\n", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t\xa0]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


@tool(
    "read_webpage",
    "Baixa o texto de uma página da internet e devolve o conteúdo para você resumir/analisar.",
    schema(
        {
            "url": {"type": "string", "description": "Endereço da página."},
            "max_chars": {
                "type": "integer",
                "description": "Limite de caracteres (padrão 8000).",
            },
        },
        ["url"],
    ),
    label="Ler página web",
)
def read_webpage(url: str, max_chars: int = 8000) -> dict:
    try:
        target = _normalize_url(url)
    except ValueError as exc:
        return {"ok": False, "message": str(exc), "display": "URL inválida"}

    try:
        response = requests.get(target, headers={"User-Agent": _UA}, timeout=20)
        response.raise_for_status()
    except Exception as exc:
        return {"ok": False, "message": f"Não consegui acessar a página: {exc}", "display": "Falha ao acessar site"}

    content_type = response.headers.get("Content-Type", "")
    if "html" not in content_type and "text" not in content_type:
        return {
            "ok": False,
            "message": f"O link não é uma página de texto ({content_type}).",
            "display": "Conteúdo não textual",
        }

    # requests assume ISO-8859-1 quando o site não declara charset; isso
    # corrompe acentos em páginas brasileiras. Usa apparent_encoding como fallback.
    encoding = response.encoding
    if not encoding or encoding.lower() in ("iso-8859-1", "latin-1"):
        encoding = response.apparent_encoding or "utf-8"
    try:
        raw = response.content.decode(encoding, errors="replace")
    except (LookupError, TypeError):
        raw = response.content.decode("utf-8", errors="replace")
    text = _html_to_text(raw)
    limit = max(1000, min(int(max_chars or 8000), 30000))
    truncated = len(text) > limit
    return {
        "ok": True,
        "message": f"Conteúdo de {target}:\n\n{text[:limit]}" + ("\n\n[conteúdo truncado]" if truncated else ""),
        "url": target,
        "display": f"Página lida: {urlparse(target).netloc}",
    }


@tool(
    "download_file",
    "Baixa um arquivo da internet para a pasta Downloads (ou outra pasta indicada).",
    schema(
        {
            "url": {"type": "string", "description": "Link direto do arquivo."},
            "filename": {
                "type": "string",
                "description": "Nome para salvar (opcional; usa o nome do link).",
            },
            "folder": {
                "type": "string",
                "description": "Pasta de destino (padrão: downloads).",
            },
        },
        ["url"],
    ),
    label="Baixar arquivo",
)
def download_file(url: str, filename: str = "", folder: str = "downloads") -> dict:
    try:
        target = _normalize_url(url)
    except ValueError as exc:
        return {"ok": False, "message": str(exc), "display": "URL inválida"}

    destination = resolve_folder(folder)
    destination.mkdir(parents=True, exist_ok=True)
    name = _safe_name(filename) if filename.strip() else ""
    if not name:
        name = _safe_name(Path(urlparse(target).path).name or f"download_{datetime.now():%Y%m%d_%H%M%S}")
    path = destination / name
    if path.exists():
        stem, suffix = path.stem, path.suffix
        for index in range(2, 200):
            candidate = destination / f"{stem} ({index}){suffix}"
            if not candidate.exists():
                path = candidate
                break

    max_bytes = 300 * 1024 * 1024
    total = 0
    try:
        with requests.get(target, headers={"User-Agent": _UA}, stream=True, timeout=30) as response:
            response.raise_for_status()
            with path.open("wb") as handle:
                for chunk in response.iter_content(chunk_size=256 * 1024):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > max_bytes:
                        handle.close()
                        path.unlink(missing_ok=True)
                        return {
                            "ok": False,
                            "message": "O arquivo passa de 300 MB e o download foi cancelado.",
                            "display": "Download grande demais",
                        }
                    handle.write(chunk)
    except Exception as exc:
        path.unlink(missing_ok=True)
        return {"ok": False, "message": f"Falha no download: {exc}", "display": "Falha no download"}

    return {
        "ok": True,
        "message": f"Download concluído: {path} ({_human_size(path.stat().st_size)}).",
        "path": str(path),
        "display": f"Baixado: {path.name}",
    }
