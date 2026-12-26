"""Testes da versão Android (rodam no Windows com JARVIS_MOBILE_ROOT falso)."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
for _path in (ROOT, Path(__file__).resolve().parent):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

os.environ["JARVIS_MOBILE"] = "1"

from jarvis.config import Config  # noqa: E402
from jarvis.core.agent import Agent  # noqa: E402
from jarvis.core.llm import Reply, ToolCall  # noqa: E402
from jarvis_mobile import paths  # noqa: E402
from jarvis_mobile.runtime import runtime  # noqa: E402
from jarvis_mobile.tools import MobileToolkit, REGISTRY, execute  # noqa: E402
from jarvis_mobile.wake import strip_wake_word  # noqa: E402


class MobileDataCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self._env = patch.dict(os.environ, {
            "JARVIS_MOBILE_ROOT": str(self.base),
            "APPDATA": str(self.base / "dados"),
            "HOME": str(self.base / "home"),
            "USERPROFILE": str(self.base / "home"),
        })
        self._env.start()

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()


class TestMobilePaths(MobileDataCase):
    def test_special_folders_map_to_android_storage(self) -> None:
        self.assertEqual(paths.resolve_folder("downloads"), self.base / "Download")
        self.assertEqual(paths.resolve_folder("imagens"), self.base / "DCIM" / "Camera")
        self.assertEqual(paths.resolve_folder("documentos"), self.base / "Documents")

    def test_create_folder_uses_parent_and_does_not_use_alias_as_name(self) -> None:
        result = execute("create_folder", {"path": "música", "parent": "downloads"})
        self.assertTrue(result.ok, result.content)
        self.assertTrue((self.base / "Download" / "música").is_dir())
        self.assertFalse((self.base / "Music").exists())
        payload = json.loads(result.content)
        self.assertIn(str(self.base / "Download" / "música"), payload["display"])

    def test_create_folder_with_subfolders_and_app_private(self) -> None:
        self.assertTrue(execute("create_folder", {"path": "Projetos/2026", "parent": "app"}).ok)
        self.assertTrue((paths.private_root() / "Projetos" / "2026").is_dir())

    def test_write_read_move_and_trash(self) -> None:
        target = self.base / "Download" / "notas.txt"
        self.assertTrue(execute("write_file", {"path": str(target), "content": "Olá, Jarvis!"}).ok)
        self.assertIn("Olá, Jarvis!", execute("read_file", {"path": str(target)}).content)
        moved = self.base / "Documents" / "notas.txt"
        self.assertTrue(execute("move_file", {"source": str(target), "destination": str(moved)}).ok)
        self.assertFalse(target.exists())
        self.assertTrue(execute("delete_file", {"path": str(moved)}).ok)
        self.assertFalse(moved.exists())
        self.assertTrue(any(p.name == "notas.txt" for p in paths.trash_dir().iterdir()))

    def test_search_ignores_accents(self) -> None:
        deep = self.base / "Documents" / "a" / "b"
        deep.mkdir(parents=True)
        (deep / "Relatório Final.txt").write_text("x", encoding="utf-8")
        result = execute("search_files", {"query": "relatorio final"})
        self.assertTrue(result.ok)
        self.assertIn("Relatório Final.txt", result.content)


class TestMobileTools(MobileDataCase):
    def test_registry_is_separate_from_desktop(self) -> None:
        self.assertIn("calculate", REGISTRY)
        self.assertIn("open_app", REGISTRY)
        self.assertIn("get_location", REGISTRY)
        from jarvis.tools import REGISTRY as desktop
        self.assertNotIn("get_location", desktop)

    def test_calculate_and_coercion(self) -> None:
        result = execute("calculate", {"expression": "15% de 240"})
        self.assertTrue(result.ok, result.content)
        self.assertIn("36", result.content)
        self.assertFalse(execute("calculate", {"expression": "abc"}).ok)
        self.assertTrue(execute("set_timer", {"seconds": "1", "message": "teste"}).ok)

    def test_memory_requires_specific_term(self) -> None:
        execute("remember", {"fact": "O usuário se chama Nathan"})
        execute("remember", {"fact": "O usuário gosta de café"})
        self.assertFalse(execute("forget_memory", {"query": "a"}).ok)
        self.assertIn("Nathan", execute("recall_memory", {}).content)
        self.assertTrue(execute("forget_memory", {"query": "café"}).ok)

    def test_open_app_uses_deep_link_that_android_understands(self) -> None:
        urls: list[str] = []
        with patch.object(runtime, "launch_fn", lambda url: urls.append(url) or True):
            result = execute("open_app", {"name": "whatsapp"})
        self.assertTrue(result.ok)
        self.assertTrue(urls[0].startswith("https://wa.me"), urls)
        self.assertFalse(urls[0].startswith("intent:"))

    def test_copy_file_and_file_info(self) -> None:
        source = self.base / "Download" / "orig.txt"
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text("conteudo", encoding="utf-8")
        copied = execute(
            "copy_file",
            {"source": str(source), "destination": str(self.base / "Documents")},
        )
        self.assertTrue(copied.ok, copied.content)
        self.assertTrue((self.base / "Documents" / "orig.txt").exists())
        info = execute("file_info", {"path": str(self.base / "Documents" / "orig.txt")})
        self.assertTrue(info.ok, info.content)
        self.assertIn("orig.txt", info.content)

    def test_datetime_and_system_info(self) -> None:
        self.assertTrue(execute("get_datetime", {}).ok)
        self.assertTrue(execute("get_system_info", {}).ok)

    def test_prompt_is_mobile_and_includes_memory(self) -> None:
        from jarvis_mobile.prompt import system_prompt
        execute("remember", {"fact": "O usuário gosta de café"})
        prompt = system_prompt(Config())
        self.assertIn("Android", prompt)
        self.assertIn("café", prompt)
        self.assertIn("Jarvis", prompt)


class TestMobileUI(MobileDataCase):
    def test_update_uses_current_flet_api(self) -> None:
        from jarvis_mobile.app import JarvisApp

        calls: list[tuple] = []

        class FakePage:
            def update(self, *controls):
                calls.append(controls)

        app = JarvisApp.__new__(JarvisApp)
        app.page = FakePage()
        asyncio.run(app._update())
        self.assertEqual(len(calls), 1)

    def test_private_root_is_writable_appdata(self) -> None:
        self.assertEqual(paths.private_root(), self.base / "dados" / "Jarvis")

    def test_fish_key_from_build_is_applied(self) -> None:
        import jarvis_mobile.defaults as defaults
        from jarvis_mobile import defaults_apply

        with patch.object(defaults, "FISH_AUDIO_API_KEY", "sk-fish-do-build"):
            defaults_apply.apply()
        self.assertEqual(Config.load().fish_audio_api_key, "sk-fish-do-build")
        self.assertEqual(Config.load().tts_engine, "fish")

    def test_model_is_a_dropdown_and_fetch_fills_it(self) -> None:
        import flet as ft
        from jarvis_mobile.app import JarvisApp

        app = JarvisApp(MagicMock())
        self.assertIsInstance(app.model_dropdown, ft.Dropdown)
        self.assertIsNotNone(app.fetch_models_btn)

        async def no_save(event=None):
            return None

        with patch.object(app, "save_settings", no_save), patch(
            "jarvis_mobile.app.list_models", return_value=["modelo-a", "modelo-b"]
        ):
            asyncio.run(app.fetch_models())
        names = [option.key for option in app.model_dropdown.options]
        self.assertIn("modelo-a", names)
        self.assertIn("modelo-b", names)
        self.assertEqual(app.model_dropdown.value, "modelo-a")

    def test_build_without_running_loop_like_android(self) -> None:
        """No Android, main(page) roda fora do event loop."""
        from jarvis_mobile.app import JarvisApp

        loop = asyncio.new_event_loop()
        thread = threading.Thread(target=loop.run_forever, daemon=True)
        thread.start()
        try:
            class FakePage:
                overlay = []
                width = 400

                def update(self, *controls):
                    pass

                def add(self, *controls):
                    pass

                def run_task(self, handler, *args, **kwargs):
                    return asyncio.run_coroutine_threadsafe(handler(*args, **kwargs), loop)

            app = JarvisApp(FakePage())
            app.build()  # não pode levantar "no running event loop"
            self.assertTrue(app.nucleo._running)
            app.nucleo.stop()
        finally:
            loop.call_soon_threadsafe(loop.stop)
            thread.join(timeout=2)
            loop.close()

    def test_nucleo_changes_state_and_has_particles(self) -> None:
        from jarvis_mobile.nucleo import NucleoVisual

        nucleo = NucleoVisual(MagicMock(), size=120, fps=12)
        nucleo.set_state("processing")
        self.assertEqual(nucleo.state, "processing")
        self.assertGreaterEqual(len(nucleo.dots), 6)
        self.assertIsNotNone(nucleo.root)


class TestRateLimitMessage(unittest.TestCase):
    def test_429_is_friendly(self) -> None:
        from jarvis_mobile.app import _friendly_error

        text = _friendly_error("HTTP 429: Provider returned error")
        self.assertIn("limite", text.lower())
        self.assertNotIn("Provider returned error", text)


class TestWakeWord(unittest.TestCase):
    def test_variants(self) -> None:
        cases = {
            "Jarvis, cria uma pasta na Downloads": ("cria uma pasta na Downloads", True),
            "Ok Jarvis, abra o WhatsApp": ("abra o WhatsApp", True),
            "ei jarviz! pesquise o tempo": ("pesquise o tempo", True),
            "cria uma pasta": ("cria uma pasta", False),
        }
        for phrase, expected in cases.items():
            self.assertEqual(strip_wake_word(phrase), expected)


class TestMobileAgent(MobileDataCase):
    def test_agent_uses_mobile_toolkit(self) -> None:
        replies = [
            Reply(tool_calls=[ToolCall("1", "calculate", {"expression": "2+2"})]),
            Reply(text="Pronto! Deu 4."),
        ]
        config = Config()
        with patch.object(config, "is_ready", return_value=True), patch.object(
            config, "active", return_value={"kind": "openai", "api_key": "x", "base_url": "https://api.openai.com/v1"}
        ), patch("jarvis.core.agent.chat", side_effect=replies) as chat:
            agent = Agent(
                config, emit=lambda kind, payload: None, confirm=lambda t, d: True,
                toolkit=MobileToolkit,
            )
            answer = agent.run([], "Quanto é 2+2?")
        self.assertEqual(answer, "Pronto! Deu 4.")
        self.assertEqual(chat.call_count, 2)


if __name__ == "__main__":
    unittest.main()
