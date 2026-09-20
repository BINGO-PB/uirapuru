#!/usr/bin/env python

# ---------------------------------------------------------------------------
#  inpe_verify.py  --  verificacao headless do inpe_decimation8_1k.py
#
#  O script original (pipelines/python/inpe_decimation8_1k.py, entregue pelo
#  INPE/SARAO junto com o modelo inpe_decimation8_1k_fix.slx) nao roda num
#  terminal remoto: usa raw_input(), matplotlib.pyplot.show() e fitsio. Este
#  harness reproduz EXATAMENTE o mesmo fluxo de acesso ao hardware, na mesma
#  ordem, e troca o final (plot/FITS) por um relatorio de texto/JSON.
#
#  Fluxo do original que e reproduzido aqui:
#    1. conexao na SKARAB e leitura do memory map (sem reprogramar o FPGA)
#    2. descoberta dos Yellow Blocks xps:skarab_adc4x3g_14 (Master primeiro)
#    3. sincronismo ao PPS   (utc_time + sw_pps, linhas 337-350 do original)
#    4. configuracao do ADC  (enable_dout(False) -> configure_skarab_adc ->
#       data mode -> ganhos -> DDCs -> reset -> sync -> enable_dout(True))
#    5. registradores de runtime: acc_len, fft_shift, shift (linhas 507-524)
#       e os pulsos rst_cpoge / cnt_rst
#    6. get_data() (linha 88): acc_cnt + leitura dos BRAMs mem_left_0_0 e
#       mem_left_0_1 (1024 palavras de 32 bits cada), intercalados 512+512
#    7. plot_spectrum() (linha 113): pico, indice e frequencia do pico
#
#  Nada e programado no FPGA: o design que ja esta carregado e o que e lido.
#
#  Uso:
#    ../venvs/casperfpga27/bin/python scripts/inpe_verify.py
#    ../venvs/casperfpga27/bin/python scripts/inpe_verify.py --json
#    ../venvs/casperfpga27/bin/python scripts/inpe_verify.py --no-write
#
#  NOTA IMPORTANTE (diferenca em relacao ao original):
#  o original le as BRAMs com skarab.read(name, 1024*4, 0). Neste SKARAB isso
#  cai no comando de leitura em bloco (BigReadWishbone) da 40GbE, que NAO
#  responde ('retransmit count exceeded, giving up: 30'), e ainda pede 4096
#  bytes quando cada BRAM do design tem 2048 bytes (512 palavras). Aqui a
#  leitura e feita palavra a palavra (use_bulk=False) e com o tamanho real do
#  dispositivo, que e o que funciona no firmware embarcado 3.20.331. Use
#  --probe-bulk para medir/comprovar a indisponibilidade do modo em bloco.
#
#  ACESSO: este design so funciona pelo caminho de 40GbE. O `--ip` pode ser
#  `10.10.20.101` (IP da placa na 40GbE), o que exige rodar o casperfpga na
#  maquina ligada nessa rede (bingo-02). Sem `--fpg` existente no disco, o
#  memory map e lido da propria placa - e essa leitura usa o modo em bloco,
#  que so responde pela 40GbE.
# ---------------------------------------------------------------------------
import argparse
import collections
import json
import logging
import math
import os
import struct
import sys
import time

import casperfpga
from casperfpga import skarab_definitions as sd

# ---------------------------------------------------------------------------
#  constantes copiadas do inpe_decimation8_1k.py (secao "2. SCRIPT CONFIG")
# ---------------------------------------------------------------------------
ADC_YELLOW_BLOCK_TAGS = ("xps:skarab_adc4x3g_14", "xps:skarab_adc4x3g_14_byp")

