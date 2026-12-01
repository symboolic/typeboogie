"""Rete LAN peer-to-peer: UDP multicast, presenza, note e piano armonico.

Scoperta via multicast (hello); note e piano armonico in UNICAST: in Wi-Fi il multicast viaggia
alla velocità minima e viene trattenuto dal risparmio energetico (DTIM), l'unicast no.

Messaggi (JSON, uno per datagramma):
  hello  {id, name, role, instr, uport, ver}    multicast ogni secondo: presenza
  note   {id, sp, p, v, d}                       sp = fase di sessione (step), d = durata in step
  plan   {id, style, t, origin, pivot, mod, ts}  solo dal leader: stato armonico condiviso
  req    {id, what, value}                       richiesta di cambio (stile, tonalità, ...) al leader
Si trasmettono solo note già generate, mai tasti o tempi di digitazione.
"""

from __future__ import annotations

import errno
import json
import math
import os
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from .clock import SESSION_STEPS
from .styles import INSTRUMENTS, STYLES

GROUP = os.environ.get("KEYPIANO_GROUP", "239.255.42.99")
BROADCAST = "255.255.255.255"  # Limited broadcast stays on the local network.
DEFAULT_PORT = 47999
FALLBACK_PORT = 42799
PORT = int(os.environ.get("KEYPIANO_PORT", str(DEFAULT_PORT)))


def _discovery_ports(port: int) -> tuple[int, ...]:
    # A local port override must not hide hosts running on the original port.
    # Announce on every candidate, even when its receive socket cannot bind.
    return tuple(dict.fromkeys((port, DEFAULT_PORT, FALLBACK_PORT)))


DISCOVERY_PORTS = _discovery_ports(PORT)
VERSION = 1
PEER_TIMEOUT = 4.0
MAX_PEERS = 32
MAX_PACKET_BYTES = 8192
RECV_BUFFER = 65535   # massimo datagramma UDP: il limite applicativo si applica dopo la ricezione
_EMSGSIZE = {errno.EMSGSIZE, 10040}   # 10040 = WSAEMSGSIZE (Windows)


def normalize_name(value) -> str:
    """Nome mostrato ad altri: solo testo stampabile, al massimo 40 caratteri."""
    if not isinstance(value, str):
        return ""
    return "".join(c for c in value if c.isprintable()).strip()[:40]


def _number(value, low: float, high: float, integer=False) -> bool:
    return (
        type(value) in ((int,) if integer else (int, float))
        and low <= value <= high
        and math.isfinite(value)
    )


def _text(value, limit: int) -> bool:
    return (
        isinstance(value, str)
        and len(value) <= limit
        and all(ord(c) >= 32 and not 0xD800 <= ord(c) <= 0xDFFF for c in value)   # niente controlli né surrogati isolati
    )


def valid_message(msg) -> bool:
    """Validate the wire format before updating peers or scheduling audio."""
    if not isinstance(msg, dict) or not _text(msg.get("id"), 128) or not msg["id"]:
        return False
    kind = msg.get("type")
    if kind == "hello":
        return (
            msg.get("ver") == VERSION
            and type(msg.get("ver")) is int
            and _text(msg.get("name"), 40)
            and msg.get("role") in ("stage", "player")
            and _text(msg.get("instr", ""), 40)
            and msg.get("instr", "") in ("", *INSTRUMENTS)
            and _number(msg.get("uport"), 1, 65535, integer=True)
        )
    if kind == "note":
        return (
            _number(msg.get("sp"), 0, SESSION_STEPS)
            and _number(msg.get("p"), 0, 127, integer=True)
            and _number(msg.get("v"), 0, 127, integer=True)
            and _number(msg.get("d"), 0.001, 256)
        )
    if kind == "plan":
        pivot = msg.get("pivot")
        return (
            _text(msg.get("style"), 40)
            and msg["style"] in STYLES
            and _number(msg.get("t"), -5, 6, integer=True)
            and _number(msg.get("origin"), 0, SESSION_STEPS)
            and _number(msg.get("ts"), 0.5, 2)
            and _number(msg.get("mod"), 0, 3600)
            and ("name" not in msg or _text(msg["name"], 40))
            and (msg.get("paused") is None or _number(
                msg["paused"], 0, STYLES[msg["style"]].total_steps - 1, integer=True))
            and (msg.get("baton") is None or _text(msg["baton"], 128))
            and (
                pivot is None
                or (
                    isinstance(pivot, list)
                    and len(pivot) == 2
                    and _number(pivot[0], 0, SESSION_STEPS)
                    and _number(pivot[1], -5, 6, integer=True)
                )
            )
        )
    if kind == "req":
        what, value = msg.get("what"), msg.get("value")
        if what == "style":
            return _text(value, 40) and value in STYLES
        bounds = {
            "key": (-5, 6, True),
            "mod": (0, 3600, False),
            "tempo": (0.5, 2, False),
        }
        return (
            isinstance(what, str) and what in bounds and _number(value, *bounds[what])
        )
    return False


