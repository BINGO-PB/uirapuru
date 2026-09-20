"""src/uirapuru_telescope/tests/control/unit/test_control_models.py

Domain models (Fase 2): ObservationRequest built from the shipped example
JSON (Uirapuru mirror), AcquisitionSpec round-trip serialization, and
rejection of invalid payloads by Pydantic.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from uirapuru_control.domain.models import (
    AcquisitionSpec,
    AcquisitionState,
    MetricsSnapshot,
    ObservationRequest,
    ObservationResult,
    TelemetrySample,
    build_acquisition_spec,
)
from uirapuru_control.domain.states import ControlState


def test_example_request_loads(example_request: Path) -> None:
    request: ObservationRequest = ObservationRequest.model_validate_json(
        example_request.read_text()
    )
    assert request.name == "uirapuru_first_light_01"
    assert request.nchannels == 1024
    assert request.acc_len == 366210
    assert request.mode == "spead"
    assert request.transport == "udp"
    assert request.compression == "gzip"
    assert request.skarab.fpg.endswith(".fpg")
    assert request.skarab.registers["fft_shift"] == 1023
    assert request.metadata["observation"]["OBSERVER"] == "lbarosi"
    assert isinstance(request.utc_start, datetime)


def test_minimal_request_defaults() -> None:
    request = ObservationRequest(name="obs-1")
    assert request.nchannels == 1024
    assert request.acc_len == 366210
    assert request.duration_s == 0.0
    assert request.mode == "spead"
    assert request.transport == "udp"
    assert request.skarab.fpg == ""
    assert request.metadata == {}


@pytest.mark.parametrize(
    "payload",
    [
        {},  # missing required name
        {"name": "x", "nchannels": 0},
        {"name": "x", "acc_len": -5},
        {"name": "x", "duration_s": -1.0},
        {"name": "x", "mode": "ftp"},
        {"name": "x", "transport": "serial"},
        {"name": "x", "flush_interval": 0},
        {"name": "x", "unknown_field": 1},
    ],
)
def test_invalid_request_rejected(payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ObservationRequest.model_validate(payload)


def test_acquisition_spec_roundtrip(example_request: Path) -> None:
    request: ObservationRequest = ObservationRequest.model_validate_json(
        example_request.read_text()
    )
    spec = build_acquisition_spec(request, output_path="/tmp/obs.hdf")
    payload = spec.to_payload()
    rebuilt: AcquisitionSpec = AcquisitionSpec.from_payload(payload)
    assert rebuilt == spec
    assert rebuilt.observation == "uirapuru_first_light_01"
    assert rebuilt.output_path == "/tmp/obs.hdf"
    assert rebuilt.nchannels == 1024
    assert rebuilt.compression == "gzip"
    assert rebuilt.metadata == request.metadata


def test_build_spec_metadata_override() -> None:
    request = ObservationRequest(name="obs-2")
    spec = build_acquisition_spec(request, output_path="out.hdf", metadata={"a": 1})
    assert spec.metadata == {"a": 1}
    # without an override the request metadata is carried over
    spec2 = build_acquisition_spec(request, output_path="out.hdf")
    assert spec2.metadata == request.metadata == {}


def test_acquisition_spec_required_fields() -> None:
    with pytest.raises(ValidationError):
        AcquisitionSpec.model_validate({"observation": "x"})  # missing output_path


def test_telemetry_metrics_result_models() -> None:
    sample = TelemetrySample(utc=datetime(2026, 9, 4, 12, 0, 0))
    assert sample.state is AcquisitionState.STREAMING
    assert sample.link_ok is True
    assert sample.frames == 0

    snapshot = MetricsSnapshot(state=ControlState.ACQUIRING, total_frames=3, total_dropped=1)
    assert snapshot.observation is None
    assert snapshot.rate_hz is None

    result = ObservationResult(
        observation="obs-3", state=ControlState.COMPLETED, frames=10, message="ok"
    )
    assert result.output_path is None
    assert result.message == "ok"
