#!/usr/bin/env python2.7
"""UIRAPURU/pipelines/python/uirapuru_decimation8_1k.py

Configura uma (ou mais) SKARAB para a operacao de espectrometro do UIRAPURU.
Tem tres acoes mutuamente exclusivas (--acquire e o padrao):

    --acquire   configura a placa e enuncia o stream UDP:
                    1. programa o FPG (ou so le o memory map, se upload = false);
                    2. configura as placas ADC4x3G (modo, ganhos, DDC, sincronismo);
                    3. sincroniza os contadores UTC ao PPS;
                    4. aponta o destino do stream SPEAD (dest_ip/dest_port);
                    5. aplica os registradores de runtime e os pulsos de reset.
    --stop      encerra a operacao: desabilita a saida de dados dos ADCs e aplica
                a secao `stop` do payload (registradores/pulsos). Nao reprograma.
    --stats     ping de informacoes, somente leitura: identidade da placa, links
                de rede (1GbE/40GbE), design em execucao e contadores.

--stop e --stats trabalham sobre o design que JA esta na placa e nunca
reprogramam o FPGA: o memory map e lido da propria placa quando ela o fornece
(caso do SKARAB, que guarda o .fpg na flash) e, se nao fornecer, de `fpg.file`
(o campo design.memory_map do JSON diz qual foi usado).

O script NAO le dados: nenhuma leitura de BRAM, nenhum processamento local
(interleave/fftshift/FFT). Quem emite o stream e o proprio firmware (40GbE);
quem recebe, grava e persiste e a rotina de controle do SDHDF (cliente UDP +
scheduler). Aqui so se enuncia o caminho de dados: escrever o destino UDP
(dest_ip/dest_port) no design e conferir se o contador de acumulacao avanca.

Contrato de execucao (rotina de controle / scheduler)
-----------------------------------------------------
    entrada  --payload ARQ|-   payload JSON ou YAML; '-' le de stdin
    stdout   um objeto JSON com o resultado (tambem quando falha)
    stderr   log humano, com timestamp
    saida    0 = ok | 1 = falha na execucao | 2 = uso/configuracao invalida

O JSON tem: script, action (acquire|stop|stats), mode, status, error, exit_code,
started_utc, finished_utc, duration_s, payload, payload_sha256;
skarab{ips,fpg_file,fpg_uploaded}; adc{config efetiva + yb_type, clock_source,
actual_ddc_centre_freq}; spead{enabled,destinations}; registers{applied,skipped};
pulses{applied,skipped}; stream{register,checked,first,second,running};
yellow_blocks; warnings[].  Em --stop: adc_output_disabled, memory_map.
Em --stats: board{host, embedded_software_version, ethernet_links{one_gbe_link_up,
fortygbe_links_up[], one_gbe_compiled_in, fortygbe_compiled_in[], raw}},
design{clock_source, bitstream_md5, build_date, memory_devices, memory_map,
adc_yellow_blocks[], adc_yellow_block_type}.  (O clk_rate nao e exposto pelo
casperfpga: use o valor do YAML gerado por `make pipeline_doc`.)

Uso
---
    python uirapuru_decimation8_1k.py --payload req.json   # payload do SDHDF
    cat req.json | python uirapuru_decimation8_1k.py --payload -
    python uirapuru_decimation8_1k.py --stats --skarab 192.168.10.254
    python uirapuru_decimation8_1k.py --stop  --skarab 192.168.10.254
    python uirapuru_decimation8_1k.py --dry-run             # valida sem hardware
    python uirapuru_decimation8_1k.py --print-config        # config efetiva (YAML)

Precedencia: **defaults do codigo < payload < argumentos da CLI**.

Convencao do arquivo
--------------------
ASCII puro de proposito: o Python 2.7 exige declaracao de encoding (PEP 263)
quando ha caracteres nao-ASCII, e formatadores automaticos removem essa linha ao
salvar, quebrando o script com `SyntaxError: Non-ASCII character`. Os textos com
acento ficam nos arquivos de dados (YAML/Markdown do pipeline).

Historico e creditos
--------------------
Adaptado por Mathews Chirindo - SARAO, com autorizacao da PERALEX ELECTRONICS
(PTY) LTD (copyright (c) 2021, cedido aos clientes onde contratado). Nesta
revisao o script virou configurador + enunciador do stream UDP, com resultado
JSON para a rotina de controle.

# BINGO Collaboration
# @BINGO-PB
"""

import argparse
import collections
import copy
import hashlib
import json
import logging
import os
import sys
import time

import casperfpga
from casperfpga import skarab_definitions as sd

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

LOG = logging.getLogger("uirapuru.decimation8_1k")


class PayloadError(Exception):
    """Payload/configuracao invalida -> saida 2 (erro de uso, nao de hardware)."""


class OrderedLoader(yaml.SafeLoader if yaml else object):
    """Loader que preserva a ordem das chaves do YAML (o dict do py2.7 nao preserva)."""


def _construct_ordered_mapping(loader, node):
    loader.flatten_mapping(node)
    return collections.OrderedDict(loader.construct_pairs(node))


if yaml:
    OrderedLoader.add_constructor(
        yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_ordered_mapping
    )
    # o dumper do PyYAML nao conhece OrderedDict: representa como mapa comum
    yaml.SafeDumper.add_representer(
        collections.OrderedDict,
        lambda dumper, data: dumper.represent_dict(list(data.items())),
    )


def ordered(value):
    """Converte dicts/listas em estruturas ordenadas (ordem previsivel no dump)."""
    if isinstance(value, dict):
        return collections.OrderedDict(
            (key, ordered(item)) for key, item in value.items()
        )
    if isinstance(value, list):
        return [ordered(item) for item in value]
    return value


