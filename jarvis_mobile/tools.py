"""Ferramentas do Jarvis Android.

São independentes dos módulos de desktop (que usam APIs do Windows) e usam
apenas bibliotecas disponíveis no app: pathlib, requests, threading e Flet
através de ``runtime``.
"""

from __future__ import annotations

import ast
import fnmatch
import ipaddress
import socket
import html
import math
import operator
import re
import shutil
import sys
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote_plus, urlparse

import requests

from jarvis.tools.base import Tool, execute_tool, schema, tools_for

from . import paths
from .android_bridge import (
    is_android, native_open_app, open_app_settings as native_settings,
    read_installed_apps, schedule_alarm,
)
from .policy import _APP_LINKS, _PACKAGES, APP_LABELS, app_allowed
from .runtime import runtime

REGISTRY: dict[str, Tool] = {}

_UA = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/124 Mobile Safari/537.36 Jarvis/1.0"
_BIN_OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_FUNCTIONS = {
    "abs": abs, "round": round, "min": min, "max": max, "pow": pow,
    "sqrt": math.sqrt, "floor": math.floor, "ceil": math.ceil, "log": math.log,
    "log10": math.log10, "sin": math.sin, "cos": math.cos, "tan": math.tan,
}
_CONSTANTS = {"pi": math.pi, "e": math.e}

