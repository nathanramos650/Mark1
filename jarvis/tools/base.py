"""Registro de ferramentas que o Jarvis pode executar no computador."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable

# Limite de caracteres devolvido ao modelo por ferramenta
MAX_RESULT_CHARS = 6000


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    fn: Callable[..., dict[str, Any]]
    requires_approval: bool = False
    label: str = ""


@dataclass
class ToolResult:
    ok: bool
    content: str
    summary: str
    display: str = ""


REGISTRY: dict[str, Tool] = {}


def tool(
    name: str,
    description: str,
    parameters: dict[str, Any] | None = None,
    requires_approval: bool = False,
    label: str = "",
):
    """Decorador que registra uma função como ferramenta do assistente."""

    def decorator(fn: Callable[..., dict[str, Any]]):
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


def _schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required or [],
    }


# ---------------------------------------------------------------------------
# Schemas por provedor
# ---------------------------------------------------------------------------


def openai_tools() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters,
            },
        }
        for t in REGISTRY.values()
    ]


def anthropic_tools() -> list[dict[str, Any]]:
    return [
        {
            "name": t.name,
            "description": t.description,
            "input_schema": t.parameters,
        }
        for t in REGISTRY.values()
    ]


def gemini_tools() -> list[dict[str, Any]]:
    # A conversão de schema para o Gemini acontece em core/llm.py
    return [
        {
            "name": t.name,
            "description": t.description,
            "input_schema": t.parameters,
        }
        for t in REGISTRY.values()
    ]


def tools_for(kind: str) -> list[dict[str, Any]]:
    if kind == "anthropic":
        return anthropic_tools()
    if kind == "gemini":
        return gemini_tools()
    return openai_tools()


# ---------------------------------------------------------------------------
# Execução
# ---------------------------------------------------------------------------


def execute_tool(name: str, arguments: dict[str, Any]) -> ToolResult:
    tool_def = REGISTRY.get(name)
    if tool_def is None:
        return ToolResult(
            ok=False,
            content=json.dumps(
                {"ok": False, "message": f"Ferramenta desconhecida: {name}"}, ensure_ascii=False
            ),
            summary=f"Ferramenta inexistente: {name}",
        )

    # Remove chaves extras que alguns modelos inventam
    properties = tool_def.parameters.get("properties")
    if isinstance(properties, dict):
        arguments = {key: value for key, value in (arguments or {}).items() if key in properties}

    try:
        result = tool_def.fn(**arguments)
        if not isinstance(result, dict):
            result = {"ok": True, "message": str(result)}
    except TypeError as exc:
        result = {
            "ok": False,
            "message": f"Argumentos inválidos para {name}: {exc}",
        }
    except Exception as exc:  # nunca derrubar o app por causa de uma ferramenta
        result = {
            "ok": False,
            "message": f"Erro ao executar {name}: {type(exc).__name__}: {exc}",
        }

    ok = bool(result.get("ok", True))
    message = str(result.get("message", "")).strip() or ("Concluído." if ok else "Falhou.")
    payload = dict(result)
    payload["ok"] = ok
    payload["message"] = message

    content = json.dumps(payload, ensure_ascii=False, default=str)
    if len(content) > MAX_RESULT_CHARS:
        content = content[:MAX_RESULT_CHARS] + "... (resultado truncado)"

    display = str(result.get("display") or message)
    if len(display) > 140:
        display = display[:137] + "..."

    return ToolResult(ok=ok, content=content, summary=display, display=display)


def tool_names() -> list[str]:
    return list(REGISTRY.keys())


__all__ = [
    "REGISTRY",
    "Tool",
    "ToolResult",
    "execute_tool",
    "gemini_tools",
    "anthropic_tools",
    "openai_tools",
    "tools_for",
    "tool",
    "schema",
    "tool_names",
]

schema = _schema
