"""Estilos compartilhados da interface."""

from __future__ import annotations

import flet as ft

from . import theme


def field(**kwargs) -> ft.TextField:
    """TextField com o visual escuro do Jarvis."""
    base = dict(
        filled=True,
        fill_color=theme.INPUT_BG,
        border_color=theme.BORDER,
        focused_border_color=theme.CYAN,
        border_radius=10,
        text_size=13,
        color=theme.TEXT,
        hint_style=ft.TextStyle(color=theme.DIM, size=12),
        label_style=ft.TextStyle(color=theme.MUTED, size=12),
        content_padding=ft.padding.symmetric(horizontal=14, vertical=12),
    )
    base.update(kwargs)
    return ft.TextField(**base)


def dropdown(**kwargs) -> ft.Dropdown:
    base = dict(
        filled=True,
        fill_color=theme.INPUT_BG,
        border_color=theme.BORDER,
        focused_border_color=theme.CYAN,
        border_radius=10,
        text_size=13,
        color=theme.TEXT,
        label_style=ft.TextStyle(color=theme.MUTED, size=12),
        content_padding=ft.padding.symmetric(horizontal=14, vertical=12),
    )
    base.update(kwargs)
    return ft.Dropdown(**base)


def section_title(text: str, subtitle: str = "") -> ft.Column:
    controls: list[ft.Control] = [
        ft.Text(text, size=14, weight=ft.FontWeight.W_600, color=theme.TEXT),
    ]
    if subtitle:
        controls.append(ft.Text(subtitle, size=11.5, color=theme.MUTED))
    return ft.Column(controls, spacing=2, tight=True)


def card(content: ft.Control, **kwargs) -> ft.Container:
    base = dict(
        content=content,
        bgcolor=theme.SURFACE,
        border=ft.border.all(1, theme.alpha(theme.CYAN, 0.12)),
        border_radius=theme.RADIUS,
        padding=ft.padding.all(18),
        shadow=[
            ft.BoxShadow(
                blur_radius=26,
                color=theme.alpha("#000000", 0.35),
                offset=ft.Offset(0, 10),
            )
        ],
    )
    base.update(kwargs)
    return ft.Container(**base)


def dot(color: str, size: int = 8) -> ft.Container:
    return ft.Container(width=size, height=size, border_radius=size / 2, bgcolor=color)
