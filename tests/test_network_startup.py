"""Port conflicts, startup cleanup and retryable multiplayer failures."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from keypiano import net
from keypiano.engine import Settings
from keypiano.ensemble import Ensemble


class NetworkStartupTests(unittest.TestCase):
    def start(self, blocked=(), *, ports=(47999, 42799), fail_unicast=False, autostart=True, role="stage"):
        created = []

        def socket_factory(*args):
            sock = Mock()
            sock.getsockname.return_value = ("127.0.0.1", 23456)

            def bind(address):
                if address[1] in blocked or (address[1] == 0 and fail_unicast):
                    raise OSError("port unavailable")

            sock.bind.side_effect = bind
            created.append(sock)
            return sock

        with (patch.object(net, "DISCOVERY_PORTS", ports),
              patch.object(net, "lan_ip", return_value="127.0.0.1"),
              patch.object(net.socket, "socket", side_effect=socket_factory),
              patch.object(net.threading, "Thread") as threads):
            try:
                instance = net.Net("Pianist", role, Mock(), autostart=autostart)
                if not autostart:
                    threads.assert_not_called()
            except OSError:
                for sock in created:
                    sock.close.assert_called_once()
                threads.assert_not_called()
                raise
        return instance, created

    def test_blocked_original_port_uses_alternate_and_still_announces_on_both(self):
        instance, sockets = self.start(blocked=(47999,))
        try:
            self.assertEqual(instance.discovery_ports, [42799])
            self.assertFalse(instance.legacy_discovery)
            sockets[0].close.assert_called_once()
            with patch.object(net, "DISCOVERY_PORTS", (47999, 42799)):
                instance.send("hello", ver=1)
            self.assertEqual([call.args[1] for call in instance.tx.sendto.call_args_list],
                             [(net.GROUP, 47999), (net.GROUP, 42799),
                              (net.BROADCAST, 47999), (net.BROADCAST, 42799)])
        finally:
            instance.close()
        for sock in sockets:
            sock.close.assert_called_once()

    def test_only_announcements_are_broadcast_on_the_selected_interface(self):
        instance, _ = self.start()
        try:
            instance.tx.bind.assert_called_once_with(("127.0.0.1", 0))
            instance.tx.setsockopt.assert_any_call(net.socket.SOL_SOCKET,
                                                  net.socket.SO_BROADCAST, 1)
            instance.send("note", sp=1, p=60, v=100, d=1)
            self.assertEqual([call.args[1] for call in instance.tx.sendto.call_args_list],
                             [(net.GROUP, 47999), (net.GROUP, 42799)])
        finally:
            instance.close()

    def test_multicast_send_failure_does_not_skip_broadcast_discovery(self):
        instance, _ = self.start(ports=(18000,))
        try:
            instance.tx.sendto.side_effect = [OSError("multicast unavailable"), None]
            instance.send("hello", ver=1)
            self.assertEqual([call.args[1] for call in instance.tx.sendto.call_args_list],
                             [(net.GROUP, 18000), (net.BROADCAST, 18000)])
        finally:
            instance.close()

    def test_available_original_port_still_works_when_alternate_is_blocked(self):
        instance, _ = self.start(blocked=(42799,))
        try:
            self.assertEqual(instance.discovery_ports, [47999])
            self.assertTrue(instance.legacy_discovery)
        finally:
            instance.close()

    def test_no_discovery_port_fails_without_leaking_sockets_or_starting_threads(self):
        with self.assertRaises(OSError):
            self.start(blocked=(47999, 42799))

    def test_custom_client_port_keeps_default_host_discovery(self):
        ports = net._discovery_ports(18000)
        self.assertEqual(ports, (18000, 47999, 42799))
        instance, _ = self.start(ports=ports, role="player")
        try:
            self.assertEqual(instance.discovery_ports, [18000, 47999, 42799])
            self.assertTrue(instance.legacy_discovery)
            instance.send("hello", ver=1)
            self.assertEqual([call.args[1] for call in instance.tx.sendto.call_args_list],
                             [(net.GROUP, port) for port in ports]
                             + [(net.BROADCAST, port) for port in ports])
        finally:
            instance.close()

    def test_blocked_custom_port_still_listens_on_default_ports(self):
        instance, _ = self.start(blocked=(18000,), ports=net._discovery_ports(18000))
        try:
            self.assertEqual(instance.discovery_ports, [47999, 42799])
            self.assertTrue(instance.legacy_discovery)
        finally:
            instance.close()

    def test_blocked_default_ports_do_not_remove_their_announcements(self):
        ports = net._discovery_ports(18000)
        instance, _ = self.start(blocked=(47999, 42799), ports=ports)
        try:
            self.assertEqual(instance.discovery_ports, [18000])
            self.assertFalse(instance.legacy_discovery)
            instance.send("hello", ver=1)
            self.assertEqual([call.args[1] for call in instance.tx.sendto.call_args_list],
                             [(net.GROUP, port) for port in ports]
                             + [(net.BROADCAST, port) for port in ports])
        finally:
            instance.close()

    def test_default_and_fallback_ports_are_not_opened_twice(self):
        self.assertEqual(net._discovery_ports(47999), (47999, 42799))
        self.assertEqual(net._discovery_ports(42799), (42799, 47999))

    def test_later_unicast_failure_closes_discovery_sockets_too(self):
        with self.assertRaises(OSError):
            self.start(fail_unicast=True)

    def test_network_failure_closes_link_clock(self):
        engine = SimpleNamespace(style=SimpleNamespace(bpm=104), s=Settings())
        with (patch("keypiano.ensemble.LinkClock") as clock,
              patch("keypiano.ensemble.Net", side_effect=OSError("port unavailable")),
              self.assertRaises(OSError)):
            Ensemble(engine, "stage", "Pianist")
        clock.return_value.close.assert_called_once()

    def test_deferred_network_start_is_idempotent(self):
        instance, _ = self.start(autostart=False)
        try:
            with patch.object(net.threading, "Thread") as threads:
                instance.start()
                count = threads.call_count
                self.assertEqual(count, len(instance.discovery_ports) + 2)
                instance.start()
                self.assertEqual(threads.call_count, count)
        finally:
            instance.close()

    def test_ensemble_is_ready_before_announcing_or_receiving_replies(self):
        engine = SimpleNamespace(style=SimpleNamespace(bpm=104), s=Settings())
        with (patch("keypiano.ensemble.LinkClock"),
              patch("keypiano.ensemble.Net") as network):
            network.return_value.id = "local-client"
            def check_ready():
                ensemble = network.call_args.args[2].__self__
                self.assertFalse(ensemble.has_plan)
                self.assertEqual(ensemble.stats["rx"], 0)
                self.assertIsNotNone(ensemble.net)
            network.return_value.start.side_effect = check_ready
            Ensemble(engine, "player", "Pianist")
            self.assertFalse(network.call_args.kwargs["autostart"])
            network.return_value.start.assert_called_once()


if __name__ == "__main__":
    unittest.main()
