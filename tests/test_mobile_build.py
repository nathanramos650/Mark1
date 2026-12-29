"""Testes do build do APK: separação entre APK privado e APK público."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import build_mobile_defaults


class TestBuildDefaults(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.appdata = self.root / "appdata"
        (self.appdata / "Jarvis").mkdir(parents=True)
        (self.appdata / "Jarvis" / "config.json").write_text(
            json.dumps({"fish_audio_api_key": "sk-fish-secreta"}), encoding="utf-8"
        )
        self.output = self.root / "defaults.py"

    def _run(self, *args: str, env: dict[str, str] | None = None) -> str:
        with patch.object(sys, "argv", ["build_mobile_defaults.py", str(self.output), *args]), patch.dict(
            "os.environ", {"APPDATA": str(self.appdata), **(env or {})}, clear=False
        ):
            build_mobile_defaults.main()
        return self.output.read_text(encoding="utf-8")

    def test_private_build_embeds_configured_key(self) -> None:
        body = self._run()
        self.assertIn("sk-fish-secreta", body)

    def test_public_flag_omits_key(self) -> None:
        body = self._run("--public")
        self.assertIn("FISH_AUDIO_API_KEY = ''", body)
        self.assertNotIn("sk-fish-secreta", body)

    def test_public_env_omits_key(self) -> None:
        body = self._run(env={"JARVIS_PUBLIC_APK": "1"})
        self.assertIn("FISH_AUDIO_API_KEY = ''", body)
        self.assertNotIn("sk-fish-secreta", body)


if __name__ == "__main__":
    unittest.main()
