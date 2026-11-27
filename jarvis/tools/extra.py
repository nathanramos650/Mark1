"""Ferramentas extras: cálculo exato, voz, janelas e apps em execução."""

from __future__ import annotations

import ast
import ctypes
import json
import math
import operator
import os
from typing import Any

from ..config import Config
from ..voice import speak, voice_ready
from .apps import _app_keywords, _enumerate_windows, _matching_processes, _normalize
from .base import schema, tool

# ---------------------------------------------------------------------------
# Calculadora segura (sem eval)
# ---------------------------------------------------------------------------

_BIN_OPS: dict[type, Any] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

_UNARY_OPS: dict[type, Any] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

_FUNCTIONS: dict[str, Any] = {
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "pow": pow,
    "sqrt": math.sqrt,
    "floor": math.floor,
    "ceil": math.ceil,
    "log": math.log,
    "log10": math.log10,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
}

_CONSTANTS: dict[str, float] = {"pi": math.pi, "e": math.e}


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
        left = _eval_node(node.left)
        right = _eval_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("expoente muito grande")
        return _BIN_OPS[type(node.op)](left, right)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        function = _FUNCTIONS.get(node.func.id)
        if function is not None and not node.keywords:
            return function(*[_eval_node(arg) for arg in node.args])
    raise ValueError("expressão não permitida")


def calculate_expression(expression: str) -> float | int:
    """Avalia uma expressão matemática simples sem executar código arbitrário."""
    text = (expression or "").strip()
    if not text:
        raise ValueError("expressão vazia")
    if len(text) > 300:
        raise ValueError("expressão muito longa")
    tree = ast.parse(text, mode="eval")
    value = _eval_node(tree)
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ValueError("resultado inválido")
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("resultado muito grande ou infinito")
        # Evita 0.30000000000000004 em operações comuns.
        return round(value, 10)
    return value


@tool(
    "calculate",
    "Faz um cálculo matemático exato. Use para contas, porcentagens, conversões "
    "simples e expressões como 'sqrt(144)', '15% de 240' ou '2**10'. "
    "Suporta + - * / // % ** e funções abs, round, min, max, sqrt, log, sin, cos, tan.",
    schema(
        {
            "expression": {
                "type": "string",
                "description": "Expressão matemática. Ex: '127*39', 'sqrt(144)', '(10+5)/3'.",
            }
        },
        ["expression"],
    ),
    label="Calcular",
)
def calculate(expression: str) -> dict:
    text = (expression or "").strip()
    # Linguagem natural comum: "15% de 240" -> "15/100*240"
    lowered = text.lower().replace(",", ".")
    if "% de " in lowered:
        left, _, right = lowered.partition("% de ")
        text = f"({left.strip()})/100*({right.strip()})"
    try:
        result = calculate_expression(text)
    except Exception as exc:
        return {
            "ok": False,
            "message": f"Não consegui calcular essa expressão: {exc}",
            "display": "Cálculo inválido",
        }
    return {
        "ok": True,
        "result": result,
        "message": f"Resultado: {result}",
        "display": f"{text} = {result}",
    }


@tool(
    "speak_text",
    "Fala um texto em voz alta no computador. Use quando o usuário pedir para "
    "você dizer, ler ou anunciar algo. Requer pyttsx3 instalado.",
    schema(
        {
            "text": {
                "type": "string",
                "description": "Texto curto que deve ser falado.",
            }
        },
        ["text"],
    ),
    label="Falar texto",
)
def speak_text(text: str) -> dict:
    content = (text or "").strip()
    if not content:
        return {"ok": False, "message": "Não há texto para falar.", "display": "Nada para falar"}
    language = "pt-BR"
    config = None
    try:
        config = Config.load()
        language = config.voice_language or language
    except Exception:
        pass
    if not voice_ready(config):
        return {
            "ok": False,
            "message": "Nenhuma voz configurada. Use Fish Audio ou instale pyttsx3.",
            "display": "Voz indisponível",
        }
    if len(content) > 500:
        content = content[:497] + "..."
    if not speak(content, language, config):
        return {"ok": False, "message": "Não consegui iniciar a voz.", "display": "Falha ao falar"}
    return {
        "ok": True,
        "message": "Texto falado em voz alta.",
        "display": "Falando agora",
    }


