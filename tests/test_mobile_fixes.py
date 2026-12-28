"""Testes das correções do app Android (rodam sem Flet rodando e sem celular)."""

from __future__ import annotations

import asyncio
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

os.environ["JARVIS_MOBILE"] = "1"

import flet as ft  # noqa: E402

from jarvis.config import Config  # noqa: E402
from jarvis_mobile import paths, policy, tools, voice  # noqa: E402
from jarvis_mobile.app import JarvisApp  # noqa: E402
from jarvis_mobile.runtime import runtime  # noqa: E402
from jarvis_mobile.tools import _decode_page  # noqa: E402


class MobileCase(unittest.TestCase):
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
        # Cada teste começa sem página/callback de runtime (evita vazamento entre testes).
        self._runtime = patch.multiple(runtime, page=None, launch_fn=None)
        self._runtime.start()

    def tearDown(self) -> None:
        self._runtime.stop()
        self._env.stop()
        self._tmp.cleanup()


class TestScreenUpdate(MobileCase):
    def test_update_uses_sync_page_update_not_update_async(self) -> None:
        """Flet 0.28 não tem update_async: o app antigo nunca redesenhava a tela."""
        page = MagicMock(spec=["update", "overlay"])  # sem update_async, como no Flet 0.28
        fake = MagicMock()
        fake.page = page
        asyncio.run(JarvisApp._update(fake))
        page.update.assert_called_once()

    def test_update_failure_is_logged_not_raised(self) -> None:
        fake = MagicMock()
        fake.page.update.side_effect = RuntimeError("boom")
        with self.assertLogs("jarvis_mobile.app", level="WARNING"):
            asyncio.run(JarvisApp._update(fake))

    def test_invoke_prefers_async_variant(self) -> None:
        class Control:
            async def start_recording_async(self, **kw):
                return ("async", kw)

            def start_recording(self, **kw):
                return ("sync", kw)

        result = asyncio.run(
            JarvisApp._invoke(MagicMock(), Control(), "start_recording", output_path="x")
        )
        self.assertEqual(result[0], "async")

    def test_invoke_runs_sync_method_in_thread_when_no_async(self) -> None:
        class Control:
            def has_permission(self):
                return True

        self.assertTrue(asyncio.run(JarvisApp._invoke(MagicMock(), Control(), "has_permission")))

    def test_attach_adds_control_and_updates_page(self) -> None:
        fake = MagicMock()
        fake.page.overlay = []
        control = object()
        JarvisApp._attach(fake, control)
        self.assertEqual(fake.page.overlay, [control])
        fake.page.update.assert_called_once()

    def test_apk_goes_to_shared_download_folder(self) -> None:
        target = JarvisApp._apk_destination()
        self.assertEqual(target, self.base / "Download" / "JarvisMobile.apk")

    def test_apk_falls_back_to_private_folder_when_download_is_blocked(self) -> None:
        (self.base / "Download").write_text("arquivo no lugar da pasta")  # mkdir passa a falhar
        target = JarvisApp._apk_destination()
        self.assertEqual(target.name, "JarvisMobile.apk")
        self.assertEqual(target.parent.name, "updates")


class TestPrivateRoot(MobileCase):
    def test_falls_back_to_appdata_when_home_is_not_writable(self) -> None:
        blocker = self.base / "home"
        blocker.write_text("não é pasta")  # Path.home()/Jarvis não pode ser criado
        root = paths.private_root()
        self.assertEqual(root, self.base / "dados" / "Jarvis")


