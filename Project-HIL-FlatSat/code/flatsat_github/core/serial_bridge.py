"""
serial_bridge.py — FlatSat serial bridge
=========================================
Reads raw bytes from either a real Arduino serial port OR the simulator,
emits TelemetryPacket objects, and tracks basic stream health stats.

The rest of the pipeline (physics engine, attack injector, Flask backend)
only ever sees TelemetryPacket objects — they never touch serial ports or
the simulator directly.  Swapping hardware in = changing one argument here.

Usage
-----
# With simulator (no hardware):
    bridge = SerialBridge.from_simulator(motion="spin_z", rate_hz=100)

# With real hardware:
    bridge = SerialBridge.from_port("/dev/ttyUSB0", baud=115200)

# Both modes use the same API:
    for packet in bridge.stream():
        print(packet)

    # or: read one at a time
    pkt = bridge.read_one()   # returns None on timeout / bad packet

    bridge.close()
    print(bridge.stats)
"""

import threading
import time
import queue
import logging
from dataclasses import dataclass, field
from typing import Iterator, Optional

from core.errcodes import TerminusError, PORT_LOST, TELEMETRY_STALLED
from core.packet import TelemetryPacket, AccelPacket, find_frame, PACKET_SIZE
from testing_protocols.simulator import Simulator, MotionProfile

log = logging.getLogger(__name__)


# ── stream health stats ────────────────────────────────────────────────────────
@dataclass
class BridgeStats:
    packets_received : int   = 0
    packets_corrupt  : int   = 0
    accel_received   : int   = 0    # type-B accelerometer packets (not counted in packets_received)
    bytes_discarded  : int   = 0
    dropouts         : int   = 0    # gap > 2× expected interval
    last_timestamp   : int   = 0    # ms from last good packet
    start_time       : float = field(default_factory=time.time)

    @property
    def uptime_s(self) -> float:
        return time.time() - self.start_time

    @property
    def packet_rate_hz(self) -> float:
        return self.packets_received / max(self.uptime_s, 1e-6)

    @property
    def corruption_rate_pct(self) -> float:
        total = self.packets_received + self.packets_corrupt
        return 100 * self.packets_corrupt / max(total, 1)

    def __str__(self) -> str:
        return (
            f"BridgeStats("
            f"rx={self.packets_received} "
            f"corrupt={self.packets_corrupt} ({self.corruption_rate_pct:.1f}%) "
            f"discarded={self.bytes_discarded}B "
            f"dropouts={self.dropouts} "
            f"rate={self.packet_rate_hz:.1f}Hz "
            f"uptime={self.uptime_s:.1f}s)"
        )


# ── abstract byte source ───────────────────────────────────────────────────────
class _ByteSource:
    """Base class — subclasses provide raw bytes."""
    def read(self, n: int) -> bytes:
        raise NotImplementedError
    def close(self):
        pass
    @property
    def source_name(self) -> str:
        return "unknown"


class _SerialSource(_ByteSource):
    """Wraps a real pyserial Serial port."""
    def __init__(self, port: str, baud: int, timeout: float = 0.1):
        import serial
        self._ser = serial.Serial(port, baud, timeout=timeout)
        self._port = port
        log.info(f"Opened serial port {port} at {baud} baud")

    def read(self, n: int) -> bytes:
        # Return as soon as ANY bytes are available (up to everything waiting), instead of
        # blocking until n bytes or the timeout: waiting for n bytes capped the host at
        # ~10 packets/s on a 15 Hz stream, so readings fell further behind real time.
        try:
            waiting = self._ser.in_waiting
            return self._ser.read(max(1, waiting))
        except Exception as e:             # cable pulled / Bluetooth dropped / device reset
            raise TerminusError(PORT_LOST, f"{self._port}: {e}") from e

    def close(self):
        if self._ser.is_open:
            self._ser.close()
            log.info(f"Closed serial port {self._port}")

    @property
    def source_name(self) -> str:
        return self._port


