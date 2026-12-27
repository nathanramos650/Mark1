"""Política de apps que o Jarvis pode abrir no Android (sem depender do Flet).

A lista fica em ``config.json`` (``mobile_allowed_apps``):
- ``None``  -> todos os apps conhecidos são permitidos (padrão, preserves upgrades);
- ``[]``    -> nenhum app pode ser aberto pelo agente;
- ``[...]`` -> apenas os pacotes/nomes marcados em Ajustes > Apps permitidos.
"""

from __future__ import annotations

from typing import Any

from jarvis.config import Config

from . import paths

# Nome falado / alias -> pacote Android
_PACKAGES: dict[str, str] = {
    "whatsapp": "com.whatsapp", "zap": "com.whatsapp",
    "youtube": "com.google.android.youtube",
    "instagram": "com.instagram.android",
    "facebook": "com.facebook.katana",
    "telegram": "org.telegram.messenger",
    "spotify": "com.spotify.music",
    "netflix": "com.netflix.mediaclient",
    "gmail": "com.google.android.gm",
    "maps": "com.google.android.apps.maps", "mapa": "com.google.android.apps.maps",
    "drive": "com.google.android.apps.docs",
    "câmera": "com.android.camera2", "camera": "com.android.camera2",
    "galeria": "com.google.android.apps.photos", "fotos": "com.google.android.apps.photos",
    "navegador": "com.android.chrome", "chrome": "com.android.chrome",
    "loja": "com.android.vending", "play store": "com.android.vending",
    "calculadora": "com.google.android.calculator",
    "relógio": "com.google.android.deskclock", "relogio": "com.google.android.deskclock",
    # Apps populares (ampliação pedida nas notas da retomada Android).
    "tiktok": "com.zhiliaoapp.musically",
    "uber": "com.ubercab",
    "99": "com.99app", "99pop": "com.99app",
    "ifood": "br.com.ifood",
    "rappi": "com.rappi",
    "discord": "com.discord",
    "x": "com.twitter.android", "twitter": "com.twitter.android",
    "linkedin": "com.linkedin.android",
    "mercado livre": "com.mercadolibre", "mercadolivre": "com.mercadolibre", "ml": "com.mercadolibre",
    "shopee": "com.shopee.br",
    "amazon": "com.amazon.mShop.android.shopping",
    "magalu": "br.com.magazineluiza", "magazine luiza": "br.com.magazineluiza",
    "shein": "com.shein",
    "nubank": "com.nubank",
    "itau": "br.com.itau", "itaú": "br.com.itau",
    "bradesco": "com.bradesco",
    "banco do brasil": "br.com.bb.android", "bb": "br.com.bb.android",
    "caixa": "br.com.caixa", "caixa economica": "br.com.caixa", "caixa econômica": "br.com.caixa",
    "waze": "com.waze",
    "twitch": "tv.twitch.android.app",
    "reddit": "com.reddit.frontpage",
    "pinterest": "com.pinterest",
    "snapchat": "com.snapchat.android",
    "teams": "com.microsoft.teams",
    "zoom": "us.zoom.videomeetings",
    "meet": "com.google.android.apps.meetings",
}

# Links que o Android resolve no app instalado quando ele existe (e no navegador quando não).
# "intent:#Intent;package=...;end" NÃO é tratado pelo Android fora do Chrome e o Flet
# engole a falha silenciosamente.
_APP_LINKS: dict[str, str] = {
    "com.whatsapp": "https://wa.me/",
    "com.google.android.youtube": "https://www.youtube.com/",
    "com.instagram.android": "https://www.instagram.com/",
    "com.facebook.katana": "https://www.facebook.com/",
    "org.telegram.messenger": "https://t.me/",
    "com.spotify.music": "https://open.spotify.com/",
    "com.netflix.mediaclient": "https://www.netflix.com/browse",
    "com.google.android.gm": "mailto:",
    "com.google.android.apps.maps": "geo:0,0?q=",
    "com.google.android.apps.docs": "https://drive.google.com/",
    "com.android.chrome": "https://www.google.com/",
    "com.android.vending": "https://play.google.com/store",
    "com.zhiliaoapp.musically": "https://www.tiktok.com/",
    "com.ubercab": "https://m.uber.com/",
    "com.99app": "https://99app.com/",
    "br.com.ifood": "https://www.ifood.com.br/",
    "com.rappi": "https://www.rappi.com.br/",
    "com.discord": "https://discord.com/app",
    "com.twitter.android": "https://x.com/",
    "com.linkedin.android": "https://www.linkedin.com/",
    "com.mercadolibre": "https://www.mercadolivre.com.br/",
    "com.shopee.br": "https://shopee.com.br/",
    "com.waze": "https://www.waze.com/",
    "tv.twitch.android.app": "https://www.twitch.tv/",
    "com.reddit.frontpage": "https://www.reddit.com/",
    "com.pinterest": "https://www.pinterest.com/",
    "com.snapchat.android": "https://www.snapchat.com/",
    "com.microsoft.teams": "https://teams.microsoft.com/",
    "us.zoom.videomeetings": "https://zoom.us/",
    "com.google.android.apps.meetings": "https://meet.google.com/",
}

