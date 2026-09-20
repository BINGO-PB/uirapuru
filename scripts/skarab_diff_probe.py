#!/usr/bin/env python
# ---------------------------------------------------------------------------
#  skarab_diff_probe.py -- sonda A/B do mesmo SKARAB por caminhos diferentes
#
#  Compara as MESMAS leituras feitas pelo IP de controle (1GbE, 192.168.10.254)
#  e pelo IP de dados (40GbE, 10.10.20.101). Serve para responder:
#    - os registradores do design respondem igual pelos dois caminhos?
#    - a leitura em bloco (BigReadWishbone) so responde pela 40GbE?
#    - a escrita e verificavel?
#    - os mezaninos ADC respondem no I2C pelos dois caminhos?
#
#  Nao reprograma o FPGA: so le e faz um ciclo de escrita/restauracao em acc_len.
#
#  Uso:
#    python skarab_diff_probe.py --ip 192.168.10.254 --fpg /caminho/design.fpg
#    python skarab_diff_probe.py --ip 10.10.20.101    --fpg /caminho/design.fpg
# ---------------------------------------------------------------------------

import argparse
import logging
import sys
import time

import casperfpga
from casperfpga import skarab_definitions as sd

DESIGN_REGISTERS = ("acc_cnt", "acc_len", "fft_shift", "shift", "cnt_rst1", "ovf")
BOARD_REGISTERS = (
    "sys_board_id",
    "sys_rev",
    "sys_rev_rcs",
    "sys_scratchpad",
    "sys_clkcounter",
)
I2C_INTERFACES = (1, 2, 4)


def connect(ip, timeout=2.0, retries=5):
    last = None
    for attempt in range(retries):
        try:
            return casperfpga.CasperFpga(ip, timeout=timeout)
        except Exception as exc:
            last = exc
            time.sleep(0.5)
    raise SystemExit("  [erro] sem conexao em %s: %s" % (ip, last))


def read_reg(skarab, name, retries=2):
    if name not in skarab.memory_devices:
        return "ausente"
    for attempt in range(retries):
        try:
            return skarab.read_uint(name)
        except Exception as exc:
            last = "%s: %s" % (type(exc).__name__, str(exc)[:48])
            time.sleep(0.2)
    return last


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Sonda A/B do mesmo SKARAB pelos caminhos de 1GbE e 40GbE"
    )
    parser.add_argument("--ip", required=True)
    parser.add_argument("--fpg", required=True)
    parser.add_argument("--timeout", type=float, default=2.0)
    args = parser.parse_args(argv)

    logging.getLogger("casperfpga").setLevel(logging.ERROR)
    logging.getLogger("tftpy").setLevel(logging.ERROR)

    skarab = connect(args.ip, args.timeout)
    skarab.get_system_information(args.fpg)
    print("  ==================================================================")
    print(
        "  SKARAB %s   (%d dispositivos, clk_src=%s)"
        % (
            skarab.host,
            len(skarab.memory_devices),
            (skarab.system_info or {}).get("clk_src"),
        )
    )
    print("  ==================================================================")

    print("  -- registradores do design --")
    for name in DESIGN_REGISTERS:
        print("    %-14s = %s" % (name, read_reg(skarab, name)))

    print("  -- registradores de placa (constantes) --")
    for name in BOARD_REGISTERS:
        print("    %-14s = %s" % (name, read_reg(skarab, name)))

    print("  -- acc_cnt em 4 leituras (1 s entre elas) --")
    series = []
    for _ in range(4):
        series.append(read_reg(skarab, "acc_cnt"))
        time.sleep(1.0)
    print(
        "    %s  -> %s"
        % (series, "AVANCA" if len(set(map(str, series))) > 1 else "CONSTANTE")
    )

    print("  -- escrita/leitura de acc_len (ciclo seguro) --")
    original = read_reg(skarab, "acc_len")
    print("    antes............ %s" % original)
    try:
        skarab.write_int("acc_len", 123456)
        time.sleep(0.3)
        print("    escreveu 123456.. %s" % read_reg(skarab, "acc_len"))
    except Exception as exc:
        print("    escrita falhou... %s: %s" % (type(exc).__name__, str(exc)[:48]))
    try:
        if isinstance(original, (int, long)):
            skarab.write_int("acc_len", original)
        print("    restaurado....... %s" % read_reg(skarab, "acc_len"))
    except Exception as exc:
        print("    restauracao falhou %s" % str(exc)[:48])

    print("  -- memoria (BRAM mem_left_0_0) --")
    for label, kwargs in (
        ("palavra a palavra", {"use_bulk": False}),
        ("em bloco", {"use_bulk": True}),
    ):
        started = time.time()
        try:
            raw = skarab.read("mem_left_0_0", 2048, 0, **kwargs)
            nonzero = len([byte for byte in raw if byte != "\x00"])
            print(
                "    %-18s OK   %5.2fs  %d B, %d bytes nao nulos"
                % (label, time.time() - started, len(raw), nonzero)
            )
        except Exception as exc:
            print(
                "    %-18s ERRO %5.2fs  %s"
                % (label, time.time() - started, str(exc)[:60])
            )

    print("  -- I2C dos mezaninos (firmware 0x7E/0x7F) --")
    transport = skarab.transport
    for interface in I2C_INTERFACES:
        try:
            transport.write_i2c(
                interface, sd.STM_I2C_DEVICE_ADDRESS, sd.ADC_FIRMWARE_MAJOR_VERSION_REG
            )
            major = transport.read_i2c(interface, sd.STM_I2C_DEVICE_ADDRESS, 1)
            transport.write_i2c(
                interface, sd.STM_I2C_DEVICE_ADDRESS, sd.ADC_FIRMWARE_MINOR_VERSION_REG
            )
            minor = transport.read_i2c(interface, sd.STM_I2C_DEVICE_ADDRESS, 1)
        except Exception as exc:
            print("    i2c %d -> ERRO %s" % (interface, type(exc).__name__))
            continue
        if isinstance(major, list) and isinstance(minor, list):
            print("    i2c %d -> firmware %d.%d" % (interface, major[0], minor[0]))
        else:
            print("    i2c %d -> sem resposta (%r/%r)" % (interface, major, minor))

    print("  -- links de ethernet (registrador 0xC) --")
    try:
        print("    0x%08X" % transport.read_board_reg(sd.C_RD_ETH_IF_LINK_UP_ADDR))
    except Exception as exc:
        print("    ERRO %s" % str(exc)[:60])
    return 0


if __name__ == "__main__":
    sys.exit(main())
