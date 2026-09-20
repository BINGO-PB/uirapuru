"""src/uirapuru_telescope/apps/uirapuru_orchestrator/src/uirapuru_orchestrator/orchestrator.py

Spawns the acquisition chain as subprocesses and stops them in the right
order. Two topologies:

- ``spead``: SKARAB control (board, or the fake board emitting SPEAD) ->
  ``uirapuru_acquire`` (SPEAD receiver) -> ``uirapuru_record``;
- ``bram``: SKARAB control (reading the registers) -> ``uirapuru_record``.

Startup follows the data flow (each consumer binds before its producer starts);
teardown is the reverse so the recorder is the last one standing and can
finalize the SDHDF file.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import signal
import subprocess
import time
from dataclasses import dataclass, field
from threading import Event


@dataclass
class Orchestrator:
    """Coordinates the control/acquire/record subprocess lifecycle."""

    record_cmd: list[str]
    acquire_cmd: list[str] | None = None
    control_cmd: list[str] | None = None
    settle: float = 0.5
    log = None
    processes: list[tuple[str, subprocess.Popen]] = field(default_factory=list, init=False)

    def _chain(self) -> list[tuple[str, list[str]]]:
        """Processors in data-flow order: consumer first, producer last."""
        chain = [("record", self.record_cmd)]
        if self.acquire_cmd:
            chain.append(("acquire", self.acquire_cmd))
        if self.control_cmd:
            chain.append(("control", self.control_cmd))
        return chain

    def run(self, duration: float | None = None, stop_event: Event | None = None) -> int:
        """Start the chain and return the producer (control) exit code."""
        for name, cmd in self._chain():
            if self.log is not None:
                self.log.info("starting %s: %s", name, " ".join(cmd))
            self.processes.append((name, subprocess.Popen(cmd)))
            time.sleep(self.settle)  # let the consumer bind its socket

        producer = next((proc for name, proc in self.processes if name != "record"), None)
        deadline = time.time() + duration if duration else None
        try:
            while True:
                if stop_event is not None and stop_event.is_set():
                    break
                if deadline is not None and time.time() >= deadline:
                    break
                if producer is not None and producer.poll() is not None:
                    break
                time.sleep(0.2)
        finally:
            self.stop()
        if producer is None or producer.returncode is None:
            return 0
        return producer.returncode

    def stop(self) -> None:
        """Stop in reverse data-flow order: producer first, recorder last."""
        while self.processes:
            name, process = self.processes.pop()
            if self.log is not None:
                self.log.info("stopping %s", name)
            self._terminate(process)

    @staticmethod
    def _terminate(process: subprocess.Popen) -> None:
        if process.poll() is None:
            process.send_signal(signal.SIGTERM)
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
