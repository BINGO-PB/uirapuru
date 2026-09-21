#!/usr/bin/env python
"""src/uirapuru_telescope/apps/uirapuru_acquire/src/uirapuru_acquire/uirapuru_acquire.py

Uirapuru data receiver (Python 3).

Binds the SPEAD port, decodes the INAF / SPEAD-64-48 stream emitted by the
SKARAB side and forwards ``URPU`` frames to the recording client
(``uirapuru_record``). This is the process that used to be the "SPEAD adapter"
inside the controller: it deliberately lives outside the Python 2.7 layer,
because receiving and processing data never needs the restricted environment.

The decoding of the addressed payload item ``0x1800`` is driven by a
:class:`~uirapuru_acquire.receiver.payload.PayloadLayout`. The layout itself is
decided (four products per channel: ``XX``, ``YY``, ``Re XY*``, ``Im XY*``);
the only provisional parameter is the payload word dtype, because the byte order
inside each 32-bit word is still pending a real INAF capture
(``docs/plans/e2e_notebook.md`` section 5.2, P8).

Every product the board sends is forwarded: a session selects which ones with
``--payload-products`` (default: all four), and each frame carries one spectrum
per selected product, so the recorder writes the whole correlation set into the
SDHDF ``data`` array instead of throwing the cross products away.

Usage:
    python -m uirapuru_acquire.uirapuru_acquire --spead-port 9999 \\
        --output-host 127.0.0.1 --output-port 9000 --duration 10

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
import time

from uirapuru_acquire.ports import StreamServer
from uirapuru_acquire.receiver.payload import (
    ALL_PRODUCTS,
    DEFAULT_WORD_DTYPE,
    PAYLOAD_WORD_BYTES,
    PRODUCTS,
    PayloadLayout,
    parse_products,
)
from uirapuru_acquire.receiver.spead_source import SpeadFrameSource
from uirapuru_acquire.udp_stream_server import UdpStreamServer
from uirapuru_acquire.unix_stream_server import UnixStreamServer

_POLL = 0.05
_STATS_INTERVAL = 5.0
_DEFAULT_BUFFER = 1 << 26  # 64 MiB send buffer


def _build_logger(verbose: bool = False) -> logging.Logger:
    logger = logging.getLogger("uirapuru_acquire.receiver")
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    return logger


def build_payload_layout(args: argparse.Namespace) -> PayloadLayout:
    """Build the payload layout from the parsed CLI arguments."""
    return PayloadLayout(word_dtype=args.payload_dtype)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="uirapuru-acquire",
        description="Uirapuru SPEAD receiver: decodes the INAF stream and feeds the recorder.",
    )
    parser.add_argument("--spead-port", type=int, default=9999, help="UDP port of the SPEAD stream")
    parser.add_argument("--output-host", default="127.0.0.1", help="Recording client host")
    parser.add_argument("--output-port", type=int, default=9000, help="Recording client port")
    parser.add_argument(
        "--transport",
        choices=["udp", "unix"],
        default="udp",
        help="Transport to the recording client",
    )
    parser.add_argument("--unix-socket", default="", help="Unix socket path (--transport unix)")
    parser.add_argument("--nchannels", type=int, default=1024, help="Spectral channels per dump")
    parser.add_argument("--n-pols", type=int, default=2, help="Polarisations in the payload")
    parser.add_argument(
        "--payload-dtype",
        default=DEFAULT_WORD_DTYPE,
        help="Raw payload word type (INAF: uint32 big-endian) -- byte order still pending",
    )
    parser.add_argument(
        "--payload-word-bytes",
        type=int,
        default=PAYLOAD_WORD_BYTES,
        help="Bytes of payload per heap word",
    )
    parser.add_argument(
        "--payload-products",
        default=ALL_PRODUCTS,
        help=(
            "Which products of the payload item 0x1800 the frames carry: "
            f"{ALL_PRODUCTS!r} (every product the board sends -- the default), "
            "'flat' (the wire words as they arrive, a diagnostic that mixes "
            f"them), or a comma-separated subset of {', '.join(PRODUCTS)} "
            "in the order to record"
        ),
    )
    parser.add_argument(
        "--chunk-frames", type=int, default=64, help="Frames decoded per chunk before forwarding"
    )
    parser.add_argument("--ring-heaps", type=int, default=1024, help="SPEAD ring buffer size")
    parser.add_argument(
        "--duration", type=float, default=0.0, help="Stop after N seconds (0 = never)"
    )
    parser.add_argument("--stats-interval", type=float, default=_STATS_INTERVAL)
    parser.add_argument("--verbose", action="store_true", help="Debug logging")
    return parser


def run_receiver(
    source: SpeadFrameSource,
    stream: StreamServer,
    *,
    target_host: str,
    target_port: int,
    duration: float = 0.0,
    stop_event: threading.Event | None = None,
    log: logging.Logger | None = None,
    stats_interval: float = _STATS_INTERVAL,
) -> int:
    """Forward decoded frames until the deadline or ``stop_event``; return the count."""
    stream.open(target_host, target_port, _DEFAULT_BUFFER)
    deadline = time.time() + duration if duration else None
    sent = 0
    next_stats = time.time() + stats_interval
    try:
        while True:
            if stop_event is not None and stop_event.is_set():
                break
            if deadline is not None and time.time() >= deadline:
                break
            frame = source.receive(_POLL)
            if frame is None:
                continue
            stream.send(frame)
            sent += 1
            if log is not None and time.time() >= next_stats:
                next_stats = time.time() + stats_interval
                stats = source.stats()
                log.info(
                    "heaps=%d frames=%d chunks=%d dropped=%d malformed=%d "
                    "late=%d resyncs=%d packets=%d",
                    stats.heaps,
                    stats.frames,
                    stats.chunks,
                    stats.dropped,
                    stats.malformed,
                    stats.late_packets,
                    stats.resyncs,
                    stats.packets,
                )
    finally:
        stream.close()
        source.close()
        if log is not None:
            stats = source.stats()
            log.info("receiver stopped: %d frames forwarded (%d heaps)", sent, stats.heaps)
    return sent


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    log = _build_logger(args.verbose)

    try:
        products = parse_products(args.payload_products)
    except ValueError as exc:
        # the message lists what the payload carries: a typo should cost a
        # one-line error, not a traceback
        print(f"uirapuru-acquire: {exc}", file=sys.stderr)
        return 2
    source = SpeadFrameSource(
        nchannels=args.nchannels,
        n_pols=args.n_pols,
        layout=build_payload_layout(args),
        payload_word_bytes=args.payload_word_bytes,
        payload_products=products,
        chunk_frames=args.chunk_frames,
        ring_heaps=args.ring_heaps,
        logger=log,
    )
    log.info(
        "forwarding %d payload product(s) per frame: %s",
        len(products),
        ", ".join(products),
    )
    if args.transport == "unix":
        stream: StreamServer = UnixStreamServer(logger=log)
        target_host = args.unix_socket
        target_port = 0
    else:
        stream = UdpStreamServer(logger=log)
        target_host = args.output_host
        target_port = args.output_port

    stop_event = threading.Event()

    def on_signal(signum: int, frame: object) -> None:
        del signum, frame
        stop_event.set()

    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, on_signal)
        signal.signal(signal.SIGINT, on_signal)

    try:
        source.open(args.spead_port)
    except ImportError as exc:  # pragma: no cover - depends on the environment
        log.error("spead2 is required for the receiver: %s", exc)
        return 1

    run_receiver(
        source,
        stream,
        target_host=target_host,
        target_port=target_port,
        duration=args.duration,
        stop_event=stop_event,
        log=log,
        stats_interval=args.stats_interval,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