def lan_ip() -> str:
    """IP LAN; l'override esplicito risolve VPN o routing non standard."""
    if os.environ.get("KEYPIANO_IFACE_IP"):
        return os.environ["KEYPIANO_IFACE_IP"]
    if sys.platform != "darwin":
        # The multicast route can pick a Hyper-V virtual switch on Windows.
        # A documentation-only unicast address selects the default outbound
        # interface; UDP connect does not transmit a datagram.
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.connect(("192.0.2.1", 9))
                return probe.getsockname()[0]
        except OSError:
            return "0.0.0.0"
    for ifc in ("en0", "en1", "en2", "en3", "en4", "en5", "en6", "en7", "en8"):
        try:
            ip = subprocess.run(
                ["ipconfig", "getifaddr", ifc],
                capture_output=True,
                text=True,
                timeout=2,
            ).stdout.strip()
        except Exception:
            ip = ""
        if ip:
            return ip
    return "0.0.0.0"


@dataclass
class Peer:
    id: str
    name: str
    role: str = "player"
    uport: int = 0
    instr: str = ""
    last_seen: float = 0.0
    addr: str = ""
    channel: int = -1
    stats: dict = field(default_factory=lambda: {"notes": 0, "late": 0})


class Net:
    _host_id: str | None = None
    on_expire = None
    def __init__(
        self, name: str, role: str, on_message: Callable[[dict, Peer | None], None],
        *, autostart: bool = True,
    ):
        # id ordinabile per anzianità: il nodo acceso da più tempo fa da leader
        self.id = f"{time.time():.3f}-{uuid.uuid4().hex[:6]}"
        self.name = normalize_name(name) or f"Pianist-{uuid.uuid4().hex[:4]}"
        self.role = role
        self.instr = ""
        self.ip = lan_ip()
        print(f"net: interface {self.ip}", file=sys.stderr, flush=True)
        self.on_message = on_message
        self.peers: dict[str, Peer] = {}
        self._lock = threading.Lock()
        self._running = True
        self._started = False
        self._host_id: str | None = None   # client: l'host scelto resta lo stesso per tutta la sessione
        self.on_expire: Callable[[list[str]], None] | None = None   # chiamato con gli id dei peer usciti

        self._receivers = []
        self.discovery_ports = []
        self.announce_ports = DISCOVERY_PORTS
        self.uni = self.tx = None
        try:
            for port in DISCOVERY_PORTS:
                rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
                try:
                    rx.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    if hasattr(socket, "SO_REUSEPORT"):
                        rx.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
                    rx.bind(("", port))
                    mreq = struct.pack("4s4s", socket.inet_aton(GROUP), socket.inet_aton(self.ip))
                    rx.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
                    rx.settimeout(0.5)
                except OSError as error:
                    rx.close()
                    if len(DISCOVERY_PORTS) == 1:
                        raise
                    print(f"net: discovery port {port} unavailable: {error}", file=sys.stderr, flush=True)
                    last_error = error
                    continue
                self._receivers.append(rx)
                self.discovery_ports.append(port)
            if not self._receivers:
                raise last_error
            self.rx = self._receivers[0]
            self.legacy_discovery = DEFAULT_PORT in self.discovery_ports

            # Porta effimera annunciata nell'hello: note e piano armonico.
            self.uni = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            self.uni.bind((self.ip if self.ip != "0.0.0.0" else "", 0))
            self.uni.settimeout(0.5)
            self.uport = self.uni.getsockname()[1]

            self.tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            self.tx.bind((self.ip if self.ip != "0.0.0.0" else "", 0))
            self.tx.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            self.tx.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
            self.tx.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
            self.tx.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(self.ip))
        except Exception:
            self.close()
            raise

        if autostart:
            try:
                self.start()
            except Exception:
                self.close()
                raise

    def start(self):
        if self._started or not self._running:
            return
        self._started = True
        for rx in self._receivers:
            threading.Thread(target=self._rx_loop, args=(rx,), daemon=True, name="keypiano-net-rx").start()
        threading.Thread(
            target=self._rx_loop, args=(self.uni,), daemon=True, name="keypiano-net-uni"
        ).start()
        threading.Thread(
            target=self._hello_loop, daemon=True, name="keypiano-net-hello"
        ).start()

    # ------------------------------------------------------------ invio
    def send(self, kind: str, **payload):
        if not self._running:
            return
        msg = {"type": kind, "id": self.id, **payload}
        data = json.dumps(msg, separators=(",", ":")).encode()
        destinations = [(GROUP, port) for port in self.announce_ports]
        if kind == "hello":
            # Some LANs/adapters drop multicast. Legacy peers already receive
            # broadcast on the same UDP socket; no address configuration needed.
            destinations.extend((BROADCAST, port) for port in self.announce_ports)
        for destination in destinations:
            try:
                self.tx.sendto(data, destination)
            except OSError as e:
                if self._running:
                    print("net send:", e)

    def send_to(self, peer: Peer, kind: str, **payload):
        if not self._running or not peer.addr or not peer.uport:
            return
        msg = {"type": kind, "id": self.id, **payload}
        try:
            self.uni.sendto(
                json.dumps(msg, separators=(",", ":")).encode(), (peer.addr, peer.uport)
            )
        except OSError as e:
            if self._running:
                print("net send_to:", e)

    def _hello_loop(self):
        while self._running:
            self.send(
                "hello",
                name=self.name,
                role=self.role,
                instr=self.instr,
                uport=self.uport,
                ver=VERSION,
            )
            self._expire()
            time.sleep(1.0)

    # ------------------------------------------------------------ ricezione
    def _rx_loop(self, sock):
        while self._running:
            try:
                data, addr = sock.recvfrom(RECV_BUFFER)
            except socket.timeout:
                continue
            except OSError as e:
                # un datagramma più grande del buffer (WSAEMSGSIZE su Windows) non deve fermare la ricezione
                if self._running and (e.errno in _EMSGSIZE or getattr(e, "winerror", None) == 10040):
                    continue
                break
            try:
                if len(data) > MAX_PACKET_BYTES:
                    continue
                msg = json.loads(data)
                if not valid_message(msg):
                    continue
            except (ValueError, TypeError, OverflowError, RecursionError):
                continue
            pid = msg.get("id")
            if not pid or pid == self.id:
                continue
            reply_hello = False
            with self._lock:
                peer = self.peers.get(pid)
                # Legacy hosts answer our multicast hello with a unicast plan.
                # Their multicast hello may be unavailable locally (port conflict
                # or one-way multicast). That valid reply is sufficient to learn
                # the host's ID and return endpoint on a trusted LAN.
                if (peer is None and sock is self.uni and self.role == "player"
                        and msg.get("type") == "plan" and len(self.peers) < MAX_PEERS):
                    peer = self.peers[pid] = Peer(
                        pid, normalize_name(msg.get("name")) or f"Host {addr[0]}",
                        role="stage", uport=addr[1], addr=addr[0])
                if msg.get("type") == "hello":
                    if peer is None:
                        if len(self.peers) >= MAX_PEERS:
                            continue
                        peer = self.peers[pid] = Peer(pid, normalize_name(msg.get("name")) or "?")
                        reply_hello = True
                        print(
                            f"net: nuovo giocatore {peer.name} ({addr[0]})", flush=True
                        )
                    peer.name = normalize_name(msg.get("name")) or "?"
                    peer.role = msg.get("role", "player")
                    peer.instr = normalize_name(msg.get("instr"))
                    peer.uport = int(msg.get("uport", 0))
                    peer.addr = addr[0]   # l'indirizzo segue l'ultimo hello (es. cambio di rete)
                elif peer is None:
                    continue
                if peer:
                    peer.last_seen = time.monotonic()
            if reply_hello:
                # Complete reciprocal discovery even if the other side cannot
                # receive this node's multicast announcements. Reply once per
                # peer so unicast acknowledgements cannot loop indefinitely.
                self.send_to(peer, "hello", name=self.name, role=self.role,
                             instr=self.instr, uport=self.uport, ver=VERSION)
            try:
                self.on_message(msg, peer)
            except Exception as e:
                print("net handler:", e, flush=True)

    def _expire(self):
        now = time.monotonic()
        with self._lock:
            gone = [p for p, v in self.peers.items() if now - v.last_seen > PEER_TIMEOUT]
            for pid in gone:
                print(f"net: {self.peers[pid].name} uscito", flush=True)
                del self.peers[pid]
                if pid == self._host_id:
                    self._host_id = None
        if gone and self.on_expire:
            try:
                self.on_expire(gone)
            except Exception as e:
                print("net expire:", e, flush=True)

    # ------------------------------------------------------------ stato
    def alive(self) -> list[Peer]:
        with self._lock:
            return sorted(self.peers.values(), key=lambda p: p.id)

    def stage(self) -> Peer | None:
        """L'host: il primo accettato resta tale finché è vivo; poi il più anziano fra i peer con ruolo stage.
        Un nuovo arrivato con un id «più anziano» non prende il posto dell'host in silenzio."""
        st = [p for p in self.alive() if p.role == "stage"]
        if not st:
            return None
        with self._lock:
            cur = next((p for p in st if p.id == self._host_id), None)
            if cur is None:
                cur = st[0]
                self._host_id = cur.id
        return cur

    def players(self) -> list[Peer]:
        return [p for p in self.alive() if p.role != "stage"]

    def close(self):
        self._running = False
        for s in (*self._receivers, self.uni, self.tx):
            if s is None:
                continue
            try:
                s.close()
            except OSError:
                pass
