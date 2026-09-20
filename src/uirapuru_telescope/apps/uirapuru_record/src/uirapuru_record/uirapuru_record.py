#!/usr/bin/env python
"""src/uirapuru_telescope/apps/uirapuru_record/src/uirapuru_record/uirapuru_record.py

Uirapuru recording client CLI.

Receives the UDP data stream from ``uirapuru_acquire`` and saves it to an
SDHDF file on disk. When a database URL is provided it also registers the
observation and its product in the ``bingo_sdhdf_files`` catalog on close.

Usage:
    python uirapuru_record.py --bind-port 9000 --output obs.hdf \
        --metadata observation_metadata.json --duration 10
    python uirapuru_record.py --bind-port 9000 --output obs.hdf \
        --metadata observation_metadata.json --db-url sqlite:///catalog.db
    python uirapuru_record.py --transport unix --unix-socket /tmp/uirapuru.sock \
        --output obs.hdf --metadata observation_metadata.json

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import argparse
import getpass
import signal
import sys
import threading

from bingo_sdhdf_files.adapters.postgres import PostgresObservationRegistry
from bingo_sdhdf_files.ports.registry import ObservationRegistryPort

from uirapuru_record.adapters.sdhdf_writer import SdhdfRecordSink
from uirapuru_record.adapters.udp_receiver import UdpStreamReceiver
from uirapuru_record.adapters.unix_receiver import UnixStreamReceiver
from uirapuru_record.application.record import record_stream
from uirapuru_record.config import load_config, merge_sections
from uirapuru_record.ports.receiver import StreamReceiverPort

DEFAULTS = {
    "record": {
        "bind_host": "127.0.0.1",
        "bind_port": 9000,
        "buffer_size": 1 << 26,
        "duration": 0.0,
        "nchannels": 1024,
        "beams": 1,
        "bands": 1,
        "db_url": None,
        "observer": None,
        "calibration_mode": "sky",
        "transport": "udp",
        "unix_socket": "",
        "flush_interval": None,
        "compression": None,
        "log_dir": "/var/log/uirapuru",
    }
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="uirapuru_record",
        description="Uirapuru recording client (UDP -> SDHDF).",
    )
    parser.add_argument("--config", help="TOML configuration file")
    parser.add_argument("--bind-host", help="Host to bind the receiver socket")
    parser.add_argument("--bind-port", type=int, help="UDP port to bind")
    parser.add_argument("--buffer-size", type=int, help="Socket receive buffer size")
    parser.add_argument(
        "--transport", choices=["udp", "unix"], help="Stream transport (default udp)"
    )
    parser.add_argument("--unix-socket", help="Unix socket path (--transport unix)")
    parser.add_argument(
        "--flush-interval", type=int, help="Flush + record a history line every N frames"
    )
    parser.add_argument("--compression", help="SDHDF data filter, e.g. gzip")
    parser.add_argument("--output", required=True, help="Output SDHDF file path")
    parser.add_argument("--metadata", required=True, help="Observation-metadata JSON template")
    parser.add_argument("--db-url", help="Database URL for catalog registration")
    parser.add_argument("--no-register", action="store_true", help="Do not register in the catalog")
    parser.add_argument(
        "--duration", type=float, help="Recording duration in seconds (0 = until stopped)"
    )
    parser.add_argument("--nchannels", type=int, help="Number of spectrum channels")
    parser.add_argument("--beams", type=int, help="Number of beam instances")
    parser.add_argument("--bands", type=int, help="Number of band instances")
    parser.add_argument("--observer", help="Observer name (default: OS user)")
    parser.add_argument(
        "--calibration-mode",
        choices=["sky", "hot", "warm", "cold"],
        help="Observation load: sky -> astronomy data, hot/warm/cold -> calibrator data",
    )
    parser.add_argument("--log-dir", help="Log directory (default /var/log/uirapuru)")
    return parser


def _build_registry(db_url: str | None) -> ObservationRegistryPort | None:
    if db_url is None:
        return None
    registry = PostgresObservationRegistry(db_url)
    registry.initialize()
    return registry


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    file_cfg: dict[str, dict[str, object]] = {}
    if args.config:
        file_cfg = load_config(args.config)

    cli_values: dict[str, object] = {}
    for name in (
        "bind_host",
        "bind_port",
        "buffer_size",
        "duration",
        "nchannels",
        "beams",
        "bands",
        "db_url",
        "observer",
        "calibration_mode",
        "transport",
        "unix_socket",
        "flush_interval",
        "compression",
        "log_dir",
    ):
        value = getattr(args, name)
        if value is not None:
            cli_values[name] = value
    cfg = merge_sections(DEFAULTS, file_cfg, {"record": cli_values})["record"]

    if args.no_register:
        cfg["db_url"] = None
    db_url = cfg.get("db_url")
    observer = cfg.get("observer") or getpass.getuser()

    log = None
    try:
        from uirapuru_acquire.skarab.logger import build_logger

        log_dir = str(cfg.get("log_dir") or "/var/log/uirapuru")
        log = build_logger("uirapuru_record", log_dir=log_dir)
    except ImportError:
        pass  # uirapuru_acquire not on path; logging is optional here

    registry = _build_registry(str(db_url) if db_url else None)
    if cfg.get("transport") == "unix":
        receiver: StreamReceiverPort = UnixStreamReceiver(
            buffer_size=int(cfg.get("buffer_size") or (1 << 26))
        )
    else:
        receiver = UdpStreamReceiver(buffer_size=int(cfg.get("buffer_size") or (1 << 26)))
    sink = SdhdfRecordSink(
        args.output,
        args.metadata,
        nchannels=int(cfg.get("nchannels") or 1024),
        beams=int(cfg.get("beams") or 1),
        bands=int(cfg.get("bands") or 1),
        registry=registry,
        observer=observer,
        calibration_mode=str(cfg.get("calibration_mode") or "sky"),
        flush_interval=int(cfg["flush_interval"]) if cfg.get("flush_interval") else None,
        compression=str(cfg["compression"]) if cfg.get("compression") else None,
        log=log,
    )

    stop_event = threading.Event()

    def on_signal(signum, frame):
        stop_event.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    # the unix transport addresses the controller by socket path
    bind_host = str(cfg.get("unix_socket") or cfg.get("bind_host") or "127.0.0.1")
    bind_port = 0 if cfg.get("transport") == "unix" else int(cfg.get("bind_port") or 9000)
    count = record_stream(
        receiver,
        sink,
        host=bind_host,
        port=bind_port,
        buffer_size=int(cfg.get("buffer_size") or (1 << 26)),
        duration=float(cfg.get("duration") or 0.0) or None,
        stop_event=stop_event,
        log=log,
    )
    print(f"recorded {count} frames -> {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
