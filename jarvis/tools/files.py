"""Ferramentas de arquivos e documentos (criar, ler, listar, mover, apagar)."""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import unicodedata
from datetime import datetime
from pathlib import Path

from .base import schema, tool

# ---------------------------------------------------------------------------
# Utilidades de caminho
# ---------------------------------------------------------------------------

_ALIASES = {
    "desktop": ("Desktop",),
    "area de trabalho": ("Desktop",),
    "documentos": ("Documents",),
    "meus documentos": ("Documents",),
    "area de trabalho": ("Desktop",),
    "musicas": ("Music",),
    "documents": ("Documents",),
    "downloads": ("Downloads",),
    "baixados": ("Downloads",),
    "imagens": ("Pictures",),
    "pictures": ("Pictures",),
    "fotos": ("Pictures",),
    "musicas": ("Music",),
    "músicas": ("Music",),
    "musica": ("Music",),
    "música": ("Music",),
    "music": ("Music",),
    "videos": ("Videos",),
    "vídeos": ("Videos",),
}


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", text.lower()).strip()


def _open_in_explorer(path: Path) -> bool:
    """Abre um arquivo/pasta no Windows. Retorna True se o comando iniciou."""
    try:
        os.startfile(str(path))  # type: ignore[attr-defined]
        return True
    except Exception:
        try:
            subprocess.Popen(["explorer.exe", str(path)], close_fds=True)
            return True
        except Exception:
            logging.warning("Não foi possível abrir no Explorer: %s", path, exc_info=True)
            return False


_KNOWN_FOLDER_IDS = {
    "Desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
    "Documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
    "Downloads": "374DE290-123F-4565-9164-39C4925E467B",
    "Pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
    "Music": "4BD8D571-6D19-48D3-BE97-422220080E43",
    "Videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
}
_known_cache: dict[str, Path] = {}


def _windows_known_folder(folder_name: str) -> Path | None:
    """Pergunta ao Windows onde a pasta realmente está (OneDrive, outro disco, idioma...)."""
    folder_id = _KNOWN_FOLDER_IDS.get(folder_name)
    if os.name != "nt" or not folder_id:
        return None
    try:
        import ctypes
        import uuid
        from ctypes import wintypes

        class _GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        value = uuid.UUID(folder_id)
        guid = _GUID()
        guid.Data1, guid.Data2, guid.Data3 = value.time_low, value.time_mid, value.time_hi_version
        guid.Data4[:] = value.bytes[8:]

        shell32, ole32 = ctypes.windll.shell32, ctypes.windll.ole32  # type: ignore[attr-defined]
        shell32.SHGetKnownFolderPath.argtypes = [
            ctypes.POINTER(_GUID), wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_wchar_p),
        ]
        shell32.SHGetKnownFolderPath.restype = ctypes.c_long
        ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        pointer = ctypes.c_wchar_p()
        result = shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(pointer))
        try:
            if result == 0 and pointer.value:
                return Path(pointer.value)
        finally:
            ole32.CoTaskMemFree(ctypes.cast(pointer, ctypes.c_void_p))
    except Exception:
        logging.debug("SHGetKnownFolderPath falhou para %s", folder_name, exc_info=True)
    return None


def _known_folder(folder_name: str) -> Path:
    cached = _known_cache.get(folder_name)
    if cached is not None:
        return cached
    path = _windows_known_folder(folder_name)
    if path is None:
        home = Path.home()
        path = home / folder_name
        for candidate in (home / folder_name, home / "OneDrive" / folder_name):
            if candidate.exists():
                path = candidate
                break
    _known_cache[folder_name] = path
    return path


def _is_absolute_like(raw: str) -> bool:
    return bool(re.match(r"^[a-zA-Z]:[\\/]", raw)) or raw.startswith(("\\\\", "/", "~", "%"))


def _resolve_relative(raw: str) -> Path:
    """Resolve 'Downloads/música' -> <Downloads>/música (e não Documentos/Downloads/música).

    O primeiro segmento é comparado com os apelidos de pastas especiais; se não
    for um apelido, o caminho é relativo a Documentos.
    """
    parts = [p for p in re.split(r"[\\/]+", raw) if p]
    if parts:
        alias = _ALIASES.get(_normalize(parts[0]))
        if alias:
            return _known_folder(alias[0]).joinpath(*parts[1:])
    return _known_folder("Documents").joinpath(*parts)


