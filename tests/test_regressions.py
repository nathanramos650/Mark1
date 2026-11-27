"""Testes de regressão: cada teste aqui falhava no código original."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
for _path in (ROOT, Path(__file__).resolve().parent):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from jarvis.core.agent import MAX_HISTORY_MESSAGES, Agent  # noqa: E402
from jarvis.core.llm import Reply, ToolCall  # noqa: E402
from jarvis.tools import files  # noqa: E402
from jarvis.tools.base import MAX_RESULT_CHARS, ToolResult, execute_tool, schema, tool  # noqa: E402

from test_jarvis import IsolatedData  # noqa: E402


class TestPaths(unittest.TestCase):
    """'Downloads/música' deve cair em Downloads, não em Documentos/Downloads/música."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self._patch = patch.object(files, "_known_folder", lambda name: self.base / name)
        self._patch.start()

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()

    def test_alias_as_first_segment(self) -> None:
        self.assertEqual(files.resolve_folder("Downloads/música"), self.base / "Downloads" / "música")
        self.assertEqual(files.resolve_folder("desktop/Projetos"), self.base / "Desktop" / "Projetos")
        self.assertEqual(files.resolve_folder("área de trabalho/x"), self.base / "Desktop" / "x")

    def test_alias_alone_and_plain_relative(self) -> None:
        self.assertEqual(files.resolve_folder("downloads"), self.base / "Downloads")
        self.assertEqual(files.resolve_folder("MeusTestes"), self.base / "Documents" / "MeusTestes")

    def test_files_follow_the_same_rule(self) -> None:
        self.assertEqual(files.resolve_file("Downloads/a.txt"), self.base / "Downloads" / "a.txt")
        self.assertEqual(files.resolve_file("notas.txt"), self.base / "Documents" / "notas.txt")

    def test_absolute_path_is_untouched(self) -> None:
        absolute = str(self.base / "x" / "y")
        self.assertEqual(files.resolve_folder(absolute), Path(absolute))

    def test_create_folder_lands_in_downloads(self) -> None:
        result = files.create_folder("Downloads/música", open_after=False)
        self.assertTrue(result["ok"])
        self.assertTrue((self.base / "Downloads" / "música").is_dir())
        self.assertFalse((self.base / "Documents").exists())

    def test_new_folder_named_like_a_system_folder_goes_to_parent(self) -> None:
        # Antes: path="música" virava a pasta Música do Windows, ignorando "na Downloads".
        for name in ("música", "fotos", "vídeos", "documentos"):
            result = files.create_folder(name, parent="downloads", open_after=False)
            self.assertTrue(result["ok"], result)
            self.assertTrue((self.base / "Downloads" / name).is_dir(), name)
        self.assertFalse((self.base / "Music").exists())
        self.assertFalse((self.base / "Pictures").exists())

    def test_parent_accepts_subfolders_and_full_path(self) -> None:
        self.assertTrue(files.create_folder("Projetos/2026", parent="desktop", open_after=False)["ok"])
        self.assertTrue((self.base / "Desktop" / "Projetos" / "2026").is_dir())
        explicit = self.base / "outro"
        self.assertTrue(files.create_folder("x", parent=str(explicit), open_after=False)["ok"])
        self.assertTrue((explicit / "x").is_dir())

    def test_result_shows_full_path(self) -> None:
        result = files.create_folder("música", parent="downloads", open_after=False)
        self.assertIn(str(self.base / "Downloads" / "música"), result["display"])

    def test_search_ignores_accents_and_finds_deep_files(self) -> None:
        deep = self.base / "Documents" / "a" / "b" / "c"
        deep.mkdir(parents=True)
        (deep / "Relatório Final.txt").write_text("x")
        result = files.search_files("relatorio final")
        self.assertIn("Relatório Final.txt", result["message"])

    def test_delete_never_falls_back_to_permanent_delete(self) -> None:
        victim = self.base / "Documents" / "importante.txt"
        victim.parent.mkdir(parents=True)
        victim.write_text("dados")
        with patch.dict(sys.modules, {"send2trash": None}):  # força falha da Lixeira
            result = files.delete_file(str(victim))
        self.assertFalse(result["ok"])
        self.assertTrue(victim.exists())


