"""src/uirapuru_telescope/apps/uirapuru_acquire/src/uirapuru_acquire/skarab/application/acquire.py

The acquisition flow: connect to the SKARAB, load the FPG, apply initial
values, report status/properties, then stream data frames to the recording
client until stopped (signal or duration).

Depends only on the duck-typed ports in :mod:`uirapuru_acquire.ports`; the
concrete adapters (real casperfpga or simulated) are selected at the CLI.

# BINGO Collaboration
# @BINGO-PB
"""

import time

from uirapuru_acquire.skarab import ansi

_POLL = 0.05


class AcquisitionFlow(object):
    """Runs a single acquisition session against a SKARAB controller."""

    def __init__(self, controller, source, stream, logger,
                 bitstream=None, upload=True, init_values=None, color=True):
        self._controller = controller
        self._source = source
        self._stream = stream
        self._logger = logger
        self._bitstream = bitstream
        self._upload = bool(upload)
        self._init_values = dict(init_values or {})
        self._color = color
        self.sent = 0

    def run(self, source_port=None, target_host=None, target_port=None,
            duration=None, stop_event=None):
        """Execute the acquisition; return the number of frames streamed."""
        self._logger.info("connecting to SKARAB controller...")
        self._controller.connect()

        if self._bitstream:
            if self._upload:
                self._logger.info("loading FPG %s", self._bitstream)
            else:
                self._logger.info(
                    "not reprogramming the board; reading the design already "
                    "loaded (%s)", self._bitstream)
            self._controller.load_fpg(self._bitstream, upload=self._upload)

        if self._init_values:
            self._logger.info("setting initial values: %s", self._init_values)
            self._controller.set_initial_values(**self._init_values)

        properties = self._controller.read_properties()
        status = self._controller.read_status()
        self._report(properties, status)

        if self._source is not None:
            self._source.open(source_port)
        if self._stream is not None:
            self._stream.open(target_host, target_port)

        self._controller.start()
        if self._source is None:
            # real board in SPEAD mode: the data never passes through here
            self._logger.info("acquisition started; the board streams SPEAD itself")
        else:
            self._logger.info("acquisition started; streaming to %s:%s",
                              target_host, target_port)

        deadline = None
        if duration:
            deadline = time.time() + duration
        try:
            while True:
                if stop_event is not None and stop_event.is_set():
                    break
                if deadline is not None and time.time() >= deadline:
                    break
                if self._source is None:
                    time.sleep(_POLL)
                    continue
                frame = self._source.receive(_POLL)
                if frame is not None:
                    self._stream.send(frame)
                    self.sent += 1
        finally:
            self._controller.stop()
            if self._stream is not None:
                self._stream.close()
            if self._source is not None:
                self._source.close()
            self._logger.info("acquisition stopped; %d frames streamed", self.sent)
        return self.sent

    def _report(self, properties, status):
        print(ansi.banner("SKARAB properties", self._color))
        for key in sorted(properties):
            print(ansi.key_value(key, properties[key], self._color))
        print(ansi.banner("SKARAB status", self._color))
        for key in sorted(status):
            print(ansi.key_value(key, status[key], self._color))
