"""src/uirapuru_telescope/apps/uirapuru_orchestrator/src/uirapuru_orchestrator/orchestrator.py

Spawns the acquisition chain as subprocesses and stops them in the right
order. Two topologies:

- ``spead``: SKARAB control (board, or the fake board emitting SPEAD) ->
  ``uirapuru_acquire`` (SPEAD receiver) -> ``uirapuru_record``;
- ``bram``: SKARAB control (reading the registers) -> ``uirapuru_record``.

Startup follows the data flow (each consumer binds before its producer starts);
teardown is the reverse so the recorder is the last one standing and can
finalize the SDHDF file. That last step is not instant and it scales with the
file: ``SdhdfRecordSink.close`` rewrites the whole document twice (the last
flush, then the closing metadata), so a 900 MB session needs ~18 s and a 3 GB
one needs ~60 s on the bingo-02 disks. The grace the orchestrator gives a child
between ``SIGTERM`` and ``SIGKILL`` is therefore a real budget
(:data:`STOP_GRACE_S`), not a formality: cutting it short leaves a file that
validates but whose closing metadata (``UTC_END``,
``NUMBER_OF_INTEGRATIONS``, ``software_versions``) is empty and whose run never
reaches the catalog.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import signal
import socket
import subprocess
import time
from dataclasses import dataclass, field
from threading import Event

#: Seconds a child gets to honour ``SIGTERM`` before it is killed. The recorder
#: is the reason for the size: closing a session rewrites the SDHDF twice, and
#: measured on the bingo-02 disks that is ~20 s per GB (0.6 s read + 8.5 s
#: write per pass on a 900 MB file, 2026-09-21). It has to stay *below* the
#: control plane's ``scheduler.stop_timeout_s``, which is what the control
#: gives the orchestrator itself to finish.
STOP_GRACE_S: float = 120.0


@dataclass
class Orchestrator:
    """Coordinates the control/acquire/record subprocess lifecycle."""

    record_cmd: list[str]
    acquire_cmd: list[str] | None = None
    control_cmd: list[str] | None = None
    settle: float = 0.5
    log = None
    #: UDP ports the consumers bind. A consumer has to be *listening* before
    #: its producer starts: the recorder builds its catalog link and creates
    #: the SDHDF file before it binds, so a blind delay either drops the first
    #: seconds of every observation or, if the stop arrives meanwhile, loses
    #: the whole recording.
    bind_port: int = 0
    spead_port: int = 0
    #: how long a consumer may take to bind before the chain gives up
    startup_timeout_s: float = 30.0
    #: how long a child may take to honour SIGTERM before it is killed. The
    #: recorder is the child that matters (see :data:`STOP_GRACE_S`): its close
    #: rewrites the whole SDHDF, so this has to cover that file-sized work.
    stop_grace_s: float = STOP_GRACE_S
    processes: list[tuple[str, subprocess.Popen]] = field(default_factory=list, init=False)

    def _chain(self) -> list[tuple[str, list[str], int]]:
        """Processors in data-flow order, with the port each must hold.

        Consumer first, producer last; the third element is the UDP port the
        process has to be listening on before the next one starts (0 = the
        process does not receive, so there is nothing to wait for).
        """
        chain = [("record", self.record_cmd, self.bind_port)]
        if self.acquire_cmd:
            chain.append(("acquire", self.acquire_cmd, self.spead_port))
        if self.control_cmd:
            chain.append(("control", self.control_cmd, 0))
        return chain

    def run(self, duration: float | None = None, stop_event: Event | None = None) -> int:
        """Start the chain and return the exit code of the run.

        The producer (the controller) drives the run, so its status is the
        chain's -- except that the recorder has the last word on one question
        the producer cannot answer: whether anything was recorded at all. A
        producer that exits cleanly while the recorder reports ``nothing
        recorded`` (``uirapuru_record``'s own status 3) is a failed session, and
        the chain says so instead of swallowing it.
        """
        for name, cmd, ready_port in self._chain():
            if self.log is not None:
                self.log.info("starting %s: %s", name, " ".join(cmd))
            process = subprocess.Popen(cmd)
            self.processes.append((name, process))
            time.sleep(self.settle)  # let the process start (and fail fast)
            if ready_port and not self._wait_listening(process, ready_port):
                if self.log is not None:
                    self.log.error(
                        "%s never listened on udp/%d (timeout %.0fs): stopping the chain",
                        name,
                        ready_port,
                        self.startup_timeout_s,
                    )
                self.stop()
                return 1

        producer = next((proc for name, proc in self.processes if name != "record"), None)
        recorder = next((proc for name, proc in self.processes if name == "record"), None)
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
        code = 0 if producer is None or producer.returncode is None else producer.returncode
        if code == 0 and recorder is not None and recorder.returncode:
            code = recorder.returncode
        return code

    def stop(self) -> None:
        """Stop in reverse data-flow order: producer first, recorder last."""
        while self.processes:
            name, process = self.processes.pop()
            if self.log is not None:
                self.log.info("stopping %s", name)
            self._terminate(process)

    def _wait_listening(self, process: subprocess.Popen, port: int) -> bool:
        """Wait until ``process`` holds ``port``; ``False`` if it exits first.

        The probe is itself a bind: while the child holds the port this bind
        fails with ``EADDRINUSE``, so a bind that *succeeds* means nobody is
        listening yet. It costs nothing and needs no cooperation from the
        child, which is what makes it usable on the Python 2.7 controller too.
        """
        deadline = time.monotonic() + self.startup_timeout_s
        while time.monotonic() < deadline:
            if process.poll() is not None:
                return False
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                try:
                    probe.bind(("127.0.0.1", port))
                except OSError:
                    return True
            time.sleep(0.05)
        return False

    def _terminate(self, process: subprocess.Popen) -> None:
        """Ask a child to stop, then insist once :attr:`stop_grace_s` is over.

        The grace is not a formality for the recorder: it is the time the
        closing rewrite of the SDHDF takes, and a file that is killed in the
        middle of it keeps its integrations but loses ``UTC_END``, the
        integration count and the catalog registration.
        """
        if process.poll() is None:
            process.send_signal(signal.SIGTERM)
        try:
            process.wait(timeout=self.stop_grace_s)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