class TestExecuteTool(unittest.TestCase):
    def test_truncation_keeps_json_valid(self) -> None:
        @tool("_big_tool", "x", schema({}))
        def big() -> dict:
            return {"ok": False, "message": "x" * (MAX_RESULT_CHARS * 2)}

        result = execute_tool("_big_tool", {})
        payload = json.loads(result.content)          # antes: JSONDecodeError
        self.assertFalse(payload["ok"])
        self.assertTrue(payload["truncated"])

    def test_string_booleans_are_coerced(self) -> None:
        seen: dict = {}

        @tool("_flag_tool", "x", schema({"open_after": {"type": "boolean"}}))
        def flag(open_after: bool = True) -> dict:
            seen["value"] = open_after
            return {"ok": True, "message": "ok"}

        execute_tool("_flag_tool", {"open_after": "false"})
        self.assertIs(seen["value"], False)            # antes: "false" era truthy

    def test_numbers_and_enums_are_coerced(self) -> None:
        got: dict = {}

        @tool("_num_tool", "x", schema({"level": {"type": "integer"}, "mode": {"type": "string", "enum": ["a", "b"]}}, ["level"]))
        def num(level: int, mode: str = "a") -> dict:
            got.update(level=level, mode=mode)
            return {"ok": True, "message": "ok"}

        self.assertTrue(execute_tool("_num_tool", {"level": "75", "mode": "B"}).ok)
        self.assertEqual(got, {"level": 75, "mode": "b"})
        self.assertFalse(execute_tool("_num_tool", {"level": "abc"}).ok)
        self.assertFalse(execute_tool("_num_tool", {"level": 1, "mode": "z"}).ok)

    def test_missing_required_argument_is_explained(self) -> None:
        message = json.loads(execute_tool("calculate", {"expressao": "2+2"}).content)["message"]
        self.assertIn("expression", message)
        self.assertIn("expressao", message)            # diz o que o modelo mandou de errado

    def test_broken_json_arguments_are_explained(self) -> None:
        message = json.loads(execute_tool("calculate", {"_raw": '{"expression": "2+'}).content)["message"]
        self.assertIn("JSON inválido", message)

    def test_empty_string_is_a_valid_value(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "vazio.txt"
            self.assertTrue(execute_tool("write_file", {"path": str(target), "content": ""}).ok)
            self.assertTrue(target.exists())


def _agent(config) -> Agent:
    return Agent(config=config, emit=lambda k, p: None, confirm=lambda t, d: True)


class TestAgentRegressions(IsolatedData):
    def test_no_false_recovery_after_successful_retry(self) -> None:
        """Falha -> retry com sucesso -> resposta final NÃO deve disparar 'a tarefa falhou'."""
        replies = [
            Reply(tool_calls=[ToolCall("1", "create_folder", {"path": "a"})]),
            Reply(tool_calls=[ToolCall("2", "create_folder", {"path": "Downloads/a"})]),
            Reply(text="Pronto!"),
        ]
        results = [ToolResult(False, '{"ok": false, "message": "erro"}', "x"), ToolResult(True, '{"ok": true, "message": "ok"}', "y")]
        with patch("jarvis.core.agent.chat", side_effect=replies) as chat, patch("jarvis.core.agent.execute_tool", side_effect=results):
            answer = _agent(self.ready_config()).run([], "cria pasta")
        self.assertEqual(answer, "Pronto!")
        self.assertEqual(chat.call_count, 3)           # antes: 4 (recuperação indevida)

    def test_failure_on_last_tool_still_forces_retry(self) -> None:
        replies = [
            Reply(tool_calls=[ToolCall("1", "create_folder", {"path": "a"})]),
            Reply(text="Pronto!"),                       # mentira: a ferramenta falhou
            Reply(text="Não consegui criar a pasta."),
        ]
        with patch("jarvis.core.agent.chat", side_effect=replies) as chat, patch(
            "jarvis.core.agent.execute_tool", return_value=ToolResult(False, '{"ok": false, "message": "sem permissão"}', "x")
        ):
            answer = _agent(self.ready_config()).run([], "cria pasta")
        self.assertEqual(answer, "Não consegui criar a pasta.")
        self.assertEqual(chat.call_count, 3)

    def test_identical_failed_call_is_not_executed_twice(self) -> None:
        call = {"path": "a"}
        replies = [
            Reply(tool_calls=[ToolCall("1", "create_folder", call)]),
            Reply(tool_calls=[ToolCall("2", "create_folder", call)]),
            Reply(text="Não deu."),
            Reply(text="Não consegui criar a pasta."),   # resposta após a recuperação
        ]
        with patch("jarvis.core.agent.chat", side_effect=replies), patch(
            "jarvis.core.agent.execute_tool", return_value=ToolResult(False, '{"ok": false, "message": "erro"}', "x")
        ) as execute:
            _agent(self.ready_config()).run([], "cria pasta")
        self.assertEqual(execute.call_count, 1)

    def test_history_is_repaired_when_cancelled_mid_tools(self) -> None:
        history = [
            {"role": "user", "content": "faz duas coisas"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "a", "name": "x", "arguments": {}}, {"id": "b", "name": "y", "arguments": {}}]},
            {"role": "tool", "tool_call_id": "a", "name": "x", "content": "{}"},
            # a resposta de "b" nunca chegou (cancelado)
        ]
        repaired = Agent._repair_history(history)
        self.assertEqual([m["role"] for m in repaired], ["user", "assistant", "tool", "tool"])
        self.assertEqual(repaired[-1]["tool_call_id"], "b")

    def test_orphan_tool_message_is_dropped(self) -> None:
        repaired = Agent._repair_history([{"role": "tool", "tool_call_id": "z", "content": "{}"}, {"role": "user", "content": "oi"}])
        self.assertEqual([m["role"] for m in repaired], ["user"])

    def test_trim_never_starts_in_the_middle_of_a_tool_exchange(self) -> None:
        for extra in (0, 1):                             # as duas paridades
            messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "pergunta"}]
            for i in range(30):
                messages.append({"role": "assistant", "content": "", "tool_calls": [{"id": str(i), "name": "x", "arguments": {}}]})
                messages.append({"role": "tool", "tool_call_id": str(i), "name": "x", "content": "{}"})
            if extra:
                messages.append({"role": "assistant", "content": "ok"})
            Agent._trim(messages)
            self.assertLessEqual(len(messages), MAX_HISTORY_MESSAGES + 1)
            self.assertEqual(messages[1]["role"], "user")                  # pergunta original preservada
            self.assertNotEqual(messages[2]["role"], "tool")               # nada de tool órfã
            self.assertEqual(Agent._repair_history(messages[1:]), messages[1:])  # histórico consistente

    def test_trim_drops_whole_old_turns_first(self) -> None:
        messages = [{"role": "system", "content": "s"}]
        for turn in range(30):
            messages += [{"role": "user", "content": f"u{turn}"}, {"role": "assistant", "content": f"a{turn}"}]
        Agent._trim(messages)
        self.assertEqual(messages[1]["role"], "user")
        self.assertEqual(messages[-1]["content"], "a29")