class _SimulatorSource(_ByteSource):
    """
    Wraps the Simulator, running it in a background thread and
    providing bytes through a queue — identical API to the serial source.
    """
    def __init__(self, motion: MotionProfile, rate_hz: int, seed: int | None):
        self._sim   = Simulator(motion=motion, rate_hz=rate_hz,
                                realtime=True, seed=seed)
        self._buf   = b""
        self._queue : queue.Queue[bytes] = queue.Queue(maxsize=256)
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        log.info(f"Simulator source started (motion={motion}, rate={rate_hz}Hz)")

    def _run(self):
        for raw in self._sim.as_bytes_stream():
            try:
                self._queue.put(raw, timeout=1.0)
            except queue.Full:
                pass   # drop if consumer is too slow

    def read(self, n: int) -> bytes:
        """
        Pull bytes from the queue until we have at least n.
        Blocks briefly if the buffer is empty.
        """
        while len(self._buf) < n:
            try:
                chunk = self._queue.get(timeout=0.5)
                self._buf += chunk
            except queue.Empty:
                break   # return what we have (may be less than n)
        result, self._buf = self._buf[:n], self._buf[n:]
        return result

    def close(self):
        self._sim.stop()

    @property
    def source_name(self) -> str:
        return f"simulator({self._sim._motion.__class__.__name__})"


