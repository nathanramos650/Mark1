"""Testes das correções de segurança e robustez (sem rede, sem tocar nos dados reais)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from jarvis import updater  # noqa: E402
from jarvis.config import app_data_dir  # noqa: E402
from jarvis.core import llm  # noqa: E402
from jarvis.tools import files, web  # noqa: E402
from jarvis.tools.base import execute_tool  # noqa: E402


class Isolated(unittest.TestCase):
    """APPDATA aponta para uma pasta temporária."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self._old = os.environ.get("APPDATA")
        os.environ["APPDATA"] = str(self.tmp)

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("APPDATA", None)
        else:
            os.environ["APPDATA"] = self._old
        self._tmp.cleanup()


class TestOpenItem(Isolated):
    def test_executables_are_not_opened(self) -> None:
        for name in ("setup.exe", "run.bat", "x.ps1", "atalho.lnk", "a.vbs", "inst.msi"):
            target = self.tmp / name
            target.write_text("x")
            with patch.object(files, "_open_in_explorer", return_value=True) as opener:
                result = execute_tool("open_item", {"path": str(target)})
            self.assertFalse(result.ok, name)
            opener.assert_not_called()

    def test_regular_files_still_open(self) -> None:
        target = self.tmp / "nota.txt"
        target.write_text("oi")
        with patch.object(files, "_open_in_explorer", return_value=True) as opener:
            result = execute_tool("open_item", {"path": str(target)})
        self.assertTrue(result.ok)
        opener.assert_called_once()


class TestSecrets(Isolated):
    def test_config_json_cannot_be_read_or_copied(self) -> None:
        config = app_data_dir() / "config.json"
        config.write_text(json.dumps({"providers": {"openai": {"api_key": "sk-segredo"}}}))
        read = execute_tool("read_file", {"path": str(config)})
        self.assertFalse(read.ok)
        self.assertNotIn("sk-segredo", read.content)

        copy = execute_tool("copy_file", {"source": str(config), "destination": str(self.tmp / "pub" / "c.json")})
        self.assertFalse(copy.ok)
        self.assertFalse((self.tmp / "pub" / "c.json").exists())

        move = execute_tool("move_file", {"source": str(config), "destination": str(self.tmp / "pub2" / "c.json")})
        self.assertFalse(move.ok)
        self.assertTrue(config.exists())

    def test_ssh_folder_is_blocked(self) -> None:
        key = self.tmp / ".ssh" / "id_rsa"
        key.parent.mkdir()
        key.write_text("-----BEGIN PRIVATE KEY-----")
        self.assertFalse(execute_tool("read_file", {"path": str(key)}).ok)

    def test_normal_files_are_readable(self) -> None:
        target = self.tmp / "ok.txt"
        target.write_text("conteudo normal")
        result = execute_tool("read_file", {"path": str(target)})
        self.assertTrue(result.ok)
        self.assertIn("conteudo normal", result.content)


class TestStartupFolder(Isolated):
    def startup(self) -> Path:
        folder = self.tmp / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
        folder.mkdir(parents=True)
        return folder

    def test_write_file_blocked_in_startup(self) -> None:
        target = self.startup() / "malware.bat"
        result = execute_tool("write_file", {"path": str(target), "content": "calc"})
        self.assertFalse(result.ok)
        self.assertFalse(target.exists())

    def test_download_blocked_in_startup(self) -> None:
        folder = self.startup()
        with patch.object(web, "_ensure_public_host"), patch.object(web.requests, "get") as getter:
            result = execute_tool(
                "download_file", {"url": "https://exemplo.com/a.bat", "folder": str(folder)}
            )
        self.assertFalse(result.ok)
        getter.assert_not_called()
        self.assertEqual(list(folder.iterdir()), [])


class TestWriteFileBackup(Isolated):
    def test_overwrite_keeps_backup_but_append_does_not(self) -> None:
        target = self.tmp / "doc.txt"
        self.assertTrue(execute_tool("write_file", {"path": str(target), "content": "versao 1"}).ok)
        self.assertFalse((self.tmp / "doc.txt.bak").exists())  # arquivo novo: sem backup

        self.assertTrue(execute_tool("write_file", {"path": str(target), "content": "versao 2"}).ok)
        self.assertEqual((self.tmp / "doc.txt.bak").read_text(), "versao 1")
        self.assertEqual(target.read_text(), "versao 2")

        (self.tmp / "doc.txt.bak").unlink()
        self.assertTrue(execute_tool("write_file", {"path": str(target), "content": "+3", "append": True}).ok)
        self.assertFalse((self.tmp / "doc.txt.bak").exists())


class TestPrivateHosts(unittest.TestCase):
    def test_internal_addresses_are_rejected(self) -> None:
        for url in (
            "http://127.0.0.1:8080/x",
            "http://192.168.0.1/",
            "http://10.0.0.5/admin",
            "http://169.254.169.254/latest/meta-data",
            "http://[::1]/",
        ):
            with self.assertRaises(ValueError, msg=url):
                web._ensure_public_host(url)

    def test_public_address_is_accepted(self) -> None:
        web._ensure_public_host("https://8.8.8.8/")  # não levanta

    def test_read_webpage_blocks_localhost_without_request(self) -> None:
        with patch.object(web.requests, "get") as getter:
            result = execute_tool("read_webpage", {"url": "http://127.0.0.1:11434/api/tags"})
        self.assertFalse(result.ok)
        getter.assert_not_called()

    def test_read_webpage_caps_huge_pages(self) -> None:
        response = MagicMock()
        response.headers = {"Content-Type": "text/html; charset=utf-8"}
        response.encoding = "utf-8"
        response.iter_content.return_value = iter([b"<p>" + b"a" * 1024 * 1024 + b"</p>"] * 50)
        with patch.object(web, "_ensure_public_host"), patch.object(web.requests, "get", return_value=response):
            result = execute_tool("read_webpage", {"url": "https://exemplo.com", "max_chars": 2000})
        self.assertTrue(result.ok)
        self.assertLess(len(result.content), 6000)


