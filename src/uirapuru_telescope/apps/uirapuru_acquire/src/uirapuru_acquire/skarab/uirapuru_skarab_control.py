#!/usr/bin/env python
"""src/uirapuru_telescope/apps/uirapuru_acquire/src/uirapuru_acquire/skarab/uirapuru_skarab_control.py

Uirapuru SKARAB control CLI (the Python 2.7 side of the acquisition chain).

Connects to a SKARAB board (real ``casperfpga`` or ``--simulate``), loads the
FPG, applies initial register values and reports status/properties with ANSI
colors. Depending on ``--mode`` it either streams data itself (``bram``:
polls the registers and forwards ``URPU`` frames) or leaves the streaming to
the board and only keeps the acquisition running (``spead``: the board emits
the INAF SPEAD stream, received by the ``uirapuru_acquire`` receiver). With
``--simulate --mode spead`` this same process plays the fake board and emits
real SPEAD. Parameters come from a TOML file and/or the CLI; ``--daemon``
detaches into the background and logs go to ``/var/log/uirapuru``.

The **hardware truth** is not in the TOML: it lives in the *device profile*
YAML on this machine (``--profile <name>`` ->
``<profile_dir>/<name>.config.yaml``), which ``observation.toml`` names through
``[acquisition] device_profile``. The profile supplies the board IP(s), the FPG
path and ``upload``, and the register values; this run adds the SPEAD
destination (``--spead-dest-host``/``--spead-dest-port``), which fills the
``spead.registers`` slots the profile ships as ``null``. Precedence:
**defaults < profile < TOML < CLI**.

Usage:
    python -m uirapuru_acquire.skarab.uirapuru_skarab_control --simulate \\
        --output-host 127.0.0.1 --output-port 9999 --duration 10
    python -m uirapuru_acquire.skarab.uirapuru_skarab_control --config uirapuru.toml --daemon
    python -m uirapuru_acquire.skarab.uirapuru_skarab_control \\
        --profile uirapuru_decimation8_1k --profile-dir ../yaml \\
        --spead-dest-host 10.0.7.20 --spead-dest-port 8512

# BINGO Collaboration
# @BINGO-PB
"""

import argparse
import signal
import sys
import threading

from uirapuru_acquire.skarab import daemon
from uirapuru_acquire.skarab import logger as uirapuru_logger
from uirapuru_acquire.skarab.adapters import device_profile
from uirapuru_acquire.skarab.application.acquire import AcquisitionFlow
from uirapuru_acquire.skarab.application.factory import build_pipeline
from uirapuru_acquire.skarab.config import load_config, merge_sections

DEFAULTS = {
    "acquire": {
        "skarab_host": "10.0.0.3",
        "bitstream": "",
        "source_port": 9999,
        "output_host": "127.0.0.1",
        "output_port": 9000,
        "duration": 0.0,
        "nchannels": 1024,
        "rate_hz": 20.0,
        "daemon": False,
        "simulate": False,
        "mode": "spead",
        "stream": "",
        "n_pols": 2,
        "centre_freq": 0,
        "integration_time": 1,
        "load": "sky",
        "transport": "udp",
        "unix_socket": "",
        "log_dir": "/var/log/uirapuru",
        "color": True,
        # --- device profile: the hardware truth, read on this machine --------
        "profile": "",          # <name> -> <profile_dir>/<name>.config.yaml
        "profile_dir": "",      # where the profiles live (empty = cwd)
        "spead_dest_host": None,  # dest_ip: machine running uirapuru-acquire
        "spead_dest_port": None,  # dest_port: port the receiver binds
        "upload": True,          # False drives the design already loaded
    },
    "skarab": {
        "init": {},
    },
}


