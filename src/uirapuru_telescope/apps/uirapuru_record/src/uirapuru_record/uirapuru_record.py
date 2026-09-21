#!/usr/bin/env python
"""src/uirapuru_telescope/apps/uirapuru_record/src/uirapuru_record/uirapuru_record.py

Uirapuru recording client CLI.

Receives the UDP data stream from ``uirapuru_acquire`` and saves it to an
SDHDF file on disk. On close it also records the run, its pass and the file
(hashed) in the **telescope catalog** (ADR-0011), so the data is traceable;
``--no-register`` skips that step explicitly.

The catalog target follows the catalog's own precedence: ``--db-url``, then
``UIRAPURU_CATALOG_DB_URL``, then a local ``catalog.db``.

A session that lands **no integration** closes its run ``aborted`` and exits
with ``3`` (``EXIT_NOTHING_RECORDED``): the runbook's success criterion is
frames > 0, and a wrapper has to be able to tell "the board sent nothing" from a
crash. A session whose file is already recorded exits ``4``
(``EXIT_FILE_RECORDED``) unless the operator says what they mean with
``--append`` (add this pass to it) or ``--force`` (start over).

A session that is one **part** of an observation passes ``--leave-open``: the
products and the file hash are recorded and the run stays ``running``, so a
later part — a calibration taken after manual work on the receiver — appends to
the same file instead of the run claiming an outcome it does not have yet.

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

from uirapuru_catalog.config import database_origin, resolve_db_url
from uirapuru_catalog.domain.enums import SourceKind, StreamTransport

from uirapuru_record.adapters.catalog_registry import (
    CatalogRunRegistrar,
    CatalogSettings,
)
from uirapuru_record.adapters.sdhdf_writer import (
    EXISTING_APPEND,
    EXISTING_OVERWRITE,
    EXISTING_REFUSE,
    PAYLOAD_PRODUCTS,
    SdhdfRecordSink,
)
from uirapuru_record.adapters.udp_receiver import UdpStreamReceiver
from uirapuru_record.adapters.unix_receiver import UnixStreamReceiver
from uirapuru_record.application.record import record_stream
from uirapuru_record.config import load_config, merge_sections
from uirapuru_record.ports.receiver import StreamReceiverPort
from uirapuru_record.ports.registrar import RunRegistrarPort

#: Exit status of a recording that produced no integration at all. Distinct from
#: a crash (1) and from argparse's usage error (2), so a wrapper -- the
#: orchestrator, a field script -- can tell "the board sent nothing" from "the
#: process broke".
EXIT_NOTHING_RECORDED = 3

#: Exit status of a recording refused because the file it would write is already
#: recorded (and hashed) in the catalog: the operator has to say what they mean
#: with ``--append``/``--force``, or write to another name.
EXIT_FILE_RECORDED = 4

DEFAULTS = {
    "record": {
        "bind_host": "127.0.0.1",
        "bind_port": 9000,
        "buffer_size": 1 << 26,
        "duration": 0.0,
        "nchannels": 1024,
        "beams": 1,
        "bands": 1,
        "payload_products": "all",
        "existing": EXISTING_REFUSE,
        "leave_open": False,
        "observer": None,
        "calibration_mode": "sky",
        "source": None,
        "transport": "udp",
        "unix_socket": "",
        "flush_interval": None,
        "flush_seconds": 300.0,
        "compression": None,
        "log_dir": "/var/log/uirapuru",
    },
    # Recording is registered unless it is explicitly not: a run without a
    # catalog row cannot be traced back to its file. ``None`` means "not
    # configured here", so the registrar's own documented defaults apply.
    # ``backend``/``mode`` name rows that must exist in the catalog: they are
    # what answers "which board, which bitstream" for the run.
    "catalog": {
        "db_url": None,
        "facility": None,
        "project_code": None,
        "project_name": None,
        "backend": None,
        "mode": None,
    },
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
        "--flush-interval",
        type=int,
        help="Flush + record a history line every N frames",
    )
    parser.add_argument(
        "--flush-seconds",
        type=float,
        help="Flush + record a history line every N seconds (default 300)",
    )
    parser.add_argument("--compression", help="SDHDF data filter, e.g. gzip")
    parser.add_argument("--output", required=True, help="Output SDHDF file path")
    parser.add_argument("--metadata", required=True, help="Observation-metadata JSON template")
    parser.add_argument(
        "--db-url",
        help="Catalog database URL (default: $UIRAPURU_CATALOG_DB_URL, then ./catalog.db)",
    )
    parser.add_argument("--facility", help="Catalog facility this recording belongs to")
    parser.add_argument("--project", help="Catalog project code recorded for the run")
    parser.add_argument("--backend", help="Catalog backend (board) the recording used, by name")
    parser.add_argument(
        "--mode", help="Catalog backend mode (bitstream x registers x script), by name"
    )
    parser.add_argument(
        "--no-register",
        action="store_true",
        help="Record the file without a catalog row",
    )
    parser.add_argument(
        "--duration",
        type=float,
        help="Recording duration in seconds (0 = until stopped)",
    )
    parser.add_argument("--nchannels", type=int, help="Number of spectrum channels")
    parser.add_argument("--beams", type=int, help="Number of beam instances")
    parser.add_argument("--bands", type=int, help="Number of band instances")
    parser.add_argument(
        "--payload-products",
        help=(
            "Products the stream carries, in the order they land on the product "
            "axis of the SDHDF data array: 'all' (the four products of the "
            "payload item 0x1800 -- the default), 'flat', or a comma-separated "
            "list. They must match what uirapuru-acquire forwards, or the file "
            "records the axis without naming it"
        ),
    )
    overwrite = parser.add_mutually_exclusive_group()
    overwrite.add_argument(
        "--force",
        action="store_true",
        help=(
            "Overwrite the file of a run that is already recorded (deliberately): "
            "without it the recorder refuses, because the catalog froze that "
            "file's hash"
        ),
    )
    overwrite.add_argument(
        "--append",
        action="store_true",
        help=(
            "Add this pass to the file that is already there instead of refusing "
            "(the integrations already in it are kept)"
        ),
    )
    parser.add_argument(
        "--leave-open",
        action="store_true",
        help=(
            "Do not close the run: this session is one part of an observation and "
            "another part is still to come (a calibration taken after manual work "
            "on the receiver). The products and the file hash are recorded and "
            "the run stays running"
        ),
    )
    parser.add_argument("--observer", help="Observer name (default: OS user)")
    parser.add_argument(
        "--calibration-mode",
        choices=["sky", "hot", "warm", "cold"],
        help="Observation load: sky -> astronomy data, hot/warm/cold -> calibrator data",
    )
    parser.add_argument(
        "--source",
        choices=["bram", "spead"],
        help="Where the acquisition read the data from (recorded on the pass)",
    )
    parser.add_argument("--log-dir", help="Log directory (default /var/log/uirapuru)")
    return parser


def _parse_products(text: object) -> tuple[str, ...]:
    """Parse ``--payload-products`` into the names the SDHDF file declares.

    ``all`` (or an empty value) means the four products of the payload item
    ``0x1800``; anything else is a comma-separated list. The names are the
    session's own declaration -- the sink compares them with the product count
    the frames actually carried and only names the axis when they agree.
    """
    value = str(text or "").strip()
    if value in ("", "all"):
        return PAYLOAD_PRODUCTS
    products = tuple(part.strip() for part in value.split(",") if part.strip())
    return products or PAYLOAD_PRODUCTS


def _build_registrar(
    catalog_cfg: dict[str, object], *, log=None
) -> tuple[CatalogRunRegistrar, str]:
    """Build the catalog registrar, and describe where it writes."""
    explicit = catalog_cfg.get("db_url")
    url = resolve_db_url(str(explicit) if explicit else None)
    values = dict(catalog_cfg)
    values["db_url"] = url
    settings = CatalogSettings.from_mapping(values)
    registrar = CatalogRunRegistrar.from_settings(settings, log=log)
    origin = database_origin(str(explicit) if explicit else None)
    return registrar, f"{url} [{origin}]"


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    # The stop handlers are installed before anything slow. Building the
    # catalog registrar takes seconds (engine + schema provisioning) and
    # creating the SDHDF file takes a moment too; a SIGTERM arriving in that
    # window would otherwise hit the default action and kill the process with
    # no output and no file -- a recording lost without a trace. With the
    # handler in place the request is remembered and honoured as soon as the
    # sink exists.
    stop_event = threading.Event()

    def on_signal(signum, frame):
        stop_event.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    file_cfg: dict[str, dict[str, object]] = {}
    if args.config:
        file_cfg = load_config(args.config)

    cli_values: dict[str, object] = {}
    if args.append:
        cli_values["existing"] = EXISTING_APPEND
    elif args.force:
        cli_values["existing"] = EXISTING_OVERWRITE
    if args.leave_open:
        # a store_true flag cannot go in the loop below: it is never None, so it
        # would override a `leave_open = true` coming from the configuration file
        cli_values["leave_open"] = True
    for name in (
        "bind_host",
        "bind_port",
        "buffer_size",
        "duration",
        "nchannels",
        "beams",
        "bands",
        "payload_products",
        "observer",
        "calibration_mode",
        "source",
        "transport",
        "unix_socket",
        "flush_interval",
        "flush_seconds",
        "compression",
        "log_dir",
    ):
        value = getattr(args, name)
        if value is not None:
            cli_values[name] = value
    catalog_values: dict[str, object] = {}
    if args.db_url:
        catalog_values["db_url"] = args.db_url
    if args.facility:
        catalog_values["facility"] = args.facility
    if args.project:
        catalog_values["project_code"] = args.project
    if args.backend:
        catalog_values["backend"] = args.backend
    if args.mode:
        catalog_values["mode"] = args.mode
    merged = merge_sections(DEFAULTS, file_cfg, {"record": cli_values, "catalog": catalog_values})
    cfg = merged["record"]
    observer = cfg.get("observer") or getpass.getuser()

    log = None
    try:
        from uirapuru_acquire.skarab.logger import build_logger

        log_dir = str(cfg.get("log_dir") or "/var/log/uirapuru")
        log = build_logger("uirapuru_record", log_dir=log_dir)
    except ImportError:
        pass  # uirapuru_acquire not on path; logging is optional here

    registrar: RunRegistrarPort | None = None
    catalog_note = "not registered (--no-register)"
    if not args.no_register:
        registrar, catalog_note = _build_registrar(merged["catalog"], log=log)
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
        products=_parse_products(cfg.get("payload_products")),
        existing=str(cfg.get("existing") or EXISTING_REFUSE),
        leave_open=bool(cfg.get("leave_open")),
        registrar=registrar,
        observer=observer,
        calibration_mode=str(cfg.get("calibration_mode") or "sky"),
        source=SourceKind(str(cfg["source"])) if cfg.get("source") else None,
        stream_transport=StreamTransport(str(cfg.get("transport") or "udp")),
        flush_interval=int(cfg["flush_interval"]) if cfg.get("flush_interval") else None,
        flush_seconds=float(cfg["flush_seconds"]) if cfg.get("flush_seconds") else None,
        compression=str(cfg["compression"]) if cfg.get("compression") else None,
        log=log,
    )

    # the unix transport addresses the controller by socket path
    bind_host = str(cfg.get("unix_socket") or cfg.get("bind_host") or "127.0.0.1")
    bind_port = 0 if cfg.get("transport") == "unix" else int(cfg.get("bind_port") or 9000)
    try:
        result = record_stream(
            receiver,
            sink,
            host=bind_host,
            port=bind_port,
            buffer_size=int(cfg.get("buffer_size") or (1 << 26)),
            duration=float(cfg.get("duration") or 0.0) or None,
            stop_event=stop_event,
            log=log,
        )
    except FileExistsError as exc:
        # the file belongs to a run the catalog already recorded: nothing was
        # written, and the operator has to choose what they meant
        print(f"refusing to record over a recorded file: {exc}", file=sys.stderr)
        return EXIT_FILE_RECORDED
    print(f"recorded {result.frames} frames -> {args.output}")
    print(f"catalog: {catalog_note}")
    if result.registration_error is not None:
        # the file is complete and valid: a catalog failure is reported, not
        # turned into a lost recording
        print(
            f"catalog: registration FAILED: {result.registration_error}",
            file=sys.stderr,
        )
        print(
            "catalog: the SDHDF file is complete; record the run with "
            "'uirapuru-catalog run open/close' or retry",
            file=sys.stderr,
        )
    if result.frames == 0:
        # nothing reached the recorder: the run is closed ABORTED (see the sink)
        # and the exit status is the only thing a wrapper can act on
        print(
            "recorded 0 frames: no integration arrived, the run is closed "
            "aborted -- check the stream and the socket buffer",
            file=sys.stderr,
        )
        return EXIT_NOTHING_RECORDED
    return 0


if __name__ == "__main__":
    sys.exit(main())
