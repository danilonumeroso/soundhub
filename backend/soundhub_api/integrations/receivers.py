"""Provider-neutral receiver boundary, independent of PCM distribution."""
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Capabilities:
    volume: bool = False
    mute: bool = False
    grouping: bool = False
    synchronized_playback: bool = False
    sample_formats: tuple[str, ...] = ()
    latency_reporting: str = 'none'


@dataclass(frozen=True)
class Receiver:
    id: str
    adapter_id: str
    title: str
    capabilities: Capabilities
    connected: bool
    volume_percent: int | None = None
    muted: bool | None = None


@dataclass(frozen=True)
class ControlResult:
    status: str
    code: str


class ReceiverControl(Protocol):
    async def start(self) -> tuple[Receiver, ...]: ...
    async def refresh(self) -> tuple[Receiver, ...]: ...
    async def reconnect(self) -> tuple[Receiver, ...]: ...
    def snapshots(self, interval: float = 2): ...
    async def set_volume(self, device_id: str, percent: int) -> ControlResult: ...
    async def set_mute(self, device_id: str, muted: bool) -> ControlResult: ...
    async def close(self) -> None: ...
