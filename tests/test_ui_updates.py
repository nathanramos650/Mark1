"""Testes do coalescer de atualizações da interface (sem abrir janela Flet)."""

from __future__ import annotations

import asyncio
import queue
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from jarvis.ui.app import JarvisApp  # noqa: E402


def _fake_app() -> JarvisApp:
    app = JarvisApp.__new__(JarvisApp)
    app.events = queue.Queue()
    app.page = MagicMock()
    app._ui_dirty_controls = {}
    app._ui_dirty_page = False
    app._ui_last_flush = 0.0
    app._ui_fail_logged = 0.0
    return app


async def _pump_once(app: JarvisApp) -> None:
    task = asyncio.create_task(app._pump())
    await asyncio.sleep(0.25)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


class TestUICoalescer(unittest.TestCase):
    def test_controls_are_sent_in_one_update(self) -> None:
        app = _fake_app()
        first, second = MagicMock(), MagicMock()
        app._request_ui_update(first)
        app._request_ui_update(second)
        app._request_ui_update(first)  # duplicata não gera update extra
        asyncio.run(_pump_once(app))
        self.assertEqual(app.page.update.call_count, 1)
        self.assertEqual(app.page.update.call_args.args, (first, second))
        self.assertFalse(app._ui_dirty_controls)

    def test_status_event_reaches_the_screen(self) -> None:
        app = _fake_app()
        app.status_text = MagicMock()
        app.spinner = MagicMock()
        app.events.put(("status", {"text": "Pensando..."}))
        asyncio.run(_pump_once(app))
        self.assertEqual(app.page.update.call_count, 1)
        self.assertEqual(app.status_text.value, "Pensando...")

    def test_full_page_request_wins_over_controls(self) -> None:
        app = _fake_app()
        app._request_ui_update(MagicMock())
        app._request_ui_update()  # sem controles: página inteira
        asyncio.run(_pump_once(app))
        self.assertEqual(app.page.update.call_count, 1)
        self.assertEqual(app.page.update.call_args.args, ())
        self.assertFalse(app._ui_dirty_page)
        self.assertFalse(app._ui_dirty_controls)


if __name__ == "__main__":
    unittest.main()
