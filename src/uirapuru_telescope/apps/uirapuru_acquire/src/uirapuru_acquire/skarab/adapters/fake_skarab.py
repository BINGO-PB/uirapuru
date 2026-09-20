"""src/uirapuru_telescope/apps/uirapuru_acquire/src/uirapuru_acquire/skarab/adapters/fake_skarab.py

Simulated SKARAB controller and frame source (no hardware required). Used
with ``--simulate`` to exercise the full acquisition path in software.

# BINGO Collaboration
# @BINGO-PB
"""

import time

import numpy

from uirapuru_acquire.frame import pack_frame
from uirapuru_acquire.ports import FrameSource, SkarabController


class FakeSkarabController(SkarabController):
    """A scripted SKARAB board producing synthetic spectra.

    The spectra mimic a drift scan: a smooth bandpass, noise, and a faint
    21-cm-like line that walks across the band as the accumulation advances.
    With ``load`` set to a calibration load (``hot``/``warm``/``cold``) the
    continuum is raised and the line is absent, as for a real load.
    """

    _CALIBRATION_LOADS = ("hot", "warm", "cold")

    def __init__(self, host="fake-skarab", nchannels=1024, load="sky", drift_period=240):
        self.host = host
        self.nchannels = nchannels
        self.load = load
        self._drift_period = max(2, int(drift_period))
        self._rng = numpy.random.RandomState(0)
        self._acc_n = 0
        self._fpg = None
        self._running = False
        self._status = {"acc_cnt": 0, "running": False, "sync_cnt": 0}
        self._properties = {
            "host": host,
            "fpga": "skarab-40gbe",
            "adc_clk_mhz": 3000.0,
            "nchannels": nchannels,
            "bitstream": None,
        }

    def connect(self):
        return True

    def load_fpg(self, bitstream, upload=True):
        self._fpg = bitstream
        self._properties["bitstream"] = bitstream
        self._properties["fpg_uploaded"] = bool(upload)
        self._status["bitstream"] = bitstream

    def set_initial_values(self, **kwargs):
        for key, value in kwargs.items():
            self._status[key] = value
            self._properties[key] = value

    def read_status(self):
        return dict(self._status)

    def read_properties(self):
        return dict(self._properties)

    def read_bram_frame(self, nchannels):
        """Simulated BRAM read: advance the accumulation and return a frame."""
        return self.next_spectrum()

    def start(self):
        self._running = True
        self._status["running"] = True

    def stop(self):
        self._running = False
        self._status["running"] = False

    def next_spectrum(self):
        """Advance the accumulation and return ``(acc_n, spectrum)``.

        The dump is a bandpass + noise, plus a spectral line that drifts
        across the band (``sky`` only): the resulting waterfall shows the
        characteristic diagonal, like a real drift scan.
        """
        self._acc_n += 1
        n = self.nchannels
        x = numpy.arange(n, dtype="f8")
        calibration = self.load in self._CALIBRATION_LOADS
        continuum = 14.0 if calibration else 5.0
        bandpass = continuum + 3.0 * numpy.exp(-0.5 * ((x - n / 2.0) / (n / 3.0)) ** 2)
        spectrum = bandpass + self._rng.normal(0.0, 0.4, n)
        if not calibration:
            phase = (self._acc_n % self._drift_period) / float(self._drift_period)
            centre = n * (0.15 + 0.7 * phase)
            spectrum += 14.0 * numpy.exp(-0.5 * ((x - centre) / (n / 90.0)) ** 2)
        self._status["acc_cnt"] = self._acc_n
        return self._acc_n, spectrum.astype("f4")


class FakeFrameSource(FrameSource):
    """Emits packed frames from a :class:`FakeSkarabController` at a rate."""

    def __init__(self, controller, rate_hz=20.0):
        self._controller = controller
        self._period = 1.0 / rate_hz
        self._next = 0.0

    def open(self, port):
        self._next = time.time()

    def receive(self, timeout):
        if not self._controller._running:
            return None
        now = time.time()
        if now < self._next:
            return None
        self._next = now + self._period
        acc_n, spectrum = self._controller.next_spectrum()
        return pack_frame(acc_n, now, spectrum)

    def close(self):
        pass
