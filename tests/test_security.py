"""Regressioni dei problemi trovati dalla revisione di sicurezza (rete Ensemble, updater, comandi della UI)."""
import errno
import json
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from keypiano import config, ensemble, net, updater
from keypiano.net import Net, Peer


def _net(messages):
    n = Net.__new__(Net)
    n.id, n._running, n._lock, n.peers = "self", True, threading.Lock(), {}
    n.role, n.name, n.instr, n.uport = "stage", "Host", "", 23456
    seen = []
    n.on_message = lambda msg, peer: seen.append(msg["type"])
    n.send_to = Mock()

    class Socket:
        def recvfrom(self, size):
            if not messages:
                raise OSError("chiuso")
            item = messages.pop(0)
            if isinstance(item, BaseException):
                raise item
            return item, ("192.0.2.10", 5555)
    sock = Socket()
    n.uni = object()
    return n, sock, seen


HELLO = json.dumps({"type": "hello", "id": "p1", "name": "Peer", "role": "player",
                    "instr": "", "uport": 4000, "ver": net.VERSION}).encode()


class ReceiveTests(unittest.TestCase):
    def test_oversize_datagram_does_not_stop_the_receiver(self):
        win = OSError("WSAEMSGSIZE")
        win.winerror = 10040
        n, sock, seen = _net([OSError(errno.EMSGSIZE, "troppo grande"), win, b"x" * (net.MAX_PACKET_BYTES + 1), HELLO])
        n._rx_loop(sock)
        self.assertEqual(seen, ["hello"])

    def test_ids_with_lone_surrogates_are_rejected(self):
        msg = json.loads(HELLO)
        msg["id"] = "p\ud800"
        self.assertFalse(net.valid_message(msg))

    def test_first_accepted_host_is_kept_while_alive(self):
        n = Net.__new__(Net)
        n._lock, n.peers = threading.Lock(), {}
        n.peers["2.0-a"] = Peer("2.0-a", "A", role="stage")
        self.assertEqual(n.stage().id, "2.0-a")
        n.peers["1.0-b"] = Peer("1.0-b", "B", role="stage")      # id «più anziano»: non deve subentrare
        self.assertEqual(n.stage().id, "2.0-a")
        del n.peers["2.0-a"]                                        # l'host esce: solo allora si cambia
        self.assertEqual(n.stage().id, "1.0-b")


def _ensemble():
    lock = threading.RLock()
    scheduled = []
    eng = SimpleNamespace(
        _lock=lock, enabled=True, step_sec=0.1, observer=None, last_key=0.0, fade=1.0, base_active=True,
        s=SimpleNamespace(base_enabled=True, others_volume=100), sfid=1,
        style=SimpleNamespace(melody_reverb=40), now=lambda: 100.0,
        synth=Mock(), _at=lambda t, fn, *a: scheduled.append((t, fn)), _note=Mock())
    ens = ensemble.Ensemble.__new__(ensemble.Ensemble)
    ens.e, ens.role, ens.baton = eng, "stage", None
    ens.clock = SimpleNamespace(step_at=lambda t: 1000.0, time_of_step=lambda s: 100.0 + (s - 1000.0) * 0.1)
    ens.activity, ens.peer_ch, ens.turn_start = {}, {}, 0
    ens.stats = {"rx": 0, "late": 0, "max_late_ms": 0.0, "dropped": 0}
    ens._buckets, ens._ch_epoch, ens._pending, ens._closed = {}, {}, 0, False
    ens._pool_warned, ens._ui_window = False, (0.0, 0)
    ens.net = SimpleNamespace(alive=lambda: [])
    ens._touch = lambda pid, t: ens.activity.__setitem__(pid, t)
    return ens, eng, scheduled


def _note(sp_offset=0.0):
    sp = ensemble.to_phase(1000.0 + sp_offset)
    return {"type": "note", "id": "p1", "sp": sp, "p": 60, "v": 90, "d": 2}


class RemoteNoteTests(unittest.TestCase):
    def test_flood_is_rate_limited_and_far_future_notes_are_dropped(self):
        ens, eng, scheduled = _ensemble()
        peer = Peer("p1", "Peer")
        for _ in range(500):
            ens._remote_note(_note(), peer)
        self.assertLessEqual(len(scheduled), ensemble.PEER_NOTE_BURST)
        before = len(scheduled)
        ens._buckets.clear()
        ens._remote_note(_note(sp_offset=ensemble.EARLY_DROP_STEPS + 8), peer)
        self.assertEqual(len(scheduled), before)

    def test_expired_peer_frees_its_channel_and_its_queued_notes_are_silent(self):
        ens, eng, scheduled = _ensemble()
        peer = Peer("p1", "Peer")
        ens._remote_note(_note(), peer)
        ch = ens.peer_ch["p1"][0]
        ens._peers_gone(["p1"])
        self.assertNotIn("p1", ens.peer_ch)
        self.assertNotIn("p1", ens.activity)
        scheduled[0][1]()                       # la nota in coda arriva al suo tempo…
        eng._note.assert_not_called()           # … ma non suona
        eng.synth.all_notes_off.assert_any_call(ch)

    def test_channel_pool_exhaustion_drops_notes_without_exceptions(self):
        ens, eng, scheduled = _ensemble()
        ens.peer_ch = {f"x{c}": (c, "auto") for c in range(ensemble.FIRST_PEER_CH, 256)}
        ens._remote_note(_note(), Peer("p1", "Peer"))
        self.assertEqual(scheduled, [])
        self.assertEqual(ens.stats["dropped"], 1)


