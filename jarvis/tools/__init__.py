"""Pacote de ferramentas do Jarvis.

Importar este pacote registra todas as ferramentas disponíveis.
"""

from __future__ import annotations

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
