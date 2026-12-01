"""Windows routing and native-API contracts, exercised locally without a desktop."""

import ctypes
import queue
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import Mock, patch

from keypiano import audioinfo_windows, keys, runtime, synth
from keypiano.audioinfo import output_devices
from keypiano.audioinfo_windows import _transport
from keypiano.audioinfo_windows import output_devices as windows_outputs
from keypiano.net import lan_ip
from keypiano.windows_keys import (
    _ROWS,
    EXTENDED,
    INJECTED,
    WM_KEYDOWN,
    WM_KEYUP,
    WM_SYSKEYDOWN,
    KeyboardPacket,
    WindowsKeyState,
    WindowsKeyWatcher,
)


class WindowsKeysTests(unittest.TestCase):
    def test_all_physical_positions_match_mac_events(self):
        for win_row, mac_row in zip(_ROWS, keys._ROWS, strict=True):
            for scan, vk in zip(win_row, mac_row, strict=True):
                state = WindowsKeyState()
                state.feed(WM_KEYDOWN, 0x2A, 0, 0)
                self.assertEqual(state.feed(WM_KEYDOWN, scan, 0, 1), keys.classify(vk, True, 1))

    def test_autorepeat_and_key_release(self):
        state = WindowsKeyState()
        self.assertIsNotNone(state.feed(WM_KEYDOWN, 0x1E, 0, 1))
        self.assertIsNone(state.feed(WM_KEYDOWN, 0x1E, 0, 2))
        self.assertIsNone(state.feed(WM_KEYUP, 0x1E, 0, 3))
        self.assertIsNotNone(state.feed(WM_KEYDOWN, 0x1E, 0, 4))

    def test_special_keys_and_keypad_are_not_letters(self):
        for scan, flags, kind in ((0x39, 0, "space"), (0x1C, 0, "enter"),
                                  (0x1C, EXTENDED, "enter"), (0x0E, 0, "backspace"),
                                  (0x53, EXTENDED, "backspace"), (0x0F, 0, "tab")):
            self.assertEqual(WindowsKeyState().feed(WM_KEYDOWN, scan, flags, 1).kind, kind)
        for scan, flags in ((0x48, EXTENDED), (0x48, 0), (0x53, 0), (0x1E, EXTENDED)):
            self.assertIsNone(WindowsKeyState().feed(WM_KEYDOWN, scan, flags, 1))

    def test_both_shifts_are_tracked_independently(self):
        state = WindowsKeyState()
        state.feed(WM_KEYDOWN, 0x2A, 0, 0)
        state.feed(WM_KEYDOWN, 0x36, 0, 0)
        state.feed(WM_KEYUP, 0x2A, 0, 0)
        self.assertTrue(state.feed(WM_KEYDOWN, 0x1E, 0, 1).shift)
        state.feed(WM_KEYUP, 0x36, 0, 2)
        self.assertFalse(state.feed(WM_KEYDOWN, 0x30, 0, 3).shift)

    def test_shortcuts_and_altgr_are_silent_until_released(self):
        for scan, flags in ((0x1D, 0), (0x1D, EXTENDED), (0x38, 0),
                            (0x38, EXTENDED), (0x5B, EXTENDED), (0x5C, EXTENDED)):
            state = WindowsKeyState()
            state.feed(WM_SYSKEYDOWN, scan, flags, 0)
            self.assertIsNone(state.feed(WM_KEYDOWN, 0x1E, 0, 1))
            state.feed(WM_KEYUP, scan, flags, 2)
            self.assertIsNotNone(state.feed(WM_KEYDOWN, 0x30, 0, 3))

    def test_injected_events_do_not_change_physical_key_state(self):
        state = WindowsKeyState()
        self.assertIsNone(state.feed(WM_KEYDOWN, 0x1E, INJECTED, 1))
        self.assertIsNotNone(state.feed(WM_KEYDOWN, 0x1E, 0, 2))
        state.feed(WM_KEYUP, 0x1E, INJECTED, 3)
        self.assertIsNone(state.feed(WM_KEYDOWN, 0x1E, 0, 4))

    def run_native_hook(self, events, key_state=lambda vk: 0, hook_handle=123):
        user, kernel = Mock(), Mock()
        callback_returns = []

        def install(hook_id, callback, module, thread_id):
            self.assertEqual(hook_id, 13)
            if hook_handle:
                for code, message, scan, flags, vk in events:
                    packet = KeyboardPacket(vk, scan, flags, 0, 0)
                    callback_returns.append(callback(code, message, ctypes.addressof(packet)))
            return hook_handle

        user.SetWindowsHookExW.side_effect = install
        user.CallNextHookEx.return_value = 456
        user.GetMessageW.return_value = 0
        user.GetAsyncKeyState.side_effect = key_state
        kernel.GetCurrentThreadId.return_value = 10
        kernel.GetModuleHandleW.return_value = 11
        watcher = WindowsKeyWatcher(Mock())
        with (patch.object(ctypes, "WinDLL", side_effect=[user, kernel], create=True),
              patch.object(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, create=True),
              patch.object(ctypes, "WinError", return_value=OSError("hook failed"), create=True),
              patch.object(ctypes, "get_last_error", return_value=5, create=True)):
            watcher._run()
        return watcher, user, callback_returns

    def test_packet_matches_the_x64_windows_abi(self):
        self.assertEqual(ctypes.sizeof(KeyboardPacket), 24)
        self.assertEqual(KeyboardPacket.scanCode.offset, 4)
        self.assertEqual(KeyboardPacket.extra.offset, 16)

    def test_native_hook_always_forwards_and_unhooks(self):
        events = [(0, WM_KEYDOWN, 0x1E, 0, 0x41), (0, WM_KEYDOWN, 0x1E, 0, 0x41),
                  (0, WM_KEYDOWN, 0x30, INJECTED, 0x42), (-1, WM_KEYDOWN, 0, 0, 0)]
        watcher, user, returns = self.run_native_hook(
            events, key_state=lambda vk: 0x8000 if vk == 0x41 else 0)
        self.assertIsNone(watcher._error)
        self.assertEqual(returns, [456] * 4)
        user.UnhookWindowsHookEx.assert_called_once_with(123)
        self.assertEqual(watcher._events.get_nowait().kind, "char")
        with self.assertRaises(queue.Empty):
            watcher._events.get_nowait()
        self.assertNotIn("ToUnicode", [call[0] for call in user.mock_calls])

    def test_modifiers_held_before_listener_start_are_respected(self):
        for vk, expected_shift, expected_count in ((0xA2, False, 0), (0xA1, True, 1)):
            watcher, _, _ = self.run_native_hook(
                [(0, WM_KEYDOWN, 0x1E, 0, 0x41)],
                key_state=lambda key, vk=vk: 0x8000 if key == vk else 0)
            self.assertEqual(watcher._events.qsize(), expected_count)
            if expected_count:
                self.assertEqual(watcher._events.get_nowait().shift, expected_shift)

    def test_lost_keyup_recovers_without_muting_the_next_press(self):
        events = [(0, WM_KEYDOWN, 0x1E, 0, 0x41)] * 2
        watcher, _, _ = self.run_native_hook(events)
        self.assertEqual(watcher._events.qsize(), 2)

    def test_failed_hook_is_reported_and_stop_posts_quit(self):
        watcher, user, _ = self.run_native_hook([], hook_handle=0)
        self.assertIsInstance(watcher._error, OSError)
        self.assertTrue(watcher._stopping.is_set())
        user.UnhookWindowsHookEx.assert_not_called()
        with patch.object(ctypes, "WinDLL", return_value=user, create=True):
            watcher.stop()
        user.PostThreadMessageW.assert_called_once_with(10, 0x12, 0, 0)

    def test_windows_dispatch_does_not_import_pynput(self):
        with (patch.object(sys, "platform", "win32"),
              patch("keypiano.windows_keys.WindowsKeyWatcher") as native):
            callback = Mock()
            watcher = keys.KeyWatcher(callback)
            watcher.start()
            watcher.stop()
            native.assert_called_once_with(callback)
            native.return_value.start.assert_called_once()
            native.return_value.stop.assert_called_once()


