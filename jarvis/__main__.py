"""Permite rodar com: python -m jarvis"""

from __future__ import annotations

import logging
import sys
import traceback


def _configure_logging() -> None:
    try:
        from .config import app_data_dir

        log_file = app_data_dir() / "jarvis.log"
        logging.basicConfig(
            filename=str(log_file),
            level=logging.INFO,
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
            encoding="utf-8",
        )
    except Exception:
        logging.basicConfig(level=logging.INFO)


def main() -> None:
    _configure_logging()

    def _hook(exc_type, exc_value, exc_tb):
        logging.error("Erro não tratado:\n%s", "".join(traceback.format_exception(exc_type, exc_value, exc_tb)))
        sys.__excepthook__(exc_type, exc_value, exc_tb)

    sys.excepthook = _hook

    from .ui.app import run

    run()


if __name__ == "__main__":
    main()