_META_CHARSET = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?\s*([A-Za-z0-9_.:-]+)""", re.IGNORECASE)


def _decode_page(data: bytes, declared: str | None) -> str:
    """requests assume ISO-8859-1 sem charset declarado e troca os acentos; evita isso."""
    names: list[str] = []
    if declared and declared.lower() not in ("iso-8859-1", "latin-1"):
        names.append(declared)
    meta = _META_CHARSET.search(data[:4096])
    if meta:
        names.append(meta.group(1).decode("ascii", errors="ignore"))
    for name in names:
        try:
            return data.decode(name)
        except (LookupError, UnicodeDecodeError):
            continue
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def mobile_tool(
    name: str,
    description: str,
    parameters: dict[str, Any] | None = None,
    requires_approval: bool = False,
    label: str = "",
) -> Callable:
    def decorator(fn: Callable[..., dict]) -> Callable:
        REGISTRY[name] = Tool(
            name=name,
            description=description,
            parameters=parameters or {"type": "object", "properties": {}},
            fn=fn,
            requires_approval=requires_approval,
            label=label or name,
        )
        return fn
    return decorator


def execute(name: str, arguments: dict[str, Any]):
    return execute_tool(name, arguments, registry=REGISTRY)


def tools_for_mobile(kind: str):
    return tools_for(kind, registry=REGISTRY)


# ---------------------------------------------------------------------------
# Memória
# ---------------------------------------------------------------------------


def _memory_path() -> Path:
    return paths.data_dir() / "memoria.md"


def _read_memory() -> str:
    try:
        return _memory_path().read_text(encoding="utf-8") if _memory_path().exists() else ""
    except OSError:
        return ""


def memory_text(limit: int = 2500) -> str:
    raw = _read_memory().strip()
    if not raw:
        return ""
    facts = [line for line in raw.splitlines() if line.strip() and not line.startswith("#")]
    if sum(len(line) + 1 for line in facts) <= limit:
        return "\n".join(facts)
    head_budget, tail_budget = limit // 3, limit - limit // 3 - 60
    head, used = [], 0
    for line in facts:
        if used + len(line) + 1 > head_budget:
            break
        head.append(line)
        used += len(line) + 1
    tail, used = [], 0
    for line in reversed(facts[len(head):]):
        if used + len(line) + 1 > tail_budget:
            break
        tail.append(line)
        used += len(line) + 1
    tail.reverse()
    omitted = len(facts) - len(head) - len(tail)
    middle = [f"(... {omitted} fato(s) omitidos; use recall_memory para ver tudo)"] if omitted else []
    return "\n".join(head + middle + tail)


@mobile_tool(
    "remember",
    "Guarda um fato importante sobre o usuário para lembrar em conversas futuras.",
    schema({"fact": {"type": "string", "description": "Fato curto e objetivo."}}, ["fact"]),
    label="Memorizar",
)
def remember(fact: str) -> dict:
    text = re.sub(r"\s+", " ", (fact or "").strip())
    if not text:
        return {"ok": False, "message": "Nada para memorizar.", "display": "Memória vazia"}
    existing = _read_memory()
    if text.lower() in existing.lower():
        return {"ok": True, "message": "Já estava na memória.", "display": "Já memorizado"}
    try:
        _memory_path().parent.mkdir(parents=True, exist_ok=True)
        with _memory_path().open("a", encoding="utf-8") as handle:
            if not existing:
                handle.write("# Memória do Jarvis\n\n")
            handle.write(f"- [{datetime.now():%d/%m/%Y}] {text}\n")
    except OSError as exc:
        return {"ok": False, "message": f"Não consegui salvar: {exc}", "display": "Falha ao memorizar"}
    return {"ok": True, "message": "Memorizado com sucesso.", "display": "Fato memorizado"}


@mobile_tool("recall_memory", "Mostra tudo o que o Jarvis já memorizou.", schema({}), label="Consultar memória")
def recall_memory() -> dict:
    raw = _read_memory().strip()
    return {"ok": True, "message": raw[:4000] or "A memória está vazia.", "display": "Memória consultada"}


@mobile_tool(
    "forget_memory",
    "Apaga da memória os fatos que contenham o texto informado.",
    schema({"query": {"type": "string", "description": "Trecho do fato a esquecer."}}, ["query"]),
    label="Esquecer fato",
)
def forget_memory(query: str) -> dict:
    term = (query or "").strip().lower()
    if len(term) < 4:
        return {"ok": False, "message": "Termo muito curto. Use um trecho mais específico.", "display": "Termo curto"}
    lines = _read_memory().splitlines(keepends=True)
    kept = [line for line in lines if line.startswith("#") or term not in line.lower()]
    removed = len(lines) - len(kept)
    if not removed:
        return {"ok": False, "message": "Não encontrei nada com esse texto.", "display": "Nada encontrado"}
    try:
        _memory_path().write_text("".join(kept), encoding="utf-8")
    except OSError as exc:
        return {"ok": False, "message": f"Erro ao salvar: {exc}", "display": "Falha ao esquecer"}
    return {"ok": True, "message": f"{removed} linha(s) removida(s).", "display": "Memória atualizada"}


# ---------------------------------------------------------------------------
# Cálculo
# ---------------------------------------------------------------------------


def _eval_node(node: ast.AST) -> Any:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.Name) and node.id in _CONSTANTS:
        return _CONSTANTS[node.id]
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval_node(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left, right = _eval_node(node.left), _eval_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("expoente muito grande")
        return _BIN_OPS[type(node.op)](left, right)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        fn = _FUNCTIONS.get(node.func.id)
        if fn and not node.keywords:
            return fn(*[_eval_node(arg) for arg in node.args])
    raise ValueError("expressão não permitida")


def calculate_expression(expression: str) -> float | int:
    text = (expression or "").strip()
    if not text or len(text) > 300:
        raise ValueError("expressão vazia ou muito longa")
    value = _eval_node(ast.parse(text, mode="eval"))
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        raise ValueError("resultado inválido")
    return round(value, 10) if isinstance(value, float) else value


@mobile_tool(
    "calculate",
    "Faz um cálculo matemático exato (contas, porcentagens, raiz, potências).",
    schema({"expression": {"type": "string", "description": "Ex: '127*39', '15% de 240', 'sqrt(144)'."}}, ["expression"]),
    label="Calcular",
)
def calculate(expression: str) -> dict:
    text = (expression or "").strip()
    lowered = text.lower().replace(",", ".")
    if "% de " in lowered:
        left, _, right = lowered.partition("% de ")
        text = f"({left.strip()})/100*({right.strip()})"
    try:
        result = calculate_expression(text)
    except Exception as exc:
        return {"ok": False, "message": f"Não consegui calcular: {exc}", "display": "Cálculo inválido"}
    return {"ok": True, "message": f"Resultado: {result}", "result": result, "display": f"{text} = {result}"}


# ---------------------------------------------------------------------------
# Internet
# ---------------------------------------------------------------------------


def _ensure_public_host(url: str) -> None:
    """Bloqueia localhost/rede interna em leitura e download (mesma regra do desktop)."""
    host = urlparse(url).hostname or ""
    if not host:
        raise ValueError("URL sem endereço válido.")
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0].split("%")[0])
        except ValueError:
            continue
        if ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise ValueError(f"Endereço local bloqueado: {host}")


def _normalize_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        raise ValueError("Informe uma URL.")
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", raw):
        raw = "http://" + raw if raw.startswith("localhost") or re.match(r"^\d+\.\d+\.\d+\.\d+", raw) else "https://" + raw
    return raw


@mobile_tool(
    "web_search",
    "Pesquisa na internet e devolve os resultados em texto (título, trecho e link).",
    schema({"query": {"type": "string", "description": "Termo da busca."}}, ["query"]),
    label="Pesquisar",
)
def web_search(query: str) -> dict:
    term = (query or "").strip()
    if not term:
        return {"ok": False, "message": "Informe o que pesquisar.", "display": "Busca vazia"}
    try:
        response = requests.get(
            "https://html.duckduckgo.com/html/?q=" + quote_plus(term),
            headers={"User-Agent": _UA}, timeout=25,
        )
        response.raise_for_status()
        page = response.text
        blocks = re.findall(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', page, re.S)[:5]
        snippets = re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', page, re.S)[:5]
        lines = []
        for index, (url, title) in enumerate(blocks):
            clean_title = html.unescape(re.sub(r"<[^>]+>", "", title)).strip()
            snippet = html.unescape(re.sub(r"<[^>]+>", "", snippets[index])).strip() if index < len(snippets) else ""
            clean_url = html.unescape(url)
            if "uddg=" in clean_url:
                parsed = urlparse(clean_url if clean_url.startswith("http") else "https:" + clean_url)
                from urllib.parse import parse_qs
                clean_url = parse_qs(parsed.query).get("uddg", [clean_url])[0]
            lines.append(f"{index + 1}. {clean_title}\n   {snippet}\n   {clean_url}")
        if not lines:
            return {"ok": True, "message": "Nenhum resultado encontrado.", "display": "Nada encontrado"}
        return {"ok": True, "message": "\n".join(lines), "display": f"Encontrei {len(lines)} resultado(s)"}
    except Exception as exc:
        return {"ok": False, "message": f"Falha na busca: {type(exc).__name__}", "display": "Falha na busca"}


@mobile_tool(
    "read_webpage",
    "Lê o conteúdo de uma página e devolve o texto.",
    schema(
        {
            "url": {"type": "string", "description": "Endereço da página."},
            "max_chars": {"type": "integer", "description": "Máximo de caracteres (padrão 8000)."},
        },
        ["url"],
    ),
    label="Ler página",
)
def read_webpage(url: str, max_chars: int = 8000) -> dict:
    try:
        target = _normalize_url(url)
        _ensure_public_host(target)
        response = requests.get(target, headers={"User-Agent": _UA}, timeout=25)
        response.raise_for_status()
        raw = _decode_page(response.content[: 5 * 1024 * 1024], response.encoding)
        text = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", raw)
        text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</h\d>|</tr>", "\n", text)
        text = html.unescape(re.sub(r"(?s)<[^>]+>", " ", text))
        text = re.sub(r"\n\s*\n+", "\n", text).strip()
        limit = max(500, min(int(max_chars or 8000), 12000))
        return {"ok": True, "message": text[:limit], "display": f"Lido: {urlparse(target).netloc}"}
    except Exception as exc:
        return {"ok": False, "message": f"Não consegui ler a página: {type(exc).__name__}", "display": "Falha ao ler"}


@mobile_tool(
    "open_link",
    "Abre um site ou link no navegador do celular.",
    schema({"url": {"type": "string", "description": "Endereço ou link."}}, ["url"]),
    label="Abrir link",
)
def open_link(url: str) -> dict:
    try:
        target = _normalize_url(url)
    except ValueError as exc:
        return {"ok": False, "message": str(exc), "display": "Link inválido"}
    if runtime.launch(target):
        return {"ok": True, "message": f"Abrindo {target}.", "display": f"Abrindo: {urlparse(target).netloc}"}
    return {"ok": False, "message": "Não consegui abrir o link.", "display": "Falha ao abrir"}


@mobile_tool(
    "download_file",
    "Baixa um arquivo da internet para a pasta Downloads do celular.",
    schema(
        {
            "url": {"type": "string", "description": "Link direto do arquivo."},
            "filename": {"type": "string", "description": "Nome para salvar (opcional)."},
            "folder": {"type": "string", "description": "Pasta de destino (padrão: downloads)."},
        },
        ["url"],
    ),
    label="Baixar arquivo",
)
def download_file(url: str, filename: str = "", folder: str = "downloads") -> dict:
    try:
        target = _normalize_url(url)
        _ensure_public_host(target)
        destination = paths.resolve_folder(folder or "downloads")
        fallback_note = ""
        try:
            destination.mkdir(parents=True, exist_ok=True)
            (destination / ".jarvis_write_test").write_text("ok", encoding="utf-8")
            (destination / ".jarvis_write_test").unlink()
        except OSError:
            # Android 11+ pode negar escrita na pasta compartilhada: salva no espaço do app.
            destination = paths.private_root() / "Downloads"
            destination.mkdir(parents=True, exist_ok=True)
            fallback_note = " O Android não deixou gravar na pasta pedida, então salvei no espaço privado do Jarvis."
        name = paths.safe_name(filename) if filename.strip() else paths.safe_name(Path(urlparse(target).path).name or "download")
        path = paths.unique_path(destination / name)
        with requests.get(target, headers={"User-Agent": _UA}, stream=True, timeout=60) as response:
            response.raise_for_status()
            with path.open("wb") as handle:
                for chunk in response.iter_content(8192):
                    if chunk:
                        handle.write(chunk)
        return {"ok": True, "message": f"Baixado: {path.name} ({paths.human_size(path.stat().st_size)}).{fallback_note}", "path": str(path), "display": f"Baixado: {path.name}"}
    except Exception as exc:
        return {"ok": False, "message": f"Falha no download: {exc}", "display": "Falha no download"}


# ---------------------------------------------------------------------------
# Arquivos
# ---------------------------------------------------------------------------


@mobile_tool(
    "list_files",
    "Lista arquivos e pastas de uma pasta do celular (downloads, documentos, imagens, app ou caminho).",
    schema(
        {
            "folder": {"type": "string", "description": "Pasta: downloads, documentos, imagens, musicas, videos, app ou caminho."},
            "pattern": {"type": "string", "description": "Filtro por nome, ex: '*.pdf'."},
            "limit": {"type": "integer", "description": "Máximo de itens (padrão 60)."},
        },
        ["folder"],
    ),
    label="Listar arquivos",
)
def list_files(folder: str, pattern: str = "", limit: int = 60) -> dict:
    try:
        base = paths.resolve_folder(folder)
        if not base.exists():
            return {"ok": False, "message": f"Pasta não encontrada: {base}", "display": "Pasta não encontrada"}
        entries = sorted(base.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
        if pattern:
            entries = [p for p in entries if fnmatch.fnmatch(p.name.lower(), pattern.lower())]
        entries = entries[: max(1, min(int(limit or 60), 300))]
        lines = [("📁 " if p.is_dir() else "📄 ") + p.name for p in entries]
        return {
            "ok": True,
            "message": f"{base}:\n" + ("\n".join(lines) if lines else "(vazia)"),
            "display": f"{len(entries)} item(ns) em {base.name}",
        }
    except Exception as exc:
        return {"ok": False, "message": f"Erro ao listar: {exc}", "display": "Falha ao listar"}


@mobile_tool(
    "search_files",
    "Busca arquivos nas pastas do celular, ignorando acentos. Limite de tempo de 8 segundos.",
    schema(
        {
            "query": {"type": "string", "description": "Termo da busca."},
            "folder": {"type": "string", "description": "Pasta inicial (opcional; padrão: pastas principais)."},
        },
        ["query"],
    ),
    label="Buscar arquivos",
)
def search_files(query: str, folder: str = "") -> dict:
    term = paths._normalize(query)
    if not term:
        return {"ok": False, "message": "Informe o termo da busca.", "display": "Busca vazia"}
    if (folder or "").strip():
        roots = [paths.resolve_folder(folder)]
    else:
        roots = [paths.external_root() / name for name in ("Download", "Documents", "DCIM", "Pictures", "Music", "Movies")]
        roots.append(paths.private_root())
    seen: set[str] = set()
    roots = [r for r in roots if r.exists() and not (str(r).lower() in seen or seen.add(str(r).lower()))]
    skip = {"android", "data", "obb", "cache", "node_modules", ".git", "__pycache__"}
    found: list[Path] = []
    queue: deque[tuple[Path, int]] = deque((r, 0) for r in roots)
    visited: set[str] = set()
    scanned = 0
    deadline = time.monotonic() + 8.0
    exhausted = False
    while queue and len(found) < 30:
        if scanned > 40000 or time.monotonic() > deadline:
            exhausted = True
            break
        directory, depth = queue.popleft()
        key = str(directory).lower()
        if key in visited or depth > 8:
            continue
        visited.add(key)
        try:
            children = list(directory.iterdir())
        except OSError:
            continue
        for child in children:
            scanned += 1
            try:
                is_dir = child.is_dir()
            except OSError:
                continue
            if is_dir:
                if child.name.lower() not in skip and not child.name.startswith("."):
                    queue.append((child, depth + 1))
            elif term in paths._normalize(child.name):
                found.append(child)
                if len(found) >= 30:
                    break
    if not found:
        note = " (busca interrompida pelo limite de tempo)" if exhausted else ""
        return {"ok": True, "message": f"Nada encontrado com '{query}'{note}.", "display": "Nada encontrado"}
    lines = []
    for item in found:
        try:
            lines.append(f"{item} ({paths.human_size(item.stat().st_size)})")
        except OSError:
            lines.append(str(item))
    return {"ok": True, "message": f"Encontrei {len(found)} arquivo(s):\n" + "\n".join(lines), "display": f"{len(found)} arquivo(s)"}


@mobile_tool(
    "create_folder",
    "Cria uma pasta nova. Informe o NOME em path e ONDE criar em parent (downloads, documentos, imagens, app ou caminho).",
    schema(
        {
            "path": {"type": "string", "description": "Nome da pasta nova (pode ter subpastas: 'Projetos/2026')."},
            "parent": {"type": "string", "description": "Onde criar: downloads, documentos, imagens, musicas, videos, app ou caminho."},
        },
        ["path"],
    ),
    label="Criar pasta",
)
def create_folder(path: str, parent: str = "") -> dict:
    try:
        if (parent or "").strip():
            names = [paths.safe_name(part) for part in re.split(r"[\\/]+", path or "") if part.strip()]
            if not names:
                return {"ok": False, "message": "Informe o nome da pasta.", "display": "Nome vazio"}
            target = paths.resolve_folder(parent).joinpath(*names)
        else:
            target = paths.resolve_folder(path)
        created = not target.exists()
        target.mkdir(parents=True, exist_ok=True)
        return {
            "ok": True,
            "message": f"Pasta {'criada' if created else 'já existia'} em: {target}.",
            "path": str(target), "created": created,
            "display": f"{'Criada' if created else 'Já existia'}: {target}",
        }
    except Exception as exc:
        return {"ok": False, "message": f"Erro ao criar pasta: {exc}", "display": "Falha ao criar"}


@mobile_tool(
    "write_file",
    "Escreve (ou acrescenta) texto em um arquivo do celular. Cria as pastas necessárias.",
    schema(
        {
            "path": {"type": "string", "description": "Caminho ou nome relativo a uma pasta especial."},
            "content": {"type": "string", "description": "Conteúdo do arquivo."},
            "append": {"type": "boolean", "description": "Se true, acrescenta ao final."},
        },
        ["path", "content"],
    ),
    label="Escrever arquivo",
)
def write_file(path: str, content: str, append: bool = False) -> dict:
    try:
        target = paths.resolve_file(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a" if append else "w", encoding="utf-8") as handle:
            handle.write(content if isinstance(content, str) else str(content))
        return {"ok": True, "message": f"Arquivo salvo: {target}", "path": str(target), "display": f"Salvo: {target.name}"}
    except Exception as exc:
        return {"ok": False, "message": f"Erro ao escrever: {exc}", "display": "Falha ao salvar"}


@mobile_tool(
    "read_file",
    "Lê o conteúdo de um arquivo de texto do celular.",
    schema({"path": {"type": "string", "description": "Caminho do arquivo."}}, ["path"]),
    label="Ler arquivo",
)
def read_file(path: str) -> dict:
    try:
        target = paths.resolve_file(path)
        if not target.is_file():
            return {"ok": False, "message": "Não é um arquivo.", "display": "Arquivo não encontrado"}
        body = target.read_text(encoding="utf-8", errors="replace")
        truncated = len(body) > 12000
        if truncated:
            body = body[:12000]
        return {"ok": True, "message": f"Conteúdo de {target.name}:\n\n{body}" + ("\n[... truncado]" if truncated else ""), "display": f"Lido: {target.name}"}
    except Exception as exc:
        return {"ok": False, "message": f"Erro ao ler: {exc}", "display": "Falha ao ler"}


@mobile_tool(
    "copy_file",
    "Copia um arquivo para outra pasta do celular.",
    schema(
        {
            "source": {"type": "string", "description": "Arquivo de origem."},
            "destination": {"type": "string", "description": "Pasta ou caminho de destino."},
        },
        ["source", "destination"],
    ),
    label="Copiar arquivo",
)
def copy_file(source: str, destination: str) -> dict:
    try:
        src = paths.resolve_file(source)
        if not src.is_file():
            return {"ok": False, "message": "Arquivo de origem não encontrado.", "display": "Origem não encontrada"}
        dst = paths.resolve_file(destination)
        if (
            dst.is_dir()
            or str(destination).rstrip().endswith(("\\", "/"))
            or not dst.suffix  # "Documents" sem extensão = pasta
        ):
            dst = dst / src.name
        if dst == src:
            return {"ok": False, "message": "Origem e destino são o mesmo arquivo.", "display": "Nada a copiar"}
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst = paths.unique_path(dst)
        shutil.copy2(src, dst)
        return {"ok": True, "message": f"Copiado para {dst}", "path": str(dst), "display": f"Copiado: {dst.name}"}
    except Exception as exc:
        return {"ok": False, "message": f"Erro ao copiar: {exc}", "display": "Falha ao copiar"}


@mobile_tool(
    "file_info",
    "Mostra tamanho, tipo e data de modificação de um arquivo ou pasta.",
    schema({"path": {"type": "string", "description": "Caminho do arquivo ou pasta."}}, ["path"]),
    label="Informações do arquivo",
)
def file_info(path: str) -> dict:
    try:
        target = paths.resolve_file(path)
        if not target.exists():
            return {"ok": False, "message": "Não encontrei o arquivo.", "display": "Não encontrado"}
        stat = target.stat()
        kind = "pasta" if target.is_dir() else "arquivo"
        modified = datetime.fromtimestamp(stat.st_mtime).strftime("%d/%m/%Y %H:%M")
        message = (
            f"{target.name} ({kind})\nTamanho: {paths.human_size(stat.st_size)}\n"
            f"Modificado em: {modified}"
        )
        return {"ok": True, "message": message, "display": f"{target.name}: {paths.human_size(stat.st_size)}"}
    except Exception as exc:
        return {"ok": False, "message": f"Erro: {exc}", "display": "Falha"}


@mobile_tool(
    "get_datetime",
    "Diz a data, o dia da semana e a hora atuais.",
    schema({}),
    label="Data e hora",
)
def get_datetime() -> dict:
    now = datetime.now()
    weekdays = (
        "segunda-feira", "terça-feira", "quarta-feira", "quinta-feira",
        "sexta-feira", "sábado", "domingo",
    )
    text = f"{weekdays[now.weekday()]}, {now:%d/%m/%Y} às {now:%H:%M}"
    return {"ok": True, "message": text, "display": text}


@mobile_tool(
    "get_system_info",
    "Mostra informações básicas do aparelho e do app.",
    schema({}),
    label="Informações do aparelho",
)
def get_system_info() -> dict:
    try:
        import platform

        text = (
            f"Sistema: Android ({platform.release()})\n"
            f"Arquitetura: {platform.machine()}\n"
            f"Python: {sys.version.split()[0]}\n"
            f"Versão do app: {__import__('jarvis.version', fromlist=['VERSION']).VERSION}"
        )
        return {"ok": True, "message": text, "display": "Informações do aparelho"}
    except Exception as exc:
        return {"ok": False, "message": f"Erro: {exc}", "display": "Falha"}


@mobile_tool(
    "delete_file",
    "Move um arquivo ou pasta para a lixeira do Jarvis (não apaga permanentemente).",
    schema({"path": {"type": "string", "description": "Caminho do arquivo ou pasta."}}, ["path"]),
    requires_approval=True,
    label="Excluir arquivo",
)
def delete_file(path: str) -> dict:
    try:
        target = paths.resolve_file(path)
        if not target.exists():
            return {"ok": False, "message": "Não encontrei esse item.", "display": "Não encontrado"}
        trash = paths.trash_dir()
        trash.mkdir(parents=True, exist_ok=True)
        destination = paths.unique_path(trash / target.name)
        target.rename(destination)
        return {"ok": True, "message": f"{target.name} foi para a lixeira do Jarvis.", "display": f"Excluído: {target.name}"}
    except Exception as exc:
        return {"ok": False, "message": f"Não consegui mover para a lixeira ({type(exc).__name__}). Nada foi apagado.", "display": "Falha ao excluir"}


@mobile_tool(
    "move_file",
    "Move um arquivo ou pasta para outro lugar no celular.",
    schema(
        {
            "source": {"type": "string", "description": "Caminho de origem."},
            "destination": {"type": "string", "description": "Pasta ou caminho de destino."},
        },
        ["source", "destination"],
    ),
    label="Mover arquivo",
)
def move_file(source: str, destination: str) -> dict:
    try:
        src = paths.resolve_file(source)
        dst = paths.resolve_file(destination)
        if not src.exists():
            return {"ok": False, "message": "Origem não encontrada.", "display": "Origem não encontrada"}
        if dst.is_dir() or destination.rstrip().endswith(("\\", "/")):
            dst = dst / src.name
        dst.parent.mkdir(parents=True, exist_ok=True)
        src.rename(dst)
        return {"ok": True, "message": f"Movido para: {dst}", "display": f"Movido: {src.name}"}
    except Exception as exc:
        return {"ok": False, "message": f"Erro ao mover: {exc}", "display": "Falha ao mover"}


@mobile_tool(
    "open_item",
    "Abre um arquivo ou pasta no aplicativo padrão do celular.",
    schema({"path": {"type": "string", "description": "Caminho do arquivo ou pasta."}}, ["path"]),
    label="Abrir item",
)
def open_item(path: str) -> dict:
    try:
        target = paths.resolve_file(path)
        if not target.exists():
            return {"ok": False, "message": "Não encontrei esse item.", "display": "Não encontrado"}
        # O Android bloqueia file:// entre apps (FileUriExposedException) e o Flet não tem
        # FileProvider; por isso não dá para garantir a abertura. Seja honesto com o usuário.
        url = target.as_uri() if target.is_absolute() else str(target)
        runtime.launch(url)
        return {
            "ok": True,
            "message": (
                f"Pedi ao Android para abrir {target.name}. Se nada abrir, o Android não permite que o "
                f"Jarvis abra arquivos direto: ele está em {target} e dá para abrir pelo app Arquivos."
            ),
            "path": str(target),
            "display": f"Local: {target}",
        }
    except Exception as exc:
        return {"ok": False, "message": f"Erro ao abrir: {exc}", "display": "Falha ao abrir"}


# ---------------------------------------------------------------------------
# Apps, localização, voz, timer
# ---------------------------------------------------------------------------


@mobile_tool(
    "list_installed_apps",
    "Lista aplicativos instalados no celular (após escanear em Ajustes) e os "
    "apps conhecidos do Jarvis, com os nomes aceitos para abrir.",
    schema({}),
    label="Listar apps",
)
def list_installed_apps() -> dict:
    scanned = read_installed_apps()
    known = sorted({key for key in _PACKAGES if " " not in key})
    if scanned:
        names = sorted(
            {*known, *{label.lower() for label in scanned.values()}, *scanned.keys()}
        )
        return {
            "ok": True,
            "message": (
                "Apps instalados (escaneados): " + ", ".join(names) +
                ".\nUse o nome do app ou o pacote (ex: com.whatsapp) para abrir."
            ),
            "display": f"{len(names)} apps",
        }
    return {"ok": True, "message": "Apps conhecidos: " + ", ".join(known), "display": f"{len(known)} apps"}


_PACKAGE_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]*(\.[a-zA-Z][a-zA-Z0-9_]*)+$")


def _resolve_package(name: str) -> str | None:
    """Resolve o pacote Android a partir do nome informado pelo usuário.

    Tenta: pacote explícito (com.empresa.app), catálogo fixo (_PACKAGES),
    correspondência parcial e apps escaneados na ponte nativa
    (installed_apps.json).
    """
    raw = (name or "").strip()
    key = paths._normalize(name)
    if not key:
        return None
    # Pacote informado diretamente (ex: com.whatsapp ou com.empresa.app).
    if _PACKAGE_RE.fullmatch(raw):
        return raw
    if key in _PACKAGES.values():
        return key
    # Catálogo fixo por nome/alias.
    package = _PACKAGES.get(key)
    if package:
        return package
    # Correspondência parcial no catálogo fixo (só aliases com 4+ letras para
    # não capturar nomes de pacotes ou palavras comuns por acidente).
    for candidate, value in _PACKAGES.items():
        if len(candidate) >= 4 and (candidate in key or key in candidate):
            return value
    # Apps escaneados: compara por pacote ou nome amigável.
    scanned = read_installed_apps()
    if key in scanned:
        return key
    for pkg, label in scanned.items():
        norm_label = paths._normalize(label)
        if norm_label == key or (len(key) >= 4 and (key in norm_label or norm_label in key)):
            return pkg
    return None


@mobile_tool(
    "open_app",
    "Abre um aplicativo instalado no celular pelo nome (whatsapp, youtube, câmera, maps...), "
    "desde que esteja marcado em Ajustes > Apps permitidos. Usa a ponte nativa do "
    "Android, que resolve apps de qualquer fabricante e pacotes fora do catálogo fixo.",
    schema({"name": {"type": "string", "description": "Nome do app ou pacote (ex: com.whatsapp)."}}, ["name"]),
    label="Abrir app",
)
def open_app(name: str) -> dict:
    package = _resolve_package(name)
    if not package:
        return {"ok": False, "message": f"Não conheço o app '{name}'. Escaneie os apps em Ajustes ou diga o nome do pacote dele.", "display": "App desconhecido"}

    # Nome amigável para mostrar ao usuário (do escaneado ou do catálogo fixo).
    scanned = read_installed_apps()
    display_name = scanned.get(package) or APP_LABELS.get(package, name)

    if not app_allowed(package, display_name):
        return {
            "ok": False,
            "message": (
                f"Você não permitiu o Jarvis abrir {display_name}. "
                "Marque esse app em Ajustes > Apps permitidos para liberar, "
                "ou use 'abrir permissões de <app>' para a tela do Android."
            ),
            "display": "App bloqueado",
        }
    # 1. Ponte nativa: abre pelo componente real salvo no scan (ou pelo pacote),
    #    funcionando com câmera de qualquer fabricante e apps fora do catálogo.
    if native_open_app(package, runtime.page):
        return {
            "ok": True,
            "message": f"Abrindo {display_name}...",
            "display": f"Abrindo: {display_name}",
        }
    # 2. Link direto que o Android entrega ao app instalado (ex: wa.me, geo:).
    link = _APP_LINKS.get(package)
    if link and runtime.launch(link):
        return {
            "ok": True,
            "message": f"Pedi ao Android para abrir {display_name}. Se o app não estiver instalado, abre no navegador.",
            "display": f"Abrindo: {display_name}",
        }
    # 3. Google Play como último recurso (depende da Play Store).
    if runtime.launch(f"market://launch?id={package}"):
        return {"ok": True, "message": f"Tentando abrir {display_name} pela Play Store. Se nada abrir, toque no ícone do app.", "display": f"Abrindo: {display_name}"}
    # 4. intent:#Intent (só o Chrome interpreta; pode falhar silenciosamente).
    if runtime.launch(f"intent:#Intent;package={package};end"):
        return {"ok": True, "message": f"Tentei abrir {display_name}, mas o Android pode não permitir. Se nada abrir, toque no ícone do app.", "display": f"Abrindo: {display_name}"}
    return {
        "ok": False,
        "message": f"O Android não permite que o Jarvis abra {display_name} direto. Peça para o usuário abrir pelo ícone do app.",
        "display": "Não foi possível abrir",
    }


@mobile_tool(
    "open_app_settings",
    "Abre a tela de Permissões do Android para um app (ou para o próprio Jarvis, "
    "se nenhum nome for passado), para o usuário liberar o que o sistema exige.",
    schema({"name": {"type": "string", "description": "Nome ou pacote do app (opcional; padrão: Jarvis)."}}),
    label="Permissões de app",
)
def open_app_settings(name: str = "") -> dict:
    package = "com.jarvis.app"
    label = "Jarvis"
    if (name or "").strip():
        resolved = _resolve_package(name)
        if not resolved:
            return {"ok": False, "message": f"Não conheço o app '{name}'. Diga o nome do pacote dele.", "display": "App desconhecido"}
        package = resolved
        label = read_installed_apps().get(package) or APP_LABELS.get(package, name.strip())
    if native_settings(package, runtime.page):
        return {
            "ok": True,
            "message": f"Abrindo as permissões de {label} no Android. Libere o que for necessário e volte ao Jarvis.",
            "display": f"Permissões: {label}",
        }
    return {"ok": False, "message": "Essa opção só funciona no APK do Android.", "display": "Indisponível"}


@mobile_tool(
    "get_location",
    "Obtém a localização atual do celular (latitude e longitude).",
    schema({}),
    label="Localização",
)
def get_location() -> dict:
    data = runtime.location()
    if not data or data.get("latitude") is None:
        return {"ok": False, "message": "Não consegui acessar a localização. Verifique a permissão.", "display": "Sem localização"}
    return {
        "ok": True,
        "message": f"Localização aproximada: latitude {data['latitude']:.5f}, longitude {data['longitude']:.5f}.",
        "display": "Localização obtida",
    }


@mobile_tool(
    "speak_text",
    "Fala um texto em voz alta no celular.",
    schema({"text": {"type": "string", "description": "Texto curto para falar."}}, ["text"]),
    label="Falar texto",
)
def speak_text(text: str) -> dict:
    content = (text or "").strip()
    if not content:
        return {"ok": False, "message": "Não há texto para falar.", "display": "Nada para falar"}
    if runtime.speak(content[:500]):
        return {"ok": True, "message": "Texto falado em voz alta.", "display": "Falando agora"}
    return {"ok": False, "message": "Não consegui falar agora.", "display": "Voz indisponível"}


_last_photo: str = ""


def register_camera_path(path: str) -> None:
    """Guarda o caminho da última foto escolhida/anexada pelo usuário."""
    global _last_photo
    _last_photo = str(path or "")


@mobile_tool(
    "get_last_photo",
    "Devolve o caminho da última foto que o usuário anexou pela interface.",
    schema({}),
    label="Última foto",
)
def get_last_photo() -> dict:
    if not _last_photo:
        return {"ok": False, "message": "Nenhuma foto anexada ainda.", "display": "Sem foto"}
    return {"ok": True, "message": f"Foto anexada: {_last_photo}", "path": _last_photo, "display": "Foto anexada"}


_TTIMERS: list[threading.Timer] = []


@mobile_tool(
    "set_timer",
    "Cria um lembrete/timer que avisa o usuário depois de um tempo. No Android usa "
    "o AlarmManager nativo e funciona mesmo com o app em segundo plano ou tela bloqueada.",
    schema(
        {
            "seconds": {"type": "integer", "description": "Segundos até o aviso."},
            "message": {"type": "string", "description": "Mensagem do aviso."},
        },
        ["seconds", "message"],
    ),
    label="Criar lembrete",
)
def set_timer(seconds: int, message: str) -> dict:
    delay = max(1, min(int(seconds or 0), 86400))
    text = (message or "").strip() or "O timer terminou!"
    if is_android() and schedule_alarm(delay, f"⏰ {text}", runtime.page):
        return {
            "ok": True,
            "message": (
                f"Lembrete configurado para daqui a {delay} segundo(s). "
                "O aviso vai aparecer mesmo se o Jarvis estiver em segundo plano ou o celular bloqueado."
            ),
            "display": "Lembrete ativo",
        }
    timer = threading.Timer(delay, lambda: runtime.notify(f"⏰ {text}"))
    timer.daemon = True
    timer.start()
    _TTIMERS.append(timer)
    return {"ok": True, "message": f"Lembrete configurado para daqui a {delay} segundo(s). Importante: o aviso só aparece se o Jarvis estiver aberto na tela; com o celular bloqueado ou o app em segundo plano o Android pode não deixar avisar.", "display": "Lembrete ativo"}


class MobileToolkit:
    """Objeto passado ao Agent para usar as ferramentas do celular."""

    REGISTRY = REGISTRY
    execute_tool = staticmethod(execute)
    tools_for = staticmethod(tools_for_mobile)
    system_prompt = staticmethod(lambda config: __import__("jarvis_mobile.prompt", fromlist=["system_prompt"]).system_prompt(config))


__all__ = [
    "REGISTRY", "MobileToolkit", "execute", "tools_for_mobile", "memory_text",
    "calculate_expression", "paths", "runtime",
]
