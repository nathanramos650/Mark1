"""Ferramentas de internet: abrir sites, buscar, ler páginas e baixar arquivos."""

from __future__ import annotations

import html
import ipaddress
import re
import socket
import webbrowser
from datetime import datetime
from pathlib import Path
from urllib.parse import quote_plus, urlparse

import requests

from .base import schema, tool
from .files import _ensure_writable, _human_size, _safe_name, resolve_folder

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


def _ensure_public_host(url: str) -> None:
    """Bloqueia endereços locais/da rede interna em read_webpage e download_file.

    Uma página maliciosa podia instruir o assistente a ler serviços internos
    (roteador, localhost, metadados de nuvem 169.254.x.x) e devolver o conteúdo.
    open_url não passa por aqui: ele só abre no navegador do usuário.
    """
    host = urlparse(url).hostname or ""
    if not host:
        raise ValueError("URL sem endereço válido.")
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return  # sem DNS agora: a própria requisição vai falhar com mensagem clara
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0].split("%")[0])
        except ValueError:
            continue
        if ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise ValueError(
                f"Por segurança o Jarvis não acessa endereços locais/da rede interna ({host}). "
                "Use open_url para abrir no navegador."
            )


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


_META_CHARSET = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?\s*([A-Za-z0-9_.:-]+)""", re.IGNORECASE)


def _decode_page(data: bytes, declared: str | None) -> str:
    """Decodifica a página sem corromper acentos.

    requests assume ISO-8859-1 quando o site não declara charset, o que estraga páginas
    brasileiras. Ordem: charset do cabeçalho (se não for o falso padrão) -> <meta charset>
    -> UTF-8 -> cp1252. A detecção automática foi evitada de propósito: em textos curtos em
    português ela escolhe codificações exóticas (cp1006, cp1250...) e troca os acentos.
    """
    candidates: list[str] = []
    if declared and declared.lower() not in ("iso-8859-1", "latin-1"):
        candidates.append(declared)
    meta = _META_CHARSET.search(data[:4096])
    if meta:
        candidates.append(meta.group(1).decode("ascii", errors="ignore"))
    for name in candidates:
        try:
            return data.decode(name)
        except (LookupError, UnicodeDecodeError):
            continue
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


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
        _ensure_public_host(target)
    except ValueError as exc:
        return {"ok": False, "message": str(exc), "display": "Endereço bloqueado"}

    max_page_bytes = 5 * 1024 * 1024  # evita estourar a memória com páginas gigantes
    try:
        response = requests.get(target, headers={"User-Agent": _UA}, timeout=20, stream=True)
        response.raise_for_status()
        content_type = response.headers.get("Content-Type", "")
        if "html" not in content_type and "text" not in content_type:
            response.close()  # recusa antes de baixar o corpo
            return {
                "ok": False,
                "message": f"O link não é uma página de texto ({content_type}).",
                "display": "Conteúdo não textual",
            }
        body = bytearray()
        for chunk in response.iter_content(chunk_size=64 * 1024):
            body.extend(chunk)
            if len(body) >= max_page_bytes:
                break
        response.close()
        page_bytes = bytes(body)
    except Exception as exc:
        return {"ok": False, "message": f"Não consegui acessar a página: {exc}", "display": "Falha ao acessar site"}

    raw = _decode_page(page_bytes, response.encoding)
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

    try:
        _ensure_public_host(target)
        destination = resolve_folder(folder)
        _ensure_writable(destination)  # antes não era checado: dava para baixar para a pasta Inicializar
    except (ValueError, PermissionError) as exc:
        return {"ok": False, "message": str(exc), "display": "Download bloqueado"}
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