class TestOpenAndApps(MobileCase):
    def test_camera_package_is_found_in_scanned_apps(self) -> None:
        from jarvis_mobile.android_bridge import find_camera_package
        apps = {
            "com.android.chrome": "Chrome",
            "com.example.camera": "Câmera",
        }
        self.assertEqual(find_camera_package(apps), "com.example.camera")

    def test_open_camera_uses_native_bridge_when_camera_is_scanned(self) -> None:
        app = JarvisApp.__new__(JarvisApp)
        app.page = MagicMock()
        app.status = MagicMock(value="")
        app._update = MagicMock(side_effect=lambda: asyncio.sleep(0))
        app._launch = MagicMock()
        with patch("jarvis_mobile.app.find_camera_package", return_value="com.example.camera"), patch(
            "jarvis_mobile.app.launch_bridge", return_value=True
        ) as bridge:
            asyncio.run(app.open_camera(None))
        bridge.assert_called_once_with("open", package="com.example.camera", page=app.page)
        app._launch.assert_not_called()

    def test_open_app_accepts_explicit_package(self) -> None:
        from jarvis_mobile.tools import _resolve_package
        self.assertEqual(_resolve_package("com.empresa.app"), "com.empresa.app")
        self.assertEqual(_resolve_package("br.com.banco.meu"), "br.com.banco.meu")
        self.assertIsNone(_resolve_package("nao é pacote!"))

    def test_expanded_catalog_resolves_popular_apps(self) -> None:
        from jarvis_mobile.tools import _resolve_package
        for name, package in (
            ("tiktok", "com.zhiliaoapp.musically"),
            ("uber", "com.ubercab"),
            ("ifood", "br.com.ifood"),
            ("discord", "com.discord"),
            ("x", "com.twitter.android"),
            ("linkedin", "com.linkedin.android"),
            ("mercado livre", "com.mercadolibre"),
            ("nubank", "com.nubank"),
        ):
            self.assertEqual(_resolve_package(name), package)

    def test_bridge_url_encodes_params(self) -> None:
        from jarvis_mobile.android_bridge import bridge_url
        url = bridge_url("alarm", params={"seconds": 30, "message": "Hora de sair & ir!"})
        self.assertTrue(url.startswith("jarvis://bridge?action=alarm&"))
        self.assertIn("seconds=30", url)
        self.assertIn("message=Hora+de+sair+%26+ir%21", url)
        self.assertEqual(bridge_url("open", "com.whatsapp"),
                         "jarvis://bridge?action=open&package=com.whatsapp")

    def test_open_app_settings_uses_native_bridge(self) -> None:
        with patch("jarvis_mobile.tools.native_settings", return_value=True) as bridge:
            result = tools.execute("open_app_settings", {"name": "câmera"})
        self.assertTrue(result.ok)
        bridge.assert_called_once_with("com.android.camera2", runtime.page)

    def test_open_app_uses_native_bridge_when_page_is_available(self) -> None:
        page = MagicMock()
        with patch.object(runtime, "page", page), patch(
            "jarvis_mobile.tools.native_open_app", return_value=True
        ) as native:
            result = tools.execute("open_app", {"name": "whatsapp"})
        self.assertTrue(result.ok)
        native.assert_called_once_with("com.whatsapp", page)

    def test_scan_installed_apps_via_invoke_native(self) -> None:
        from jarvis_mobile import android_bridge
        apps = [{
            "package": "com.example.app",
            "label": "Meu App",
            "activity": "com.example.app.MainActivity",
            "component": "com.example.app/com.example.app.MainActivity",
        }]
        with patch.object(android_bridge, "invoke_native", return_value={"ok": True, "apps": apps}):
            scanned = android_bridge.scan_installed_apps()
        self.assertEqual(scanned, apps)
        self.assertEqual(
            android_bridge.read_app_component("com.example.app"), apps[0]["component"]
        )
        self.assertEqual(
            android_bridge.read_installed_apps()["com.example.app"], "Meu App"
        )

    def test_native_open_app_uses_launch_bridge(self) -> None:
        from jarvis_mobile import android_bridge
        with patch.object(android_bridge, "launch_bridge", return_value=True) as lb:
            result = android_bridge.native_open_app("com.whatsapp")
        self.assertTrue(result)
        lb.assert_called_once_with("open", "com.whatsapp", page=None)

    def test_open_app_never_sends_intent_url_first(self) -> None:
        urls: list[str] = []
        with patch.object(runtime, "launch_fn", lambda url: urls.append(url) or True):
            for name in ("whatsapp", "youtube", "maps", "gmail", "chrome"):
                result = tools.execute("open_app", {"name": name})
                self.assertTrue(result.ok, name)
        self.assertTrue(all(not u.startswith("intent:") for u in urls), urls)

    def test_open_app_without_link_is_honest_when_nothing_works(self) -> None:
        with patch.object(runtime, "launch_fn", lambda url: False):
            result = tools.execute("open_app", {"name": "calculadora"})
        self.assertFalse(result.ok)

    def test_open_item_tells_where_the_file_is(self) -> None:
        target = self.base / "Documents" / "a.txt"
        target.parent.mkdir(parents=True)
        target.write_text("oi")
        with patch.object(runtime, "launch_fn", lambda url: True):
            result = tools.execute("open_item", {"path": str(target)})
        payload = json.loads(result.content)
        self.assertEqual(payload["path"], str(target))
        self.assertIn(str(target), payload["message"])

    def test_launch_forces_external_application_on_android(self) -> None:
        """Sem _blank, o Flet 0.28 abre http(s) no navegador interno, não no app nativo."""
        app = JarvisApp.__new__(JarvisApp)
        app.page = MagicMock()
        self.assertTrue(app._launch("https://wa.me/"))
        app.page.launch_url.assert_called_once_with(
            "https://wa.me/", web_window_name="_blank"
        )

    def test_runtime_launch_returns_callback_result(self) -> None:
        with patch.object(runtime, "launch_fn", lambda url: False):
            self.assertFalse(runtime.launch("https://wa.me/"))
        with patch.object(runtime, "launch_fn", lambda url: True):
            self.assertTrue(runtime.launch("https://wa.me/"))


