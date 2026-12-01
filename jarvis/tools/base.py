"""Registro de ferramentas que o Jarvis pode executar no computador."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable

# Limite de caracteres devolvido ao modelo por ferramenta
MAX_RESULT_CHARS = 14000  # cabe o padrão de read_file (12000) sem cortar o JSON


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


def openai_tools(registry: dict[str, Tool] | None = None) -> list[dict[str, Any]]:
    active = REGISTRY if registry is None else registry
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters,
            },
        }
        for t in active.values()
    ]


def anthropic_tools(registry: dict[str, Tool] | None = None) -> list[dict[str, Any]]:
    active = REGISTRY if registry is None else registry
    return [
        {
            "name": t.name,
            "description": t.description,
            "input_schema": t.parameters,
        }
        for t in active.values()
    ]


def gemini_tools(registry: dict[str, Tool] | None = None) -> list[dict[str, Any]]:
    # A conversão de schema para o Gemini acontece em core/llm.py
    active = REGISTRY if registry is None else registry
    return [
        {
            "name": t.name,
            "description": t.description,
            "input_schema": t.parameters,
        }
        for t in active.values()
    ]


def tools_for(kind: str, registry: dict[str, Tool] | None = None) -> list[dict[str, Any]]:
    if kind == "anthropic":
        return anthropic_tools(registry)
    if kind == "gemini":
        return gemini_tools(registry)
    return openai_tools(registry)


# ---------------------------------------------------------------------------
# Execução
# ---------------------------------------------------------------------------


_TRUE = {"true", "1", "sim", "yes", "y", "verdadeiro", "on"}
_FALSE = {"false", "0", "nao", "não", "no", "n", "falso", "off", ""}


def _coerce(value: Any, spec: dict[str, Any], key: str) -> Any:
    """Converte o valor que o modelo mandou para o tipo declarado no schema.

    Modelos pequenos costumam mandar "false" (texto) em vez de false (booleano);
    em Python, a string "false" é verdadeira e a ferramenta faria o contrário.
    """
    kind = spec.get("type")
    if value is None:
        return None
    if kind == "boolean":
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        text = str(value).strip().lower()
        if text in _TRUE:
            return True
        if text in _FALSE:
            return False
        raise ValueError(f"'{key}' deve ser true ou false")
    if kind in ("integer", "number"):
        if isinstance(value, bool):
            raise ValueError(f"'{key}' deve ser um número")
        try:
            number = float(str(value).strip().replace(",", ".")) if isinstance(value, str) else float(value)
        except (TypeError, ValueError):
            raise ValueError(f"'{key}' deve ser um número") from None
        if kind == "integer":
            return int(round(number))
        return int(number) if number.is_integer() and isinstance(value, int) else number
    if kind == "string":
        if isinstance(value, str):
            value_text = value
        elif isinstance(value, (dict, list)):
            value_text = json.dumps(value, ensure_ascii=False)
        else:
            value_text = str(value)
        enum = spec.get("enum")
        if enum and value_text not in enum:
            lowered = {str(item).lower(): item for item in enum}
            if value_text.strip().lower() in lowered:
                return lowered[value_text.strip().lower()]
            raise ValueError(f"'{key}' deve ser um destes valores: {', '.join(map(str, enum))}")
        return value_text
    return value


def _error(message: str) -> ToolResult:
    return ToolResult(
        ok=False,
        content=json.dumps({"ok": False, "message": message}, ensure_ascii=False),
        summary=message[:137] + "..." if len(message) > 140 else message,
    )


def execute_tool(
    name: str, arguments: dict[str, Any], registry: dict[str, Tool] | None = None
) -> ToolResult:
    active = REGISTRY if registry is None else registry
    tool_def = active.get(name)
    if tool_def is None:
        return _error(f"Ferramenta desconhecida: {name}. Use apenas as ferramentas da lista.")

    arguments = dict(arguments or {})
    if "_raw" in arguments and len(arguments) == 1:
        # O modelo mandou JSON inválido (geralmente cortado). Antes isso virava
        # um "argumento faltando" confuso; agora o erro diz o que aconteceu.
        return _error(
            f"Os argumentos de {name} chegaram como JSON inválido. "
            "Provavelmente o conteúdo era grande demais e foi cortado pelo limite de resposta do modelo. "
            "Divida em partes menores (para arquivos: write_file com append=true em vários passos) "
            "e chame a ferramenta de novo com um objeto JSON completo e válido."
        )

    properties = tool_def.parameters.get("properties")
    required = list(tool_def.parameters.get("required") or [])
    if isinstance(properties, dict):
        unknown = [key for key in arguments if key not in properties]
        arguments = {key: value for key, value in arguments.items() if key in properties}
        try:
            for key in list(arguments):
                arguments[key] = _coerce(arguments[key], properties[key], key)
        except ValueError as exc:
            return _error(f"Argumento inválido em {name}: {exc}.")
        missing = [key for key in required if arguments.get(key) is None]  # "" é válido (ex.: arquivo vazio)
        if missing:
            accepted = ", ".join(properties) or "nenhum"
            hint = f" (você enviou: {', '.join(unknown)})" if unknown else ""
            return _error(
                f"Faltou o parâmetro obrigatório {', '.join(repr(m) for m in missing)} em {name}{hint}. "
                f"Parâmetros aceitos: {accepted}."
            )

    try:
        result = tool_def.fn(**arguments)
        if not isinstance(result, dict):
            result = {"ok": True, "message": str(result)}
    except TypeError as exc:
        result = {"ok": False, "message": f"Argumentos inválidos para {name}: {exc}"}
    except Exception as exc:  # nunca derrubar o app por causa de uma ferramenta
        result = {"ok": False, "message": f"Erro ao executar {name}: {type(exc).__name__}: {exc}"}

    ok = bool(result.get("ok", True))
    message = str(result.get("message", "")).strip() or ("Concluído." if ok else "Falhou.")
    payload = dict(result)
    payload["ok"] = ok
    payload["message"] = message

    content = json.dumps(payload, ensure_ascii=False, default=str)
    if len(content) > MAX_RESULT_CHARS:
        # Corta só o campo "message": o JSON continua válido (antes ficava
        # quebrado e o agente não conseguia ler o erro/resultado).
        overflow = len(content) - MAX_RESULT_CHARS + 60
        payload["message"] = message[: max(200, len(message) - overflow)] + "… [resultado truncado]"
        payload["truncated"] = True
        content = json.dumps(payload, ensure_ascii=False, default=str)
        if len(content) > MAX_RESULT_CHARS + 2000:  # outros campos enormes
            payload = {"ok": ok, "message": payload["message"][:2000], "truncated": True}
            content = json.dumps(payload, ensure_ascii=False, default=str)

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