class RequestCooldownTests(unittest.TestCase):
    def test_host_accepts_one_request_per_client_every_two_minutes(self):
        ens, eng, _ = _ensemble()
        clock = [100.0]
        eng.now = lambda: clock[0]
        eng._emit = Mock()
        ens._req_at = {}
        ens._request = Mock()
        peer = Peer("p1", "Peer")
        req = {"type": "req", "id": "p1", "what": "tempo", "value": 1.15}
        ens._on_msg(req, peer)
        clock[0] += 60
        ens._on_msg(req, peer)                       # troppo presto: ignorata, avviso sull'host
        self.assertEqual(ens._request.call_count, 1)
        eng._emit.assert_called_once()
        clock[0] += 10
        ens._on_msg(req, Peer("p2", "Altro"))        # un altro client ha la sua quota
        self.assertEqual(ens._request.call_count, 2)
        clock[0] += 1
        ens._on_msg(req, Peer("p3", "Terzo"))        # ma in tutto una ogni 10 s
        self.assertEqual(ens._request.call_count, 2)
        clock[0] += ensemble.REQUEST_COOLDOWN_SEC
        ens._on_msg(req, peer)
        self.assertEqual(ens._request.call_count, 3)
        self.assertEqual(eng._emit.call_count, 1)    # avvisi accorpati


class ClientSessionTests(unittest.TestCase):
    def test_client_session_never_touches_local_preferences(self):
        from keypiano.engine import Engine, Settings
        local = Settings(style="jazz", transpose=2, tempo_scale=1.0, modulation=240.0)
        eng = Engine(local, realtime=False)
        fake = Mock(is_stage=False, close=Mock(), instr="", reset_clock=Mock(), peer_ch={})
        with patch("keypiano.ensemble.Ensemble", return_value=fake):
            eng.start_ensemble("player", "Io")
            self.assertIsNot(eng.s, local)
            eng.s.style, eng.s.transpose, eng.s.tempo_scale, eng.s.modulation = "lofi", -3, 1.15, 90.0   # piano dell'host
            eng.transpose = -3
            self.assertEqual((local.style, local.transpose, local.tempo_scale, local.modulation), ("jazz", 2, 1.0, 240.0))
            eng.stop_ensemble()
        self.assertIs(eng.s, local)
        self.assertEqual((eng.style.key, eng.transpose), ("jazz", 2))
        with patch("keypiano.ensemble.Ensemble", return_value=fake):
            eng.start_ensemble("player", "Io")                       # rientro da client: si riparte dalle locali
            self.assertEqual((eng.s.style, eng.s.transpose), ("jazz", 2))
            eng.stop_ensemble()


class SettingsTests(unittest.TestCase):
    def test_invalid_values_are_rejected(self):
        for key, value in [("tempo_scale", 0), ("tempo_scale", float("nan")), ("idle_timeout", -1),
                           ("octaves", 50), ("base_volume", 999), ("style", "nope"), ("ens_role", "root"),
                           ("transpose", 99), ("quantize", "yes"), ("unknown", 1)]:
            with self.assertRaises(ValueError, msg=(key, value)):
                config.coerce_setting(key, value)

    def test_ui_values_are_accepted(self):
        for key, value in [("tempo_scale", 1.15), ("idle_timeout", 60), ("octaves", 1.5), ("chord_window", 0.07),
                           ("improv", 1), ("base_volume", 127), ("transpose", -5), ("modulation", 240),
                           ("turn_bars", 16), ("quantize", True), ("key_pull", 0.5), ("ens_role", "player")]:
            self.assertEqual(config.coerce_setting(key, value), value)

    def test_saved_settings_are_sanitized_on_load(self):
        bad = json.dumps({"tempo_scale": 0, "octaves": 99, "style": "jazz", "base_volume": "loud"})
        with patch.object(config.CONF.__class__, "read_text", return_value=bad):
            s, _ = config.load_settings()
        self.assertEqual((s.tempo_scale, s.octaves, s.base_volume), (1.0, 4.0, 85))


class UpdaterTests(unittest.TestCase):
    def test_release_tags_must_be_strict_versions(self):
        self.assertEqual(updater.strict_version("v1.2.3"), (1, 2, 3))
        for tag in ("1.2", "v1.2.3-beta", "v1.2.3 ; rm", "latest", ""):
            with self.assertRaises(updater.UpdateError):
                updater.strict_version(tag)

    def test_redirects_must_stay_on_https_github_hosts(self):
        updater.check_download_url("https://release-assets.githubusercontent.com/x")
        for url in ("http://objects.githubusercontent.com/x", "https://evil.example/x", "file:///etc/passwd"):
            with self.assertRaises(updater.UpdateError):
                updater.check_download_url(url)

    def test_zip_entries_must_stay_inside_staging(self):
        import io
        import zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("../evil.txt", "x")
        with self.assertRaises(updater.UpdateError):
            updater.check_zip(buf)


if __name__ == "__main__":
    unittest.main()


class UpdatePageTest(unittest.TestCase):
    def test_release_page_and_mode(self):
        from keypiano import runtime, updater
        upd = updater.Update("1.0.1", "", 1, "x", 1, None)
        self.assertEqual(upd.page, "https://github.com/symboolic/typeboogie/releases/tag/v1.0.1")
        self.assertIsNone(runtime.update_mode())   # non frozen: niente aggiornamenti


class StableAssetNamesTest(unittest.TestCase):
    def test_updater_ignores_stable_aliases(self):
        from keypiano import updater
        import inspect
        self.assertIn('f"{b}-{v}-macOS-arm64.zip"', inspect.getsource(updater))   # macOS: solo nomi esatti con la versione
        self.assertIsNone(updater.WINDOWS_ASSET_RE.fullmatch("Typeboogie-windows-x64-setup.exe"))