class WindowsRuntimeTests(unittest.TestCase):
    def test_windows_opens_audio_without_opening_midi_input(self):
        from keypiano import engine
        native_synth = Mock()
        native_synth.sfload.return_value = 1
        with (patch.object(sys, "platform", "win32"),
              patch.object(engine.fluidsynth, "Synth", return_value=native_synth),
              patch.object(engine.fluidsynth, "new_fluid_audio_driver", return_value=123),
              patch.object(engine, "list_output_devices", return_value=[]),
              patch.object(engine.threading, "Thread")):
            instance = engine.Engine()
            native_synth.start.assert_not_called()
            native_synth.setting.assert_any_call("audio.driver", "dsound")
            native_synth.setting.assert_any_call("audio.dsound.device", "default")
            self.assertEqual(native_synth.audio_driver, 123)
            instance.stop()

    def test_failed_windows_audio_start_does_not_leave_a_silent_engine(self):
        from keypiano import engine
        native_synth = Mock()
        with (patch.object(sys, "platform", "win32"),
              patch.object(engine.fluidsynth, "Synth", return_value=native_synth),
              patch.object(engine.fluidsynth, "new_fluid_audio_driver", return_value=None),
              patch.object(engine, "list_output_devices", return_value=[]),
              self.assertRaises(RuntimeError)):
            engine.Engine()
        native_synth.delete.assert_called_once()

    def test_settings_and_audio_are_platform_specific(self):
        with patch.dict("os.environ", {"APPDATA": "/roaming"}, clear=True):
            with patch.object(sys, "platform", "win32"):
                self.assertEqual(runtime.settings_path(), Path("/roaming/KeyPiano/settings.json"))
                self.assertEqual(runtime.audio_driver(), "dsound")
                self.assertEqual(runtime.device_setting(), "audio.dsound.device")
                self.assertTrue(keys.has_input_permission())
                self.assertFalse(runtime.automatic_updates())
                with patch.object(sys, "frozen", True, create=True):
                    self.assertTrue(runtime.automatic_updates())
            with patch.object(sys, "platform", "darwin"):
                self.assertIn("Library/Application Support", str(runtime.settings_path()))
                self.assertEqual(runtime.audio_driver(), "coreaudio")
                with patch.object(sys, "frozen", True, create=True):
                    self.assertTrue(runtime.automatic_updates())
            with patch.dict("os.environ", {"KEYPIANO_CONF": "/custom/settings.json"}):
                self.assertEqual(runtime.settings_path(), Path("/custom/settings.json"))

    def test_development_update_commands_never_call_bundle_updater(self):
        from keypiano.server import Server
        server = Server.__new__(Server)
        with (patch.object(sys, "platform", "win32"),
              patch.object(sys, "frozen", False, create=True),
              patch("keypiano.server.updater.check") as check,
              patch("keypiano.server.updater.install") as install):
            server._check_update()
            server._install_update()
            check.assert_not_called()
            install.assert_not_called()

    def test_audio_transport_uses_driver_properties(self):
        for bus, form, expected in (("BTHENUM", 3, "Bluetooth"),
                                    ("BTHHFENUM", 3, "Bluetooth"),
                                    ("BTHLEDEVICE", 3, "Bluetooth LE"),
                                    ("USB", 1, "USB"), ("HDAUDIO", 9, "HDMI / DisplayPort"),
                                    ("SOUNDWIRE", 1, "integrato"),
                                    (None, None, "DirectSound")):
            self.assertEqual(_transport(bus, form), expected)

    def test_empty_native_string_is_safe_and_its_variant_is_released(self):
        ole = Mock()
        def empty_string(obj, index, types, args):
            args[1]._obj.vt = 31  # a nullable VT_LPWSTR
        with patch.object(audioinfo_windows, "_call", side_effect=empty_string):
            self.assertEqual(audioinfo_windows._property(
                ole, None, "a45c254e-df1c-4efd-8020-67d146a850e0", 24), "")
        ole.PropVariantClear.assert_called_once()

    def test_buffer_duration_is_not_device_latency(self):
        from keypiano.engine import Engine
        engine = Engine.__new__(Engine)
        engine.samplerate = 48000
        engine.synth = Mock()
        engine.synth.get_setting.side_effect = [16, 64]
        with patch.object(sys, "platform", "win32"):
            self.assertAlmostEqual(engine.output_buffer_ms, 1024 / 48000 * 1000)
        with patch.object(sys, "platform", "darwin"):
            self.assertIsNone(engine.output_buffer_ms)

    @unittest.skipIf(sys.platform == "darwin", "su macOS la cartella temporanea passa da /private/var: test pensato per Windows")
    def test_fluidsynth_uses_absolute_dll_and_retains_search_handle(self):
        with tempfile.TemporaryDirectory() as folder:
            dll = Path(folder) / "libfluidsynth-3.dll"
            dll.touch()
            original = ctypes.util.find_library
            original_cwd = Path.cwd()
            def importing(name):
                self.assertEqual(Path.cwd(), Path(folder))
                self.assertEqual(ctypes.util.find_library("fluidsynth"), str(dll))
                return "loaded"
            with (patch.object(sys, "platform", "win32"),
                  patch.dict("os.environ", {"KEYPIANO_FLUIDSYNTH_DIR": folder}),
                  patch.object(synth.importlib, "import_module", side_effect=importing),
                  patch.object(synth.os, "add_dll_directory", return_value="search-handle", create=True)):
                self.assertEqual(synth.load_fluidsynth(), "loaded")
            self.assertIs(ctypes.util.find_library, original)
            self.assertEqual(Path.cwd(), original_cwd)
            self.assertIn("search-handle", synth._dll_directories)

    def test_default_output_uses_native_guid_and_reports_unknown_latency(self):
        dsound = Mock()
        guid = uuid.uuid4().bytes_le
        def default(alias, target):
            ctypes.memmove(target, guid, 16)
            return 0
        def enumerate_devices(callback, context):
            callback(None, "Primary Sound Driver", "", None)
            current = ctypes.create_string_buffer(guid, 16)
            callback(ctypes.addressof(current), "USB headphones 🎹", "", None)
            return 0
        dsound.GetDeviceID.side_effect = default
        dsound.DirectSoundEnumerateW.side_effect = enumerate_devices
        with (patch.object(ctypes, "WinDLL", return_value=dsound, create=True),
              patch.object(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, create=True)):
            rows = windows_outputs()
        self.assertEqual(list(rows), ["USB headphones 🎹"])
        self.assertTrue(rows["USB headphones 🎹"].is_default)
        self.assertIsNone(rows["USB headphones 🎹"].latency_ms)

    @unittest.skipIf(sys.platform == "darwin", "su macOS la cartella temporanea passa da /private/var: test pensato per Windows")
    def test_frozen_dll_load_restores_cwd_and_lookup_after_an_import_error(self):
        with tempfile.TemporaryDirectory() as folder:
            native = Path(folder) / "fluidsynth/bin"
            native.mkdir(parents=True)
            (native / "libfluidsynth-3.dll").touch()
            original_cwd, original_lookup = Path.cwd(), ctypes.util.find_library
            with (patch.object(sys, "platform", "win32"),
                  patch.object(sys, "frozen", True, create=True),
                  patch.object(sys, "_MEIPASS", folder, create=True),
                  patch.object(synth.os, "add_dll_directory", create=True) as add,
                  patch.object(synth.importlib, "import_module", side_effect=ImportError("DLL dependency missing")),
                  self.assertRaises(ImportError)):
                synth.load_fluidsynth()
            add.assert_called_once_with(str(native))
            self.assertEqual(Path.cwd(), original_cwd)
            self.assertIs(ctypes.util.find_library, original_lookup)

    def test_missing_windows_dll_fails_with_setup_instructions(self):
        with (tempfile.TemporaryDirectory() as folder,
              patch.object(sys, "platform", "win32"),
              patch.dict("os.environ", {"KEYPIANO_FLUIDSYNTH_DIR": folder}),
              self.assertRaisesRegex(ImportError, "setup_windows.ps1")):
            synth.load_fluidsynth()

    def test_non_mac_audio_metadata_does_not_load_coreaudio(self):
        with patch.object(sys, "platform", "linux"):
            self.assertEqual(output_devices(), {})

    def test_lan_interface_uses_default_unicast_route_instead_of_virtual_multicast(self):
        with (patch.object(sys, "platform", "win32"),
              patch.dict("os.environ", {}, clear=True),
              patch("keypiano.net.socket.socket") as socket,
              patch("keypiano.net.subprocess.run") as run):
            probe = socket.return_value.__enter__.return_value
            probe.getsockname.return_value = ("192.0.2.10", 12345)
            self.assertEqual(lan_ip(), "192.0.2.10")
            probe.connect.assert_called_once_with(("192.0.2.1", 9))
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
