"""Rete Ensemble: formato dei messaggi, scoperta e limiti (dai test del ramo Windows)."""
import json
import threading
import unittest
from unittest.mock import Mock

from keypiano.ensemble import Ensemble
from keypiano.net import MAX_PEERS, Net, Peer, normalize_name, valid_message


HELLO = dict(
    type="hello", id="peer", ver=1, name="Pianist", role="player", instr="", uport=12345
)
PLAN = dict(
    type="plan",
    id="peer",
    style="jazz",
    t=0,
    origin=0,
    ts=1,
    mod=240,
    pivot=None,
    baton=None,
)
NOTE = dict(type="note", id="peer", sp=1, p=60, v=100, d=1)


class NetworkTests(unittest.TestCase):
    def test_paused_plan_offset_is_optional_and_bounded_to_its_progression(self):
        from keypiano.styles import STYLES

        self.assertTrue(valid_message(PLAN))
        for style, definition in STYLES.items():
            for paused in (None, 0, 16, definition.total_steps - 1):
                self.assertTrue(valid_message({**PLAN, "style": style, "paused": paused}))
            for paused in (True, False, "16", [], -1, 16.0, definition.total_steps):
                self.assertFalse(valid_message({**PLAN, "style": style, "paused": paused}))

    def test_saved_names_fit_the_wire_format(self):
        self.assertEqual(normalize_name("  Pianist\n\t  "), "Pianist")
        self.assertEqual(len(normalize_name("x" * 63)), 40)
        self.assertEqual(normalize_name(None), "")

    def receiver(self, messages, *, unicast=False, role="player"):
        net = Net.__new__(Net)
        net.id, net._running, net._lock, net.peers = "self", True, threading.Lock(), {}
        seen = []
        net.on_message = lambda msg, peer: seen.append(msg["type"])

        class Socket:
            def recvfrom(self, size):
                if messages:
                    return messages.pop(0), ("127.0.0.1", 5555)
                raise OSError("closed")

        sock = Socket()
        net.uni = sock if unicast else object()
        net.role, net.name, net.instr, net.uport = role, "Local pianist", "", 23456
        net.send_to = Mock()
        return net, sock, seen

    def test_legacy_host_is_discovered_from_its_unicast_plan_reply(self):
        net, sock, seen = self.receiver([json.dumps(PLAN).encode()], unicast=True)
        net._rx_loop(sock)
        self.assertEqual(seen, ["plan"])
        host = net.stage()
        self.assertEqual((host.id, host.role, host.addr, host.uport),
                         ("peer", "stage", "127.0.0.1", 5555))
        self.assertEqual(host.name, "Host 127.0.0.1")

    def test_only_valid_unicast_plans_can_bootstrap_a_client_host(self):
        for unicast, role, packet in ((False, "player", PLAN), (True, "stage", PLAN),
                                      (True, "player", {**PLAN, "t": 100}),
                                      (True, "player", NOTE)):
            net, sock, seen = self.receiver([json.dumps(packet).encode()],
                                            unicast=unicast, role=role)
            net._rx_loop(sock)
            self.assertEqual(seen, [])
            self.assertEqual(net.peers, {})

    def test_reciprocal_hello_is_sent_once_and_does_not_loop(self):
        net, sock, _ = self.receiver([json.dumps(HELLO).encode()] * 2, unicast=True)
        net._rx_loop(sock)
        net.send_to.assert_called_once_with(net.peers["peer"], "hello", name=net.name,
                                            role=net.role, instr=net.instr,
                                            uport=net.uport, ver=1)

    def test_updated_host_names_are_optional_and_validated(self):
        packet = {**PLAN, "name": "Studio piano"}
        self.assertTrue(valid_message(packet))
        net, sock, _ = self.receiver([json.dumps(packet).encode()], unicast=True)
        net._rx_loop(sock)
        self.assertEqual(net.stage().name, "Studio piano")
        for name in (None, "x" * 41, "line\nbreak"):
            self.assertFalse(valid_message({**PLAN, "name": name}))

    def test_bootstrapped_host_obeys_peer_limit(self):
        net, sock, seen = self.receiver([json.dumps(PLAN).encode()], unicast=True)
        net.peers = {str(i): Peer(str(i), "Pianist") for i in range(MAX_PEERS)}
        net._rx_loop(sock)
        self.assertEqual(seen, [])
        self.assertEqual(len(net.peers), MAX_PEERS)

    def test_receiver_survives_bad_packets_then_accepts_valid_peer_and_note(self):
        bad = [
            b"[]",
            b"null",
            b"1",
            b'"str"',
            b"\xff",
            b"{",
            b"x" * 9000,
            json.dumps({**HELLO, "uport": "not-a-port"}).encode(),
            json.dumps({**HELLO, "id": []}).encode(),
            json.dumps({**NOTE, "d": float("inf")}).encode(),
        ]
        net, sock, seen = self.receiver(
            bad + [json.dumps(HELLO).encode(), json.dumps(NOTE).encode()]
        )
        net._rx_loop(sock)
        self.assertEqual(seen, ["hello", "note"])
        self.assertEqual(len(net.peers), 1)

    def test_schema_and_finite_audio_limits(self):
        for message in [
            HELLO,
            PLAN,
            NOTE,
            dict(type="req", id="peer", what="tempo", value=1.15),
        ]:
            self.assertTrue(valid_message(message), message)
        for message in [
            {**PLAN, "ts": float("nan")},
            {**PLAN, "ts": 0},
            {**PLAN, "pivot": [0, 99]},
            {**PLAN, "mod": float("inf")},
            {**PLAN, "t": []},
            {**NOTE, "p": 128},
            {**NOTE, "v": True},
            {**NOTE, "sp": -1},
            {**HELLO, "ver": 2},
            {**HELLO, "uport": 0},
            {**HELLO, "role": "solo"},
            {**HELLO, "name": "x" * 41},
            dict(type="req", id="peer", what="tempo", value=-1),
            dict(type="req", id="peer", what=[], value=1),
        ]:
            self.assertFalse(valid_message(message), message)

    def test_peer_limit_and_unknown_notes(self):
        net, sock, seen = self.receiver(
            [json.dumps(NOTE).encode(), json.dumps(HELLO).encode()]
        )
        net.peers = {str(i): Peer(str(i), "Pianist") for i in range(MAX_PEERS)}
        net._rx_loop(sock)
        self.assertEqual(seen, [])
        self.assertEqual(len(net.peers), MAX_PEERS)