INPE_ACC_LEN = 366210  # linha 483: --acc_len default
INPE_FFT_SHIFT = 1023  # linha 514
INPE_SHIFT = 0  # linha 524
INPE_RESAMPLER = 0  # linha 84: 0=375 MHz, 1=320 MHz, 2=256 MHz
INPE_BW_MHZ = {0: 375.0, 1: 320.0, 2: 256.0}
INPE_DDC_CENTRE_FREQ_HZ = 1120000000  # linha 306 (padrao do script)
INPE_CHANNEL_GAIN_DB = -6  # linha 265
INPE_DECIMATION = 8  # linha 420: configure_skarab_adc(nyq, 8, resampler)
INPE_NYQUIST_ZONE = sd.FIRST_NYQ_ZONE  # linha 250
INPE_DATA_MODE = sd.ADC_DATA_MODE  # linha 258
INPE_BINS = 1024  # espectro completo (512 palavras por BRAM)
INPE_BINS_PER_BRAM = INPE_BINS // 2
INPE_BRAM_NAMES = ("mem_left_0_0", "mem_left_0_1")  # linhas 91-92
INPE_PULSE_REGISTERS = ("rst_cpoge", "cnt_rst")  # linhas 520-523
INPE_RUNTIME_REGISTERS = (
    ("acc_len", INPE_ACC_LEN),
    ("fft_shift", INPE_FFT_SHIFT),
    ("shift", INPE_SHIFT),
)
INPE_DEFAULT_FPG = (
    "/share/lbarosi/UIRAPURU/pipelines/fpg/uirapuru_decimation8_1k_fix.fpg"
)
INPE_DEFAULT_IP = "192.168.10.254"

LOG = logging.getLogger("inpe_verify")


# ---------------------------------------------------------------------------
#  utilidades
# ---------------------------------------------------------------------------
def connect(ip, timeout, retries):
    """Conecta com retry: o autodetect de transporte do casperfpga e instavel."""
    last = None
    for attempt in range(1, retries + 1):
        try:
            skarab = casperfpga.CasperFpga(ip, timeout=timeout)
            LOG.debug("conectado na tentativa %d", attempt)
            return skarab
        except Exception as exc:
            last = exc
            print(
                "  [aviso] tentativa %d/%d de conexao falhou: %s"
                % (attempt, retries, exc),
                file=sys.stderr,
            )
            time.sleep(1.0)
    raise SystemExit("  [erro] nao foi possivel conectar em %s: %s" % (ip, last))


def discover_adcs(skarab):
    """Yellow Blocks do ADC4x3G, Master primeiro (o original faz o mesmo)."""
    blocks = []
    for name in skarab.memory_devices:
        device = skarab.memory_devices[name]
        info = getattr(device, "device_info", None)
        if not info or info.get("tag") not in ADC_YELLOW_BLOCK_TAGS:
            continue
        blocks.append(
            {
                "name": getattr(device, "name", name),
                "tag": info["tag"],
                "role": getattr(device, "master_slave", None),
                "site": getattr(device, "mezzanine_site", None),
                "i2c": getattr(device, "i2c_interface", None),
                "device": device,
            }
        )
    blocks.sort(key=lambda block: 0 if block["role"] == "Master" else 1)
    return blocks


def probe_adc_i2c(adc):
    """Le a versao do firmware do STM32 do mezanino (0x7E/0x7F).

    O casperfpga devolve int 0 quando o I2C falha, e o erro aparece depois como
    um TypeError opaco - por isso a checagem explicita antes de configurar.
    """
    interface = getattr(adc, "i2c_interface", None)
    detail = collections.OrderedDict(
        [
            ("mezzanine_site", getattr(adc, "mezzanine_site", None)),
            ("i2c_interface", interface),
            ("firmware", None),
            ("erro", None),
        ]
    )
    try:
        transport = adc.parent.transport
        transport.write_i2c(
            interface, sd.STM_I2C_DEVICE_ADDRESS, sd.ADC_FIRMWARE_MAJOR_VERSION_REG
        )
        major = transport.read_i2c(interface, sd.STM_I2C_DEVICE_ADDRESS, 1)
        transport.write_i2c(
            interface, sd.STM_I2C_DEVICE_ADDRESS, sd.ADC_FIRMWARE_MINOR_VERSION_REG
        )
        minor = transport.read_i2c(interface, sd.STM_I2C_DEVICE_ADDRESS, 1)
    except Exception as exc:
        detail["erro"] = "%s: %s" % (type(exc).__name__, exc)
        return False, detail
    if isinstance(major, list) and isinstance(minor, list):
        detail["firmware"] = "%d.%d" % (major[0], minor[0])
        return True, detail
    detail["erro"] = (
        "sem resposta (read_i2c devolveu %r/%r; interface 0 = placa mae, "
        "1..4 = mezaninos 0..3)" % (major, minor)
    )
    return False, detail


def set_pps(skarab, software_pps=False):
    """Sincronismo ao PPS: identico a set_pps() do uirapuru e as linhas 337-350."""
    mask = 0x2 if software_pps else 0x0
    frac_time = time.time() % 1.0
    if frac_time > 0.8:
        time.sleep(1.1 - frac_time)
        frac_time = time.time() % 1.0

    skarab.write_int("utc_time", int(time.time()) + 1)
    skarab.write_int("sw_pps", mask)
    if software_pps:
        time.sleep(1.0 - frac_time)
    skarab.write_int("sw_pps", mask | 0x5)
    if not software_pps:
        time.sleep(1.0)
    skarab.write_int("sw_pps", mask)