APP_LABELS: dict[str, str] = {
    "com.whatsapp": "WhatsApp",
    "com.google.android.youtube": "YouTube",
    "com.instagram.android": "Instagram",
    "com.facebook.katana": "Facebook",
    "org.telegram.messenger": "Telegram",
    "com.spotify.music": "Spotify",
    "com.netflix.mediaclient": "Netflix",
    "com.google.android.gm": "Gmail",
    "com.google.android.apps.maps": "Google Maps",
    "com.google.android.apps.docs": "Google Drive",
    "com.android.camera2": "Câmera",
    "com.google.android.apps.photos": "Galeria / Fotos",
    "com.android.chrome": "Chrome",
    "com.android.vending": "Play Store",
    "com.google.android.calculator": "Calculadora",
    "com.google.android.deskclock": "Relógio",
    "com.zhiliaoapp.musically": "TikTok",
    "com.ubercab": "Uber",
    "com.99app": "99",
    "br.com.ifood": "iFood",
    "com.rappi": "Rappi",
    "com.discord": "Discord",
    "com.twitter.android": "X (Twitter)",
    "com.linkedin.android": "LinkedIn",
    "com.mercadolibre": "Mercado Livre",
    "com.shopee.br": "Shopee",
    "com.amazon.mShop.android.shopping": "Amazon",
    "br.com.magazineluiza": "Magalu",
    "com.shein": "Shein",
    "com.nubank": "Nubank",
    "br.com.itau": "Itaú",
    "com.bradesco": "Bradesco",
    "br.com.bb.android": "Banco do Brasil",
    "br.com.caixa": "Caixa",
    "com.waze": "Waze",
    "tv.twitch.android.app": "Twitch",
    "com.reddit.frontpage": "Reddit",
    "com.pinterest": "Pinterest",
    "com.snapchat.android": "Snapchat",
    "com.microsoft.teams": "Microsoft Teams",
    "us.zoom.videomeetings": "Zoom",
    "com.google.android.apps.meetings": "Google Meet",
}


def known_apps() -> list[tuple[str, str]]:
    """Lista ordenada de (pacote, nome amigável) para a tela de Ajustes."""
    packages = sorted(set(_PACKAGES.values()) | set(APP_LABELS))
    return [(pkg, APP_LABELS.get(pkg, pkg)) for pkg in packages]


def allowed_apps(config: Config | None = None) -> list[str] | None:
    """Devolve a lista de pacotes permitidos, ou None quando todos são permitidos."""
    cfg = config or Config.load()
    value: Any = getattr(cfg, "mobile_allowed_apps", None)
    if value is None or not isinstance(value, (list, tuple, set)):
        return None
    return [str(item) for item in value if isinstance(item, str) and item.strip()]


def app_allowed(package: str, name: str = "", config: Config | None = None) -> bool:
    """True se o pacote pode ser aberto de acordo com a lista do usuário."""
    allowed = allowed_apps(config)
    if allowed is None:
        return True
    tokens = set()
    for entry in allowed:
        norm = paths._normalize(entry)
        if norm:
            tokens.add(norm)
            mapped = _PACKAGES.get(norm)
            if mapped:
                tokens.add(paths._normalize(mapped))
    candidates = {paths._normalize(package or "")}
    if name:
        candidates.add(paths._normalize(name))
    for alias, pkg in _PACKAGES.items():
        if pkg == package:
            candidates.add(paths._normalize(alias))
    return bool(candidates & tokens)


__all__ = [
    "_PACKAGES", "_APP_LINKS", "APP_LABELS", "known_apps", "allowed_apps", "app_allowed",
]
