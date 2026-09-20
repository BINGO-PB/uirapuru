"""src/uirapuru_telescope/apps/uirapuru_acquire/src/uirapuru_acquire/skarab/application/factory.py

Composition root for the SKARAB-side pipeline: builds the ``(controller,
frame source, stream server)`` triple by dependency injection from the
resolved configuration.

The two acquisition modes differ in who produces the stream:

- ``bram``: the controller polls the BRAM registers and streams ``URPU``
frames straight to the recording client;
- ``spead``: the board emits the INAF SPEAD stream itself, so on real
  hardware the controller has **no local source and no local stream** — it
  only configures the board and stays up (``--simulate`` swaps in
  :class:`SpeadStreamServer` so the fake board produces real SPEAD).

# BINGO Collaboration
# @BINGO-PB
"""

from uirapuru_acquire.skarab.adapters.bram_source import BramFrameSource
from uirapuru_acquire.skarab.adapters.casperfpga_adapter import CasperfpgaSkarabController
from uirapuru_acquire.skarab.adapters.fake_skarab import FakeFrameSource, FakeSkarabController
from uirapuru_acquire.skarab.adapters.spead_stream_server import SpeadStreamServer
from uirapuru_acquire.udp_stream_server import UdpStreamServer
from uirapuru_acquire.unix_stream_server import UnixStreamServer


def build_pipeline(cfg):
    """Return ``(controller, source, stream)`` for a resolved config dict.

    ``cfg`` keys used: ``simulate``, ``skarab_host``, ``bitstream``,
    ``nchannels``, ``n_pols``, ``rate_hz``, ``mode`` (``bram`` or ``spead``),
    ``stream`` (``spead``/``urpu``; empty derives it from ``mode``) and
    ``transport`` (``udp`` or ``unix``).
    """
    simulate = cfg.get("simulate", False)
    nchannels = cfg.get("nchannels", 1024)

    if simulate:
        controller = FakeSkarabController(
            host=cfg.get("skarab_host", "fake-skarab"),
            nchannels=nchannels,
            load=cfg.get("load", "sky"),
        )
    else:
        controller = CasperfpgaSkarabController(
            cfg.get("skarab_host", "10.0.0.3"), bitstream=cfg.get("bitstream") or None
        )

    mode = cfg.get("mode", "spead")
    if mode == "bram":
        source = BramFrameSource(controller, nchannels=nchannels)
    elif mode == "spead":
        # simulated board: the fake controller feeds the SPEAD emitter;
        # real board: the data never passes through this process
        source = (
            FakeFrameSource(controller, rate_hz=cfg.get("rate_hz", 20.0)) if simulate else None
        )
    else:
        raise ValueError("unknown acquisition mode %r (use 'bram' or 'spead')" % (mode,))

    stream_kind = cfg.get("stream") or ("spead" if mode == "spead" else "urpu")
    if stream_kind == "spead":
        if not simulate:
            return controller, None, None
        stream = SpeadStreamServer(
            nchannels=nchannels,
            n_pols=cfg.get("n_pols", 2),
            centre_freq=cfg.get("centre_freq", 0),
            integration_time=cfg.get("integration_time", 1),
        )
    elif stream_kind == "urpu":
        transport = cfg.get("transport", "udp")
        if transport == "unix":
            stream = UnixStreamServer()
        elif transport == "udp":
            stream = UdpStreamServer()
        else:
            raise ValueError("unknown transport %r (use 'udp' or 'unix')" % (transport,))
    else:
        raise ValueError("unknown stream %r (use 'spead' or 'urpu')" % (stream_kind,))

    return controller, source, stream