class TestAllowedApps(MobileCase):
    def test_all_apps_allowed_by_default(self) -> None:
        self.assertIsNone(policy.allowed_apps(Config()))
        self.assertTrue(policy.app_allowed("com.whatsapp", "whatsapp", Config()))

    def test_whitelist_blocks_apps_not_selected(self) -> None:
        cfg = Config()
        cfg.mobile_allowed_apps = ["com.whatsapp", "com.google.android.apps.maps"]
        self.assertTrue(policy.app_allowed("com.whatsapp", "whatsapp", cfg))
        self.assertTrue(policy.app_allowed("com.google.android.apps.maps", "maps", cfg))
        self.assertFalse(policy.app_allowed("com.google.android.youtube", "youtube", cfg))
        with patch.object(Config, "load", return_value=cfg):
            with patch.object(runtime, "launch_fn", lambda url: True):
                blocked = tools.execute("open_app", {"name": "youtube"})
                allowed = tools.execute("open_app", {"name": "whatsapp"})
        self.assertFalse(blocked.ok)
        self.assertIn("Ajustes", blocked.content)
        self.assertTrue(allowed.ok)

    def test_empty_whitelist_blocks_every_app(self) -> None:
        cfg = Config()
        cfg.mobile_allowed_apps = []
        with patch.object(Config, "load", return_value=cfg), patch.object(
            runtime, "launch_fn", lambda url: True
        ):
            result = tools.execute("open_app", {"name": "whatsapp"})
        self.assertFalse(result.ok)

    def test_settings_switches_persist_whitelist(self) -> None:
        app = JarvisApp(MagicMock())
        self.assertIn("com.whatsapp", app.app_switches)
        for package, switch in app.app_switches.items():
            switch.value = package != "com.whatsapp"
        asyncio.run(app.save_settings(None))
        saved = Config.load().mobile_allowed_apps
        self.assertNotIn("com.whatsapp", saved)
        self.assertIn("com.google.android.youtube", saved)
        with patch.object(runtime, "launch_fn", lambda url: True):
            self.assertFalse(tools.execute("open_app", {"name": "whatsapp"}).ok)

    def test_select_all_and_none_buttons(self) -> None:
        app = JarvisApp(MagicMock())
        app.page = MagicMock()
        app._select_no_apps()
        self.assertTrue(all(not s.value for s in app.app_switches.values()))
        app._select_all_apps()
        self.assertTrue(all(s.value for s in app.app_switches.values()))