class TestMemoryAndRenderer(IsolatedData):
    def test_forget_requires_specific_term(self) -> None:
        from jarvis.tools.memory import forget_memory, recall_memory, remember

        remember("O usuário se chama Nathan")
        remember("O usuário gosta de café")
        self.assertFalse(forget_memory("a")["ok"])
        self.assertIn("Nathan", recall_memory()["message"])
        self.assertTrue(forget_memory("café")["ok"])

    def test_memory_prompt_keeps_oldest_facts_and_whole_lines(self) -> None:
        from jarvis.tools.memory import memory_text, remember

        remember("O usuário se chama Nathan")
        for i in range(200):
            remember(f"Fato número {i} sobre a rotina do usuário")
        text = memory_text(1200)
        self.assertLessEqual(len(text), 1300)
        self.assertIn("Nathan", text)                     # antes: o fato mais antigo sumia
        self.assertIn("Fato número 199", text)
        self.assertTrue(all(line.startswith(("-", "(")) for line in text.splitlines()))

    def test_renderer_does_not_lose_state_updates(self) -> None:
        try:
            from jarvis.ui.nucleo_holografico import HologramRenderer
        except ImportError:
            self.skipTest("pygame não instalado neste ambiente")

        renderer = HologramRenderer(200)
        renderer.set_state("processing")
        renderer.set_state("responding")
        with renderer._lock:
            state, renderer._pending_state = renderer._pending_state, None
        self.assertEqual(state, "responding")


if __name__ == "__main__":
    unittest.main()
