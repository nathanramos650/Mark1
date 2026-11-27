"""Testes rápidos do Jarvis (sem rede e sem mexer nos dados reais do usuário)."""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from jarvis.config import Config  # noqa: E402
from jarvis.core import llm  # noqa: E402
from jarvis.core.agent import Agent  # noqa: E402
from jarvis.core.llm import Reply, ToolCall  # noqa: E402
from jarvis.core.sessions import load_sessions, new_session, save_sessions, title_from  # noqa: E402
from jarvis.tools.base import ToolResult, execute_tool  # noqa: E402
from jarvis.tools.extra import calculate_expression  # noqa: E402
from jarvis.tools.memory import forget_memory, recall_memory, remember  # noqa: E402


class IsolatedData(unittest.TestCase):
    """Aponta APPDATA para uma pasta temporária durante o teste."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_appdata = os.environ.get("APPDATA")
        os.environ["APPDATA"] = self._tmp.name

    def tearDown(self) -> None:
        if self._old_appdata is None:
            os.environ.pop("APPDATA", None)
        else:
            os.environ["APPDATA"] = self._old_appdata
        self._tmp.cleanup()

    @staticmethod
    def ready_config() -> Config:
        config = Config()
        config.active_provider = "custom"
        config.providers["custom"] = {
            "model": "modelo-teste",
            "base_url": "http://localhost/v1",
            "api_key": "",
            "needs_key": False,
        }
        return config


class TestCalculator(IsolatedData):
    def test_expressions(self) -> None:
        self.assertEqual(calculate_expression("2 + 3 * 4"), 14)
        self.assertEqual(calculate_expression("sqrt(144)"), 12)
        self.assertEqual(calculate_expression("2 ** 10"), 1024)

    def test_rejects_code(self) -> None:
        with self.assertRaises(ValueError):
            calculate_expression("__import__('os').system('echo oi')")
        with self.assertRaises(ValueError):
            calculate_expression("open('x')")

    def test_tool_filters_unknown_arguments(self) -> None:
        result = execute_tool("calculate", {"expression": "127*39", "inventado": 123})
        self.assertTrue(result.ok)
        self.assertIn("4953", result.content)

    def test_percentage_phrase(self) -> None:
        result = execute_tool("calculate", {"expression": "15% de 240"})
        self.assertTrue(result.ok)
        self.assertIn("36", result.content)

    def test_division_by_zero_is_reported(self) -> None:
        result = execute_tool("calculate", {"expression": "1/0"})
        self.assertFalse(result.ok)

    def test_overflow_is_reported(self) -> None:
        result = execute_tool("calculate", {"expression": "1e308*10"})
        self.assertFalse(result.ok)
        with self.assertRaises(ValueError):
            calculate_expression("1e308*10")

    def test_speak_text_with_bad_config(self) -> None:
        from jarvis.tools.extra import speak_text

        config = self.ready_config()
        config.voice_language = ""
        config.fish_audio_api_key = ""
        result = speak_text("olá")
        # Não deve lançar NameError mesmo com voice_language vazia.
        self.assertIsInstance(result, dict)
        self.assertIn("ok", result)


class TestMemoryAndSessions(IsolatedData):
    def test_memory_roundtrip(self) -> None:
        self.assertTrue(remember("O usuário gosta de café")["ok"])
        self.assertIn("café", recall_memory()["message"])
        # Não duplica fatos repetidos.
        remember("O usuário gosta de café")
        self.assertEqual(recall_memory()["message"].count("gosta de café"), 1)
        forget_memory("café")
        self.assertNotIn("gosta de café", recall_memory()["message"])

    def test_sessions_roundtrip(self) -> None:
        session = new_session()
        session["display"] = [{"role": "user", "text": "Olá, Jarvis"}]
        save_sessions([session])
        loaded = load_sessions()
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0]["id"], session["id"])
        self.assertEqual(loaded[0]["display"], session["display"])

    def test_title_from(self) -> None:
        self.assertEqual(title_from("  Olá   mundo  "), "Olá mundo")
        self.assertEqual(title_from(""), "Nova conversa")

    def test_config_ready(self) -> None:
        config = self.ready_config()
        self.assertTrue(config.is_ready())
        config.providers["custom"]["model"] = ""
        self.assertFalse(config.is_ready())

    def test_preferences_persist(self) -> None:
        config = self.ready_config()
        config.user_name = "Nathan"
        config.max_steps = 9
        config.voice_language = "pt-BR"
        config.confirm_actions = False
        config.tts_engine = "fish"
        config.fish_audio_api_key = "test-key"
        config.fish_audio_reference_id = "test-ref"
        config.save()

        loaded = Config.load()
        self.assertEqual(loaded.user_name, "Nathan")
        self.assertEqual(loaded.max_steps, 9)
        self.assertEqual(loaded.voice_language, "pt-BR")
        self.assertFalse(loaded.confirm_actions)
        self.assertEqual(loaded.tts_engine, "fish")
        self.assertEqual(loaded.fish_audio_reference_id, "test-ref")

    def test_settings_preferences_roundtrip(self) -> None:
        from jarvis.ui.settings import SettingsView

        class FakePage:
            def update(self) -> None:
                pass

            def run_task(self, handler, *args) -> None:
                pass

        config = Config()  # provedor padrão não dispara busca de modelos
        config.user_name = "Nathan"
        config.max_steps = 7
        view = SettingsView(
            FakePage(),  # type: ignore[arg-type]
            config,
            lambda message, error=False: None,
            lambda: None,
            lambda: None,
        )
        self.assertEqual(view.name_field.value, "Nathan")
        self.assertEqual(view.max_steps_label.value, "7")

        view.name_field.value = "Maria"
        view._save_preferences(notify=False)
        self.assertEqual(config.user_name, "Maria")
        self.assertEqual(Config.load().user_name, "Maria")


class TestLLM(IsolatedData):
    def test_openai_message_conversion(self) -> None:
        messages = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "oi"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"id": "1", "name": "calculate", "arguments": {"expression": "2+2"}}],
            },
            {"role": "tool", "tool_call_id": "1", "name": "calculate", "content": '{"ok": true}'},
        ]
        converted = llm._to_openai_messages(messages)
        self.assertEqual(converted[0], {"role": "system", "content": "sys"})
        self.assertEqual(converted[2]["tool_calls"][0]["function"]["name"], "calculate")
        self.assertEqual(converted[-1]["role"], "tool")

    def test_gemini_schema(self) -> None:
        schema = llm._gemini_schema(
            {"type": "object", "properties": {"x": {"type": "integer"}}, "required": ["x"], "additionalProperties": False}
        )
        self.assertEqual(schema["properties"]["x"]["type"], "INTEGER")
        self.assertNotIn("additionalProperties", schema)

    def test_list_models_openrouter(self) -> None:
        provider = {
            "kind": "openai",
            "id": "openrouter",
            "base_url": "https://openrouter.ai/api/v1",
            "api_key": "k",
        }
        fake = {"data": [{"id": "b/model"}, {"id": "a/model"}, {"id": "b/model"}]}
        with patch.object(llm, "_get", return_value=fake) as get:
            models = llm.list_models(provider)
        self.assertEqual(models, ["a/model", "b/model"])
        self.assertEqual(get.call_args.args[0], "https://openrouter.ai/api/v1/models")
        self.assertIn("HTTP-Referer", get.call_args.args[1])

    def test_list_models_ollama(self) -> None:
        provider = {"kind": "openai", "id": "ollama", "base_url": "http://localhost:11434/v1"}
        with patch.object(llm, "_get", return_value={"models": [{"name": "llama3.2:latest"}]}) as get:
            models = llm.list_models(provider)
        self.assertEqual(models, ["llama3.2:latest"])
        self.assertEqual(get.call_args.args[0], "http://localhost:11434/api/tags")

    def test_list_models_empty(self) -> None:
        provider = {"kind": "openai", "id": "openrouter", "base_url": "http://localhost/v1"}
        with patch.object(llm, "_get", return_value={"data": []}):
            with self.assertRaises(llm.LLMError):
                llm.list_models(provider)

    def test_openai_parses_tool_calls(self) -> None:
        fake = {
            "choices": [
                {
                    "message": {
                        "content": "ok",
                        "tool_calls": [
                            {"id": "c1", "function": {"name": "calculate", "arguments": '{"expression": "2+2"}'}}
                        ],
                    }
                }
            ]
        }
        provider = {"kind": "openai", "base_url": "http://localhost/v1", "model": "m", "api_key": "k"}
        with patch.object(llm, "_post", return_value=fake) as post:
            reply = llm.chat(provider, [{"role": "user", "content": "oi"}], tools=[])
        self.assertEqual(reply.text, "ok")
        self.assertEqual(reply.tool_calls[0].name, "calculate")
        self.assertEqual(reply.tool_calls[0].arguments["expression"], "2+2")
        self.assertEqual(post.call_args.args[0], "http://localhost/v1/chat/completions")

    def test_opencode_list_models(self) -> None:
        provider = {"kind": "opencode", "id": "opencode", "base_url": "http://127.0.0.1:1234"}
        fake = {
            "data": [
                {"id": "gpt-4o", "modelID": "gpt-4o", "providerID": "openai", "type": "chat"},
                {"id": "hy4-flash-free", "modelID": "hy4-flash-free", "providerID": "opencode", "type": "chat"},
            ]
        }
        with patch.object(llm, "_get", return_value=fake) as get:
            models = llm.list_models(provider)
        self.assertEqual(models, ["openai|gpt-4o", "opencode|hy4-flash-free"])
        self.assertEqual(get.call_args.args[0], "http://127.0.0.1:1234/api/model")

    def test_opencode_parses_tool_calls(self) -> None:
        payload = {"data": {"text": '{"text":"Vou calcular","tool_calls":[{"id":"c1","name":"calculate","arguments":{"expression":"2+2"}}]}'}}
        provider = {
            "kind": "opencode",
            "base_url": "http://127.0.0.1:1234",
            "model": "openai|gpt-4o",
        }
        tools = [{"type": "function", "function": {"name": "calculate", "description": "Calcula"}}]
        with patch.object(llm, "_post", return_value=payload) as post:
            reply = llm.chat(provider, [{"role": "user", "content": "quanto é 2+2"}], tools=tools)
        self.assertEqual(reply.text, "Vou calcular")
        self.assertEqual(reply.tool_calls[0].name, "calculate")
        self.assertEqual(reply.tool_calls[0].arguments["expression"], "2+2")
        sent = post.call_args.args[1]
        self.assertEqual(sent["model"], {"id": "gpt-4o", "providerID": "openai"})
        self.assertIn('"name":"calculate"', sent["prompt"])

    def test_opencode_plain_text_fallback(self) -> None:
        payload = {"data": {"text": "Olá, tudo bem?"}}
        provider = {"kind": "opencode", "base_url": "http://127.0.0.1:1234", "model": ""}
        with patch.object(llm, "_post", return_value=payload):
            reply = llm.chat(provider, [{"role": "user", "content": "oi"}], tools=[])
        self.assertEqual(reply.text, "Olá, tudo bem?")
        self.assertEqual(reply.tool_calls, [])

    def test_opencode_ready_without_model(self) -> None:
        config = Config()
        config.active_provider = "opencode"
        config.providers["opencode"] = {"model": "", "base_url": "", "api_key": ""}
        self.assertTrue(config.is_ready())


class TestAgent(IsolatedData):
    def test_cancel_stops_before_calling_model(self) -> None:
        cancel = threading.Event()
        cancel.set()
        agent = Agent(
            config=self.ready_config(),
            emit=lambda kind, payload: None,
            confirm=lambda title, detail: True,
            cancelled=cancel.is_set,
        )
        history: list[dict] = []
        with patch("jarvis.core.agent.chat") as fake_chat, patch("jarvis.core.agent.execute_tool") as fake_exec:
            answer = agent.run(history, "oi")
        self.assertTrue(agent.cancelled)
        self.assertEqual(answer, "")
        fake_chat.assert_not_called()
        fake_exec.assert_not_called()

    def test_tool_then_final_answer(self) -> None:
        agent = Agent(
            config=self.ready_config(),
            emit=lambda kind, payload: None,
            confirm=lambda title, detail: True,
        )
        replies = [
            Reply(tool_calls=[ToolCall(id="1", name="calculate", arguments={"expression": "2+2"})]),
            Reply(text="Resultado: 4"),
        ]
        history: list[dict] = []
        with patch("jarvis.core.agent.chat", side_effect=replies), patch(
            "jarvis.core.agent.execute_tool",
            return_value=ToolResult(True, '{"ok": true, "result": 4}', "4"),
        ) as fake_exec:
            answer = agent.run(history, "quanto é 2+2?")

        self.assertEqual(answer, "Resultado: 4")
        fake_exec.assert_called_once()
        self.assertEqual(history[-1]["role"], "assistant")
        self.assertTrue(any(message.get("role") == "tool" for message in history))

    def test_failed_tool_forces_retry(self) -> None:
        agent = Agent(
            config=self.ready_config(),
            emit=lambda kind, payload: None,
            confirm=lambda title, detail: True,
        )
        replies = [
            Reply(tool_calls=[ToolCall(id="1", name="create_folder", arguments={"path": "musica"})]),
            Reply(text="Pasta criada com sucesso!"),  # modelo erra ao finalizar
            Reply(tool_calls=[ToolCall(id="2", name="create_folder", arguments={"path": "Downloads/música"})]),
            Reply(text="Agora sim, pasta criada em Downloads."),
        ]
        results = [
            ToolResult(False, '{"ok": false, "message": "erro"}', "Falha"),
            ToolResult(True, '{"ok": true, "message": "ok"}', "Pasta pronta"),
        ]
        history: list[dict] = []
        with patch("jarvis.core.agent.chat", side_effect=replies), patch(
            "jarvis.core.agent.execute_tool", side_effect=results
        ) as fake_exec:
            answer = agent.run(history, "cria pasta música na downloads")

        self.assertIn("Agora sim", answer)
        self.assertEqual(fake_exec.call_count, 2)
        self.assertIn("Downloads", str(fake_exec.call_args_list[1]))


class TestHologram(IsolatedData):
    def test_state_delegation(self) -> None:
        from jarvis.ui.nucleo_holografico import HologramRenderer, State, TechOrb

        hologram = HologramRenderer(200)
        hologram.set_state("processing")
        self.assertEqual(hologram._pending_state, "processing")
        hologram.set_state("responding")
        self.assertEqual(hologram._pending_state, "responding")
        hologram.set_state("idle")
        self.assertEqual(hologram._pending_state, "idle")

    def test_unknown_state_does_not_crash(self) -> None:
        import os

        import pygame

        from jarvis.ui.nucleo_holografico import State, TechOrb

        os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
        pygame.init()
        pygame.display.set_mode((1, 1))
        orb = TechOrb()
        orb.set_state("repousando")
        self.assertEqual(orb.state, State.IDLE)
        orb.update(0.1)


if __name__ == "__main__":
    unittest.main()
