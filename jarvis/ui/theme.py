"""Paleta e estilos visuais do Jarvis."""

from __future__ import annotations

# Fundo / superfícies
BG = "#04070F"
SIDEBAR = "#070D19"
SURFACE = "#0B1526"
SURFACE_2 = "#101E34"
INPUT_BG = "#08111F"
BORDER = "#1B334F"
BORDER_SOFT = "#122539"
PANEL = "#060C17"

# Texto
TEXT = "#E8EFFA"
TEXT_SOFT = "#C3D2E6"
MUTED = "#8298B5"
DIM = "#5C7392"

# Cores de destaque
ACCENT = "#2F81F7"
ACCENT_DARK = "#1A57BE"
CYAN = "#38E1F0"
NEON = "#22D3EE"
ARC = "#5AA9FF"
GLOW = "#7DF9FF"
CORE = "#EAFEFF"
GREEN = "#3DDC97"
RED = "#F87171"
YELLOW = "#FBBF24"
PURPLE = "#A78BFA"

RADIUS = 14


def alpha(color: str, opacity: float) -> str:
    """Aplica opacidade a uma cor no formato aceito pelo Flet."""
    opacity = max(0.0, min(1.0, float(opacity)))
    return f"{color},{opacity}"
