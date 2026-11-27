"""Pacote de ferramentas do Jarvis.

Importar este pacote registra todas as ferramentas disponíveis.
"""

from __future__ import annotations

import os

# No Android não importamos as ferramentas de Windows (ctypes/psutil/pywin32).
# O app mobile configura JARVIS_MOBILE=1 antes de importar qualquer módulo.
if os.getenv("JARVIS_MOBILE") != "1":
    from . import apps, extra, files, memory, system, web  # noqa: F401  (registram as tools)
from .base import (
    REGISTRY,
    Tool,
    ToolResult,
    anthropic_tools,
    execute_tool,
    gemini_tools,
    openai_tools,
    tool,
    tool_names,
    tools_for,
)

__all__ = [
    "REGISTRY",
    "Tool",
    "ToolResult",
    "anthropic_tools",
    "execute_tool",
    "gemini_tools",
    "openai_tools",
    "tool",
    "tool_names",
    "tools_for",
]