class TestMobileWeb(MobileCase):
    def test_local_network_is_blocked(self) -> None:
        for url in ("http://192.168.0.1/", "http://127.0.0.1:8000", "http://169.254.169.254/"):
            with self.assertRaises(ValueError, msg=url):
                tools._ensure_public_host(url)

    def test_read_webpage_does_not_request_local_addresses(self) -> None:
        with patch.object(tools.requests, "get") as getter:
            result = tools.execute("read_webpage", {"url": "http://192.168.0.1/admin"})
        self.assertFalse(result.ok)
        getter.assert_not_called()

    def test_accents_survive_pages_without_charset(self) -> None:
        self.assertEqual(_decode_page("ação".encode("utf-8"), "ISO-8859-1"), "ação")
        self.assertEqual(_decode_page("coração".encode("cp1252"), None), "coração")

    def test_download_falls_back_to_private_folder(self) -> None:
        (self.base / "Download").write_text("bloqueia mkdir")
        response = MagicMock()
        response.__enter__ = lambda s: s
        response.__exit__ = lambda s, *a: False
        response.iter_content.return_value = iter([b"dados"])
        with patch.object(tools, "_ensure_public_host"), patch.object(
            tools.requests, "get", return_value=response
        ):
            result = tools.execute("download_file", {"url": "https://exemplo.com/a.pdf", "folder": "downloads"})
        self.assertTrue(result.ok, result.content)
        self.assertIn("privado", result.content)


class TestVoiceProviders(MobileCase):
    def _config(self, base_url: str, key: str = "k", kind: str = "openai") -> Config:
        cfg = Config()
        cfg.active_provider = "custom_test"
        cfg.providers = {"custom_test": {"kind": kind, "base_url": base_url, "api_key": key, "model": "m"}}
        return cfg

    def test_groq_uses_its_own_whisper_model(self) -> None:
        self.assertEqual(
            voice._transcription_model({"base_url": "https://api.groq.com/openai/v1"}),
            "whisper-large-v3-turbo",
        )
        self.assertEqual(
            voice._transcription_model({"base_url": "https://api.openai.com/v1"}), "whisper-1"
        )

    def test_transcription_support_detection(self) -> None:
        with patch.object(Config, "active", lambda self: self.providers["custom_test"]):
            self.assertTrue(voice.transcription_supported(self._config("https://api.openai.com/v1")))
            self.assertTrue(voice.transcription_supported(self._config("https://api.groq.com/openai/v1")))
            self.assertFalse(voice.transcription_supported(self._config("https://openrouter.ai/api/v1")))
            self.assertFalse(voice.transcription_supported(self._config("https://api.openai.com/v1", key="")))
            self.assertFalse(voice.transcription_supported(self._config("https://api.anthropic.com/v1", kind="anthropic")))

    def test_stt_never_uses_chat_model_as_whisper_model(self) -> None:
        cfg = self._config("https://api.openai.com/v1")
        with patch.object(Config, "active", lambda self: self.providers["custom_test"]):
            candidates = voice._stt_candidates(cfg)
        self.assertEqual(candidates[0][2], "whisper-1")


