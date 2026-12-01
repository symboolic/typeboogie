"""Audio shutdown and live idle controls must affect queued sound too."""

import io
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from keypiano import engine
from keypiano.engine import Engine, Settings
from keypiano.keys import KeyEvent
from keypiano.server import Server
from keypiano import server


class EngineLifecycleTests(unittest.TestCase):
    def test_protocol_uses_utf8_even_when_windows_starts_with_legacy_stdio(self):
        raw_out, raw_err = io.BytesIO(), io.BytesIO()
        out = io.TextIOWrapper(raw_out, encoding="cp1252")
        err = io.TextIOWrapper(raw_err, encoding="cp1252")
        with (patch.object(server.sys, "stdout", out),
              patch.object(server.sys, "stderr", err),
              patch.object(server, "Server"), patch.object(server.os, "_exit"),
              patch.dict(server.os.environ, {}, clear=True)):
            server.main()
            out.write('{"chord":"Do♯","name":"Bach ♭"}')
            out.flush()
        self.assertIn("Do♯".encode(), raw_out.getvalue())
        self.assertEqual(err.encoding, "utf-8")

    def offline(self, **settings):
        instance = Engine(Settings(modulation=0, **settings), realtime=False)
        self.addCleanup(instance.stop)
        return instance

    def test_off_cancels_notes_that_were_waiting_to_sound(self):
        instance = self.offline()
        instance.synth.noteon = Mock()
        instance._note(0, 60, 100, 1, t=1)
        instance.set_enabled(False)
        instance.process_until(1.1)
        instance.synth.noteon.assert_not_called()

    def test_off_silences_remote_channels_and_releases_pending_quota(self):
        instance = self.offline()
        instance.synth.all_notes_off = Mock()
        remote = SimpleNamespace(peer_ch={"peer": (16, "pianoforte")}, _pending=8)
        instance.ens = remote
        try:
            instance.all_off()
            instance.synth.all_notes_off.assert_any_call(16)
            self.assertEqual(remote._pending, 0)
        finally:
            instance.ens = None

    def test_longer_idle_delay_cancels_an_existing_slowdown_via_panel(self):
        instance = self.offline(idle_timeout=4)
        instance._note = Mock()
        instance.on_key(KeyEvent("char", 0.5, 2, False, 0))
        while instance.now() < 4.6:
            instance.vtime += 0.02
            instance.process_until(instance.now())
        self.assertIsNotNone(instance._rit)
        server = Server.__new__(Server)
        server.settings, server.engine = instance.s, instance
        server.save, server.push = Mock(), Mock()
        server.handle({"cmd": "set", "key": "idle_timeout", "value": 20})
        self.assertIsNone(instance._rit)
        self.assertEqual(instance.fade, 1)
        self.assertEqual(instance.last_key, 0)
        while instance.now() < 10:
            instance.vtime += 0.02
            instance.process_until(instance.now())
        self.assertTrue(instance.base_active)

    def test_invalid_soundfont_cleans_up_and_reports_startup_failure(self):
        synth = Mock()
        synth.sfload.return_value = -1
        with (
            patch.object(engine.fluidsynth, "Synth", return_value=synth),
            self.assertRaises(RuntimeError),
        ):
            Engine(realtime=False)
        synth.delete.assert_called_once()

    def test_failed_audio_switch_reports_failure_instead_of_claiming_success(self):
        instance = Engine.__new__(Engine)
        instance.realtime, instance._lock = True, threading.RLock()
        instance.s = Settings()
        instance.synth, instance.all_off = Mock(audio_driver=123), Mock()
        with (
            patch.object(
                engine.fluidsynth, "new_fluid_audio_driver", return_value=None
            ),
            patch.object(engine.fluidsynth, "delete_fluid_audio_driver"),
            self.assertRaises(RuntimeError),
        ):
            instance.set_audio_device("default")
        self.assertIsNone(instance.synth.audio_driver)


if __name__ == "__main__":
    unittest.main()