def configure_adc(adcs, slaves, force=False):
    """Configuracao do ADC na mesma ordem do inpe_decimation8_1k.py (secao 6)."""
    result = collections.OrderedDict(
        [("configured", False), ("probes", []), ("erro", None), ("yb_type", None)]
    )
    for block in adcs:
        ok, detail = probe_adc_i2c(block["device"])
        detail["name"] = block["name"]
        result["probes"].append(detail)

    silent = [probe for probe in result["probes"] if not probe["firmware"]]
    if silent and not force:
        result["erro"] = (
            "mezanino %s (I2C %s) mudo: configuracao do ADC nao "
            "tentada (use --force-adc para tentar de qualquer forma)"
            % (silent[0]["mezzanine_site"], silent[0]["i2c_interface"])
        )
        return result

    devices = [block["device"] for block in adcs]
    try:
        for adc in devices:
            adc.enable_skarab_adc_dout(False)
        for adc in devices:
            adc.configure_skarab_adc(INPE_NYQUIST_ZONE, INPE_DECIMATION, INPE_RESAMPLER)
        devices[0].sync_skarab_adc(slaves)
        for adc in devices:
            adc.set_skarab_adc_data_mode(INPE_DATA_MODE)
            for channel in range(4):
                adc.set_skarab_adc_channel_gain(channel, INPE_CHANNEL_GAIN_DB)
        result["yb_type"] = getattr(devices[0], "yb_type", None)
        if result["yb_type"] == sd.YB_SKARAB_ADC4X3G_14:
            for adc in devices:
                for channel in range(4):
                    result["actual_ddc_centre_freq"] = adc.configure_skarab_adc_ddcs(
                        channel, INPE_DDC_CENTRE_FREQ_HZ
                    )[0]
        for adc in devices:
            adc.reset_skarab_adc()
        devices[0].sync_skarab_adc(slaves)
        for adc in devices:
            adc.enable_skarab_adc_dout(True)
    except Exception as exc:
        result["erro"] = "%s: %s" % (type(exc).__name__, exc)
        return result
    result["configured"] = True
    return result


def has_register(skarab, name):
    """True quando o registrador existe no design carregado.

    Neste fork `skarab.registers` e um AttributeContainer que NAO implementa
    `in` por chave (o mesmo teste em memory_devices funciona). Mesma logica do
    register_exists() do uirapuru_decimation8_1k.py.
    """
    memory_devices = getattr(skarab, "memory_devices", None)
    if not memory_devices:
        return True
    return name in memory_devices


def install_tolerant_writes(skarab):
    """Escreve as cegas quando a verificacao pos-escrita falha.

    No acesso pela 40GbE as LEITURAS voltam um valor constante (0x000F0000), o
    que faz o casperfpga abortar a escrita com ValueError na verificacao
    pos-escrita. A escrita em si e aceita pela placa: aqui trocamos a excecao
    por um blindwrite do mesmo conteudo, preservando o valor escrito.
    """
    original_write = skarab.write

    def tolerant_write(device_name, data, offset=0, **kwargs):
        try:
            return original_write(device_name, data, offset, **kwargs)
        except Exception as exc:
            LOG.warning(
                "escrita em %s nao passou na verificacao (%s): escrevendo as cegas",
                device_name,
                type(exc).__name__,
            )
            return skarab.blindwrite(device_name, data, offset)

    skarab.write = tolerant_write
    return skarab


def write_runtime_registers(skarab):
    """acc_len/fft_shift/shift e os pulsos rst_cpoge/cnt_rst (linhas 507-524)."""
    written, missing = [], []
    for name, value in INPE_RUNTIME_REGISTERS:
        if has_register(skarab, name):
            skarab.write_int(name, value)
            written.append(name)
        else:
            missing.append(name)
    pulses = []
    for name in INPE_PULSE_REGISTERS:
        if has_register(skarab, name):
            skarab.write_int(name, 1)
            skarab.write_int(name, 0)
            pulses.append(name)
    return written, missing, pulses


def read_register_uint(skarab, name, retries=3):
    """Leitura tolerante de registrador (devolve None se nao existir/ falhar)."""
    if not has_register(skarab, name):
        return None
    for attempt in range(retries):
        try:
            return skarab.read_uint(name)
        except Exception:
            time.sleep(0.2)
    return None


