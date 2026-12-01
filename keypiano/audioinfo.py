"""Output metadata; native APIs are imported only on their own platform."""
from __future__ import annotations

import sys
from dataclasses import dataclass

@dataclass
class OutputInfo:
    name: str
    transport: str
    latency_ms: float | None      # latenza dichiarata dal dispositivo (driver + stream + buffer + safety offset)
    is_default: bool

    @property
    def wireless(self) -> bool:
        return self.transport.startswith("Bluetooth") or self.transport == "AirPlay"

    def label(self) -> str:
        if self.latency_ms is None:
            return self.transport
        if self.wireless:
            return f"{self.transport} · ~{self.latency_ms:.0f} ms dichiarati (spesso di più)"
        return f"{self.transport} · ~{self.latency_ms:.0f} ms"



def output_devices() -> dict[str, OutputInfo]:
    if sys.platform == "darwin":
        from .audioinfo_macos import output_devices as native
    elif sys.platform == "win32":
        from .audioinfo_windows import output_devices as native
    else:
        return {}
    return native()


def default_output() -> OutputInfo | None:
    return next((d for d in output_devices().values() if d.is_default), None)
