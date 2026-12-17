#!/usr/bin/env python
"""src/uirapuru_telescope/apps/uirapuru_orchestrator/src/uirapuru_orchestrator/uirapuru_orchestrator.py

Uirapuru acquisition orchestrator CLI.

Starts ``uirapuru_record`` and ``uirapuru_acquire`` as separate processes on
the same machine and coordinates their lifecycle (acquire streams UDP to the
recorder; on stop the recorder finalizes the SDHDF file and registers the
product).

Usage:
    python uirapuru_orchestrator.py --output obs.hdf --metadata observation_metadata.json \
        --db-url sqlite:///catalog.db --duration 10 --simulate

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import argparse
import signal
import subprocess
import sys
import threading

from uirapuru_orchestrator.orchestrator import STOP_GRACE_S, Orchestrator

# children are launched as installed modules (uv workspace members).
# ``uirapuru_acquire`` is the Python 3 SPEAD receiver; the SKARAB control app is
# the only child that may need a Python 2.7 interpreter on real hardware.
_CONTROL_MODULE = "uirapuru_acquire.skarab.uirapuru_skarab_control"
_ACQUIRE_MODULE = "uirapuru_acquire.uirapuru_acquire"
_RECORD_MODULE = "uirapuru_record.uirapuru_record"

#: module the control child needs to reach the board: it is what makes the
#: interpreter a *choice* (casperfpga lives in the field Python 2.7 venv)
_BOARD_MODULE = "casperfpga"


def interpreter_can_import(python: str, module: str = _BOARD_MODULE) -> bool:
    """True when ``python -c 'import module'`` succeeds.

    The receiver and the recorder are Python 3, the SKARAB layer is Python 2.7:
    the interpreter that drives the board has to be named, and a wrong one used
    to surface as ``ModuleNotFoundError'' from inside the child, after the chain
    had already started. This is the cheap check that turns that into a sentence.
    """
    try:
        result = subprocess.run(
            [python, "-c", f"import {module}"],
            capture_output=True,
            check=False,
        )
    except OSError:
        return False
    return result.returncode == 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="uirapuru_orchestrator",
        description="Starts/stops the Uirapuru acquire + record processes.",
    )
    parser.add_argument("--output", required=True, help="Output SDHDF file path")
    parser.add_argument("--metadata", required=True, help="Observation-metadata JSON template")
    parser.add_argument("--bind-port", type=int, default=9000, help="UDP port for the data stream")
    parser.add_argument(
        "--spead-port", type=int, default=9999, help="UDP port of the INAF SPEAD stream"
    )
    parser.add_argument(
        "--device-profile",
        default="",
        help=(
            "Device profile name for the SKARAB side: the hardware truth "
            "(<name>.config.yaml) lives on the acquisition machine"
        ),
    )
    parser.add_argument(
        "--device-profile-dir",
        default="",
        help="Directory holding the device profiles on the acquisition machine",
    )
    parser.add_argument(
        "--spead-dest-host",
        default="127.0.0.1",
        help="dest_ip: host running the receiver (written on the board)",
    )
    parser.add_argument(
        "--spead-dest-port",
        type=int,
        default=9999,
        help="dest_port: port the receiver binds (written on the board)",
    )
    parser.add_argument(
        "--no-upload",
        action="store_true",
        help="Do not reprogram the FPGA; drive it as it is",
    )
    parser.add_argument(
        "--payload-products",
        default="all",
        help=(
            "Products of the payload item 0x1800 to record, in the order they "
            "land on the product axis of the SDHDF data array: 'all' (every "
            "product the board sends), 'flat' (the wire words, a diagnostic) or "
            "a comma-separated subset of xx,yy,re_xy,im_xy"
        ),
    )
    parser.add_argument("--db-url", help="Catalog database URL forwarded to uirapuru_record")
    parser.add_argument(
        "--backend",
        default="",
        help=(
            "Catalog inventory name of the board the recording used, forwarded "
            "to uirapuru_record: the run is linked to that row, so the file "
            "answers which board produced it"
        ),
    )
    parser.add_argument(
        "--no-register",
        action="store_true",
        help="Do not register the run in the catalog",
    )
    parser.add_argument(
        "--duration", type=float, default=10.0, help="Acquisition duration in seconds"
    )
    parser.add_argument(
        "--simulate", action="store_true", help="Use the simulated SKARAB controller"
    )
    parser.add_argument(
        "--acquire-python",
        default=sys.executable,
        help=(
            "Interpreter for the SKARAB control app (the child that talks to the "
            "board): the field Python 2.7 venv with casperfpga. Checked before "
            "the chain starts when the run is not simulated"
        ),
    )
    parser.add_argument(
        "--record-python",
        default=sys.executable,
        help="Python interpreter for uirapuru_record",
    )
    parser.add_argument("--nchannels", type=int, default=1024, help="Number of spectrum channels")
    parser.add_argument("--n-pols", type=int, default=2, help="Polarisations in the SPEAD payload")
    parser.add_argument(
        "--calibration-mode",
        choices=["sky", "hot", "warm", "cold"],
        default="sky",
        help="Observation load: sky -> astronomy data, hot/warm/cold -> calibrator data",
    )
    parser.add_argument(
        "--mode",
        choices=["bram", "spead"],
        default="spead",
        help="Acquisition data source: BRAM registers or SPEAD",
    )
    parser.add_argument(
        "--transport",
        choices=["udp", "unix"],
        default="udp",
        help="Stream transport to the recording client",
    )
    parser.add_argument("--unix-socket", default="", help="Unix socket path (--transport unix)")
    parser.add_argument(
        "--flush-interval",
        type=int,
        default=None,
        help="Record: flush + history line every N frames",
    )
    parser.add_argument(
        "--flush-seconds",
        type=float,
        default=None,
        help="Record: flush + history line every N seconds",
    )
    parser.add_argument("--compression", default=None, help="SDHDF data filter, e.g. gzip")
    parser.add_argument(
        "--startup-timeout",
        type=float,
        default=30.0,
        help=(
            "How long a consumer may take to bind its port before the chain gives "
            "up: the recorder builds the catalog link and creates the SDHDF file "
            "before it listens, and starting the board earlier would drop those "
            "frames"
        ),
    )
    parser.add_argument(
        "--stop-grace",
        type=float,
        default=STOP_GRACE_S,
        help=(
            "Seconds a child gets to honour SIGTERM before it is killed. The "
            "recorder needs it to close the SDHDF (its close rewrites the whole "
            "file twice, ~20 s per GB measured), so a value too small leaves the "
            "closing metadata empty and the run out of the catalog. Keep it below "
            "the control plane's scheduler.stop_timeout_s"
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    # a simulated board is the fake controller: it needs no casperfpga. A real
    # one does, and the interpreter that has it is a fact of the machine -- so
    # it is checked here, before anything starts, instead of letting the control
    # child die with an ImportError while the recorder waits for a stream.
    if not args.simulate and not interpreter_can_import(args.acquire_python):
        print(
            f"{args.acquire_python} cannot import {_BOARD_MODULE}: the control child "
            "that drives the board needs the field interpreter (`[skarab] python` "
            "in the plan, the Python 2.7 venv with casperfpga) -- pass it with "
            "--acquire-python, or run with --simulate against the fake board",
            file=sys.stderr,
        )
        return 1

    record_cmd = [
        args.record_python,
        "-m",
        _RECORD_MODULE,
        "--bind-port",
        str(args.bind_port),
        "--output",
        args.output,
        "--metadata",
        args.metadata,
        # the recorder stays up slightly longer so it never stops before the
        # controller finishes streaming
        "--duration",
        str(args.duration + 2.0),
        "--nchannels",
        str(args.nchannels),
        "--calibration-mode",
        args.calibration_mode,
    ]
    if args.transport == "unix":
        record_cmd += ["--transport", "unix", "--unix-socket", args.unix_socket]
    # the recorder needs the product *names*, not just their count: they are what
    # the SDHDF data array declares on its product axis (PRODUCT_TYPE)
    record_cmd += ["--payload-products", args.payload_products]
    if args.flush_interval:
        record_cmd += ["--flush-interval", str(args.flush_interval)]
    if args.flush_seconds:
        record_cmd += ["--flush-seconds", str(args.flush_seconds)]
    if args.compression:
        record_cmd += ["--compression", args.compression]
    if args.db_url and not args.no_register:
        record_cmd += ["--db-url", args.db_url]
    if args.device_profile:
        # the plan names the mode (device profile = bitstream x registers x
        # script); the recorder records it on the run, so the file can answer
        # which artefacts produced it
        record_cmd += ["--mode", args.device_profile]
    if args.backend:
        # inventory row of the board, so the run also answers *which* board
        record_cmd += ["--backend", args.backend]

    control_cmd = [
        args.acquire_python,
        "-m",
        _CONTROL_MODULE,
        "--mode",
        args.mode,
        "--duration",
        str(args.duration),
        "--nchannels",
        str(args.nchannels),
        "--n-pols",
        str(args.n_pols),
        # the simulated board mimics the load being observed
        "--calibration-mode",
        args.calibration_mode,
    ]
    if args.mode == "spead":
        # the board (or the fake board) emits SPEAD straight to the receiver,
        # and the board has to be told where that receiver listens:
        # --output-* is the local sender target, --spead-dest-* are the
        # firmware registers (dest_ip/dest_port) the control app writes
        control_cmd += [
            "--stream",
            "spead",
            "--output-host",
            "127.0.0.1",
            "--output-port",
            str(args.spead_port),
            "--spead-dest-host",
            args.spead_dest_host,
            "--spead-dest-port",
            str(args.spead_dest_port),
        ]
    else:
        # register polling happens here and goes out as URPU frames
        control_cmd += [
            "--stream",
            "urpu",
            "--output-host",
            "127.0.0.1",
            "--output-port",
            str(args.bind_port),
        ]
        if args.transport == "unix":
            control_cmd += ["--transport", "unix", "--unix-socket", args.unix_socket]
    if args.simulate:
        control_cmd += ["--simulate"]

    # the hardware profile is resolved on the machine that owns the file; the
    # orchestrator only forwards the name and the run's SPEAD destination
    if args.device_profile:
        control_cmd += ["--profile", args.device_profile]
    if args.device_profile_dir:
        control_cmd += ["--profile-dir", args.device_profile_dir]
    if args.no_upload:
        control_cmd.append("--no-upload")

    acquire_cmd = None
    if args.mode == "spead":
        acquire_cmd = [
            args.record_python,
            "-m",
            _ACQUIRE_MODULE,
            "--spead-port",
            str(args.spead_port),
            "--output-host",
            "127.0.0.1",
            "--output-port",
            str(args.bind_port),
            # the receiver stays up a bit longer than the emitter
            "--duration",
            str(args.duration + 1.0),
            "--nchannels",
            str(args.nchannels),
            "--n-pols",
            str(args.n_pols),
            "--payload-products",
            args.payload_products,
        ]
        if args.transport == "unix":
            acquire_cmd += ["--transport", "unix", "--unix-socket", args.unix_socket]

    stop_event = threading.Event()

    def on_signal(signum, frame):
        stop_event.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    orchestrator = Orchestrator(
        record_cmd,
        acquire_cmd,
        control_cmd,
        # who has to be listening before the next process starts: the recorder
        # receives the stream (from the receiver, or from the board in bram
        # mode), the receiver receives the SPEAD stream from the board. With
        # the unix transport there is no UDP port to probe.
        bind_port=0 if args.transport == "unix" else args.bind_port,
        spead_port=args.spead_port if args.mode == "spead" else 0,
        startup_timeout_s=args.startup_timeout,
        stop_grace_s=args.stop_grace,
    )
    return orchestrator.run(duration=args.duration + 2.0, stop_event=stop_event)


if __name__ == "__main__":
    sys.exit(main())