def bram_length(skarab, name):
    """Tamanho em bytes da BRAM, lido do memory map do design."""
    device = skarab.memory_devices.get(name)
    length = getattr(device, "length_bytes", None)
    return length or INPE_BINS_PER_BRAM * 4


def read_bram(skarab, name, retries=3):
    """Le get_data() do original, mas pelo caminho que funciona nesta placa.

    O original pede 4096 bytes com o comando em bloco; aqui lemos 2048 bytes
    (tamanho real da BRAM) palavra a palavra. Ver a nota no topo do arquivo.

    :return: (dados, tamanho_em_bytes, erro)
    """
    length = bram_length(skarab, name)
    errors = []
    for attempt in range(retries):
        try:
            raw = skarab.read(name, length, 0, use_bulk=False)
        except Exception as exc:
            errors.append("%s: %s" % (type(exc).__name__, exc))
            continue
        if raw:
            return raw, length, None
    return None, length, errors[-1] if errors else "leitura vazia"


def probe_bulk_read(skarab, name=INPE_BRAM_NAMES[0], size=8):
    """Testa a leitura em bloco (BigReadWishbone). Custa ~30 s quando falha."""
    try:
        data = skarab.read(name, size, 0, use_bulk=True)
    except Exception as exc:
        LOG.debug("leitura em bloco falhou: %s", exc)
        return False
    return bool(data)


