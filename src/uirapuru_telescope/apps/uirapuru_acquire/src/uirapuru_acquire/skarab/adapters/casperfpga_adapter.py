"""src/uirapuru_telescope/apps/uirapuru_acquire/src/uirapuru_acquire/skarab/adapters/casperfpga_adapter.py

Real SKARAB controller adapter built on the CASPER ``casperfpga`` library.
``casperfpga`` is imported lazily so the package is importable (and testable)
on machines without the CASPER toolchain; it is only exercised on the
SKARAB acquisition machine (conda Python 2.7 environment).

# BINGO Collaboration
# @BINGO-PB
"""

import struct

import numpy

from uirapuru_acquire.ports import SkarabController


class CasperfpgaSkarabController(SkarabController):
    """Controls a SKARAB board through ``casperfpga``."""

    def __init__(self, host, bitstream=None, logger=None):
        self._host = host
        self._bitstream = bitstream
        self._fpga = None
        self._logger = logger

    def connect(self):
        import casperfpga

        self._fpga = casperfpga.CasperFpga(self._host)

    def load_fpg(self, bitstream, upload=True):
        bitstream = bitstream or self._bitstream
        if self._fpga is None:
            self.connect()
        if upload:
            self._fpga.upload_to_ram_and_program(bitstream)
        else:
            # drive the design already loaded on the board: read its memory map
            # so the register names resolve (device profile fpg.upload=false)
            self._fpga.get_system_information(bitstream)

    def set_initial_values(self, **kwargs):
        for name, value in kwargs.items():
            if hasattr(self._fpga, "write_int"):
                self._fpga.write_int(name, int(value))

    def read_status(self):
        status = {}
        for name in ("acc_cnt", "sync_cnt", "adc_status", "running"):
            try:
                status[name] = self._fpga.read_uint(name)
            except Exception:
                status[name] = None
        return status

    def read_properties(self):
        properties = {"host": self._host, "bitstream": self._bitstream}
        try:
            if self._fpga is not None and hasattr(self._fpga, "estimate_fpga_clock"):
                properties["fpga_clk_mhz"] = self._fpga.estimate_fpga_clock()
        except Exception:
            pass
        return properties

    def read_bram_frame(self, nchannels):
        """Read one spectrum from the SKARAB BRAM registers (poll mode).

        Mirrors the PERALEX-derived controller script
        (``Observations/Uirapuru_24h_31082026/uirapuru_decimation8_1k.py``):
        read the accumulation counter and the two interleaved left-channel
        memories.

        Divergence worth knowing about: that script applies
        ``np.fft.fftshift(samples[::-1])`` after the interleave (its
        ``capture.fftshift`` option, on by default) and reads as many words as
        each block actually holds, whereas this adapter returns the plain
        interleaved order and assumes exactly ``nchannels // 2`` words per
        block. Recorded spectra from the ``bram`` path are therefore in a
        different frequency order than the ones the controller script reports.
        """
        acc_n = self._fpga.read_uint("acc_cnt")
        half = int(nchannels) // 2
        a1 = struct.unpack(">%dL" % half, self._fpga.read("mem_left_0_0", half * 4, 0))
        a2 = struct.unpack(">%dL" % half, self._fpga.read("mem_left_0_1", half * 4, 0))
        interleaved = []
        for index in range(half):
            interleaved.append(a1[index])
            interleaved.append(a2[index])
        return acc_n, numpy.asarray(interleaved, dtype=numpy.float)

    def start(self):
        if hasattr(self._fpga, "write_int"):
            self._fpga.write_int("start", 1)

    def stop(self):
        if hasattr(self._fpga, "write_int"):
            self._fpga.write_int("start", 0)
