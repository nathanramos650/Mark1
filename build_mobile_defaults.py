"""Gera os padrões do celular a partir da configuração salva no desktop.

Usado por gerar_apk.bat: escreve build/mobile_app/jarvis_mobile/defaults.py com
a chave Fish Audio configurada no PC, para o app já abrir com ela preenchida.

Para APK público, passe ``--public`` ou defina ``JARVIS_PUBLIC_APK=1``: a chave
nunca é lida nem embutida no build.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def main() -> None:
    args = sys.argv[1:]
    public = "--public" in args or os.getenv("JARVIS_PUBLIC_APK", "").strip().lower() in {
        "1", "true", "yes", "sim",
    }
    positional = [arg for arg in args if arg != "--public"]
    output = Path(positional[0]) if positional else Path("build/mobile_app/jarvis_mobile/defaults.py")
    key = ""
    if not public:
        source = Path(os.getenv("APPDATA", "")) / "Jarvis" / "config.json"
        try:
            data = json.loads(source.read_text(encoding="utf-8"))
            key = str(data.get("fish_audio_api_key") or "").strip()
        except Exception:
            pass

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        '"""Padrões injetados no build — não editar à mão."""\n'
        f"FISH_AUDIO_API_KEY = {key!r}\n",
        encoding="utf-8",
    )
    if public:
        print("Fish Audio no APK: removida (build público)")
    else:
        print("Fish Audio no APK:", "preenchida" if key else "não encontrada no desktop")


if __name__ == "__main__":
    main()
