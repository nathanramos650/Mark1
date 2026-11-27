"""Testes da versão Android (rodam no Windows com JARVIS_MOBILE_ROOT falso)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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

    def test_open_app_uses_intent_and_falls_back_to_store(self) -> None:
        urls: list[str] = []
        with patch.object(runtime, "launch_fn", lambda url: urls.append(url) or True):
            result = execute("open_app", {"name": "whatsapp"})
        self.assertTrue(result.ok)
        self.assertIn("com.whatsapp", urls[0])

    def test_prompt_is_mobile_and_includes_memory(self) -> None:
        from jarvis_mobile.prompt import system_prompt
        execute("remember", {"fact": "O usuário gosta de café"})
        prompt = system_prompt(Config())
        self.assertIn("Android", prompt)
        self.assertIn("café", prompt)
        self.assertIn("Jarvis", prompt)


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
