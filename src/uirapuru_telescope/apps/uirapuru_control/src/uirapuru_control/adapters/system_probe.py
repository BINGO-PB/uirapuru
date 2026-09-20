"""src/uirapuru_telescope/apps/uirapuru_control/src/uirapuru_control/adapters/system_probe.py

Local Linux system probe (Fase 6): samples CPU/mem/disk/network from
``/proc`` and ``shutil.disk_usage`` (no extra dependency). CPU percent and
network rates are deltas between consecutive samples; the first sample
reports ``None`` for those.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

from uirapuru_control.domain.models import SystemSample

_PROC_STAT = Path("/proc/stat")
_PROC_MEMINFO = Path("/proc/meminfo")
_PROC_NET_DEV = Path("/proc/net/dev")


class LinuxSystemProbe:
    """Reads system metrics of the local Linux host."""

    def __init__(self, host: str = "localhost") -> None:
        self._host = host
        self._cpu_total: int | None = None
        self._cpu_idle: int | None = None
        self._net_rx: int | None = None
        self._net_tx: int | None = None
        self._net_time: float | None = None

    def sample(self) -> SystemSample:
        """Return the current system sample (Linux)."""
        mem = self._meminfo()
        disk = shutil.disk_usage("/")
        cpu_percent = self._cpu_percent()
        rx, tx = self._net_rates()
        return SystemSample(
            host=self._host,
            utc=datetime.now(timezone.utc),
            cpu_percent=cpu_percent,
            mem_used_bytes=mem[0],
            mem_total_bytes=mem[1],
            disk_used_bytes=int(disk.used),
            disk_total_bytes=int(disk.total),
            net_rx_bytes_s=rx,
            net_tx_bytes_s=tx,
        )

    @staticmethod
    def _meminfo() -> tuple[int, int]:
        """Return (used, total) memory in bytes from ``/proc/meminfo``."""
        try:
            values: dict[str, int] = {}
            for line in _PROC_MEMINFO.read_text().splitlines():
                parts = line.replace("kB", "").split()
                if len(parts) >= 2 and parts[0].rstrip(":") in ("MemTotal", "MemAvailable"):
                    values[parts[0].rstrip(":")] = int(parts[1]) * 1024
            total = values["MemTotal"]
            available = values.get("MemAvailable", total)
            return max(total - available, 0), total
        except (OSError, ValueError, KeyError):
            return 0, 0

    def _cpu_percent(self) -> float | None:
        """Return CPU usage percent since the previous sample."""
        try:
            line = _PROC_STAT.read_text().splitlines()[0]
            fields = [int(value) for value in line.split()[1:]]
        except (OSError, ValueError, IndexError):
            return None
        idle = fields[3] if len(fields) > 3 else 0
        total = sum(fields)
        if self._cpu_total is None or self._cpu_idle is None:
            self._cpu_total, self._cpu_idle = total, idle
            return None
        total_delta = total - self._cpu_total
        idle_delta = idle - self._cpu_idle
        self._cpu_total, self._cpu_idle = total, idle
        if total_delta <= 0:
            return 0.0
        busy = total_delta - idle_delta
        return round(100.0 * busy / total_delta, 2)

    def _net_rates(self) -> tuple[float | None, float | None]:
        """Return (rx, tx) bytes/s summed over interfaces since last sample."""
        try:
            rx_total = 0
            tx_total = 0
            for line in _PROC_NET_DEV.read_text().splitlines()[2:]:
                if ":" not in line:
                    continue
                _iface, rest = line.split(":", 1)
                fields = rest.split()
                if len(fields) >= 9:
                    rx_total += int(fields[0])
                    tx_total += int(fields[8])
        except (OSError, ValueError, IndexError):
            return None, None
        now = time.monotonic()
        rx_prev = self._net_rx
        tx_prev = self._net_tx
        time_prev = self._net_time
        if rx_prev is None or tx_prev is None or time_prev is None:
            self._net_rx, self._net_tx = rx_total, tx_total
            self._net_time = now
            return None, None
        elapsed = now - time_prev
        if elapsed <= 0:
            return None, None
        rx_rate = (rx_total - rx_prev) / elapsed
        tx_rate = (tx_total - tx_prev) / elapsed
        self._net_rx, self._net_tx = rx_total, tx_total
        self._net_time = now
        return max(rx_rate, 0.0), max(tx_rate, 0.0)