# ── main bridge ────────────────────────────────────────────────────────────────
class SerialBridge:
    """
    Reads raw bytes from a source (serial port or simulator),
    assembles complete packets using find_packet(), and emits
    TelemetryPacket objects.

    Thread-safe: can be consumed from a single thread via stream()
    or read_one(), or used as a context manager.
    """

    READ_CHUNK = PACKET_SIZE * 4   # read ahead to catch alignment quickly

    def __init__(self, source: _ByteSource, expected_rate_hz: int = 100,
                 mount=None):
        self._source   = source
        self._buf      = b""
        self._running  = False
        self._interval = 1.0 / expected_rate_hz
        self.stats     = BridgeStats()
        # Optional core.mount.MountCorrection: rotates every emitted packet's
        # quaternion / gyro / mag from the (bracket-tilted) sensor frame into
        # the plate's body frame.  None = packets pass through unchanged.
        self.mount     = mount
        # Latest type-B accelerometer packet (raw sensor-frame counts) and the host time it
        # arrived; None until the first one.  Telemetry callers never see type-B packets
        # in stream()/read_one(): they only get TelemetryPacket, as before.
        self.accel_latest : Optional[AccelPacket] = None
        self.accel_host_t : float = 0.0
        # Last telemetry packet BEFORE the mount rotation (raw sensor frame). The dead-Z-axis
        # mag check needs the raw Y channel: the mount mixes the dead Z into body X/Y.
        self.last_raw : Optional[TelemetryPacket] = None

    def _finish(self, pkt: TelemetryPacket) -> TelemetryPacket:
        self.last_raw = pkt
        return self.mount.apply(pkt) if self.mount is not None else pkt

    def _extract(self):
        """
        Pull the next TelemetryPacket out of the buffer, recording any type-B accelerometer
        packets met on the way.  Returns (pkt_or_None, other_bytes_consumed) where
        other_bytes_consumed excludes the bytes of good accel packets, so the corrupt /
        garbage bookkeeping is the same as for a type-A-only stream.
        """
        start, accel_bytes = len(self._buf), 0
        while True:
            before = len(self._buf)
            frame, self._buf = find_frame(self._buf)
            if isinstance(frame, AccelPacket):
                accel_bytes += before - len(self._buf)
                self.accel_latest = frame
                self.accel_host_t = time.monotonic()
                self.stats.accel_received += 1
                continue
            return frame, (start - len(self._buf)) - accel_bytes

    def latest_accel(self, body: bool = False):
        """
        Latest accelerometer sample as (counts_xyz, mega_ms), or None.  body=True rotates the
        vector into the plate body frame with the bridge's mount (None mount = unchanged).
        """
        a = self.accel_latest
        if a is None:
            return None
        v = a.counts
        if body and self.mount is not None:
            v = tuple(float(x) for x in self.mount.rotate_vector(v))
        return v, a.timestamp_ms

    # ── factory constructors ───────────────────────────────────────────────────
    @classmethod
    def from_simulator(
        cls,
        motion: MotionProfile = "spin_z",
        rate_hz: int = 100,
        seed: int | None = None,
    ) -> "SerialBridge":
        """Create a bridge backed by the software simulator."""
        src = _SimulatorSource(motion=motion, rate_hz=rate_hz, seed=seed)
        return cls(src, expected_rate_hz=rate_hz)

    @classmethod
    def from_port(
        cls,
        port: str,
        baud: int = 115200,
        rate_hz: int = 100,
        mount=None,
    ) -> "SerialBridge":
        """Create a bridge backed by a real serial port.

        mount: optional core.mount.MountCorrection (see calibrate_mount.py)."""
        src = _SerialSource(port, baud)
        return cls(src, expected_rate_hz=rate_hz, mount=mount)

    # ── context manager ────────────────────────────────────────────────────────
    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    # ── core API ───────────────────────────────────────────────────────────────
    def read_one(self, timeout: float = 2.0) -> Optional[TelemetryPacket]:
        """
        Block until one valid packet is received, or timeout expires.
        Returns None on timeout or unrecoverable stream error.
        """
        deadline = time.time() + timeout
        while time.time() < deadline:
            # Parse buffered bytes FIRST so a backlog drains at CPU speed, not one
            # packet per (possibly blocking) port read.
            pkt, _ = self._extract()
            if pkt is not None:
                self._update_stats(pkt)
                return self._finish(pkt)
            chunk = self._source.read(self.READ_CHUNK)
            if chunk:
                self._buf += chunk
        return None

    def stream(
        self,
        max_packets: int | None = None,
        on_corrupt: str = "warn",     # "warn" | "raise" | "silent"
        stall_timeout_s: float | None = None,
    ) -> Iterator[TelemetryPacket]:
        """
        Yield TelemetryPackets continuously.

        Parameters
        ----------
        max_packets : int | None
            Stop after this many packets (None = run forever).
        on_corrupt : str
            What to do when a corrupt packet is detected:
              "warn"   — log a warning and continue (default)
              "raise"  — raise ValueError
              "silent" — silently skip
        stall_timeout_s : float | None
            Raise TerminusError(DC-201) when no valid packet has arrived for this long
            (None = wait forever, the old behaviour). Time the consumer spends between
            packets does not count.
        """
        self._running = True
        count = 0
        last_good = time.monotonic()
        bytes_seen = 0

        try:
            need_more = True
            while self._running:
                # Only touch the port when the buffer cannot yield a packet; otherwise a
                # backlog drains one packet per (blocking) read and the stream lags.
                if need_more or len(self._buf) < PACKET_SIZE:
                    chunk = self._source.read(self.READ_CHUNK)
                    if chunk:
                        self._buf += chunk
                        bytes_seen += len(chunk)
                    need_more = False

                pkt, bytes_consumed = self._extract()

                if pkt is None and stall_timeout_s is not None \
                        and time.monotonic() - last_good > stall_timeout_s:
                    raise TerminusError(
                        TELEMETRY_STALLED,
                        f"no valid packet for {stall_timeout_s:g} s on {self._source.source_name} "
                        + (f"({bytes_seen} bytes arrived, none valid)" if bytes_seen
                           else "(no bytes at all)"))

                if pkt is None:
                    if bytes_consumed > 0:
                        # find_packet consumed bytes but produced no packet:
                        # magic matched but CRC failed → corrupt packet.
                        self.stats.packets_corrupt  += 1
                        self.stats.bytes_discarded  += bytes_consumed
                        msg = (f"Corrupt packet: {bytes_consumed}B consumed "
                               f"(total discarded={self.stats.bytes_discarded}B)")
                        if on_corrupt == "warn":
                            log.warning(msg)
                        elif on_corrupt == "raise":
                            raise ValueError(msg)
                        # "silent" → fall through
                    else:
                        # Buffer too short — wait for more bytes
                        need_more = True
                        time.sleep(self._interval * 0.1)
                    continue

                # Any bytes consumed beyond one PACKET_SIZE are leading garbage
                from core.packet import PACKET_SIZE as _PS
                garbage = bytes_consumed - _PS
                if garbage > 0:
                    self.stats.bytes_discarded += garbage

                self._update_stats(pkt)
                yield self._finish(pkt)
                last_good = time.monotonic()      # the clock restarts after the consumer is done
                bytes_seen = 0
                count += 1

                if max_packets is not None and count >= max_packets:
                    break

        except TerminusError:
            raise                          # already coded; main.py reports it once
        except Exception as e:
            log.error(f"Bridge stream error: {e}")
            raise
        finally:
            self._running = False

    def stop(self):
        """Signal stream() to stop after the current packet."""
        self._running = False

    def close(self):
        """Stop streaming and close the underlying source."""
        self.stop()
        self._source.close()
        log.info(f"Bridge closed. {self.stats}")

    # ── internal ───────────────────────────────────────────────────────────────
    def _update_stats(self, pkt: TelemetryPacket):
        s = self.stats
        s.packets_received += 1

        # Dropout detection: gap > 2× expected interval
        if s.last_timestamp > 0:
            gap_ms   = pkt.timestamp_ms - s.last_timestamp
            expected = self._interval * 1000
            if gap_ms > expected * 2:
                s.dropouts += 1
                log.warning(
                    f"Dropout detected: gap={gap_ms}ms expected≈{expected:.0f}ms"
                )

        s.last_timestamp = pkt.timestamp_ms

    def __repr__(self) -> str:
        return f"SerialBridge(source={self._source.source_name}, {self.stats})"
