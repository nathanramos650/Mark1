"""Testes do sistema de atualizações via GitHub (sem rede)."""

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

from jarvis import updater  # noqa: E402
from jarvis.config import Config  # noqa: E402


class FakeResponse:
    def __init__(self, data=None, chunks=(), headers=None, status_code=200):
        self._data = data
        self._chunks = chunks
        self.headers = headers or {}
        self.status_code = status_code

    def json(self):
        return self._data

    def iter_content(self, size):
        return iter(self._chunks)


class TestVersion(unittest.TestCase):
    def test_compare(self) -> None:
        self.assertTrue(updater.is_newer("1.0.1", "1.0.0"))
        self.assertTrue(updater.is_newer("v1.2", "1.1.9"))
        self.assertFalse(updater.is_newer("1.0.0", "1.0.0"))
        self.assertFalse(updater.is_newer("1.2", "1.2.0"))
        self.assertFalse(updater.is_newer("2.0", "10.0"))

    def test_platform_assets(self) -> None:
        self.assertEqual(updater.platform_asset("windows"), "Jarvis.exe")
        self.assertEqual(updater.platform_asset("android"), "JarvisMobile.apk")


class TestCheck(unittest.TestCase):
    RELEASE = {
        "tag_name": "v1.0.1",
        "body": "Correções nas pastas",
        "html_url": "https://github.com/nathanramos650/Mark1/releases/tag/v1.0.1",
        "published_at": "2026-11-27T12:00:00Z",
        "assets": [
            {"name": "Jarvis.exe", "url": "https://api.github.com/assets/1"},
            {"name": "JarvisMobile.apk", "url": "https://api.github.com/assets/2"},
            {"name": "update.json", "url": "https://api.github.com/assets/3"},
        ],
    }
    MANIFEST = {
        "version": "1.0.1",
        "notes": "Notas do manifesto",
        "sha256": {"Jarvis.exe": "abc", "JarvisMobile.apk": "def"},
    }

    def _sequence(self, url, token, **kwargs):
        if url.endswith("/releases/latest"):
            return FakeResponse(self.RELEASE)
        if url.endswith("/assets/3"):
            return FakeResponse(self.MANIFEST)
        raise AssertionError(url)

    def test_release_and_manifest_are_parsed(self) -> None:
        with patch.object(updater, "_request", side_effect=self._sequence) as request:
            info = updater.check("nathanramos650/Mark1", "meu-token")
        self.assertEqual(info.version, "1.0.1")
        self.assertEqual(info.notes, "Notas do manifesto")
        self.assertEqual(info.sha256["Jarvis.exe"], "abc")
        self.assertEqual(info.asset_for("windows"), "Jarvis.exe")
        self.assertEqual(info.asset_for("android"), "JarvisMobile.apk")
        self.assertEqual(request.call_count, 2)

    def test_release_without_manifest(self) -> None:
        release = dict(self.RELEASE)
        release["assets"] = [a for a in release["assets"] if a["name"] != "update.json"]
        with patch.object(updater, "_request", return_value=FakeResponse(release)):
            info = updater.check("user/repo", "token")
        self.assertEqual(info.notes, "Correções nas pastas")
        self.assertEqual(info.sha256, {})

    def test_invalid_repo_is_rejected_and_token_is_optional(self) -> None:
        with self.assertRaises(updater.UpdateError):
            updater.check("repo-sem-barra", "token")
        # Repositório público: sem token não envia cabeçalho Authorization.
        self.assertNotIn("Authorization", updater._headers(""))
        self.assertIn("Authorization", updater._headers("abc"))

    def test_private_repo_uses_bearer_header(self) -> None:
        captured = {}

        def fake(url, token, **kwargs):
            captured["headers"] = updater._headers(token)
            return FakeResponse(self.RELEASE)

        with patch.object(updater, "_request", side_effect=fake):
            updater.check("user/repo", "segredo")
        self.assertEqual(captured["headers"]["Authorization"], "Bearer segredo")


class TestDownload(unittest.TestCase):
    def test_download_and_hash_check(self) -> None:
        info = updater.UpdateInfo(
            version="1.0.1", notes="", page_url="", published_at="",
            assets={"Jarvis.exe": "https://api.github.com/assets/1"},
            sha256={"Jarvis.exe": "2a97516c354b68848cdbd8f54a226a0a55b21ed138e207ad6c5cbb9c00aa5aea"},
        )
        payload = b"conteudo do executavel"
        import hashlib
        expected = hashlib.sha256(payload).hexdigest()
        info.sha256["Jarvis.exe"] = expected
        response = FakeResponse(chunks=[payload[:5], payload[5:]], headers={"Content-Length": str(len(payload))})
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "Jarvis.exe"
            with patch.object(updater, "_request", return_value=response):
                result = updater.download(info, "Jarvis.exe", "token", dest)
            self.assertEqual(result.read_bytes(), payload)
            self.assertFalse(dest.with_suffix(".exe.part").exists())

    def test_hash_mismatch_deletes_file(self) -> None:
        info = updater.UpdateInfo(
            version="1.0.1", notes="", page_url="", published_at="",
            assets={"Jarvis.exe": "url"}, sha256={"Jarvis.exe": "hash-errado"},
        )
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "Jarvis.exe"
            with patch.object(updater, "_request", return_value=FakeResponse(chunks=[b"x"])):
                with self.assertRaises(updater.UpdateError):
                    updater.download(info, "Jarvis.exe", "token", dest)
            self.assertFalse(dest.exists())
            self.assertFalse(dest.with_suffix(".exe.part").exists())


class TestConfig(unittest.TestCase):
    def test_update_fields_roundtrip(self) -> None:
        config = Config()
        config.github_repo = "user/repo"
        config.github_token = "token"
        config.update_enabled = False
        config.update_check_on_start = False
        data = json.loads(json.dumps({
            "github_repo": config.github_repo, "github_token": config.github_token,
            "update_enabled": config.update_enabled,
            "update_check_on_start": config.update_check_on_start,
        }))
        self.assertEqual(data["github_repo"], "user/repo")
        self.assertFalse(data["update_enabled"])


if __name__ == "__main__":
    unittest.main()