_WINDOW_ACTIONS: dict[str, int] = {
    "minimize": 6,
    "minimizar": 6,
    "minimise": 6,
    "maximize": 3,
    "maximizar": 3,
    "maximise": 3,
    "restore": 9,
    "restaurar": 9,
}


@tool(
    "window_control",
    "Minimiza, maximiza ou restaura a janela de um aplicativo aberto. "
    "Use para organizar janelas sem fechar o aplicativo.",
    schema(
        {
            "action": {
                "type": "string",
                "description": "Ação: minimize, maximize ou restore.",
                "enum": ["minimize", "maximize", "restore"],
            },
            "app_name": {
                "type": "string",
                "description": "Nome do app ou parte do título da janela. Ex: 'chrome', 'Word'.",
            },
        },
        ["action", "app_name"],
    ),
    label="Controlar janela",
)
def window_control(action: str, app_name: str) -> dict:
    command = _WINDOW_ACTIONS.get((action or "").strip().lower())
    if command is None:
        return {
            "ok": False,
            "message": "Ação inválida. Use minimize, maximize ou restore.",
            "display": "Ação inválida",
        }
    name = (app_name or "").strip()
    if not name:
        return {"ok": False, "message": "Informe o aplicativo.", "display": "Nenhum app informado"}
    if os.name != "nt":
        return {"ok": False, "message": "Só funciona no Windows.", "display": "Indisponível"}

    keywords = _app_keywords(name) or {_normalize(name)}
    processes = _matching_processes(keywords)
    pids = {proc.pid for proc in processes}
    own_pid = os.getpid()

    targets = [
        window
        for window in _enumerate_windows()
        if window["pid"] != own_pid
        and (
            window["pid"] in pids
            or (not pids and any(word in window["title"] for word in keywords))
        )
    ]
    if not targets:
        return {
            "ok": False,
            "message": f"Nenhuma janela aberta encontrada para '{app_name}'.",
            "display": f"{app_name} sem janela",
        }

    changed = 0
    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    for window in targets:
        try:
            user32.ShowWindow(window["hwnd"], command)
            changed += 1
        except Exception:
            continue
    if not changed:
        return {"ok": False, "message": "Não consegui alterar a janela.", "display": "Falha"}

    action_name = {6: "minimizada", 3: "maximizada", 9: "restaurada"}[command]
    return {
        "ok": True,
        "message": f"{changed} janela(s) {action_name}(s).",
        "display": f"Janela {action_name}: {app_name}",
    }


@tool(
    "list_running_apps",
    "Lista os aplicativos que estão abertos com janela visível no Windows. "
    "Use para responder 'o que está aberto?' ou para escolher uma janela.",
    schema(
        {
            "limit": {
                "type": "integer",
                "description": "Número máximo de apps na lista (padrão 25).",
            }
        },
    ),
    label="Listar apps abertos",
)
def list_running_apps(limit: int = 25) -> dict:
    try:
        maximum = max(1, min(int(limit or 25), 100))
    except (TypeError, ValueError):
        maximum = 25
    try:
        import psutil
    except Exception:
        return {"ok": False, "message": "psutil não está instalado.", "display": "Indisponível"}

    items: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    own_pid = os.getpid()
    for window in _enumerate_windows():
        if window["pid"] == own_pid:
            continue
        try:
            process_name = psutil.Process(window["pid"]).name()
        except Exception:
            process_name = ""
        title = window["title"]
        if not title and not process_name:
            continue
        key = (process_name.lower(), title)
        if key in seen:
            continue
        seen.add(key)
        items.append({"process": process_name, "title": title, "pid": window["pid"]})
        if len(items) >= maximum:
            break

    items.sort(key=lambda item: (item["process"].lower(), item["title"]))
    return {
        "ok": True,
        "count": len(items),
        "message": json.dumps(items, ensure_ascii=False),
        "display": f"{len(items)} aplicativo(s) aberto(s)",
    }