class TestPageDecoding(unittest.TestCase):
    def test_utf8_without_declared_charset(self) -> None:
        self.assertEqual(web._decode_page("ação é nação".encode("utf-8"), "ISO-8859-1"), "ação é nação")

    def test_latin1_page_is_decoded_correctly(self) -> None:
        self.assertEqual(web._decode_page("coração".encode("cp1252"), None), "coração")

    def test_meta_charset_is_used(self) -> None:
        page = '<html><head><meta charset="iso-8859-1"></head><body>educação</body></html>'.encode("latin-1")
        self.assertIn("educação", web._decode_page(page, "ISO-8859-1"))

    def test_declared_charset_is_respected(self) -> None:
        self.assertEqual(web._decode_page("ção".encode("utf-16"), "utf-16"), "ção")

    def test_non_text_content_is_rejected_before_reading_body(self) -> None:
        response = MagicMock()
        response.headers = {"Content-Type": "application/zip"}
        with patch.object(web, "_ensure_public_host"), patch.object(web.requests, "get", return_value=response):
            result = execute_tool("read_webpage", {"url": "https://exemplo.com/a.zip"})
        self.assertFalse(result.ok)
        response.iter_content.assert_not_called()


class TestUpdaterFailsClosed(unittest.TestCase):
    def test_download_without_hash_is_refused(self) -> None:
        info = updater.UpdateInfo(
            version="1.0.1", notes="", page_url="", published_at="",
            assets={"Jarvis.exe": "url"}, sha256={},
        )
        response = MagicMock()
        response.headers = {}
        response.iter_content.return_value = iter([b"binario"])
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "Jarvis.exe"
            with patch.object(updater, "_request", return_value=response):
                with self.assertRaises(updater.UpdateError) as ctx:
                    updater.download(info, "Jarvis.exe", "token", dest)
            self.assertIn("SHA256", str(ctx.exception))
            self.assertFalse(dest.exists())
            self.assertFalse(dest.with_suffix(".exe.part").exists())


class TestLLMRetry(unittest.TestCase):
    @staticmethod
    def _resp(status: int, body: dict | None = None, headers: dict | None = None) -> MagicMock:
        response = MagicMock()
        response.status_code = status
        response.headers = headers or {}
        response.json.return_value = body if body is not None else {"error": {"message": "falha temporaria"}}
        response.text = "x"
        return response

    def test_retries_up_to_three_times_then_succeeds(self) -> None:
        sequence = [self._resp(503), self._resp(429, headers={"Retry-After": "2"}), self._resp(200, {"ok": 1})]
        with patch.object(llm.requests, "post", side_effect=sequence) as post, patch.object(llm.time, "sleep") as sleep:
            data = llm._post("http://x", {}, {})
        self.assertEqual(data, {"ok": 1})
        self.assertEqual(post.call_count, 3)
        self.assertEqual(sleep.call_args_list[1].args[0], 2.0)  # respeitou o Retry-After

    def test_gives_up_after_three_failures(self) -> None:
        with patch.object(llm.requests, "post", side_effect=[self._resp(503)] * 3) as post, patch.object(llm.time, "sleep"):
            with self.assertRaises(llm.LLMError):
                llm._post("http://x", {}, {})
        self.assertEqual(post.call_count, 3)

    def test_client_errors_are_not_retried(self) -> None:
        with patch.object(llm.requests, "post", return_value=self._resp(400)) as post, patch.object(llm.time, "sleep") as sleep:
            with self.assertRaises(llm.LLMError):
                llm._post("http://x", {}, {})
        self.assertEqual(post.call_count, 1)
        sleep.assert_not_called()


class TestAnthropicCompat(unittest.TestCase):
    PROVIDER = {"kind": "anthropic", "api_key": "k", "model": "claude-sonnet-5-5", "base_url": "https://api.anthropic.com/v1"}

    def test_temperature_rejected_is_retried_without_it(self) -> None:
        ok = {"content": [{"type": "text", "text": "oi"}]}
        calls: list[dict] = []

        def fake_post(url, payload, headers, timeout=180):
            calls.append(dict(payload))
            if "temperature" in payload:
                raise llm.LLMError("HTTP 400: `temperature` is not supported for this model")
            return ok

        with patch.object(llm, "_post", side_effect=fake_post):
            reply = llm.chat(self.PROVIDER, [{"role": "user", "content": "oi"}], temperature=0.4)
        self.assertEqual(reply.text, "oi")
        self.assertEqual(len(calls), 2)
        self.assertNotIn("temperature", calls[1])

    def test_empty_user_text_is_not_sent_as_empty_block(self) -> None:
        captured: dict = {}

        def fake_post(url, payload, headers, timeout=180):
            captured.update(payload)
            return {"content": [{"type": "text", "text": "ok"}]}

        messages = [{"role": "user", "content": "   "}, {"role": "user", "content": "pergunta real"}]
        with patch.object(llm, "_post", side_effect=fake_post):
            llm.chat(self.PROVIDER, messages)
        blocks = [b for m in captured["messages"] for b in m["content"]]
        self.assertTrue(all(b["text"].strip() for b in blocks))


class TestTruncatedToolArguments(unittest.TestCase):
    def test_hint_suggests_splitting_content(self) -> None:
        result = execute_tool("write_file", {"_raw": '{"path": "a.txt", "content": "cortad'})
        self.assertFalse(result.ok)
        self.assertIn("append", result.content)


if __name__ == "__main__":
    unittest.main()
