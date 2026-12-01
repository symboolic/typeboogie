"""Informazioni sui dispositivi di uscita CoreAudio (tipo di collegamento e latenza dichiarata), via ctypes."""
from __future__ import annotations

import ctypes
import ctypes.util
import struct
from .audioinfo import OutputInfo

_ca = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
_cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")


def _fcc(s: str) -> int:
    return struct.unpack(">I", s.encode())[0]


class _Addr(ctypes.Structure):
    _fields_ = [("selector", ctypes.c_uint32), ("scope", ctypes.c_uint32), ("element", ctypes.c_uint32)]


_ca.AudioObjectGetPropertyDataSize.argtypes = [ctypes.c_uint32, ctypes.POINTER(_Addr), ctypes.c_uint32,
                                               ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
_ca.AudioObjectGetPropertyData.argtypes = [ctypes.c_uint32, ctypes.POINTER(_Addr), ctypes.c_uint32,
                                           ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
_cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
_cf.CFRelease.argtypes = [ctypes.c_void_p]

SYSTEM = 1
GLOBAL, OUTPUT = _fcc("glob"), _fcc("outp")
TRANSPORT = {"blue": "Bluetooth", "blea": "Bluetooth LE", "usb ": "USB", "bltn": "integrato",
             "hdmi": "HDMI", "dprt": "DisplayPort", "airp": "AirPlay", "virt": "virtuale",
             "aggr": "aggregato", "thun": "Thunderbolt", "pci ": "PCI", "fwir": "FireWire"}


def _get(obj: int, sel: str, scope: int, ctype):
    addr = _Addr(_fcc(sel), scope, 0)
    val = ctype()
    size = ctypes.c_uint32(ctypes.sizeof(val))
    err = _ca.AudioObjectGetPropertyData(obj, ctypes.byref(addr), 0, None, ctypes.byref(size), ctypes.byref(val))
    if err:
        raise OSError(err)
    return val.value


def _get_array(obj: int, sel: str, scope: int) -> list[int]:
    addr = _Addr(_fcc(sel), scope, 0)
    size = ctypes.c_uint32(0)
    if _ca.AudioObjectGetPropertyDataSize(obj, ctypes.byref(addr), 0, None, ctypes.byref(size)):
        return []
    n = size.value // 4
    arr = (ctypes.c_uint32 * n)()
    if _ca.AudioObjectGetPropertyData(obj, ctypes.byref(addr), 0, None, ctypes.byref(size), arr):
        return []
    return list(arr)


def _name(obj: int) -> str:
    ref = _get(obj, "lnam", GLOBAL, ctypes.c_void_p)
    buf = ctypes.create_string_buffer(512)
    _cf.CFStringGetCString(ref, buf, 512, 0x08000100)   # UTF-8
    _cf.CFRelease(ref)
    return buf.value.decode("utf-8", "replace")




def output_devices() -> dict[str, OutputInfo]:
    """Dispositivi con canali di uscita, per nome. Non solleva eccezioni: in caso di errore ritorna {}."""
    out: dict[str, OutputInfo] = {}
    try:
        default = _get(SYSTEM, "dOut", GLOBAL, ctypes.c_uint32)
        for dev in _get_array(SYSTEM, "dev#", GLOBAL):
            streams = _get_array(dev, "stm#", OUTPUT)
            if not streams:
                continue
            try:
                name = _name(dev)
                tr = _get(dev, "tran", GLOBAL, ctypes.c_uint32)
                tr = TRANSPORT.get(struct.pack(">I", tr).decode("latin-1"), "altro")
                sr = _get(dev, "nsrt", GLOBAL, ctypes.c_double) or 48000.0
                frames = 0
                for sel in ("ltnc", "saft", "fsiz"):
                    try:
                        frames += _get(dev, sel, OUTPUT, ctypes.c_uint32)
                    except OSError:
                        pass
                try:
                    frames += _get(streams[0], "ltnc", GLOBAL, ctypes.c_uint32)
                except OSError:
                    pass
                out[name] = OutputInfo(name, tr, frames / sr * 1000, dev == default)
            except OSError:
                continue
    except Exception as e:
        print("audioinfo:", e)
    return out


def default_output() -> OutputInfo | None:
    return next((d for d in output_devices().values() if d.is_default), None)


if __name__ == "__main__":
    for d in output_devices().values():
        print(("* " if d.is_default else "  ") + f"{d.name}: {d.label()}")
