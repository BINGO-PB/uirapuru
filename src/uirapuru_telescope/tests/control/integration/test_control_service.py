"""src/uirapuru_telescope/tests/control/integration/test_control_service.py

Fase 7 gate — operation & robustness over the real ``uirapuru_control`` CLI:
a SIGTERM to the running control process triggers an ordered shutdown (stop
the acquisition, then the HTTP server), exit code 0 and no orphan Uirapuru
processes; the persisted state then reflects the interrupted observation and
``status`` reports it cleanly (safe recovery).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import json
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

_CTL = Path(sys.executable).parent / "uirapuru_control"
_ORPHAN_PATTERNS = ("uirapuru_orchestrator", "uirapuru_record", "uirapuru_acquire")


@pytest.fixture
def control_bin() -> Path:
    if not _CTL.is_file():
        pytest.skip("uirapuru_control console script is not installed")
    return _CTL


def _service_plan(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Write the observation plan that also carries the control-plane runtime.

    One file for the whole run: this used to be a ``control.toml`` plus a
    separate plan TOML.
    """
    plan = tmp_path / "observation.toml"
    state = tmp_path / "state.json"
    pid = tmp_path / "control.pid"
    log_dir = tmp_path / "logs"
    sock = tmp_path / "telemetry.sock"
    plan.write_text(
        "\n".join(
            [
                'version = "1.0"',
                "",
                "[control]",
                f'log_dir = "{log_dir}"',
                f'state_path = "{state}"',
                f'pid_file = "{pid}"',
                "",
                "[metrics]",
                'host = "127.0.0.1"',
                "port = 0",
                "",
                "[telemetry]",
                f'socket_path = "{sock}"',
                "",
                "[scheduler]",
                "poll_interval_s = 0.1",
                "stop_timeout_s = 15.0",
                "max_restarts = 0",
                "",
                "[launcher]",
                'kind = "local"',
                "",
                "[acquisition]",
                'device_profile = "uirapuru_decimation8_1k"',
                'source = "spead"',
                "",
                "[[observations]]",
                'id = "sig"',
                'name = "sig_obs"',
                "duration_s = 60.0",
                "",
            ]
        )
    )
    return plan, state, pid


def _read_state(state: Path) -> dict[str, object] | None:
    try:
        data = json.loads(state.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _no_orphans() -> list[str]:
    leftovers: list[str] = []
    for pattern in _ORPHAN_PATTERNS:
        try:
            result = subprocess.run(
                ["pgrep", "-f", pattern], capture_output=True, text=True, timeout=5
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if result.returncode == 0 and result.stdout.strip():
            leftovers.append(result.stdout.strip())
    return leftovers


def test_sigterm_ordered_shutdown_and_recovery(control_bin: Path, tmp_path: Path) -> None:
    plan, state, pid = _service_plan(tmp_path)
    out_dir = tmp_path / "out"

    process = subprocess.Popen(
        [
            str(control_bin),
            "run",
            "--plan",
            str(plan),
            "--output-dir",
            str(out_dir),
            "--simulate",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        # wait until the observation is actually acquiring (persisted state)
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            record = _read_state(state)
            if record is not None and record.get("state") == "acquiring":
                break
            if process.poll() is not None:
                break
            time.sleep(0.1)
        assert process.poll() is None, "control process exited before SIGTERM"
        assert _read_state(state) is not None
        assert _read_state(state).get("state") == "acquiring"  # type: ignore[union-attr]

        # a small settle so the acquisition subprocess is really streaming
        time.sleep(0.5)
        process.send_signal(signal.SIGTERM)

        try:
            stdout, stderr = process.communicate(timeout=40)
        except subprocess.TimeoutExpired:
            process.kill()
            stdout, stderr = process.communicate()
            message = "control process did not stop in time"
            raise AssertionError(message) from None

        failure = f"expected exit 0, got {process.returncode}\n{stdout}\n{stderr}"
        assert process.returncode == 0, failure

        # persisted state reflects the ordered stop (terminal, safe to recover)
        final = _read_state(state)
        assert final is not None
        assert final["state"] in ("completed", "aborted", "error")
        assert final["terminal"] is True
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)

    # no acquisition subprocess may survive the ordered shutdown
    assert _no_orphans() == [], "orphan uirapuru processes left behind"

    # after a restart of the control app, status reports the last state
    status = subprocess.run(
        [str(control_bin), "status", "--plan", str(plan)],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert status.returncode == 0, status.stderr
    assert '"state": "completed"' in status.stdout
