"""src/uirapuru_telescope/tests/control/integration/test_e2e_simulate.py

Fase 6 E2E in loopback (no hardware): the control stack
(:func:`uirapuru_control.application.composition.build_control_stack`) runs a
real observation through ``uirapuru_orchestrator --simulate`` —
``uirapuru_acquire`` streams synthetic spectra to ``uirapuru_record``, which
writes an SDHDF file chunk by chunk (history line per flush), records the run
and its product in the telescope catalog on close, and the monitor
(``GET /status``) receives lifecycle + telemetry during the run.

Covers the Fase 6 gate: COMPLETED with a valid ``bingo-1.0`` file + catalog
entry + per-chunk history + telemetry at /status; abort on configuration
failure (no orphan data file); and bram/spead × udp/unix smoke combos.

The ``postgres``-marked test (S8) repeats the happy path with the catalog on a
real PostgreSQL server (activated by ``UIRAPURU_TEST_POSTGRES_URL``; the shared
``postgres_url`` fixture skips it otherwise).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import json
import threading
import time
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

import pytest
from bingo_sdhdf import factory as sdhdf_factory
from uirapuru_catalog.adapters.sql.catalog import SqlCatalog
from uirapuru_catalog.domain.enums import ProductKind

from uirapuru_control.adapters.unix_telemetry import send_sample
from uirapuru_control.application.launch import build_observation_metadata
from uirapuru_control.config import Settings
from uirapuru_control.domain.models import (
    AcquisitionSpec,
    AcquisitionState,
    ObservationRequest,
    SkarabConfig,
    TelemetrySample,
    build_acquisition_spec,
)
from uirapuru_control.domain.plan import parse_observation_plan
from uirapuru_control.domain.states import ControlState
from uirapuru_control.factory import build_control_stack

#: observation duration. The scheduler counts it from before the chain is
#: spawned, and the chain does not emit before every consumer is listening
#: (the recorder builds its catalog link and creates the SDHDF file first), so
#: the duration has to exceed that startup -- about 2 s here, with the catalog
#: provisioned below -- plus enough frames to flush more than one chunk.
_DURATION_S = 8.0
_FLUSH = 20
#: device profile the loopback requests name (the hardware lives in its YAML)
_PROFILE = "uirapuru_decimation8_1k"


def _settings(tmp_path: Path, sock: Path) -> Settings:
    del tmp_path
    return parse_observation_plan(
        {
            "scheduler": {"poll_interval_s": 0.1},
            "metrics": {"host": "127.0.0.1", "port": 0},
            "telemetry": {"socket_path": str(sock)},
            "launcher": {"kind": "local"},
        }
    ).settings()


def _request(name: str, *, profile: str = _PROFILE) -> ObservationRequest:
    return ObservationRequest(
        name=name,
        duration_s=_DURATION_S,
        nchannels=64,
        mode="spead",
        transport="udp",
        flush_interval=_FLUSH,
        skarab=SkarabConfig(profile=profile),
    )


def _spec(
    request: ObservationRequest,
    tmp_path: Path,
    *,
    unix_socket: str = "",
    db_url: str | None = None,
) -> tuple[AcquisitionSpec, Path, str]:
    output = tmp_path / f"{request.name}.hdf"
    spec = build_acquisition_spec(
        request,
        output_path=str(output),
        metadata=build_observation_metadata(request),
    )
    if unix_socket:
        spec = spec.model_copy(update={"transport": "unix", "unix_socket": unix_socket})
    url = db_url or f"sqlite:///{tmp_path / 'catalog.db'}"
    # A deployment provisions the catalog once; the recorder provisions it on
    # first use, and that takes seconds (tables and views). Doing it here keeps
    # the chain's startup short, so the assertions below are about recording
    # frames, not about waiting for the schema.
    SqlCatalog(url).initialize()
    return spec, output, url


def _sample() -> TelemetrySample:
    return TelemetrySample(
        utc=datetime.now(UTC),
        state=AcquisitionState.STREAMING,
        frames=2,
        link_ok=True,
    )


def _get_status(port: int) -> dict[str, object]:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/status", timeout=2) as response:
        data = json.load(response)
    return data if isinstance(data, dict) else {}


def _assert_output(output: Path) -> None:
    """The SDHDF file is valid (bingo-1.0) and recorded at least one frame."""
    assert output.is_file()
    report = sdhdf_factory.validate_sdhdf(output, version="bingo-1.0")
    assert report.ok, report.errors
    document = sdhdf_factory.read_sdhdf(output, lazy=False)
    node = document.find("beam_0/band_0/astronomy_data/data")
    assert node.shape[0] >= 1


def test_e2e_simulate_happy_spead_udp(tmp_path: Path) -> None:
    """Full pipeline: COMPLETED, valid SDHDF, catalog, per-chunk history and
    telemetry reaching GET /status while the observation runs."""
    sock = tmp_path / "telemetry.sock"
    settings = _settings(tmp_path, sock)
    request = _request("e2e_obs")
    spec, output, db_url = _spec(request, tmp_path, unix_socket="", db_url=None)

    stack = build_control_stack(settings, db_url=db_url, simulate=True)
    stack.metrics_server.start()
    holder: dict[str, object] = {}
    try:

        def _run() -> None:
            holder["result"] = stack.scheduler.run_observation(request, spec)

        thread = threading.Thread(target=_run, daemon=True)
        thread.start()

        states_seen: set[str] = set()
        deadline = time.monotonic() + 30
        while thread.is_alive() and time.monotonic() < deadline:
            try:
                status = _get_status(stack.metrics_server.port)
                state = status.get("state")
                if isinstance(state, str):
                    states_seen.add(state)
            except OSError:
                pass
            try:
                send_sample(sock, _sample())
            except OSError:
                pass
            time.sleep(0.1)
        thread.join(timeout=15)

        result = holder.get("result")
        assert result is not None, "scheduler did not finish in time"
        assert result.state is ControlState.COMPLETED, result.message

        assert ControlState.ACQUIRING.value in states_seen
        snapshot = stack.metrics.snapshot()
        assert snapshot.state is ControlState.COMPLETED
        assert snapshot.total_frames > 0

        # SDHDF valid + per-chunk history (flush_interval) + catalog entry
        _assert_output(output)
        history = sdhdf_factory.query_history(output)
        assert len(history) >= 2, "expected a history line per flushed chunk"

        catalog = SqlCatalog(db_url)
        assert [run.name for run in catalog.list_runs()] == [output.stem]
    finally:
        stack.metrics_server.stop()


@pytest.mark.postgres
def test_e2e_simulate_postgres_catalog(tmp_path: Path, clean_postgres_catalog: str) -> None:
    """The same acquisition path with the catalog on a real PostgreSQL server
    (S8): the orchestrator hands ``--db-url`` to ``uirapuru_record``, which
    registers the observation and its products in PostgreSQL on close."""
    db_url = clean_postgres_catalog
    sock = tmp_path / "telemetry.sock"
    settings = _settings(tmp_path, sock)
    request = _request("e2e_pg")
    spec, output, _ = _spec(request, tmp_path, db_url=db_url)

    stack = build_control_stack(settings, db_url=db_url, simulate=True)
    stack.metrics_server.start()
    try:
        result = stack.scheduler.run_observation(request, spec)
        assert result.state is ControlState.COMPLETED, result.message
        _assert_output(output)

        catalog = SqlCatalog(db_url)
        assert [run.name for run in catalog.list_runs()] == ["e2e_pg"]
        run = catalog.get_run(name="e2e_pg")
        assert run.utc_end is not None
        products = catalog.list_products(run_name="e2e_pg")
        assert [product.kind for product in products] == [ProductKind.SDHDF]
        assert run.sdhdf_sha256 == products[0].sha256
    finally:
        stack.metrics_server.stop()


@pytest.mark.parametrize(
    ("mode", "transport"),
    [
        ("spead", "unix"),
        ("bram", "udp"),
        ("bram", "unix"),
    ],
    ids=["spead-unix", "bram-udp", "bram-unix"],
)
def test_e2e_simulate_smoke_matrix(tmp_path: Path, mode: str, transport: str) -> None:
    """bram/spead flows over udp/unix transports at least in smoke (simulate)."""
    sock = tmp_path / "telemetry.sock"
    settings = _settings(tmp_path, sock)
    unix_socket = str(tmp_path / f"data_{mode}.sock") if transport == "unix" else ""
    request = _request(f"e2e_{mode}_{transport}", profile=_PROFILE)
    request = request.model_copy(update={"mode": mode, "transport": transport, "duration_s": 3.0})
    spec, output, db_url = _spec(request, tmp_path, unix_socket=unix_socket)

    stack = build_control_stack(settings, db_url=db_url, simulate=True)
    stack.metrics_server.start()
    try:
        result = stack.scheduler.run_observation(request, spec)
        assert result.state is ControlState.COMPLETED, result.message
        _assert_output(output)
    finally:
        stack.metrics_server.stop()


def test_e2e_simulate_abort_on_config_failure(tmp_path: Path) -> None:
    """A failed SKARAB configuration aborts before spawning; no orphan data
    file is left behind."""
    sock = tmp_path / "telemetry.sock"
    settings = _settings(tmp_path, sock)
    request = _request("aborted", profile="")  # no profile -> configuration fails
    spec, output, db_url = _spec(request, tmp_path)

    stack = build_control_stack(settings, db_url=db_url, simulate=True)
    result = stack.scheduler.run_observation(request, spec)

    assert result.state is ControlState.ABORTED
    assert "configuration failed" in result.message
    assert not output.exists(), "no data file may be created on a config failure"

    catalog = SqlCatalog(db_url)
    catalog.initialize()
    assert catalog.list_runs() == []