class TestDialogAndLayout(MobileCase):
    def test_update_dialog_uses_flet_028_page_open(self) -> None:
        info = MagicMock(version="1.0.99", notes="Correções Android", page_url="https://github.com")
        app = JarvisApp(MagicMock())
        asyncio.run(app._show_update_dialog(info))
        app.page.open.assert_called_once()

    def test_build_wraps_interface_in_safe_area(self) -> None:
        added: list = []

        class FakePage:
            overlay = []
            width = 400

            def update(self, *controls):
                pass

            def add(self, *controls):
                added.extend(controls)

            def run_task(self, handler, *args, **kwargs):
                pass  # sem loop de eventos neste teste

        app = JarvisApp(FakePage())
        with patch.object(app.nucleo, "start"):
            app.build()
        self.assertEqual(len(added), 1)
        self.assertIsInstance(added[0], ft.SafeArea)

    def test_get_location_attaches_control_and_asks_permission(self) -> None:
        app = JarvisApp.__new__(JarvisApp)
        app.page = MagicMock()
        app.page.overlay = []
        app.geolocator = None
        locator = MagicMock()
        locator.get_current_position.return_value = MagicMock(latitude=-23.5, longitude=-46.6, accuracy=10)
        with patch("jarvis_mobile.app.ft.Geolocator", return_value=locator):
            data = app._get_location()
        self.assertEqual(data["latitude"], -23.5)
        self.assertIn(locator, app.page.overlay)
        app.page.update.assert_called_once()
        locator.request_permission.assert_called_once()

    def test_ask_permissions_uses_async_invoke(self) -> None:
        app = JarvisApp(MagicMock())
        calls = []

        class Handler:
            async def request_permission_async(self, permission):
                calls.append(permission)

        app.permissions = Handler()
        asyncio.run(app.ask_permissions(None))
        self.assertGreater(len(calls), 0)
        self.assertIn("Permissões solicitadas", app.settings_status.value)


class TestStopAndHistory(MobileCase):
    def _fake_app(self, agent_run):
        fake = MagicMock()
        fake.history = [{"role": "user", "content": "antiga"}]
        fake.busy = True
        fake.chat.controls = []
        fake.config.speak_replies = False
        fake._update = MagicMock(side_effect=lambda: asyncio.sleep(0))
        fake._chip = lambda text, ok=True: ("chip", text)
        fake._bubble = lambda text, user=False: ("bubble", text)
        fake._cancel_event = None
        agent = MagicMock()
        agent.run = agent_run
        fake._new_agent = lambda event: agent
        return fake

    def test_stop_returns_quickly_and_leaves_history_untouched(self) -> None:
        import threading as th
        release = th.Event()

        def slow_run(history, text):
            release.wait(5)
            history.append({"role": "assistant", "content": "tarde demais"})
            return "tarde demais"

        fake = self._fake_app(slow_run)

        async def scenario():
            task = asyncio.ensure_future(JarvisApp._respond(fake, "oi"))
            await asyncio.sleep(0.4)
            fake._cancel_event.set()  # equivale ao botão Parar
            await asyncio.wait_for(task, timeout=2)
            release.set()  # libera a thread simulada só depois de provar que a tela já tinha voltado

        try:
            asyncio.run(scenario())
        finally:
            release.set()
        self.assertEqual(fake.history, [{"role": "user", "content": "antiga"}])
        self.assertIn(("chip", "Cancelado."), fake.chat.controls)
        self.assertFalse(fake.busy)
        self.assertFalse(fake.stop_button.visible)

    def test_normal_run_updates_history_and_shows_answer(self) -> None:
        def run(history, text):
            history.append({"role": "user", "content": text})
            history.append({"role": "assistant", "content": "olá"})
            return "olá"

        fake = self._fake_app(run)
        asyncio.run(JarvisApp._respond(fake, "oi"))
        self.assertEqual(fake.history[-1]["content"], "olá")
        self.assertIn(("bubble", "olá"), fake.chat.controls)
        self.assertFalse(fake.busy)

    def test_emit_is_ignored_after_cancel(self) -> None:
        import threading as th
        fake = MagicMock()
        event = th.Event()
        event.set()
        JarvisApp._emit(fake, "status", {"text": "x"}, event)
        fake.page.run_task.assert_not_called()