class EnsembleTests(unittest.TestCase):
    def test_client_accepts_plans_only_from_its_selected_host(self):
        ensemble = Ensemble.__new__(Ensemble)
        ensemble.role = "player"
        ensemble.net = Mock()
        ensemble._apply_plan = Mock()
        peer = Peer("peer", "Pianist")
        for host in (None, Peer("other", "Host", role="stage")):
            ensemble.net.stage.return_value = host
            ensemble._on_msg(PLAN, peer)
        ensemble._apply_plan.assert_not_called()
        ensemble.net.stage.return_value = peer
        ensemble._on_msg(PLAN, peer)
        ensemble._apply_plan.assert_called_once_with(PLAN)


class PeerAddressTests(unittest.TestCase):
    def test_known_peer_is_not_dropped_when_its_address_changes(self):
        """Un peer noto che cambia indirizzo (es. Wi-Fi → cavo) continua a essere ascoltato."""
        net = Net.__new__(Net)
        net.id, net._running, net._lock, net.peers = "self", True, threading.Lock(), {}
        net.role, net.name, net.instr, net.uport = "stage", "Host", "", 23456
        net.send_to = Mock()
        net.uni = object()
        seen = []
        net.on_message = lambda msg, peer: seen.append((msg["type"], peer.addr if peer else None))
        packets = [(json.dumps(HELLO).encode(), ("10.0.0.2", 5555)),
                   (json.dumps(NOTE).encode(), ("10.0.0.3", 5555)),
                   (json.dumps(HELLO).encode(), ("10.0.0.3", 5555))]

        class Socket:
            def recvfrom(self, size):
                if packets:
                    return packets.pop(0)
                raise OSError("closed")

        net._rx_loop(Socket())
        self.assertEqual([k for k, _ in seen], ["hello", "note", "hello"])
        self.assertEqual(net.peers["peer"].addr, "10.0.0.3")


if __name__ == "__main__":
    unittest.main()
