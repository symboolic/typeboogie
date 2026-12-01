"""Ascolto globale della tastiera. Registra solo posizione fisica e tempi, mai i caratteri."""
from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from typing import Callable

# Keycode fisici macOS (indipendenti dal layout) -> (riga, colonna)
# riga 0 = numeri (acuta) ... riga 3 = Z-X-C (grave)
_ROWS = [
    [50, 18, 19, 20, 21, 23, 22, 26, 28, 25, 29, 27, 24],     # ` 1 2 ... =
    [12, 13, 14, 15, 17, 16, 32, 34, 31, 35, 33, 30, 42],     # Q W E ... ] \
    [0, 1, 2, 3, 5, 4, 38, 40, 37, 41, 39],                   # A S D ... '
    [10, 6, 7, 8, 9, 11, 45, 46, 43, 47, 44],                 # < Z X ... /
]
POS: dict[int, tuple[int, float]] = {}
for r, row in enumerate(_ROWS):
    for c, vk in enumerate(row):
        POS[vk] = (r, (c + 0.5 * r) / 13.5)

VK_SPACE, VK_RETURN, VK_ENTER, VK_BACKSPACE, VK_TAB, VK_FWD_DEL = 49, 36, 76, 51, 48, 117


@dataclass
class KeyEvent:
    kind: str       # char | space | enter | backspace | tab
    x: float        # 0 = sinistra, 1 = destra
    row: int        # 0 = numeri ... 3 = riga bassa
    shift: bool
    t: float


def classify(vk: int, shift: bool, t: float) -> KeyEvent | None:
    if vk in POS:
        r, x = POS[vk]
        return KeyEvent("char", min(1.0, x), r, shift, t)
    if vk == VK_SPACE:
        return KeyEvent("space", 0.5, 4, shift, t)
    if vk in (VK_RETURN, VK_ENTER):
        return KeyEvent("enter", 0.9, 2, shift, t)
    if vk in (VK_BACKSPACE, VK_FWD_DEL):
        return KeyEvent("backspace", 0.95, 0, shift, t)
    if vk == VK_TAB:
        return KeyEvent("tab", 0.0, 1, shift, t)
    return None


def has_input_permission(prompt: bool = False) -> bool:
    if sys.platform != "darwin":
        return True  # Windows hooks do not use macOS Input Monitoring permission.
    try:
        import Quartz
        ok = bool(Quartz.CGPreflightListenEventAccess())
        if not ok and prompt:
            Quartz.CGRequestListenEventAccess()
        return ok
    except Exception:
        return True


class KeyWatcher:
    """Listener globale (CGEventTap listen-only tramite pynput)."""

    def __init__(self, on_event: Callable[[KeyEvent], None]):
        self.on_event = on_event
        self._down: set[int] = set()
        self._mods: set[str] = set()
        self._listener = None
        self._windows = None

    def start(self):
        if sys.platform == "win32":
            from .windows_keys import WindowsKeyWatcher
            self._windows = WindowsKeyWatcher(self.on_event)
            self._windows.start()
            return
        from pynput import keyboard
        self._kb = keyboard
        self._listener = keyboard.Listener(on_press=self._press, on_release=self._release)
        self._listener.daemon = True
        self._listener.start()

    def stop(self):
        if self._windows:
            self._windows.stop()
        if self._listener:
            self._listener.stop()

    @property
    def running(self) -> bool:
        if self._windows:
            return bool(self._windows._thread and self._windows._thread.is_alive()
                        and not self._windows._stopping.is_set())
        return bool(self._listener and self._listener.running)

    @staticmethod
    def _vk(key) -> int | None:
        vk = getattr(key, "vk", None)
        if vk is None and hasattr(key, "value"):
            vk = getattr(key.value, "vk", None)
        return vk

    def _modname(self, key) -> str | None:
        K = self._kb.Key
        for name, keys in (("shift", (K.shift, K.shift_r)), ("cmd", (K.cmd, K.cmd_r)),
                           ("ctrl", (K.ctrl, K.ctrl_r)), ("alt", (K.alt, K.alt_r))):
            if key in keys:
                return name
        return None

    def _press(self, key):
        try:
            m = self._modname(key)
            if m:
                self._mods.add(m)
                return
            vk = self._vk(key)
            if vk is None or vk in self._down:   # ignora l'autorepeat
                return
            self._down.add(vk)
            if self._mods & {"cmd", "ctrl"}:     # scorciatoie: nessuna nota
                return
            ev = classify(vk, "shift" in self._mods, time.perf_counter())
            if ev:
                self.on_event(ev)
        except Exception as e:  # il listener non deve morire mai
            print("keywatcher:", e)

    def _release(self, key):
        m = self._modname(key)
        if m:
            self._mods.discard(m)
            return
        vk = self._vk(key)
        self._down.discard(vk)
