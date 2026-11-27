"""Memória de longo prazo do Jarvis (fatos que ele deve lembrar entre conversas)."""

from __future__ import annotations

import re
from datetime import datetime

from ..config import memory_path
from .base import schema, tool

MAX_MEMORY_CHARS = 4000


def _read_raw() -> str:
    path = memory_path()
    if not path.exists():
        return ""
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def memory_text(limit: int = 2500) -> str:
    """Texto da memória para injetar no prompt do sistema."""
    raw = _read_raw().strip()
    if not raw:
        return ""
    facts = [line for line in raw.splitlines() if line.strip() and not line.startswith("#")]
    if sum(len(line) + 1 for line in facts) <= limit:
        return "\n".join(facts)
    # Estourou o limite: antes cortava o texto no meio de uma linha e perdia SEMPRE os
    # fatos mais antigos (nome, preferências). Agora mantém linhas inteiras: os primeiros
    # fatos (base) + os mais recentes, e avisa que há mais.
    head_budget, tail_budget = limit // 3, limit - limit // 3 - 60
    head: list[str] = []
    used = 0
    for line in facts:
        if used + len(line) + 1 > head_budget:
            break
        head.append(line)
        used += len(line) + 1
    tail: list[str] = []
    used = 0
    for line in reversed(facts[len(head):]):
        if used + len(line) + 1 > tail_budget:
            break
        tail.append(line)
        used += len(line) + 1
    tail.reverse()
    omitted = len(facts) - len(head) - len(tail)
    middle = [f"(... {omitted} fato(s) omitidos; use recall_memory para ver tudo)"] if omitted > 0 else []
    return "\n".join(head + middle + tail)


@tool(
    "remember",
    "Guarda um fato importante sobre o usuário para lembrar em conversas futuras "
    "(nome, preferências, projetos, rotina).",
    schema(
        {
            "fact": {
                "type": "string",
                "description": "Fato curto e objetivo. Ex: 'O usuário se chama Nathan e usa Windows 11'.",
            }
        },
        ["fact"],
    ),
    label="Memorizar",
)
def remember(fact: str) -> dict:
    text = re.sub(r"\s+", " ", (fact or "").strip())
    if not text:
        return {"ok": False, "message": "Nada para memorizar.", "display": "Memória vazia"}

    path = memory_path()
    existing = _read_raw()
    key = text.lower()
    for line in existing.splitlines():
        if key and key in line.lower():
            return {"ok": True, "message": "Já estava na memória.", "display": "Já memorizado"}

    entry = f"- [{datetime.now():%d/%m/%Y}] {text}\n"
    try:
        with path.open("a", encoding="utf-8") as handle:
            if not existing:
                handle.write("# Memória do Jarvis\n\n")
            handle.write(entry)
    except OSError as exc:
        return {"ok": False, "message": f"Não consegui salvar na memória: {exc}", "display": "Falha ao memorizar"}

    return {"ok": True, "message": "Memorizado com sucesso.", "display": "Fato memorizado"}


@tool(
    "recall_memory",
    "Mostra tudo o que o Jarvis já memorizou sobre o usuário.",
    schema({}),
    label="Consultar memória",
)
def recall_memory() -> dict:
    raw = _read_raw().strip()
    if not raw:
        return {"ok": True, "message": "A memória está vazia.", "display": "Memória vazia"}
    return {
        "ok": True,
        "message": raw[:MAX_MEMORY_CHARS],
        "display": "Memória consultada",
    }


@tool(
    "forget_memory",
    "Apaga da memória os fatos que contenham o texto informado.",
    schema(
        {
            "query": {
                "type": "string",
                "description": "Trecho do fato que deve ser esquecido.",
            }
        },
        ["query"],
    ),
    label="Esquecer fato",
)
def forget_memory(query: str) -> dict:
    term = (query or "").strip().lower()
    if not term:
        return {"ok": False, "message": "Informe o que devo esquecer.", "display": "Nada informado"}
    if len(term) < 4:
        # "a" ou "de" apagariam quase toda a memória.
        return {
            "ok": False,
            "message": "Termo muito curto para esquecer com segurança. Use um trecho mais específico do fato.",
            "display": "Termo muito curto",
        }

    raw = _read_raw()
    lines = raw.splitlines(keepends=True)
    kept = [line for line in lines if line.startswith("#") or term not in line.lower()]
    removed = len(lines) - len(kept)
    if removed == 0:
        return {"ok": False, "message": "Não encontrei nada com esse texto na memória.", "display": "Nada encontrado"}

    try:
        memory_path().write_text("".join(kept), encoding="utf-8")
    except OSError as exc:
        return {"ok": False, "message": f"Erro ao salvar memória: {exc}", "display": "Falha ao esquecer"}

    return {"ok": True, "message": f"{removed} linha(s) removida(s) da memória.", "display": "Memória atualizada"}