def resolve_folder(folder: str | None) -> Path:
    raw = (folder or "").strip().strip('"')
    if not raw:
        return _known_folder("Documents")

    key = _normalize(raw)
    if key in ("home", "casa", "usuario", "perfil"):
        return Path.home()
    if key in _ALIASES:
        return _known_folder(_ALIASES[key][0])

    expanded = os.path.expandvars(raw)
    path = Path(expanded).expanduser()
    if path.is_absolute() or _is_absolute_like(expanded):
        return path
    return _resolve_relative(expanded)


def resolve_file(path: str) -> Path:
    raw = (path or "").strip().strip('"')
    if not raw:
        raise ValueError("Informe o caminho do arquivo.")
    expanded = os.path.expandvars(raw)
    p = Path(expanded).expanduser()
    if p.is_absolute() or _is_absolute_like(expanded):
        return p
    return _resolve_relative(expanded)


def _protected(path: Path) -> bool:
    """Impede alterações em pastas do sistema."""
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path.absolute()
    def _norm(raw: str | None, *parts: str) -> str | None:
        if not raw:
            return None
        path = Path(raw)
        for part in parts:
            path = path / part
        try:
            return str(path.resolve()).lower()
        except OSError:
            return str(path.absolute()).lower()

    sensitive = []
    for env in ("WINDIR", "ProgramFiles", "ProgramFiles(x86)", "ProgramData", "SystemRoot"):
        root = _norm(os.getenv(env))
        if root:
            sensitive.append(root)
    # Pastas de inicialização: um arquivo escrito aqui roda sozinho a cada login.
    # Era possível um site (prompt injection) mandar o Jarvis baixar/gravar um script ali.
    # Resolver os roots evita burlar a checagem com caminhos curtos (8.3) do TEMP.
    for env in ("APPDATA", "ProgramData"):
        root = _norm(
            os.getenv(env), "Microsoft", "Windows", "Start Menu", "Programs", "Startup"
        )
        if root:
            sensitive.append(root)
    text = str(resolved).lower()
    return any(text == root or text.startswith(root + os.sep) for root in sensitive)


# Extensões que EXECUTAM código quando abertas. O open_item não roda sem aprovação.
EXECUTABLE_EXTENSIONS = {
    ".exe", ".com", ".scr", ".bat", ".cmd", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse",
    ".wsf", ".wsh", ".msi", ".msp", ".hta", ".lnk", ".reg", ".jar", ".cpl", ".dll", ".apk",
}


def is_executable_file(path: Path) -> bool:
    return path.suffix.lower() in EXECUTABLE_EXTENSIONS


def is_secret_path(path: Path) -> bool:
    """Arquivos que guardam chaves/tokens e nunca devem ir para dentro de uma conversa."""
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path.absolute()
    try:
        from ..config import app_data_dir

        data_dir = app_data_dir().resolve()
        if resolved == data_dir / "config.json" or resolved.parent == data_dir and resolved.name.startswith(".config-"):
            return True
    except Exception:
        pass
    parts = {part.lower() for part in resolved.parts}
    return bool(parts & {".ssh", ".aws", ".gnupg"})


def _ensure_readable(path: Path) -> None:
    if is_secret_path(path):
        raise PermissionError(
            "Por segurança o Jarvis não lê arquivos de chaves/credenciais (config do Jarvis, .ssh, .aws)."
        )


def _ensure_writable(path: Path) -> None:
    if _protected(path):
        raise PermissionError(
            f"Por segurança o Jarvis não altera arquivos em pastas do sistema: {path}"
        )


_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _safe_name(name: str) -> str:
    clean = _INVALID.sub("", name or "").strip().strip(".")
    clean = re.sub(r"\s+", " ", clean)
    return clean[:120] or "documento"


def _unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    stem, suffix = path.stem, path.suffix
    for index in range(2, 500):
        candidate = path.with_name(f"{stem} ({index}){suffix}")
        if not candidate.exists():
            return candidate
    return path


