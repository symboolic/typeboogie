"""Windows listen-only keyboard hook using physical scan codes, never text."""

from __future__ import annotations

import ctypes
import queue
import sys
import threading
import time

from .keys import KeyEvent

# PC set-1 scan codes. Keep positions aligned with the existing Mac mapping.
_ROWS = [
    [0x29, *range(0x02, 0x0E)],
    [*range(0x10, 0x1C), 0x2B],
    list(range(0x1E, 0x29)),
    [0x56, *range(0x2C, 0x36)],  # Extra ISO key, then Z through /.
]
POS = {scan: (r, (c + 0.5 * r) / 13.5)
       for r, row in enumerate(_ROWS) for c, scan in enumerate(row)}
_MODIFIERS = {(0x2A, False): 0xA0, (0x36, False): 0xA1,
              (0x1D, False): 0xA2, (0x1D, True): 0xA3,
              (0x38, False): 0xA4, (0x38, True): 0xA5,
              (0x5B, True): 0x5B, (0x5C, True): 0x5C}
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x100, 0x101, 0x104, 0x105
EXTENDED, INJECTED = 0x01, 0x10


class KeyboardPacket(ctypes.Structure):
    # DWORD is always 32 bits on Windows; spell out widths for WSL ABI tests too.
    _fields_ = [("vkCode", ctypes.c_uint32), ("scanCode", ctypes.c_uint32),
                ("flags", ctypes.c_uint32), ("time", ctypes.c_uint32),
                ("extra", ctypes.c_size_t)]


class WindowsKeyState:
    """Translate raw hook packets into the same musical events as macOS."""

    def __init__(self):
        self.down: set[tuple[int, bool]] = set()

    def feed(self, message: int, scan: int, flags: int, t: float) -> KeyEvent | None:
        if flags & INJECTED or message not in (WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP):
            return None
        extended = bool(flags & EXTENDED)
        key = (scan, extended)
        if message in (WM_KEYUP, WM_SYSKEYUP):
            self.down.discard(key)
            return None
        if key in self.down:
            return None  # Holding a key must not generate autorepeated notes.
        self.down.add(key)
        # Ctrl, Alt/AltGr and Windows shortcuts remain silent; track both sides.
        if any(s in (0x1D, 0x38) or (s in (0x5B, 0x5C) and ext) for s, ext in self.down):
            return None
        shift = (0x2A, False) in self.down or (0x36, False) in self.down
        if not extended and scan in POS:
            row, x = POS[scan]
            return KeyEvent("char", min(1.0, x), row, shift, t)
        special = {0x39: ("space", 0.5, 4), 0x1C: ("enter", 0.9, 2),
                   0x0E: ("backspace", 0.95, 0), 0x0F: ("tab", 0.0, 1)}
        if scan == 0x53 and extended:
            return KeyEvent("backspace", 0.95, 0, shift, t)
        if scan in special and (not extended or scan == 0x1C):
            kind, x, row = special[scan]
            return KeyEvent(kind, x, row, shift, t)
        return None