def build_parser():
    parser = argparse.ArgumentParser(
        prog="uirapuru-skarab-control",
        description="Uirapuru SKARAB controller (FPG + registers + data source).",
    )
    parser.add_argument("--config", help="TOML configuration file")
    parser.add_argument(
        "--profile",
        help="Device profile name: <profile_dir>/<name>.config.yaml (the hardware truth)",
    )
    parser.add_argument("--profile-dir",
                        help="Directory holding the device profiles "
                             "(default: the current directory)")
    parser.add_argument(
        "--spead-dest-host",
        help="dest_ip: host running uirapuru-acquire (fills the profile's SPEAD slot)",
    )
    parser.add_argument(
        "--spead-dest-port",
        type=int,
        help="dest_port: UDP port the receiver binds (fills the profile's SPEAD slot)",
    )
    parser.add_argument(
        "--no-upload",
        action="store_true",
        help="Do not reprogram the FPGA; drive the design already loaded",
    )
    parser.add_argument("--skarab-host", help="SKARAB IP or hostname")
    parser.add_argument("--fpg", "--bitstream", dest="bitstream",
                        help="FPG bitstream file to load")
    parser.add_argument("--source-port", type=int,
                        help="UDP port for SPEAD packets from the SKARAB")
    parser.add_argument("--output-host", help="Recording client host")
    parser.add_argument("--output-port", type=int,
                        help="Recording client UDP port")
    parser.add_argument("--mode", choices=["bram", "spead"],
                        help="Acquisition data source: BRAM registers or SPEAD")
    parser.add_argument("--stream", choices=["spead", "urpu"],
                        help="Emitted stream: INAF SPEAD or URPU frames")
    parser.add_argument("--n-pols", type=int, help="Polarisations carried by the SPEAD payload")
    parser.add_argument("--centre-freq", type=int, help="SPEAD centre frequency")
    parser.add_argument("--integration-time", type=int, help="SPEAD integration length")
    parser.add_argument(
        "--calibration-mode",
        choices=["sky", "hot", "warm", "cold"],
        dest="load",
        help="Simulated load: sky keeps the drifting line, hot/warm/cold raise the continuum",
    )
    parser.add_argument("--transport", choices=["udp", "unix"],
                        help="Stream transport to the recording client")
    parser.add_argument("--unix-socket", help="Unix socket path (--transport unix)")
    parser.add_argument("--duration", type=float,
                        help="Acquisition duration in seconds (0 = until stopped)")
    parser.add_argument("--nchannels", type=int,
                        help="Number of spectrum channels")
    parser.add_argument("--rate-hz", type=float,
                        help="Frame production rate (simulate mode)")
    parser.add_argument("--init", metavar="KEY=VALUE", action="append",
                        help="Initial register value (repeatable)")
    parser.add_argument("--daemon", action="store_true",
                        help="Run in the background")
    parser.add_argument("--simulate", action="store_true",
                        help="Use a simulated SKARAB (no hardware)")
    parser.add_argument("--log-dir", help="Log directory (default /var/log/uirapuru)")
    parser.add_argument("--no-color", action="store_true",
                        help="Disable ANSI colors in status output")
    return parser


def _parse_init(entries):
    """Turn ``['KEY=VALUE', ...]`` into a dict of register values.

    Values go through :func:`device_profile.coerce_register_value`, so an IPv4
    address (``dest_ip=10.0.7.20``) lands as the 32-bit integer the board
    expects; anything that is not a number and not an address is kept as text
    and will fail loudly at ``write_int``.
    """
    init = {}
    for entry in entries or ():
        key, _, value = entry.partition("=")
        key = key.strip()
        if not key:
            continue
        text = value.strip()
        try:
            init[key] = device_profile.coerce_register_value(text)
        except ValueError:
            init[key] = text
    return init