def _human_size(size: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    value = float(size)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


# ---------------------------------------------------------------------------
# Documentos
# ---------------------------------------------------------------------------


def _write_docx(path: Path, content: str) -> None:
    from docx import Document  # importado aqui para o app abrir mesmo sem a lib

    doc = Document()
    for line in content.splitlines():
        text = line.rstrip()
        if text.startswith("### "):
            doc.add_heading(text[4:].strip(), level=3)
        elif text.startswith("## "):
            doc.add_heading(text[3:].strip(), level=2)
        elif text.startswith("# "):
            doc.add_heading(text[2:].strip(), level=1)
        elif text.startswith(("- ", "* ")):
            doc.add_paragraph(text[2:].strip(), style="List Bullet")
        elif re.match(r"^\d+[.)]\s+", text):
            doc.add_paragraph(re.sub(r"^\d+[.)]\s+", "", text), style="List Number")
        elif not text.strip():
            doc.add_paragraph("")
        else:
            doc.add_paragraph(text)
    doc.save(str(path))


@tool(
    "create_document",
    "Cria um documento com o texto informado e salva no computador. "
    "Extensões suportadas: .docx (Word), .txt, .md, .html, .csv, .json, .py. "
    "Use markdown simples no conteúdo (# título, ## subtítulo, - item) que no .docx vira formatação.",
    schema(
        {
            "content": {
                "type": "string",
                "description": "Conteúdo completo do documento (texto ou markdown).",
            },
            "title": {
                "type": "string",
                "description": "Título/nome do documento, sem extensão. Ex: 'Relatório de vendas'.",
            },
            "filename": {
                "type": "string",
                "description": "Nome do arquivo com extensão (opcional). Ex: 'relatorio.docx'.",
            },
            "folder": {
                "type": "string",
                "description": "Pasta de destino: 'desktop', 'documentos', 'downloads' ou caminho completo.",
            },
            "open_after": {
                "type": "boolean",
                "description": "Abre o arquivo no app padrão depois de criado (padrão: false). "
                "Use true se o usuário pedir para abrir/ver o documento.",
            },
        },
        ["content"],
    ),
    label="Criar documento",
)
def create_document(
    content: str,
    title: str = "",
    filename: str = "",
    folder: str = "documentos",
    open_after: bool = False,
) -> dict:
    destination = resolve_folder(folder)
    _ensure_writable(destination)
    destination.mkdir(parents=True, exist_ok=True)

    if filename.strip():
        name = _safe_name(filename)
        suffix = Path(name).suffix.lower()
        if not suffix:
            name += ".docx"
    else:
        suffix = ".docx"
        name = _safe_name(title or "Documento") + suffix

    if suffix not in (".docx", ".txt", ".md", ".html", ".htm", ".csv", ".json", ".py", ".log", ".xml", ".svg"):
        return {
            "ok": False,
            "message": f"Extensão '{suffix}' não suportada. Use .docx, .txt, .md, .html, .csv, .json ou .py.",
            "display": "Formato não suportado",
        }

    path = _unique_path(destination / name)
    text = content if isinstance(content, str) else str(content)

    try:
        if suffix == ".docx":
            _write_docx(path, text)
        else:
            path.write_text(text, encoding="utf-8")
    except ImportError:
        # python-docx ausente: salva como markdown
        path = _unique_path(path.with_suffix(".md"))
        path.write_text(text, encoding="utf-8")
    except Exception as exc:
        return {
            "ok": False,
            "message": f"Não foi possível salvar o documento: {exc}",
            "display": "Falha ao criar documento",
        }

    size = path.stat().st_size
    opened = _open_in_explorer(path) if open_after else False
    extra = " O arquivo foi aberto." if opened else ""
    return {
        "ok": True,
        "message": f"Documento criado: {path} ({_human_size(size)}).{extra}",
        "path": str(path),
        "opened": opened,
        "display": f"Documento criado: {path.name}" + (" (aberto)" if opened else ""),
    }


@tool(
    "write_file",
    "Escreve (ou substitui) o conteúdo de um arquivo de texto. Cria as pastas necessárias.",
    schema(
        {
            "path": {
                "type": "string",
                "description": "Caminho completo (ou relativo a Documentos) do arquivo.",
            },
            "content": {"type": "string", "description": "Conteúdo a ser gravado."},
            "append": {
                "type": "boolean",
                "description": "Se true, adiciona ao final em vez de substituir.",
            },
        },
        ["path", "content"],
    ),
    label="Escrever arquivo",
)
def write_file(path: str, content: str, append: bool = False) -> dict:
    try:
        target = resolve_file(path)
        _ensure_writable(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not append and target.is_file() and target.stat().st_size > 0:
            # Substituir sem aviso apagava o trabalho do usuário; guarda a versão anterior.
            shutil.copy2(target, target.with_name(target.name + ".bak"))
        mode = "a" if append else "w"
        with target.open(mode, encoding="utf-8") as handle:
            handle.write(content if isinstance(content, str) else str(content))
    except Exception as exc:
        return {"ok": False, "message": f"Erro ao escrever arquivo: {exc}", "display": "Falha ao escrever"}

    action = "Adicionado ao" if append else "Arquivo salvo"
    return {
        "ok": True,
        "message": f"{action}: {target}",
        "path": str(target),
        "display": f"{action}: {target.name}",
    }


@tool(
    "read_file",
    "Lê o conteúdo de um arquivo de texto (txt, md, py, csv, json, html, log...). "
    "Não use para .docx, .pdf ou imagens.",
    schema(
        {
            "path": {"type": "string", "description": "Caminho do arquivo."},
            "max_chars": {
                "type": "integer",
                "description": "Limite de caracteres a devolver (padrão 12000).",
            },
        },
        ["path"],
    ),
    label="Ler arquivo",
)
def read_file(path: str, max_chars: int = 12000) -> dict:
    try:
        target = resolve_file(path)
        _ensure_readable(target)
        if not target.exists():
            return {"ok": False, "message": f"Arquivo não encontrado: {target}", "display": "Arquivo não encontrado"}
        if target.is_dir():
            return {"ok": False, "message": f"'{target}' é uma pasta, não um arquivo.", "display": "É uma pasta"}

        size = target.stat().st_size
        if size > 5 * 1024 * 1024:
            return {"ok": False, "message": "Arquivo muito grande (acima de 5 MB).", "display": "Arquivo grande demais"}

        if target.suffix.lower() == ".docx":
            try:
                from docx import Document

                document = Document(str(target))
                text = "\n".join(paragraph.text for paragraph in document.paragraphs)
            except Exception as exc:
                return {
                    "ok": False,
                    "message": f"Não consegui ler o .docx: {exc}",
                    "display": "Falha na leitura",
                }
        else:
            raw = target.read_bytes()
            if b"\x00" in raw[:2048]:
                return {"ok": False, "message": "Parece ser um arquivo binário.", "display": "Arquivo binário"}
            text = raw.decode("utf-8", errors="replace")
    except Exception as exc:
        return {"ok": False, "message": f"Erro ao ler arquivo: {exc}", "display": "Falha na leitura"}

    limit = max(500, min(int(max_chars or 12000), 60000))
    truncated = len(text) > limit
    body = text[:limit]
    return {
        "ok": True,
        "message": f"Conteúdo de {target}:\n\n{body}" + ("\n\n[... truncado]" if truncated else ""),
        "path": str(target),
        "display": f"Lido: {target.name}",
    }


@tool(
    "list_files",
    "Lista arquivos e pastas de um diretório.",
    schema(
        {
            "folder": {
                "type": "string",
                "description": "Pasta: 'desktop', 'documentos', 'downloads' ou caminho completo.",
            },
            "pattern": {
                "type": "string",
                "description": "Filtro por nome, ex: '*.pdf' (opcional).",
            },
            "limit": {"type": "integer", "description": "Máximo de itens (padrão 60)."},
        },
        ["folder"],
    ),
    label="Listar arquivos",
)
def list_files(folder: str = "documentos", pattern: str = "", limit: int = 60) -> dict:
    try:
        base = resolve_folder(folder)
        if not base.exists():
            return {"ok": False, "message": f"Pasta não encontrada: {base}", "display": "Pasta não encontrada"}
        entries = sorted(
            base.iterdir(),
            key=lambda p: (p.is_file(), p.name.lower()),
        )
        if pattern:
            entries = [p for p in entries if p.match(pattern)]
        entries = entries[: max(1, min(int(limit or 60), 300))]
    except Exception as exc:
        return {"ok": False, "message": f"Erro ao listar: {exc}", "display": "Falha ao listar"}

    lines: list[str] = []
    for entry in entries:
        try:
            if entry.is_dir():
                lines.append(f"[pasta] {entry.name}")
            else:
                lines.append(f"[arquivo] {entry.name} ({_human_size(entry.stat().st_size)})")
        except OSError:
            lines.append(entry.name)

    if not lines:
        lines = ["(vazio)"]

    return {
        "ok": True,
        "message": f"Conteúdo de {base}:\n" + "\n".join(lines),
        "path": str(base),
        "items": [entry.name for entry in entries],
        "display": f"{len(entries)} itens em {base.name}",
    }


@tool(
    "search_files",
    "Procura arquivos pelo nome a partir de uma pasta (busca recursiva).",
    schema(
        {
            "query": {"type": "string", "description": "Parte do nome do arquivo."},
            "folder": {
                "type": "string",
                "description": "Pasta onde começar a busca (padrão: pasta do usuário).",
            },
        },
        ["query"],
    ),
    label="Buscar arquivos",
)
def search_files(query: str, folder: str = "") -> dict:
    from collections import deque
    import time as _time

    term = _normalize(query)
    if not term:
        return {"ok": False, "message": "Informe o termo da busca.", "display": "Busca vazia"}

    if (folder or "").strip():
        roots = [resolve_folder(folder)]
    else:
        # Pastas onde o usuário realmente guarda coisas vêm primeiro.
        roots = [_known_folder(n) for n in ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos")]
        roots.append(Path.home())
    seen_roots: set[str] = set()
    roots = [r for r in roots if r.exists() and not (str(r) in seen_roots or seen_roots.add(str(r)))]

    skip_dirs = {"appdata", "node_modules", ".git", "$recycle.bin", "windows", "program files", "program files (x86)", "__pycache__"}
    found: list[Path] = []
    scanned = 0
    deadline = _time.monotonic() + 8.0
    queue: deque[tuple[Path, int]] = deque((r, 0) for r in roots)
    visited: set[str] = set()
    exhausted = False

    while queue and len(found) < 30:
        if scanned > 60000 or _time.monotonic() > deadline:
            exhausted = True
            break
        directory, depth = queue.popleft()
        key = str(directory).lower()
        if key in visited or depth > 8:
            continue
        visited.add(key)
        try:
            with os.scandir(directory) as it:
                children = list(it)
        except OSError:
            continue
        for child in children:
            scanned += 1
            try:
                is_dir = child.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if is_dir:
                if _normalize(child.name) not in skip_dirs and not child.name.startswith("."):
                    queue.append((Path(child.path), depth + 1))
            elif term in _normalize(child.name):
                found.append(Path(child.path))
                if len(found) >= 30:
                    break

    where = roots[0] if len(roots) == 1 else "suas pastas principais"
    if not found:
        note = " (busca interrompida pelo limite de tempo)" if exhausted else ""
        return {
            "ok": True,
            "message": f"Nenhum arquivo encontrado com '{query}' em {where}{note}.",
            "display": "Nada encontrado",
        }
    lines = []
    for p in found:
        try:
            lines.append(f"{p} ({_human_size(p.stat().st_size)})")
        except OSError:
            lines.append(f"{p} (?)")
    return {
        "ok": True,
        "message": f"Encontrei {len(found)} arquivo(s):\n" + "\n".join(lines),
        "files": [str(p) for p in found],
        "display": f"{len(found)} arquivos encontrados",
    }


@tool(
    "create_folder",
    "Cria uma pasta NOVA. Informe o NOME em path e, separadamente, ONDE criar em parent "
    "('downloads', 'desktop', 'documentos', 'imagens', 'musicas', 'videos' ou um caminho completo). "
    "Ex.: pedido 'cria a pasta música na Downloads' -> path='música', parent='downloads'. "
    "Por padrão já abre a pasta criada no Explorador.",
    schema(
        {
            "path": {
                "type": "string",
                "description": "Nome da nova pasta (pode ter subpastas: 'Projetos/2026'). "
                "Sem parent, também aceita um caminho completo.",
            },
            "parent": {
                "type": "string",
                "description": "Onde criar: downloads, desktop, documentos, imagens, musicas, videos "
                "ou caminho completo. Obrigatório quando o usuário disser em qual pasta quer criar.",
            },
            "open_after": {
                "type": "boolean",
                "description": "Abra a pasta no Explorador depois de criada (padrão: true).",
            },
        },
        ["path"],
    ),
    label="Criar pasta",
)
def create_folder(path: str, open_after: bool = True, parent: str = "") -> dict:
    try:
        if (parent or "").strip():
            # O nome NÃO passa pelos apelidos: uma pasta chamada "música" criada dentro de
            # Downloads é Downloads\música, e não a pasta Música do Windows.
            names = [_safe_name(part) for part in re.split(r"[\\/]+", path or "") if part.strip()]
            if not names:
                return {"ok": False, "message": "Informe o nome da pasta.", "display": "Nome vazio"}
            target = resolve_folder(parent).joinpath(*names)
        else:
            target = resolve_folder(path)
        _ensure_writable(target)
        created = not target.exists()
        target.mkdir(parents=True, exist_ok=True)
    except Exception as exc:
        return {"ok": False, "message": f"Erro ao criar pasta: {exc}", "display": "Falha ao criar pasta"}

    opened = _open_in_explorer(target) if open_after else False
    extra = " A pasta foi aberta no Explorador." if opened else ""
    return {
        "ok": True,
        "message": f"Pasta {'criada' if created else 'já existia'} em: {target}.{extra}",
        "path": str(target),
        "opened": opened,
        # O caminho completo aparece no chip da ferramenta: o usuário confere onde foi parar.
        "display": f"{'Criada' if created else 'Já existia'}: {target}" + (" (aberta)" if opened else ""),
    }


@tool(
    "copy_file",
    "Copia um arquivo ou pasta para outro local.",
    schema(
        {
            "source": {"type": "string", "description": "Caminho de origem."},
            "destination": {
                "type": "string",
                "description": "Caminho de destino (arquivo ou pasta).",
            },
        },
        ["source", "destination"],
    ),
    label="Copiar arquivo",
)
def copy_file(source: str, destination: str) -> dict:
    try:
        src = resolve_file(source)
        dst = resolve_file(destination)
        if not src.exists():
            return {"ok": False, "message": f"Origem não encontrada: {src}", "display": "Origem não encontrada"}
        _ensure_readable(src)
        _ensure_writable(dst)
        if dst.is_dir() or destination.rstrip().endswith(("\\", "/")):
            dst = dst / src.name
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            return {
                "ok": False,
                "message": f"Já existe um arquivo em {dst}. Escolha outro nome.",
                "display": "Destino já existe",
            }
        if src.is_dir():
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)
    except Exception as exc:
        return {"ok": False, "message": f"Erro ao copiar: {exc}", "display": "Falha ao copiar"}
    return {"ok": True, "message": f"Copiado para {dst}", "path": str(dst), "display": f"Copiado: {dst.name}"}


@tool(
    "move_file",
    "Move (ou renomeia) um arquivo ou pasta.",
    schema(
        {
            "source": {"type": "string", "description": "Caminho de origem."},
            "destination": {"type": "string", "description": "Caminho de destino."},
        },
        ["source", "destination"],
    ),
    label="Mover arquivo",
)
def move_file(source: str, destination: str) -> dict:
    try:
        src = resolve_file(source)
        dst = resolve_file(destination)
        if not src.exists():
            return {"ok": False, "message": f"Origem não encontrada: {src}", "display": "Origem não encontrada"}
        _ensure_readable(src)
        _ensure_writable(src)
        _ensure_writable(dst)
        if dst.is_dir() or destination.rstrip().endswith(("\\", "/")):
            dst = dst / src.name
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            return {
                "ok": False,
                "message": f"Já existe algo em {dst}. Escolha outro nome.",
                "display": "Destino já existe",
            }
        shutil.move(str(src), str(dst))
    except Exception as exc:
        return {"ok": False, "message": f"Erro ao mover: {exc}", "display": "Falha ao mover"}
    return {"ok": True, "message": f"Movido para {dst}", "path": str(dst), "display": f"Movido: {dst.name}"}


@tool(
    "delete_file",
    "Envia um arquivo ou pasta para a Lixeira do Windows. "
    "Só use quando o usuário pedir explicitamente.",
    schema(
        {
            "path": {"type": "string", "description": "Caminho do arquivo ou pasta a excluir."}
        },
        ["path"],
    ),
    requires_approval=True,
    label="Excluir arquivo",
)
def delete_file(path: str) -> dict:
    try:
        target = resolve_file(path)
        if not target.exists():
            return {"ok": False, "message": f"Não encontrei: {target}", "display": "Arquivo não encontrado"}
        _ensure_writable(target)
        try:
            from send2trash import send2trash

            send2trash(str(target))
            how = "Lixeira"
        except Exception as exc:
            # Antes havia um fallback com rmtree/unlink (exclusão PERMANENTE).
            # Agora, se a Lixeira falhar, nada é apagado.
            logging.warning("Lixeira falhou ao excluir %s: %s", target, type(exc).__name__)
            return {
                "ok": False,
                "message": f"Não consegui enviar para a Lixeira ({type(exc).__name__}). Nada foi apagado.",
                "display": "Falha ao excluir",
            }
    except Exception as exc:
        return {"ok": False, "message": f"Erro ao excluir: {exc}", "display": "Falha ao excluir"}
    return {"ok": True, "message": f"{target.name} foi para a {how}.", "display": f"Excluído: {target.name}"}


@tool(
    "file_info",
    "Mostra detalhes de um arquivo ou pasta (tamanho, datas, caminho).",
    schema({"path": {"type": "string", "description": "Caminho do arquivo ou pasta."}}, ["path"]),
    label="Detalhes do arquivo",
)
def file_info(path: str) -> dict:
    try:
        target = resolve_file(path)
        if not target.exists():
            return {"ok": False, "message": f"Não encontrei: {target}", "display": "Não encontrado"}
        stat = target.stat()
        kind = "pasta" if target.is_dir() else "arquivo"
        message = (
            f"{kind.capitalize()}: {target}\n"
            f"Tamanho: {_human_size(stat.st_size)}\n"
            f"Criado: {datetime.fromtimestamp(stat.st_ctime):%d/%m/%Y %H:%M}\n"
            f"Modificado: {datetime.fromtimestamp(stat.st_mtime):%d/%m/%Y %H:%M}"
        )
    except Exception as exc:
        return {"ok": False, "message": f"Erro ao obter informações: {exc}", "display": "Falha ao obter dados"}
    return {"ok": True, "message": message, "display": f"Detalhes de {target.name}"}


@tool(
    "open_item",
    "Abre um arquivo ou pasta no aplicativo padrão do Windows (Explorer para pastas, "
    "Word/Bloco de Notas/navegador para arquivos). Use quando o usuário pedir "
    "'abrir', 'mostrar', 'ver' ou 'deixar aberto' algo.",
    schema(
        {
            "path": {
                "type": "string",
                "description": "Caminho ou nome do arquivo/pasta. Ex: 'Downloads/música', 'relatorio.docx'.",
            }
        },
        ["path"],
    ),
    label="Abrir arquivo/pasta",
)
def open_item(path: str) -> dict:
    raw = (path or "").strip()
    if not raw:
        return {"ok": False, "message": "Informe o caminho.", "display": "Nada informado"}
    try:
        # Tenta como arquivo; se não existir mas o nome casar com uma pasta, usa a pasta.
        try:
            target = resolve_file(raw)
        except Exception:
            target = resolve_folder(raw)
        if not target.exists():
            as_folder = resolve_folder(raw)
            if as_folder.exists():
                target = as_folder
        if not target.exists():
            return {"ok": False, "message": f"Não encontrei: {target}", "display": "Não encontrado"}
        if target.is_file() and is_executable_file(target):
            return {
                "ok": False,
                "message": (
                    f"'{target.name}' é um programa/script executável e o Jarvis não o abre "
                    "automaticamente por segurança. Se o usuário realmente quiser executar, use "
                    "run_command (que pede aprovação)."
                ),
                "display": "Executável bloqueado",
            }
        if not _open_in_explorer(target):
            return {"ok": False, "message": f"Não consegui abrir: {target}", "display": "Falha ao abrir"}
    except Exception as exc:
        return {"ok": False, "message": f"Erro ao abrir: {exc}", "display": "Falha ao abrir"}
    return {
        "ok": True,
        "message": f"Aberto: {target}",
        "path": str(target),
        "display": f"Abrindo {target.name}",
    }