class WindowsKeyWatcher:
    def __init__(self, on_event):
        self.on_event = on_event
        self._events = queue.Queue(maxsize=256)
        self._ready = threading.Event()
        self._stopping = threading.Event()
        self._error = None
        self._thread = None
        self._thread_id = None

    def start(self):
        if self._thread is not None:
            raise RuntimeError("Keyboard listener already started")
        self._dispatch_thread = threading.Thread(target=self._dispatch, daemon=True,
                                                  name="keypiano-key-events")
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name="keypiano-win-hook")
        self._dispatch_thread.start()
        self._thread.start()
        if not self._ready.wait(5):
            self.stop()
            raise RuntimeError("Windows keyboard listener did not start")
        if self._error is not None:
            self.stop()
            raise RuntimeError("Windows keyboard listener failed") from self._error

    def _dispatch(self):
        while not self._stopping.is_set():
            try:
                event = self._events.get(timeout=0.1)
            except queue.Empty:
                continue
            try:
                self.on_event(event)
            except Exception as exc:
                print("keywatcher:", exc, file=sys.stderr)

    def _run(self):
        hook = None
        try:
            from ctypes import wintypes as w

            user = ctypes.WinDLL("user32", use_last_error=True, winmode=0x800)
            kernel = ctypes.WinDLL("kernel32", use_last_error=True, winmode=0x800)
            callback_type = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, w.WPARAM, w.LPARAM)

            user.SetWindowsHookExW.argtypes = [ctypes.c_int, callback_type, w.HINSTANCE, w.DWORD]
            user.SetWindowsHookExW.restype = w.HANDLE
            user.CallNextHookEx.argtypes = [w.HANDLE, ctypes.c_int, w.WPARAM, w.LPARAM]
            user.CallNextHookEx.restype = ctypes.c_ssize_t
            user.UnhookWindowsHookEx.argtypes = [w.HANDLE]
            user.UnhookWindowsHookEx.restype = w.BOOL
            user.GetAsyncKeyState.argtypes = [ctypes.c_int]
            user.GetAsyncKeyState.restype = ctypes.c_short
            user.GetMessageW.argtypes = [ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT]
            user.GetMessageW.restype = ctypes.c_int
            user.PeekMessageW.argtypes = [ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT, w.UINT]
            user.PeekMessageW.restype = w.BOOL
            user.TranslateMessage.argtypes = [ctypes.POINTER(w.MSG)]
            user.DispatchMessageW.argtypes = [ctypes.POINTER(w.MSG)]
            user.DispatchMessageW.restype = ctypes.c_ssize_t
            kernel.GetModuleHandleW.argtypes = [w.LPCWSTR]
            kernel.GetModuleHandleW.restype = w.HMODULE
            kernel.GetCurrentThreadId.restype = w.DWORD
            state = WindowsKeyState()

            @callback_type
            def callback(code, message, address):
                try:
                    if code >= 0 and not self._stopping.is_set():
                        # Recover modifiers held before startup or across desktop changes.
                        # GetAsyncKeyState still describes the state before this hook event;
                        # feed() below then applies its press/release.
                        for key, vk in _MODIFIERS.items():
                            state.down.discard(key)
                            if user.GetAsyncKeyState(vk) & 0x8000:
                                state.down.add(key)
                        packet = ctypes.cast(address, ctypes.POINTER(KeyboardPacket)).contents
                        if message in (WM_KEYDOWN, WM_SYSKEYDOWN) and not packet.flags & INJECTED:
                            key = (packet.scanCode, bool(packet.flags & EXTENDED))
                            # Before an initial press the OS state is up; before
                            # autorepeat it is already down. Recover a lost keyup.
                            if key in state.down and not user.GetAsyncKeyState(packet.vkCode) & 0x8000:
                                state.down.discard(key)
                        event = state.feed(message, packet.scanCode, packet.flags, time.perf_counter())
                        if event is not None:
                            self._events.put_nowait(event)
                except queue.Full:
                    pass  # Never block another application's keyboard input.
                except Exception as exc:
                    print("keyboard hook:", exc, file=sys.stderr)
                # Always forward, including on errors. No key is consumed or replaced.
                return user.CallNextHookEx(hook, code, message, address)

            msg = w.MSG()
            user.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
            self._thread_id = kernel.GetCurrentThreadId()
            hook = user.SetWindowsHookExW(13, callback, kernel.GetModuleHandleW(None), 0)
            if not hook:
                raise ctypes.WinError(ctypes.get_last_error())
            self._ready.set()
            while not self._stopping.is_set():
                result = user.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if result == -1:
                    raise ctypes.WinError(ctypes.get_last_error())
                if result == 0:
                    break
                user.TranslateMessage(ctypes.byref(msg))
                user.DispatchMessageW(ctypes.byref(msg))
        except Exception as exc:
            self._error = exc
            print("Windows keyboard listener:", exc, file=sys.stderr)
        finally:
            if hook:
                user.UnhookWindowsHookEx(hook)
            self._ready.set()
            self._stopping.set()

    def stop(self):
        self._stopping.set()
        if self._thread_id is not None:
            from ctypes import wintypes as w
            user = ctypes.WinDLL("user32", use_last_error=True, winmode=0x800)
            user.PostThreadMessageW.argtypes = [w.DWORD, w.UINT, w.WPARAM, w.LPARAM]
            user.PostThreadMessageW.restype = w.BOOL
            user.PostThreadMessageW(self._thread_id, 0x12, 0, 0)  # WM_QUIT
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._dispatch_thread.join(timeout=2)