class TestTimerHonesty(MobileCase):
    def test_timer_warns_it_needs_the_app_open(self) -> None:
        with patch.object(tools.threading, "Timer"):
            result = tools.execute("set_timer", {"seconds": 5, "message": "teste"})
        self.assertTrue(result.ok)
        self.assertIn("aberto", result.content)

    def test_timer_uses_native_alarm_on_android(self) -> None:
        with patch.object(tools, "is_android", return_value=True), patch.object(
            tools, "schedule_alarm", return_value=True
        ) as alarm, patch.object(tools.threading, "Timer") as timer:
            result = tools.execute("set_timer", {"seconds": 5, "message": "teste"})
        self.assertTrue(result.ok)
        self.assertIn("segundo plano", result.content)
        alarm.assert_called_once_with(5, "⏰ teste", runtime.page)
        timer.assert_not_called()

    def test_scan_apps_refreshes_list_immediately(self) -> None:
        app = JarvisApp(MagicMock())
        app.page = MagicMock()
        scanned = [{"package": "com.novo.app", "label": "Novo App", "activity": "Main", "component": "com.novo.app/Main"}]
        with patch("jarvis_mobile.app.scan_installed_apps", return_value=scanned) as scan, patch(
            "jarvis_mobile.app.open_app_settings", return_value=True
        ) as settings, patch.object(app, "_refresh_allowed_apps") as refresh:
            asyncio.run(app._scan_apps(None))
            self.assertIn("1 app(s)", app.scan_status.value)
            asyncio.run(app._open_app_settings("com.whatsapp", None))
        scan.assert_called_once_with(app.page)
        refresh.assert_called_once()
        settings.assert_called_once_with("com.whatsapp", app.page)

    def test_settings_buttons_use_awaitable_callbacks(self) -> None:
        import asyncio
        app = JarvisApp(MagicMock())
        settings_controls = list(app.settings_view.controls)
        buttons = [c for row in settings_controls if isinstance(row, ft.Row)
                   for c in row.controls if isinstance(c, ft.TextButton)]
        perm_button = next(b for b in buttons if "Permissões no Android" in (b.text or ""))
        self.assertTrue(asyncio.iscoroutinefunction(perm_button.on_click))
        app_row = app.apps_list.controls[0]
        icon = next(c for c in app_row.controls if isinstance(c, ft.IconButton))
        self.assertTrue(asyncio.iscoroutinefunction(icon.on_click))

    def test_android_template_declares_native_bridge_and_permissions(self) -> None:
        manifest = ROOT / "android_template/{{cookiecutter.out_dir}}/android/app/src/main/AndroidManifest.xml"
        xml = manifest.read_text(encoding="utf-8")
        for item in (
            "android.permission.FOREGROUND_SERVICE",
            "android.permission.FOREGROUND_SERVICE_DATA_SYNC",
            "android.permission.POST_NOTIFICATIONS",
            "android.permission.RECEIVE_BOOT_COMPLETED",
            "android:scheme=\"jarvis\" android:host=\"bridge\"",
            ".JarvisBridgeActivity", ".JarvisForegroundService",
            ".JarvisAlarmReceiver", ".JarvisBootReceiver",
        ):
            self.assertIn(item, xml)
        kotlin_dir = ROOT / "android_template/{{cookiecutter.out_dir}}/android/app/src/main/kotlin/com/jarvis/app"
        bridge = (kotlin_dir / "JarvisBridgeActivity.kt").read_text(encoding="utf-8")
        for action in ("open", "scan", "settings", "start_service", "stop_service", "alarm"):
            self.assertIn(f'"{action}"', bridge)

    def test_foreground_service_toggle_starts_and_stops_native_service(self) -> None:
        app = JarvisApp(MagicMock())
        app.page = MagicMock()
        with patch("jarvis_mobile.app.start_foreground_service") as start, patch(
            "jarvis_mobile.app.stop_foreground_service"
        ) as stop:
            app.foreground_switch.value = False
            asyncio.run(app.save_settings(None))
            stop.assert_called_once_with(page=app.page)
            start.assert_not_called()
            app.foreground_switch.value = True
            asyncio.run(app.save_settings(None))
            start.assert_called_once_with(page=app.page)


if __name__ == "__main__":
    unittest.main()
