"""DirectSound device names and the current Windows default output."""

from __future__ import annotations

import ctypes
import sys
import uuid
from contextlib import contextmanager

from .audioinfo import OutputInfo


class _GUID(ctypes.Structure):
    _fields_ = [("data", ctypes.c_ubyte * 16)]

    def __init__(self, value):
        super().__init__((ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(value).bytes_le))


class _PropertyKey(ctypes.Structure):
    _fields_ = [("fmtid", _GUID), ("pid", ctypes.c_uint32)]


class _PropVariant(ctypes.Structure):
    # PROPVARIANT's union is 16 bytes on Windows x64 (including counted arrays).
    _fields_ = [("vt", ctypes.c_uint16), ("reserved", ctypes.c_uint16 * 3),
                ("data", ctypes.c_uint64 * 2)]


def _call(obj, index, types=(), args=()):
    pointer = ctypes.c_void_p
    address = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(pointer))).contents[index]
    result = ctypes.WINFUNCTYPE(ctypes.c_int32, pointer, *types)(address)(obj, *args)
    if result < 0:
        raise OSError(f"Windows audio metadata: HRESULT {result & 0xffffffff:08x}")


@contextmanager
def _interface():
    obj = ctypes.c_void_p()
    try:
        yield obj
    finally:
        if obj:
            _call(obj, 2)  # IUnknown::Release


def _property(ole, store, fmtid, pid):
    key = _PropertyKey(_GUID(fmtid), pid)
    value = _PropVariant()
    try:
        _call(store, 5, (ctypes.POINTER(_PropertyKey), ctypes.POINTER(_PropVariant)),
              (ctypes.byref(key), ctypes.byref(value)))
        if value.vt == 31:  # VT_LPWSTR
            text = ctypes.c_void_p.from_buffer(value, 8).value
            return ctypes.wstring_at(text) if text else ""
        if value.vt == 19:  # VT_UI4
            return ctypes.c_uint32.from_buffer(value, 8).value
        return None
    finally:
        ole.PropVariantClear(ctypes.byref(value))


def _transport(enumerator, form_factor):
    """Use driver properties, never guesses based on a user's device name."""
    bus = (enumerator or "").upper()
    if bus.startswith(("BTH", "BLUETOOTH")):
        return "Bluetooth LE" if "LE" in bus else "Bluetooth"
    if bus.startswith("USB"):
        return "USB"
    if form_factor == 9:  # DigitalAudioDisplayDevice (HDMI/DisplayPort)
        return "HDMI / DisplayPort"
    if bus in ("HDAUDIO", "INTELAUDIO", "SOUNDWIRE"):
        return "integrato"
    return "DirectSound"


def _endpoint_metadata():
    """IMMDevice properties, indexed by DirectSound endpoint GUID."""
    if sys.platform != "win32":
        return {}
    pointer = ctypes.c_void_p
    ole = ctypes.OleDLL("ole32")
    ole.CoInitializeEx.argtypes = [pointer, ctypes.c_uint32]
    ole.CoCreateInstance.argtypes = [ctypes.POINTER(_GUID), pointer, ctypes.c_uint32,
                                    ctypes.POINTER(_GUID), ctypes.POINTER(pointer)]
    ole.PropVariantClear.argtypes = [ctypes.POINTER(_PropVariant)]
    initialized = False
    try:
        # Calls can come from either the server thread or its device watcher.
        try:
            ole.CoInitializeEx(None, 0)
            initialized = True
        except OSError as exc:
            if getattr(exc, "winerror", 0) & 0xffffffff != 0x80010106:  # existing STA
                raise
        with _interface() as enumerator, _interface() as collection:
            ole.CoCreateInstance(
                ctypes.byref(_GUID("bcde0395-e52f-467c-8e3d-c4579291692e")), None, 1,
                ctypes.byref(_GUID("a95664d2-9614-4f35-a746-de8db63617e6")),
                ctypes.byref(enumerator))
            _call(enumerator, 3, (ctypes.c_int, ctypes.c_uint32, ctypes.POINTER(pointer)),
                  (0, 1, ctypes.byref(collection)))  # active render endpoints
            count = ctypes.c_uint32()
            _call(collection, 3, (ctypes.POINTER(ctypes.c_uint32),), (ctypes.byref(count),))
            result = {}
            device_key = "a45c254e-df1c-4efd-8020-67d146a850e0"
            audio_key = "1da5d803-d492-4edd-8c23-e0c0ffee7f0e"
            for index in range(count.value):
                try:
                    with _interface() as device, _interface() as store:
                        _call(collection, 4, (ctypes.c_uint32, ctypes.POINTER(pointer)),
                              (index, ctypes.byref(device)))
                        _call(device, 4, (ctypes.c_uint32, ctypes.POINTER(pointer)),
                              (0, ctypes.byref(store)))
                        guid = _property(ole, store, audio_key, 4)
                        if guid:
                            result[uuid.UUID(guid).bytes_le] = _transport(
                                _property(ole, store, device_key, 24),
                                _property(ole, store, audio_key, 0))
                except (OSError, ValueError):
                    continue  # A disconnected endpoint must not hide the others.
            return result
    finally:
        if initialized:
            ole.CoUninitialize()


def output_devices() -> dict[str, OutputInfo]:
    out = {}
    try:
        from ctypes import wintypes as w

        try:
            metadata = _endpoint_metadata()
        except OSError as exc:
            print("audioinfo:", exc, file=sys.stderr)
            metadata = {}
        dsound = ctypes.WinDLL("dsound", winmode=0x800)  # System32 only.
        # DirectSound's default alias resolves to the current playback endpoint.
        default_alias = ctypes.create_string_buffer(
            uuid.UUID("def00000-9c6d-47ed-aaf1-4dda8f2b5c03").bytes_le, 16
        )
        default_id = ctypes.create_string_buffer(16)
        dsound.GetDeviceID.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        dsound.GetDeviceID.restype = w.LONG
        default_known = dsound.GetDeviceID(default_alias, default_id) == 0
        callback_type = ctypes.WINFUNCTYPE(w.BOOL, ctypes.c_void_p, w.LPCWSTR,
                                           w.LPCWSTR, ctypes.c_void_p)

        @callback_type
        def collect(guid, description, module, context):
            if guid and description:
                is_default = default_known and ctypes.string_at(guid, 16) == default_id.raw
                # DirectSound does not report transport or reliable end-to-end latency.
                transport = metadata.get(ctypes.string_at(guid, 16), "DirectSound")
                out[description] = OutputInfo(description, transport, None, is_default)
            return True

        dsound.DirectSoundEnumerateW.argtypes = [callback_type, ctypes.c_void_p]
        dsound.DirectSoundEnumerateW.restype = w.LONG
        if dsound.DirectSoundEnumerateW(collect, None) != 0:
            return {}
    except OSError as exc:
        print("audioinfo:", exc, file=sys.stderr)
    return out