def spectrum_from_brams(skarab, names=INPE_BRAM_NAMES):
    """Intercala as duas BRAMs (512+512 palavras) como o get_data() original."""
    words, errors, sizes = [], {}, []
    for name in names:
        raw, length, error = read_bram(skarab, name)
        sizes.append(length)
        if raw is None:
            errors[name] = error
            words.append(None)
            continue
        words.append(struct.unpack(">%dI" % (length // 4), raw))

    if any(item is None for item in words):
        return None, errors, sizes

    interleaved = []
    for index in range(INPE_BINS_PER_BRAM):
        interleaved.append(words[0][index])
        interleaved.append(words[1][index])
    return interleaved, errors, sizes


def spectrum_report(bins):
    """Pico/indice/frequencia como o plot_spectrum() do original."""
    peak = max(bins)
    index = bins.index(peak)
    bw_mhz = INPE_BW_MHZ[INPE_RESAMPLER]
    offset_mhz = INPE_DDC_CENTRE_FREQ_HZ / 1.0e6
    peak_freq_mhz = (-INPE_BINS / 2.0 + index) * (bw_mhz / INPE_BINS) + offset_mhz
    nonzero = len([value for value in bins if value])
    return collections.OrderedDict(
        [
            ("bins", len(bins)),
            ("nonzero", nonzero),
            ("min", min(bins)),
            ("max", peak),
            ("mean", sum(bins) / float(len(bins))),
            ("peak_bin", index),
            ("peak_freq_mhz", round(peak_freq_mhz, 2)),
            ("peak_power_db", round(10.0 * math.log10(peak), 2) if peak > 0 else None),
        ]
    )


# ---------------------------------------------------------------------------
#  relatorio
# ---------------------------------------------------------------------------
def print_report(report):
    print("  =====================================================================")
    print("  inpe_decimation8_1k -- verificacao headless (design ja carregado)")
    print("  =====================================================================")
    print("  SKARAB.............. %s" % report["ip"])
    print("  memory map.......... %s" % report["fpg"])
    print("  fonte de clock...... %s" % report["clock_source"])
    print(
        "  ADC Yellow Blocks... %s"
        % (
            ", ".join(
                "%s (site %s, %s, I2C %s)"
                % (block["name"], block["site"], block["role"], block["i2c"])
                for block in report["adcs"]
            )
            or "nenhum"
        )
    )
    print("  PPS................. %s" % report["pps"])
    print(
        "  registradores....... %s%s"
        % (
            ", ".join(report["registers_written"]) or "nenhum",
            ("  (ausentes: %s)" % ", ".join(report["registers_missing"]))
            if report["registers_missing"]
            else "",
        )
    )
    print("  pulsos.............. %s" % (", ".join(report["pulses"]) or "nenhum"))
    print("  ---------------------------------------------------------------------")
    print("  ADC")
    for probe in report["adc"]["probes"]:
        print(
            "    mezanino %s (I2C %s): %s"
            % (
                probe["mezzanine_site"],
                probe["i2c_interface"],
                ("firmware %s" % probe["firmware"])
                if probe["firmware"]
                else probe["erro"],
            )
        )
    print("    configurado....... %s" % report["adc"]["configured"])
    if report["adc"]["erro"]:
        print("    motivo............ %s" % report["adc"]["erro"])
    print("  ---------------------------------------------------------------------")
    print("  AQUISICAO")
    print(
        "    acc_cnt........... %s -> %s  (%s)"
        % (
            report["stream"]["first"],
            report["stream"]["second"],
            "AVANCOU" if report["stream"]["running"] else "PARADO",
        )
    )
    if report["adc_sum_sq"]:
        print(
            "    adc_sum_sq*....... %s"
            % ", ".join("%s=%s" % item for item in report["adc_sum_sq"].items())
        )
    if report["spectrum"]:
        spectrum = report["spectrum"]
        print(
            "    BRAMs............. %s bins, %s nao nulos, min=%s max=%s media=%.3f"
            % (
                spectrum["bins"],
                spectrum["nonzero"],
                spectrum["min"],
                spectrum["max"],
                spectrum["mean"],
            )
        )
        print(
            "    leitura........... %s (palavra a palavra; bloco indisponivel)"
            % ", ".join("%s bytes" % size for size in report["bram_bytes"])
        )
        print(
            "    pico.............. bin %s   %.2f MHz   %s dB"
            % (
                spectrum["peak_bin"],
                spectrum["peak_freq_mhz"],
                spectrum["peak_power_db"],
            )
        )
    else:
        print("    BRAMs............. FALHA: %s" % report["spectrum_error"])
    print("  ---------------------------------------------------------------------")
    print("  VEREDITO........... %s" % report["verdict"])
    print("  =====================================================================")


def build_verdict(report):
    if report["spectrum"] and report["spectrum"]["nonzero"]:
        return (
            "AQUISICAO ATIVA: BRAMs com dados (pico em %.2f MHz)"
            % report["spectrum"]["peak_freq_mhz"]
        )
    if report["stream"]["running"]:
        return "contador avancando, mas BRAMs vazias: acumulacao sem dados uteis"
    if not report["adc"]["configured"]:
        return (
            "SEM AQUISICAO: o ADC nao foi configurado (%s). Com clk_src=%s o "
            "IP do usuario depende do clock do ADC, entao acc_cnt fica parado."
            % (report["adc"]["erro"], report["clock_source"])
        )
    return (
        "SEM AQUISICAO: ADC configurado mas acc_cnt parado - confira clock/PLL "
        "do ADC e o sincronismo de PPS"
    )


# ---------------------------------------------------------------------------
#  principal
# ---------------------------------------------------------------------------
def build_arg_parser():
    parser = argparse.ArgumentParser(
        description="Verificacao headless do inpe_decimation8_1k.py "
        "(le o design ja carregado, nunca programa o FPGA)"
    )
    parser.add_argument(
        "--ip",
        default=INPE_DEFAULT_IP,
        help="IP da SKARAB (default: %s)" % INPE_DEFAULT_IP,
    )
    parser.add_argument(
        "--fpg",
        default=INPE_DEFAULT_FPG,
        help=".fpg usado apenas para ler o memory map (default: o do projeto)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=1.0,
        help="timeout por requisicao (default: 1.0 s)",
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=5,
        help="tentativas de conexao/leitura (default: 5)",
    )
    parser.add_argument(
        "--settle",
        type=float,
        default=1.0,
        help="intervalo entre as duas leituras de acc_cnt (default: 1.0 s)",
    )
    parser.add_argument(
        "--no-pps",
        action="store_true",
        help="nao sincronizar ao PPS (nao escreve utc_time/sw_pps)",
    )
    parser.add_argument(
        "--no-write",
        action="store_true",
        help="somente leitura: nao escreve registradores nem pulsos",
    )
    parser.add_argument(
        "--force-adc",
        action="store_true",
        help="tenta configurar o ADC mesmo com o I2C mudo",
    )
    parser.add_argument(
        "--tolerant-writes",
        action="store_true",
        help="escreve mesmo quando a verificacao pos-escrita falha "
        "(leituras dessincronizadas, como no acesso pela 40GbE)",
    )
    parser.add_argument(
        "--probe-bulk",
        action="store_true",
        help="testa a leitura em bloco (BigReadWishbone) e informa se existe",
    )
    parser.add_argument("--json", action="store_true", help="relatorio final em JSON")
    parser.add_argument(
        "--log-level",
        default="WARNING",
        help="DEBUG | INFO | WARNING | ERROR (default: WARNING)",
    )
    return parser


def main(argv=None):
    args = build_arg_parser().parse_args(argv)
    logging.basicConfig(
        stream=sys.stderr,
        level=getattr(logging, args.log_level.upper()),
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("casperfpga").setLevel(logging.ERROR)
    logging.getLogger("tftpy").setLevel(logging.ERROR)

    report = collections.OrderedDict(
        [
            ("script", "inpe_verify"),
            ("ip", args.ip),
            ("fpg", args.fpg),
            ("clock_source", None),
            ("adcs", []),
            ("pps", "nao sincronizado"),
            ("registers_written", []),
            ("registers_missing", []),
            ("pulses", []),
            (
                "adc",
                collections.OrderedDict(
                    [("probes", []), ("configured", False), ("erro", None)]
                ),
            ),
            ("adc_sum_sq", collections.OrderedDict()),
            (
                "stream",
                collections.OrderedDict(
                    [("first", None), ("second", None), ("running", False)]
                ),
            ),
            ("bram_bytes", []),
            ("spectrum", None),
            ("spectrum_error", None),
            ("verdict", None),
        ]
    )

    skarab = connect(args.ip, args.timeout, args.retries)
    if args.tolerant_writes:
        install_tolerant_writes(skarab)
    # get_system_information() apenas le o memory map: nao reprograma o FPGA
    if args.fpg and os.path.exists(args.fpg):
        skarab.get_system_information(args.fpg)
    else:
        # sem arquivo local: le o memory map do design EM EXECUCAO na placa
        # (a leitura em bloco so responde pelo caminho de 40GbE)
        LOG.info("sem %s no disco: lendo o memory map da propria placa", args.fpg)
        skarab.get_system_information()
        report["fpg"] = "placa %s (memory map do design em execucao)" % args.ip
    report["clock_source"] = (skarab.system_info or {}).get("clk_src")

    blocks = discover_adcs(skarab)
    if not blocks:
        raise SystemExit(
            "  [erro] nenhum Yellow Block de ADC (%s) no design"
            % ", ".join(ADC_YELLOW_BLOCK_TAGS)
        )
    report["adcs"] = [
        {
            "name": block["name"],
            "tag": block["tag"],
            "site": block["site"],
            "role": block["role"],
            "i2c": block["i2c"],
        }
        for block in blocks
    ]
    devices = [block["device"] for block in blocks]

    if not args.no_pps:
        set_pps(skarab, software_pps=False)
        report["pps"] = "sincronizado (utc_time + sw_pps, PPS de hardware)"
    if not args.no_write:
        written, missing, pulses = write_runtime_registers(skarab)
        report["registers_written"], report["registers_missing"] = written, missing
        report["pulses"] = pulses

    adc_result = configure_adc(blocks, devices[1:], force=args.force_adc)
    if args.no_write:
        adc_result["configured"] = False
        adc_result["erro"] = "ADC nao configurado (--no-write)"
    report["adc"] = {key: adc_result[key] for key in ("probes", "configured", "erro")}

    first = read_register_uint(skarab, "acc_cnt", args.retries)
    time.sleep(args.settle)
    second = read_register_uint(skarab, "acc_cnt", args.retries)
    report["stream"]["first"] = first
    report["stream"]["second"] = second
    report["stream"]["running"] = bool(
        first is not None and second is not None and first != second
    )

    for name in ("adc_sum_sq0", "adc_sum_sq1", "adc_sum_sq2", "adc_sum_sq3", "ovf"):
        value = read_register_uint(skarab, name, args.retries)
        if value is not None:
            report["adc_sum_sq"][name] = value

    bins, errors, sizes = spectrum_from_brams(skarab, INPE_BRAM_NAMES)
    report["bram_bytes"] = sizes
    if bins is None:
        report["spectrum_error"] = "; ".join(
            "%s (%s)" % (name, error) for name, error in errors.items()
        )
    else:
        report["spectrum"] = spectrum_report(bins)

    if args.probe_bulk:
        report["bulk_read_available"] = probe_bulk_read(skarab)
        print(
            "  [bulk] leitura em bloco de 8 bytes: %s"
            % ("OK" if report["bulk_read_available"] else "INDISPONIVEL"),
            file=sys.stderr,
        )

    report["verdict"] = build_verdict(report)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print_report(report)
    return 0 if report["stream"]["running"] else 1


if __name__ == "__main__":
    sys.exit(main())