def utc_now():
    """Timestamp ISO-8601 em UTC (mesmo formato em todo o JSON de saida)."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# --------------------------------------------------------------------------- #
#  Constantes de dominio                                                       #
# --------------------------------------------------------------------------- #
ADC_YELLOW_BLOCK_TAGS = ("xps:skarab_adc4x3g_14", "xps:skarab_adc4x3g_14_byp")
NYQUIST_ZONES = {"first": sd.FIRST_NYQ_ZONE, "second": sd.SECOND_NYQ_ZONE}
DATA_MODES = {"adc": sd.ADC_DATA_MODE, "ramp": sd.RAMP_DATA_MODE}
GAIN_LIMITS_DB = (-6, 15)
# larguras de banda de saida (MHz) conforme o reamostrador escolhido no FPGA
RESAMPLER_BANDWIDTHS_MHZ = (375.0, 320.0, 256.0)
MAX_CHANNELS = 4

CONFIG_SUFFIX = ".config.yaml"
SCRIPT_NAME = os.path.splitext(os.path.basename(os.path.abspath(__file__)))[0]

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2

# Acoes, mutuamente exclusivas na CLI (--acquire e o comportamento padrao)
ACTION_ACQUIRE = "acquire"
ACTION_STOP = "stop"
ACTION_STATS = "stats"
ACTIONS = (ACTION_ACQUIRE, ACTION_STOP, ACTION_STATS)

DEFAULT_CONFIG = collections.OrderedDict(
    [
        (
            "skarab",
            collections.OrderedDict(
                [
                    ("ips", []),  # Master primeiro, depois os slaves
                    ("timeout", 1.0),
                    ("retries", 3),
                ]
            ),
        ),
        (
            "fpg",
            collections.OrderedDict(
                [
                    ("file", ""),  # caminho do .fpg do design
                    ("upload", True),  # False = apenas get_system_information()
                ]
            ),
        ),
        (
            "adc",
            collections.OrderedDict(
                [
                    # false = nao tocar no ADC (nenhum acesso I2C): serve para validar o
                    # caminho de dados/UDP com a placa sem ADC respondendo
                    ("configure", True),
                    ("nyquist_zone", "first"),  # first | second
                    ("data_mode", "adc"),  # adc | ramp
                    ("channels_gain", [-6, -6, -6, -6]),
                    ("ddc_centre_freq_hz", 1120000000),
                    ("decimation_rate", 8),
                    ("resampler", 0),  # 0=375 MHz, 1=320 MHz, 2=256 MHz
                    ("software_pps", False),
                ]
            ),
        ),
        (
            "spead",
            collections.OrderedDict(
                [
                    # O firmware emite o stream; aqui so apontamos o destino UDP.
                    ("enabled", True),
                    (
                        "registers",
                        collections.OrderedDict(
                            [
                                (
                                    "dest_ip",
                                    None,
                                ),  # ex.: '192.168.10.100' (None = nao escrever)
                                ("dest_port", None),  # ex.: 8512
                            ]
                        ),
                    ),
                ]
            ),
        ),
        (
            "registers",
            collections.OrderedDict(
                [  # valores de runtime
                    ("acc_len", 366210),
                    ("fft_shift", 1023),
                    ("shift", 0),
                ]
            ),
        ),
        (
            "pulse_registers",
            [  # escrita 1 seguida de 0
                "rst_cpoge",
                "cnt_rst",
            ],
        ),
        (
            "stream",
            collections.OrderedDict(
                [
                    # checagem barata de que o design esta acumulando (nao le BRAM)
                    ("verify", True),
                    ("acc_counter", "acc_cnt"),
                    ("settle_s", 0.3),
                ]
            ),
        ),
        (
            "stop",
            collections.OrderedDict(
                [
                    # --stop desabilita a saida de dados dos ADCs (parada minima). O payload
                    # pode acrescentar registradores e pulsos aplicados nesse momento.
                    ("registers", collections.OrderedDict()),
                    ("pulse_registers", []),
                ]
            ),
        ),
        (
            "runtime",
            collections.OrderedDict(
                [
                    ("log_level", "INFO"),
                ]
            ),
        ),
    ]
)


# --------------------------------------------------------------------------- #
#  Configuracao: defaults do codigo < payload (YAML/JSON) < CLI                #
# --------------------------------------------------------------------------- #
def default_config_path():
    """Caminho do YAML default: ../yaml/<design>.config.yaml."""
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.normpath(
        os.path.join(here, os.pardir, "yaml", SCRIPT_NAME + CONFIG_SUFFIX)
    )


def deep_merge(base, override):
    """Mescla `override` sobre `base`, preservando a ordem das chaves."""
    result = collections.OrderedDict(
        (key, copy.deepcopy(value)) for key, value in base.items()
    )
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def parse_payload(raw, source):
    """
    Le o payload em YAML ou JSON (YAML e um superconjunto de JSON).

    Sem PyYAML o JSON continua funcionando - util para a rotina de controle,
    que monta o payload programaticamente.
    """
    if yaml is not None:
        loaded = yaml.load(raw, Loader=OrderedLoader)
    else:
        try:
            loaded = json.loads(raw, object_pairs_hook=collections.OrderedDict)
        except ValueError as exc:
            raise PayloadError(
                "  [erro] %s: PyYAML indisponivel e o payload nao e "
                "JSON valido (%s)" % (source, exc)
            )
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        raise PayloadError(
            "  [erro] %s: o payload deve conter um mapa de chaves." % source
        )
    return loaded


def coerce_register_value(value):
    """
    Converte valores do payload no inteiro esperado pelo casperfpga.

    Aceita inteiros, booleanos (1/0), strings numericas ('0x20', '8512') e
    enderecos IPv4 ('192.168.10.100' -> 0xc0a80a64).
    """
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, (int, long)):
        return value
    if isinstance(value, float):
        return int(value)
    text = str(value).strip()
    parts = text.split(".")
    if len(parts) == 4 and all(part.isdigit() for part in parts):
        octets = [int(part) for part in parts]
        if any(octet > 255 for octet in octets):
            raise ValueError("endereco IPv4 invalido: %s" % text)
        return (octets[0] << 24) | (octets[1] << 16) | (octets[2] << 8) | octets[3]
    return int(text, 0)


def cli_overrides(args):
    """Converte os argumentos de linha de comando em overrides de configuracao."""
    overrides = {}
    if args.skarab:
        overrides.setdefault("skarab", {})["ips"] = list(args.skarab)
    if args.fpg:
        overrides.setdefault("fpg", {})["file"] = args.fpg
    if args.no_upload:
        overrides.setdefault("fpg", {})["upload"] = False
    if args.acc_len is not None:
        overrides.setdefault("registers", {})["acc_len"] = args.acc_len
    if args.nyquist:
        overrides.setdefault("adc", {})["nyquist_zone"] = args.nyquist
    if args.data_mode:
        overrides.setdefault("adc", {})["data_mode"] = args.data_mode
    if args.resampler is not None:
        overrides.setdefault("adc", {})["resampler"] = args.resampler
    if args.ddc_freq is not None:
        overrides.setdefault("adc", {})["ddc_centre_freq_hz"] = args.ddc_freq
    if args.gain:
        overrides.setdefault("adc", {})["channels_gain"] = list(args.gain)
    if args.no_verify:
        overrides.setdefault("stream", {})["verify"] = False
    if args.log_level:
        overrides.setdefault("runtime", {})["log_level"] = args.log_level
    return overrides


def selected_action(args):
    """Acao pedida na CLI: --acquire (padrao), --stop ou --stats."""
    for action in ACTIONS:
        if getattr(args, action, False):
            return action
    return ACTION_ACQUIRE


def load_config(args):
    """
    Carrega a configuracao efetiva (defaults < payload < CLI).

    :return: (cfg, origem do payload ou None)
    """
    source = args.payload or default_config_path()
    file_config = {}
    source_used = source

    if source == "-":
        file_config = parse_payload(sys.stdin.read(), "stdin")
        source_used = "stdin"
    elif os.path.isfile(source):
        with open(source, "rb") as handle:
            file_config = parse_payload(handle.read(), source)
        source_used = os.path.abspath(source)
    elif args.payload:
        raise PayloadError("  [erro] payload nao encontrado: %s" % source)
    else:
        source_used = None  # sem payload: so os defaults do codigo

    cfg = deep_merge(deep_merge(DEFAULT_CONFIG, file_config), cli_overrides(args))

    # caminhos relativos no payload sao resolvidos a partir da pasta do arquivo
    # (ex.: ../fpg/<design>.fpg dentro de pipelines/yaml/)
    if (
        source_used
        and source_used != "stdin"
        and cfg["fpg"]["file"]
        and not os.path.isabs(cfg["fpg"]["file"])
    ):
        cfg["fpg"]["file"] = os.path.normpath(
            os.path.join(os.path.dirname(source_used), cfg["fpg"]["file"])
        )

    # --print-config e modo de geracao/inspecao: aceita payload incompleto.
    # --dry-run e um passo de VALIDACAO: reprova payload invalido (saida 2).
    strict = not args.print_config
    validate_config(cfg, strict=strict, action=selected_action(args))
    return cfg, source_used


def validate_config(cfg, strict=True, action=ACTION_ACQUIRE):
    """
    Valida a configuracao efetiva.

    :param strict: True (execucao real) interrompe; False (print/dry-run) apenas
                   avisa, para permitir inspecionar uma config em branco.
    :param action: --stop e --stats trabalham sobre o design que ja esta na placa
                   (nao reprogramam), entao fpg.file e opcional neles.
    """
    errors = []

    ips = cfg["skarab"]["ips"]
    if not isinstance(ips, list) or not ips:
        errors.append(
            "skarab.ips precisa listar ao menos uma SKARAB (a primeira e o Master)"
        )

    if cfg["adc"]["nyquist_zone"] not in NYQUIST_ZONES:
        errors.append(
            "adc.nyquist_zone deve ser %s" % " ou ".join(sorted(NYQUIST_ZONES))
        )
    if cfg["adc"]["data_mode"] not in DATA_MODES:
        errors.append("adc.data_mode deve ser %s" % " ou ".join(sorted(DATA_MODES)))

    if not isinstance(cfg["adc"]["configure"], bool):
        errors.append("adc.configure deve ser true ou false")

    resampler = cfg["adc"]["resampler"]
    if not isinstance(resampler, int) or not 0 <= resampler < len(
        RESAMPLER_BANDWIDTHS_MHZ
    ):
        errors.append(
            "adc.resampler deve estar entre 0 e %d"
            % (len(RESAMPLER_BANDWIDTHS_MHZ) - 1)
        )

    gains = cfg["adc"]["channels_gain"]
    if not isinstance(gains, list) or len(gains) != MAX_CHANNELS:
        errors.append(
            "adc.channels_gain precisa ter %d valores [ch0..ch3]" % MAX_CHANNELS
        )
    else:
        for index, gain in enumerate(gains):
            if (
                not isinstance(gain, int)
                or not GAIN_LIMITS_DB[0] <= gain <= GAIN_LIMITS_DB[1]
            ):
                errors.append(
                    "adc.channels_gain[%d] deve ser inteiro entre %d e %d dB"
                    % (index, GAIN_LIMITS_DB[0], GAIN_LIMITS_DB[1])
                )

    if not isinstance(cfg["adc"]["ddc_centre_freq_hz"], (int, long)):
        errors.append("adc.ddc_centre_freq_hz deve ser inteiro (Hz)")

    if action == ACTION_ACQUIRE:
        if cfg["fpg"]["upload"] and not cfg["fpg"]["file"]:
            errors.append("fpg.file e obrigatorio quando fpg.upload = true")
        elif cfg["fpg"]["file"] and strict and not os.path.isfile(cfg["fpg"]["file"]):
            errors.append("fpg.file nao encontrado: %s" % cfg["fpg"]["file"])

    # o destino do stream precisa ser coercivel (IPv4 textual ou inteiro)
    for name, value in (cfg["spead"]["registers"] or {}).items():
        if value is None:
            continue
        try:
            coerce_register_value(value)
        except (TypeError, ValueError):
            errors.append("spead.registers.%s invalido: %r" % (name, value))

    try:
        if float(cfg["stream"]["settle_s"]) < 0:
            errors.append("stream.settle_s nao pode ser negativo")
    except (TypeError, ValueError):
        errors.append("stream.settle_s deve ser numerico")

    if errors:
        if strict:
            raise PayloadError(
                "  [erro] configuracao invalida:\n    - %s" % "\n    - ".join(errors)
            )
        for error in errors:
            LOG.warning("configuracao: %s", error)
    return errors


def config_as_text(cfg):
    """Serializa a configuracao efetiva em YAML (usada por --print-config)."""
    if yaml is None:
        raise PayloadError("  [erro] PyYAML nao esta disponivel neste interpretador")
    return yaml.safe_dump(
        ordered(cfg), default_flow_style=False, allow_unicode=True, sort_keys=False
    )


def config_digest(cfg):
    """SHA-256 da configuracao efetiva: registro deterministico do que foi aplicado."""
    canonical = json.dumps(cfg, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- #
#  SKARAB                                                                      #
# --------------------------------------------------------------------------- #
def get_skarabs(cfg):
    """Conecta nas SKARABs de `skarab.ips` (Master primeiro)."""
    skarabs = []
    for ip in cfg["skarab"]["ips"]:
        LOG.info("conectando na SKARAB %s", ip)
        try:
            skarabs.append(
                casperfpga.CasperFpga(
                    ip,
                    timeout=cfg["skarab"]["timeout"],
                    retries=cfg["skarab"]["retries"],
                )
            )
        except Exception as exc:
            # falha tipica de operacao (IP errado, placa desligada, rede): sai
            # com mensagem limpa em vez de traceback do casperfpga
            message = " ".join(str(exc).split()) or type(exc).__name__
            raise SystemExit(
                "  [erro] nao foi possivel conectar na SKARAB %s: %s" % (ip, message)
            )
    silence_stdout_loggers()  # o transporte cria loggers com o nome do host
    return skarabs


def load_fpg(skarabs, cfg):
    """Programa o FPG (ou apenas le o memory map, quando fpg.upload = false)."""
    fpg_file = cfg["fpg"]["file"]
    for skarab in skarabs:
        if cfg["fpg"]["upload"]:
            LOG.info("%s: programando com %s", skarab.host, os.path.basename(fpg_file))
            skarab.upload_to_ram_and_program(fpg_file)
        else:
            LOG.info(
                "%s: lendo o memory map de %s (sem reprogramar)",
                skarab.host,
                os.path.basename(fpg_file),
            )
            skarab.get_system_information(fpg_file)


def register_exists(skarab, name):
    """True quando o registrador existe no design carregado."""
    memory_devices = getattr(skarab, "memory_devices", None)
    if not memory_devices:
        return True  # sem memory map: tenta escrever
    return name in memory_devices


def load_memory_map(skarab, cfg):
    """
    Carrega o memory map do design EM EXECUCAO, sem reprogramar o FPGA.

    Tenta primeiro a propria placa (o SKARAB guarda o .fpg na flash quando e
    programado); se nao houver, cai para `fpg.file` do payload.

    :return: origem do memory map ('placa' ou 'arquivo')
    """
    try:
        skarab.get_system_information()
        LOG.info("%s: memory map do design em execucao lido da placa", skarab.host)
        return "placa"
    except Exception as exc:
        fpg_file = cfg["fpg"]["file"]
        if not fpg_file:
            raise SystemExit(
                "  [erro] %s: nao foi possivel ler o memory map da placa (%s) e "
                "nenhum fpg.file foi informado" % (skarab.host, type(exc).__name__)
            )
        LOG.info(
            "%s: memory map da placa indisponivel (%s); lendo de %s",
            skarab.host,
            type(exc).__name__,
            os.path.basename(fpg_file),
        )
        skarab.get_system_information(fpg_file)
        return "arquivo"


def read_eth_links(skarab):
    """
    Le o status das interfaces Ethernet do SKARAB (registrador de placa 0xC).

    Bits (conferidos em mlib_devel/.../skarab_infr.vhd, C_RD_ETH_IF_LINK_UP_ADDR):
        0       1GbE link up
        1..4    40GbE 0..3 link up
        5       GbE compilado no design
        6..9    40GbE 1..4 compilados no design
    """
    result = collections.OrderedDict([("register", "C_RD_ETH_IF_LINK_UP_ADDR")])
    try:
        value = skarab.transport.read_board_reg(sd.C_RD_ETH_IF_LINK_UP_ADDR)
    except Exception as exc:
        result["error"] = "%s: %s" % (type(exc).__name__, exc)
        return result
    result["raw"] = "0x%08X" % value
    result["one_gbe_link_up"] = bool(value & (1 << 0))
    result["fortygbe_links_up"] = [bool(value & (1 << bit)) for bit in (1, 2, 3, 4)]
    result["one_gbe_compiled_in"] = bool(value & (1 << 5))
    result["fortygbe_compiled_in"] = [bool(value & (1 << bit)) for bit in (6, 7, 8, 9)]
    return result


def write_registers(skarab, values, label="registradores"):
    """
    Escreve `{nome: valor}` na SKARAB, ignorando nomes ausentes no design.

    :return: (escritos, ignorados)
    """
    written, skipped = [], []
    for name, value in (values or {}).items():
        if value is None:
            continue  # None = nao escrever (default do payload)
        if not register_exists(skarab, name):
            skipped.append(name)
            continue
        skarab.write_int(name, coerce_register_value(value))
        written.append(name)
    if written:
        LOG.debug("%s: %s escritos: %s", skarab.host, label, ", ".join(written))
    if skipped:
        LOG.warning(
            "%s: %s ignorados (ausentes no design): %s",
            skarab.host,
            label,
            ", ".join(skipped),
        )
    return written, skipped


def append_unique(target, items):
    """Acrescenta `items` a `target` sem repetir (preserva a ordem de chegada)."""
    for item in items:
        if item not in target:
            target.append(item)
    return target


def pulse_registers(skarabs, names):
    """
    Escreve 1 e em seguida 0 nos registradores de pulso (ex.: rst_cpoge).

    :return: (pulsados, ausentes)
    """
    pulsed, skipped = [], []
    for name in names or []:
        missing = False
        for skarab in skarabs:
            if not register_exists(skarab, name):
                LOG.warning(
                    "%s: pulso ignorado (%s ausente no design)", skarab.host, name
                )
                missing = True
                continue
            skarab.write_int(name, 1)
            skarab.write_int(name, 0)
        append_unique(skipped if missing else pulsed, [name])
    return pulsed, skipped


def set_pps(skarabs, cfg):
    """Sincroniza os contadores UTC das SKARABs ao proximo PPS."""
    software_pps = bool(cfg["adc"]["software_pps"])
    mask = 0x2 if software_pps else 0x0

    LOG.info(
        "sincronizando ao PPS (%s)",
        "gerado por software" if software_pps else "de hardware",
    )
    frac_time = time.time() % 1.0  # evita iniciar colado no PPS
    if frac_time > 0.8:
        time.sleep(1.1 - frac_time)
        frac_time = time.time() % 1.0

    utc_time = int(time.time()) + 1  # sincroniza no proximo PPS
    for skarab in skarabs:
        skarab.write_int("utc_time", utc_time)
        skarab.write_int("sw_pps", mask)

    if software_pps:  # aguarda a fronteira UTC
        time.sleep(1.0 - frac_time)
    for skarab in skarabs:  # dispara a captura do PPS
        skarab.write_int("sw_pps", mask | 0x5)
    if not software_pps:  # PPS de hardware: aguarda ocorrer
        time.sleep(1.0)
    for skarab in skarabs:  # libera o LOAD_PPS
        skarab.write_int("sw_pps", mask)


def configure_spead(skarabs, cfg):
    """
    Aponta o stream SPEAD para o destino UDP configurado.

    O firmware e quem emite o stream (pela 40GbE); aqui apenas escrevemos os
    registradores de destino nas SKARABs que possuirem esses nomes.

    :return: (registradores escritos, ausentes, destinos)
    """
    registers = cfg["spead"]["registers"] or {}
    destinations = collections.OrderedDict(
        (name, value) for name, value in sorted(registers.items()) if value is not None
    )
    if not cfg["spead"]["enabled"]:
        LOG.info("SPEAD desabilitado na configuracao (spead.enabled = false)")
        return [], [], destinations
    if not destinations:
        LOG.warning(
            "SPEAD: nenhum destino configurado (dest_ip/dest_port nulos) - "
            "o stream nao tem para onde ir"
        )
        return [], [], destinations

    LOG.info(
        "destino UDP do stream: %s",
        ", ".join("%s=%s" % item for item in destinations.items()),
    )
    written, skipped = [], []
    for skarab in skarabs:
        wrote, missing = write_registers(skarab, destinations, label="SPEAD")
        append_unique(written, wrote)
        append_unique(skipped, missing)
    return written, skipped, destinations


def verify_stream(skarab, cfg):
    """
    Confere se o design esta acumulando, lendo o contador duas vezes.

    Substitui a antiga leitura de BRAM: duas leituras de registrador bastam para
    a rotina de controle saber que ha fluxo no caminho de dados.
    """
    stream_cfg = cfg["stream"]
    name = stream_cfg["acc_counter"]
    result = collections.OrderedDict(
        [
            ("register", name),
            ("checked", False),
        ]
    )
    if not stream_cfg["verify"]:
        result["reason"] = "checagem desabilitada (stream.verify = false)"
        return result
    if not register_exists(skarab, name):
        result["reason"] = "registrador ausente no design"
        return result

    result["first"] = skarab.read_uint(name)
    time.sleep(float(stream_cfg["settle_s"]))
    result["second"] = skarab.read_uint(name)
    result["checked"] = True
    result["running"] = bool(result["second"] != result["first"])
    return result


# --------------------------------------------------------------------------- #
#  ADC4x3G                                                                     #
# --------------------------------------------------------------------------- #
def discover_adc_yellow_blocks(skarab):
    """
    Encontra os Yellow Blocks do ADC4x3G na primeira SKARAB.

    :return: (lista de blocos, tag do yellow block). Os Master vem primeiro,
             seguidos dos Slave (a ordem define o objeto mestre do sync).
    """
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
                "mezzanine_site": getattr(device, "mezzanine_site", None),
                "device": device,
            }
        )
    if not blocks:
        raise SystemExit(
            "  [erro] nenhum Yellow Block de SKARAB ADC (%s) "
            "no design carregado" % ", ".join(ADC_YELLOW_BLOCK_TAGS)
        )
    blocks.sort(key=lambda block: 0 if block["role"] == "Master" else 1)
    return blocks, blocks[0]["tag"]


def get_adcs(skarabs, cfg):
    """
    Cria a lista de objetos de ADC (um por placa) e a lista de slaves.

    :return: (adcs, slaves, blocks, yb_type)
    """
    blocks, yb_type = discover_adc_yellow_blocks(skarabs[0])
    adcs = []
    for skarab in skarabs:
        for block in blocks:
            adcs.append(block["device"])
    slaves = adcs[1:] if len(adcs) > 1 else []
    return adcs, slaves, blocks, yb_type


def probe_adc_i2c(adc):
    """
    Confere se o mezanino do ADC responde no I2C ANTES de configurar.

    Le a versao do firmware do STM32 (registradores 0x7E/0x7F). O casperfpga
    devolve 0 (int) quando o I2C falha, e o erro so aparece mais tarde como um
    TypeError dentro da biblioteca - por isso a checagem explicita.

    :return: (ok, detalhe)
    """
    interface = getattr(adc, "i2c_interface", None)
    detail = collections.OrderedDict(
        [
            ("mezzanine_site", getattr(adc, "mezzanine_site", None)),
            ("i2c_interface", interface),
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


def configure_adcs(adcs, slaves, cfg, yb_type):
    """Configura, sincroniza e habilita a saida de dados das placas ADC."""
    adc_cfg = cfg["adc"]

    clock_source = None
    system_info = getattr(adcs[0].parent, "system_info", None)
    if system_info:
        clock_source = system_info.get("clk_src")
    LOG.info("fonte de clock do IP do usuario: %s", clock_source)

    state = collections.OrderedDict(
        [
            ("yb_type", yb_type),
            ("clock_source", clock_source),
            ("actual_ddc_centre_freq", None),
            ("configured", bool(adc_cfg["configure"])),
            ("i2c", []),
        ]
    )

    if not adc_cfg["configure"]:
        LOG.warning(
            "adc.configure = false: pulando a configuracao do ADC (nenhum "
            "acesso I2C); habilitando apenas a saida de dados do design"
        )
        for adc in adcs:
            adc.enable_skarab_adc_dout(True)
        return state

    nyquist_zone = NYQUIST_ZONES[adc_cfg["nyquist_zone"]]

    # O Yellow Block do ADC precisa ser inicializado ANTES de falar com o
    # mezanino: com o YB ainda desabilitado o I2C pode parecer mudo mesmo com o
    # ADC bom (aconteceu em 2026-09-20 - ver docs/howtos/acquisition-session.md).
    for adc in adcs:
        adc.enable_skarab_adc_dout(False)

    # A sonda e informativa: avisa, nunca interrompe a aquisicao. Quem decide se
    # o ADC esta bom e a propria configuracao logo abaixo.
    for adc in adcs:
        ok, detail = probe_adc_i2c(adc)
        state["i2c"].append(detail)
        if ok:
            LOG.info(
                "ADC no mezanino %s (I2C %s): firmware %s",
                detail.get("mezzanine_site"),
                detail.get("i2c_interface"),
                detail.get("firmware"),
            )
        else:
            LOG.warning(
                "sonda I2C inconclusiva (mezanino %s, I2C %s): %s",
                detail.get("mezzanine_site"),
                detail.get("i2c_interface"),
                detail.get("erro"),
            )
            LOG.warning("seguindo com a configuracao do ADC assim mesmo")

    LOG.info(
        "configurando %d ADC(s): nyquist=%s, decimacao=%s, reamostrador=%s",
        len(adcs),
        adc_cfg["nyquist_zone"],
        adc_cfg["decimation_rate"],
        adc_cfg["resampler"],
    )
    for adc in adcs:
        adc.configure_skarab_adc(
            nyquist_zone, adc_cfg["decimation_rate"], adc_cfg["resampler"]
        )

    LOG.info("sincronizando as placas ADC")
    adcs[0].sync_skarab_adc(slaves)

    LOG.info("aplicando modo de dados e ganhos por canal")
    for adc in adcs:
        adc.set_skarab_adc_data_mode(DATA_MODES[adc_cfg["data_mode"]])
        for channel, gain in enumerate(adc_cfg["channels_gain"]):
            adc.set_skarab_adc_channel_gain(channel, gain)

    # O yb_type que chega aqui e o TAG do yellow block (xps:skarab_adc4x3g_14 ou
    # ..._byp), nao o enum do casperfpga: comparar so com sd.YB_SKARAB_ADC4X3G_14
    # dava "modo Bypass" e deixava o DDC por configurar (defeito corrigido em
    # 2026-09-20; o `endswith` separa o tag do modo bypass).
    if yb_type == sd.YB_SKARAB_ADC4X3G_14 or str(yb_type).endswith("skarab_adc4x3g_14"):
        LOG.info(
            "ajustando a frequencia central dos DDCs para %d Hz",
            adc_cfg["ddc_centre_freq_hz"],
        )
        for adc in adcs:
            for channel in range(MAX_CHANNELS):
                ddc = adc.configure_skarab_adc_ddcs(
                    channel, adc_cfg["ddc_centre_freq_hz"]
                )
                state["actual_ddc_centre_freq"] = (
                    ddc[0] if isinstance(ddc, (list, tuple)) and ddc else ddc
                )
    else:
        LOG.info("design em modo Bypass: DDC nao e configurado")

    # o reset do ADC depende da fonte de clock do IP do usuario; fazer o reset
    # depois do sync mantem as placas alinhadas em ambos os casos
    for adc in adcs:
        adc.reset_skarab_adc()

    adcs[0].sync_skarab_adc(slaves)
    for adc in adcs:
        adc.enable_skarab_adc_dout(True)

    return state


# --------------------------------------------------------------------------- #
#  Execucao                                                                    #
# --------------------------------------------------------------------------- #
def run(cfg, action):
    """
    Executa a acao pedida.

    :param action: 'acquire' (padrao), 'stop' ou 'stats'.
    """
    LOG.info("acao: %s", action)
    skarabs = get_skarabs(cfg)
    if action == ACTION_STOP:
        return stop_operation(skarabs, cfg)
    if action == ACTION_STATS:
        return collect_stats(skarabs, cfg)
    return acquire(skarabs, cfg)


def acquire(skarabs, cfg):
    """
    Operacao normal: configura a SKARAB e enuncia o stream UDP.

    :return: dict de resultado (status/timestamps ficam a cargo do main).
    """
    warnings = []

    # 1. FPG
    load_fpg(skarabs, cfg)

    # 2. ADCs
    adcs, slaves, blocks, yb_type = get_adcs(skarabs, cfg)
    LOG.info("%d ADC(s) encontrados (%s)", len(adcs), yb_type)
    state = {"adcs": adcs, "slaves": slaves, "blocks": blocks, "yb_type": yb_type}

    # 3. PPS, ADC e destino do stream (UDP)
    set_pps(skarabs, cfg)
    state.update(configure_adcs(adcs, slaves, cfg, yb_type))
    spead_written, spead_skipped, destinations = configure_spead(skarabs, cfg)
    if spead_skipped:
        warnings.append(
            "registradores de destino do stream ausentes no design: %s"
            % ", ".join(spead_skipped)
        )
    if cfg["spead"]["enabled"] and not destinations:
        warnings.append("nenhum destino UDP configurado: o stream nao sai da placa")

    # 4. Registradores de runtime e pulsos
    LOG.info("aplicando registradores: %s", ", ".join(sorted(cfg["registers"])))
    applied, skipped = [], []
    for skarab in skarabs:
        wrote, missing = write_registers(skarab, cfg["registers"])
        append_unique(applied, wrote)
        append_unique(skipped, missing)
    if skipped:
        warnings.append("registradores ausentes no design: %s" % ", ".join(skipped))

    pulsed, pulse_skipped = pulse_registers(skarabs, cfg["pulse_registers"])
    if pulse_skipped:
        warnings.append("pulsos ausentes no design: %s" % ", ".join(pulse_skipped))

    # 5. Checagem de fluxo (duas leituras de contador; nenhuma leitura de BRAM)
    stream = verify_stream(skarabs[0], cfg)
    if stream.get("checked") and not stream.get("running"):
        warnings.append(
            "o contador %s nao avancou em %.2fs: confira o PPS/trigger "
            "e o destino UDP do stream"
            % (stream["register"], float(cfg["stream"]["settle_s"]))
        )
    elif not stream.get("checked"):
        warnings.append(
            "checagem de fluxo nao realizada (%s)"
            % stream.get("reason", "motivo desconhecido")
        )

    adc_result = collections.OrderedDict(
        (key, cfg["adc"][key])
        for key in (
            "nyquist_zone",
            "data_mode",
            "channels_gain",
            "decimation_rate",
            "resampler",
            "ddc_centre_freq_hz",
            "software_pps",
        )
    )
    adc_result["bandwidth_mhz"] = RESAMPLER_BANDWIDTHS_MHZ[cfg["adc"]["resampler"]]
    adc_result["configured"] = state.get("configured")
    adc_result["i2c"] = state.get("i2c")
    adc_result["yb_type"] = state.get("yb_type")
    adc_result["clock_source"] = state.get("clock_source")
    adc_result["actual_ddc_centre_freq"] = state.get("actual_ddc_centre_freq")

    return collections.OrderedDict(
        [
            (
                "skarab",
                collections.OrderedDict(
                    [
                        ("ips", list(cfg["skarab"]["ips"])),
                        ("fpg_file", cfg["fpg"]["file"] or None),
                        ("fpg_uploaded", bool(cfg["fpg"]["upload"])),
                    ]
                ),
            ),
            ("adc", adc_result),
            (
                "spead",
                collections.OrderedDict(
                    [
                        ("enabled", bool(cfg["spead"]["enabled"])),
                        (
                            "destinations",
                            collections.OrderedDict(
                                (name, str(value))
                                for name, value in destinations.items()
                            ),
                        ),
                        ("registers_written", spead_written),
                    ]
                ),
            ),
            (
                "registers",
                collections.OrderedDict([("applied", applied), ("skipped", skipped)]),
            ),
            (
                "pulses",
                collections.OrderedDict(
                    [("applied", pulsed), ("skipped", pulse_skipped)]
                ),
            ),
            ("stream", stream),
            ("yellow_blocks", [block["name"] for block in blocks]),
            ("warnings", warnings),
        ]
    )


def stop_operation(skarabs, cfg):
    """
    Encerra a operacao: desabilita a saida de dados dos ADCs e aplica a secao
    `stop` do payload (registradores e pulsos).

    Trabalha sobre o design EM EXECUCAO - nunca reprograma o FPGA.

    :return: dict de resultado da parada.
    """
    warnings = []
    origin = None
    for skarab in skarabs:
        origin = load_memory_map(skarab, cfg)
    if origin == "arquivo":
        warnings.append(
            "a placa nao forneceu o memory map: usando %s (pode nao "
            "refletir o design realmente carregado)"
            % os.path.basename(cfg["fpg"]["file"])
        )

    try:
        adcs, _slaves, blocks, _yb_type = get_adcs(skarabs, cfg)
    except SystemExit:
        adcs, blocks = [], []
        warnings.append(
            "nenhum Yellow Block de ADC no design em execucao: nada foi desabilitado"
        )

    LOG.info("desabilitando a saida de dados de %d ADC(s)", len(adcs))
    for adc in adcs:
        adc.enable_skarab_adc_dout(False)

    stop_cfg = cfg["stop"]
    applied, skipped = [], []
    for skarab in skarabs:
        wrote, missing = write_registers(skarab, stop_cfg["registers"], label="stop")
        append_unique(applied, wrote)
        append_unique(skipped, missing)
    if skipped:
        warnings.append(
            "registradores de parada ausentes no design: %s" % ", ".join(skipped)
        )

    pulsed, pulse_skipped = pulse_registers(skarabs, stop_cfg["pulse_registers"])
    if pulse_skipped:
        warnings.append(
            "pulsos de parada ausentes no design: %s" % ", ".join(pulse_skipped)
        )

    return collections.OrderedDict(
        [
            (
                "skarab",
                collections.OrderedDict(
                    [
                        ("ips", list(cfg["skarab"]["ips"])),
                        ("fpg_uploaded", False),
                        ("memory_map", origin),
                    ]
                ),
            ),
            ("adc_output_disabled", [block["name"] for block in blocks]),
            (
                "registers",
                collections.OrderedDict([("applied", applied), ("skipped", skipped)]),
            ),
            (
                "pulses",
                collections.OrderedDict(
                    [("applied", pulsed), ("skipped", pulse_skipped)]
                ),
            ),
            ("stream", verify_stream(skarabs[0], cfg)),
            ("warnings", warnings),
        ]
    )


def collect_stats(skarabs, cfg):
    """
    'Ping' de informacoes: identidade da placa, links de rede, design em execucao
    e contadores - somente leitura (nao escreve nada nem reprograma o FPGA).

    :return: dict de resultado do ping.
    """
    warnings = []
    skarab = skarabs[0]
    origin = load_memory_map(skarab, cfg)

    board = collections.OrderedDict([("host", skarab.host)])
    try:
        board["embedded_software_version"] = (
            skarab.transport.get_embedded_software_version()
        )
    except Exception as exc:
        board["embedded_software_version"] = None
        warnings.append(
            "nao foi possivel ler a versao do software embarcado (%s)"
            % type(exc).__name__
        )
    board["ethernet_links"] = read_eth_links(skarab)

    system_info = getattr(skarab, "system_info", None) or {}
    design = collections.OrderedDict(
        [
            ("clock_source", system_info.get("clk_src")),
            ("bitstream_md5", system_info.get("md5_bitstream")),
            ("build_date", system_info.get("builddate")),
            ("memory_devices", len(getattr(skarab, "memory_devices", None) or {})),
            ("memory_map", origin),
        ]
    )
    if origin == "arquivo":
        warnings.append(
            "a placa nao forneceu o memory map: usando %s (pode nao "
            "refletir o design realmente carregado)"
            % os.path.basename(cfg["fpg"]["file"])
        )
    try:
        blocks, yb_type = discover_adc_yellow_blocks(skarab)
        design["adc_yellow_blocks"] = [block["name"] for block in blocks]
        design["adc_yellow_block_type"] = yb_type
    except SystemExit:
        design["adc_yellow_blocks"] = []
        design["adc_yellow_block_type"] = None
        warnings.append("nenhum Yellow Block de ADC no design em execucao")

    return collections.OrderedDict(
        [
            (
                "skarab",
                collections.OrderedDict(
                    [("ips", list(cfg["skarab"]["ips"])), ("fpg_uploaded", False)]
                ),
            ),
            ("board", board),
            ("design", design),
            ("stream", verify_stream(skarab, cfg)),
            ("warnings", warnings),
        ]
    )


# --------------------------------------------------------------------------- #
#  CLI / main                                                                  #
# --------------------------------------------------------------------------- #
def build_arg_parser():
    parser = argparse.ArgumentParser(
        prog=SCRIPT_NAME,
        description="Configura a SKARAB (FPG + ADC + PPS + registradores) e aponta "
        "o stream SPEAD para o destino UDP. Nao le dados localmente: "
        "quem recebe/grava e a rotina de controle (cliente UDP). "
        "O resultado sai em JSON no stdout.",
    )
    parser.add_argument(
        "--payload",
        "--file",
        dest="payload",
        metavar="ARQ|-",
        help='payload de configuracao em JSON ou YAML; "-" le de '
        "stdin (default: ../yaml/%s%s)" % (SCRIPT_NAME, CONFIG_SUFFIX),
    )
    acao = parser.add_mutually_exclusive_group()
    acao.add_argument(
        "--acquire",
        action="store_true",
        help="configura a placa e enuncia o stream UDP (padrao)",
    )
    acao.add_argument(
        "--stop",
        action="store_true",
        help="encerra a operacao: desabilita a saida de dados dos "
        "ADCs (nao reprograma o FPGA)",
    )
    acao.add_argument(
        "--stats",
        action="store_true",
        help="ping: identidade da placa, links de rede, design em "
        "execucao e contadores (somente leitura)",
    )
    parser.add_argument(
        "--skarab",
        action="append",
        metavar="IP",
        help="IP/hostname da SKARAB (repita para varias; a primeira e o Master)",
    )
    parser.add_argument("-b", "--fpg", metavar="ARQ", help="arquivo .fpg do design")
    parser.add_argument(
        "--no-upload",
        action="store_true",
        help="nao reprograma o FPGA (apenas le o memory map)",
    )
    parser.add_argument(
        "-l",
        "--acc-len",
        dest="acc_len",
        type=int,
        help="comprimento da acumulacao (registrador acc_len)",
    )
    parser.add_argument(
        "--nyquist",
        choices=sorted(NYQUIST_ZONES),
        help="zona de Nyquist para otimizacao do ADC",
    )
    parser.add_argument(
        "--data-mode",
        dest="data_mode",
        choices=sorted(DATA_MODES),
        help="modo dos dados do ADC (adc|ramp)",
    )
    parser.add_argument(
        "--resampler", type=int, help="reamostrador do FPGA: 0=375, 1=320, 2=256 MHz"
    )
    parser.add_argument(
        "--ddc-freq", dest="ddc_freq", type=int, help="frequencia central dos DDCs (Hz)"
    )
    parser.add_argument(
        "--gain",
        type=int,
        nargs=4,
        metavar=("CH0", "CH1", "CH2", "CH3"),
        help="ganho por canal em dB (-6 a 15)",
    )
    parser.add_argument(
        "--no-verify",
        action="store_true",
        help="nao confere o contador de acumulacao ao final",
    )
    parser.add_argument(
        "--print-config",
        action="store_true",
        help="imprime a configuracao efetiva (YAML) e sai",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="valida o payload e mostra os passos, sem tocar no hardware",
    )
    parser.add_argument(
        "--log-level", dest="log_level", choices=("DEBUG", "INFO", "WARNING", "ERROR")
    )
    return parser


def silence_stdout_loggers():
    """
    Tira os handlers proprios das bibliotecas e deixa tudo propagar para o root.

    O casperfpga instala um CasperConsoleHandler que escreve no STDOUT colorido
    (o log chegava no meio do JSON de resultado). Deve ser chamado de novo depois
    de conectar: o transporte do SKARAB cria loggers com o nome do host.
    """
    for name in list(logging.Logger.manager.loggerDict):
        logger = logging.getLogger(name)
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
        logger.propagate = True
    logging.getLogger("casperfpga").setLevel(logging.WARNING)


def setup_logging(level):
    """
    Log humano no STDERR (o STDOUT e reservado para o JSON de resultado).

    O root passa a ser o unico destino, com um handler em sys.stderr.
    """
    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    )
    root.addHandler(handler)
    root.setLevel(getattr(logging, level.upper()))
    silence_stdout_loggers()


def emit(result):
    """Escreve o JSON de resultado no stdout (unico conteudo do stdout)."""
    sys.stdout.write(json.dumps(result, indent=2, sort_keys=False) + "\n")
    sys.stdout.flush()


def main(argv=None):
    args = build_arg_parser().parse_args(argv)
    # logging ativo desde o inicio: os avisos de validacao (--dry-run) precisam
    # aparecer antes de a configuracao definir o nivel definitivo
    setup_logging(args.log_level or "INFO")

    action = selected_action(args)
    result = collections.OrderedDict(
        [
            ("script", SCRIPT_NAME),
            ("action", action),
            ("mode", "dry-run" if args.dry_run else "run"),
            ("status", "ok"),
            ("error", None),
            ("exit_code", EXIT_OK),
            ("started_utc", utc_now()),
            ("finished_utc", None),
            ("duration_s", None),
            ("payload", None),
            ("payload_sha256", None),
        ]
    )
    emit_json = not args.print_config
    started = time.time()
    exit_code = EXIT_OK

    try:
        cfg, payload_source = load_config(args)
        setup_logging(cfg["runtime"]["log_level"])
        result["payload"] = payload_source
        result["payload_sha256"] = config_digest(cfg)
        LOG.info("payload: %s", payload_source or "defaults do script")

        if args.print_config:
            # unica saida que nao e o JSON: o proprio payload efetivo
            sys.stdout.write(config_as_text(cfg))
            return EXIT_OK

        if args.dry_run:
            LOG.info("--dry-run: nenhum hardware foi acessado (acao=%s)", action)
            result["config"] = ordered(cfg)
            return EXIT_OK

        result.update(run(cfg, action))
        return EXIT_OK

    except KeyboardInterrupt:
        print()
        LOG.info("interrompido pelo operador")
        result["error"] = "interrompido pelo operador (KeyboardInterrupt)"
        exit_code = 130

    except PayloadError as exc:  # payload/configuracao invalida
        LOG.error("%s", exc)
        result["error"] = " ".join(str(exc).split())
        exit_code = EXIT_USAGE

    except SystemExit as exc:  # falha de operacao (ex.: conexao)
        if exc.code in (0, None):  # --help/--version: sem JSON
            emit_json = False
            return EXIT_OK
        LOG.error("%s", exc.code)
        result["error"] = " ".join(str(exc.code).split())
        exit_code = exc.code if isinstance(exc.code, int) else EXIT_ERROR

    except Exception as exc:
        LOG.error("falha na execucao: %s: %s", type(exc).__name__, exc)
        if LOG.isEnabledFor(logging.DEBUG):
            LOG.exception("detalhe:")
        result["error"] = "%s: %s" % (type(exc).__name__, exc)
        exit_code = EXIT_ERROR

    finally:
        if emit_json:
            result["exit_code"] = exit_code
            result["status"] = "ok" if exit_code == EXIT_OK else "error"
            result["finished_utc"] = utc_now()
            result["duration_s"] = round(time.time() - started, 3)
            emit(result)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