def main(argv=None):
    args = build_parser().parse_args(argv)

    file_cfg = {}
    if args.config:
        file_cfg = load_config(args.config)

    cli_values = {}
    for name in ("skarab_host", "bitstream", "source_port", "output_host",
                 "output_port", "duration", "nchannels", "rate_hz",
                 "daemon", "simulate", "mode", "stream", "n_pols",
                 "centre_freq", "integration_time", "load",
                 "transport", "unix_socket", "log_dir",
                 "profile", "profile_dir", "spead_dest_host", "spead_dest_port"):
        value = getattr(args, name)
        if value is not None:
            cli_values[name] = value
    if args.no_color:
        cli_values["color"] = False
    if args.no_upload:
        cli_values["upload"] = False

    # --- device profile: the hardware truth, read where the file lives ------
    # Precedence becomes: defaults < profile < TOML file < CLI, so an operator
    # can still override anything from the field without editing the profile.
    pre = merge_sections(DEFAULTS, file_cfg, {"acquire": cli_values})["acquire"]

    log = uirapuru_logger.build_logger("uirapuru_acquire", log_dir=pre["log_dir"])
    if pre["daemon"]:
        daemon.daemonize()

    profile = None
    if pre["profile"]:
        path = device_profile.profile_path(pre["profile"], pre["profile_dir"])
        try:
            profile = device_profile.load_profile(path)
        except device_profile.DeviceProfileError as exc:
            # driving a real board without the hardware truth is not possible,
            # but --simulate must keep working without a profile on disk
            if not pre["simulate"]:
                raise SystemExit(
                    "  [erro] %s\n"
                    "         the profile lives on the acquisition machine: "
                    "pass --profile-dir <dir> (or launcher.profile_dir in "
                    "observation.toml) pointing at the folder holding "
                    "%s%s" % (exc, pre["profile"], device_profile.CONFIG_SUFFIX)
                )
            log.warning("device profile %s unavailable (%s); "
                        "--simulate continues without it", path, exc)
    if profile is not None:
        profile_defaults = {
            "acquire": {"upload": profile["upload"]},
        }
        if profile["ips"]:
            profile_defaults["acquire"]["skarab_host"] = profile["ips"][0]
        if profile["fpg_file"]:
            profile_defaults["acquire"]["bitstream"] = profile["fpg_file"]
        merged = merge_sections(DEFAULTS, profile_defaults, file_cfg, {"acquire": cli_values})
        cfg = merged["acquire"]
    else:
        cfg = pre

    # registers: the profile's runtime values first, then the SPEAD
    # destination filled from this run, then --init, then the TOML file
    init_values = {}
    if profile is not None:
        init_values.update(
            device_profile.profile_registers(
                profile, cfg["spead_dest_host"], cfg["spead_dest_port"]
            )
        )
    init_values.update(_parse_init(args.init))
    init_values.update((file_cfg.get("skarab", {}) or {}).get("init", {}) or {})

    if profile is not None:
        log.info("device profile %s: %s, FPG %s (%s)",
                 profile["path"],
                 ", ".join(profile["ips"]) or "no SKARAB listed",
                 profile["fpg_file"] or "-",
                 "upload" if cfg["upload"] else "design already loaded")
        if not profile["spead_enabled"] and cfg["mode"] == "spead":
            log.warning("the device profile disables SPEAD (spead.enabled=false) "
                        "but mode=spead: the board will not emit a stream")
    if cfg["spead_dest_host"] or cfg["spead_dest_port"]:
        log.info("SPEAD destination: %s:%s (written as registers %s/%s)",
                 cfg["spead_dest_host"] or "?",
                 cfg["spead_dest_port"] or "?",
                 device_profile.REG_DEST_IP, device_profile.REG_DEST_PORT)

    controller, source, stream = build_pipeline(cfg)
    stop_event = threading.Event()

    def on_signal(signum, frame):
        stop_event.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    # the unix transport addresses the client by socket path instead of
    # host:port; the stream server interprets ``target_host`` as the path
    target_host = cfg["unix_socket"] or cfg["output_host"]
    target_port = 0 if cfg["transport"] == "unix" else cfg["output_port"]

    flow = AcquisitionFlow(controller, source, stream, log,
                           bitstream=cfg["bitstream"],
                           upload=cfg["upload"],
                           init_values=init_values,
                           color=cfg["color"])
    flow.run(source_port=cfg["source_port"],
             target_host=target_host,
             target_port=target_port,
             duration=cfg["duration"] or None,
             stop_event=stop_event)
    return 0


if __name__ == "__main__":
    sys.exit(main())
