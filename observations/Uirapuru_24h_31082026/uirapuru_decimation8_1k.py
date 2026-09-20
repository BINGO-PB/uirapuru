#!/usr/bin/env python2.7
"""UIRAPURU/pipelines/python/uirapuru_decimation8_1k.py

Script Python 2.7 para carregar um FPG em uma (ou mais) SKARAB, configurar as
placas ADC4x3G, sincronizar a captura e ler as acumulacoes de espectro dos
blocos de memoria, deixando o stream SPEAD a cargo do firmware (registradores
`dest_ip`/`dest_port` do design).

Execucao:

```bash
python uirapuru_decimation8_1k.py --skarab 10.0.7.2 --fpg ../fpg/uirapuru_decimation8_1k.fpg
python uirapuru_decimation8_1k.py                       # usa o YAML default
python uirapuru_decimation8_1k.py --file outro.config.yaml
python uirapuru_decimation8_1k.py --print-config        # mostra a config efetiva
python uirapuru_decimation8_1k.py --dump-config ../yaml/uirapuru_decimation8_1k.config.yaml
python uirapuru_decimation8_1k.py --dry-run             # valida sem tocar no hardware
```

Precedencia da configuracao: **defaults do codigo < arquivo YAML < CLI**.
Sem `--file`, o script usa `../yaml/uirapuru_decimation8_1k.config.yaml`; a
documentacao dos registradores do mesmo design fica em
`../yaml/uirapuru_decimation8_1k.yaml` (gerada por `scripts/fpg_registers_doc.py`).

Convencao do arquivo
--------------------
Este fonte e ASCII puro de proposito: o Python 2.7 exige declaracao de encoding
(PEP 263) quando o arquivo tem caracteres nao-ASCII, e editores/formatadores
automaticos costumam remover essa linha, quebrando o script com
`SyntaxError: Non-ASCII character ... but no encoding declared`. Os textos em
portugues com acento ficam nos arquivos de dados (YAML/Markdown do pipeline).

Historico e creditos
--------------------
Adaptado por Mathews Chirindo - South African Radio Astronomy Observatory, com
autorizacao da PERALEX ELECTRONICS (PTY) LTD (copyright (c) 2021, cedido aos
clientes onde contratado). Esta versao foi modularizada para a UIRAPURU/BINGO:
configuracao em YAML, remocao do codigo de plot/FITS e registradores
configuraveis em vez de valores fixos no corpo do script.

# BINGO Collaboration
# @BINGO-PB
"""

import argparse
import collections
import copy
import json
import logging
import os
import struct
import sys
import time

import numpy as np

try:
    import yaml
except ImportError:                                     # pragma: no cover
    yaml = None

import casperfpga
from casperfpga import skarab_definitions as sd

LOG = logging.getLogger('uirapuru.decimation8_1k')


class OrderedLoader(yaml.SafeLoader if yaml else object):
    """Loader que preserva a ordem das chaves do YAML (o dict do py2.7 nao preserva)."""


def _construct_ordered_mapping(loader, node):
    loader.flatten_mapping(node)
    return collections.OrderedDict(loader.construct_pairs(node))


if yaml:
    OrderedLoader.add_constructor(
        yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_ordered_mapping)
    # o dumper do PyYAML nao conhece OrderedDict: representa como mapa comum
    yaml.SafeDumper.add_representer(
        collections.OrderedDict,
        lambda dumper, data: dumper.represent_dict(list(data.items())))


def ordered(value):
    """Converte dicts/listas em estruturas ordenadas (ordem previsivel no dump)."""
    if isinstance(value, dict):
        return collections.OrderedDict(
            (key, ordered(item)) for key, item in value.items())
    if isinstance(value, list):
        return [ordered(item) for item in value]
    return value


# --------------------------------------------------------------------------- #
#  Constantes de dominio                                                       #
# --------------------------------------------------------------------------- #
ADC_YELLOW_BLOCK_TAGS = ('xps:skarab_adc4x3g_14', 'xps:skarab_adc4x3g_14_byp')
NYQUIST_ZONES = {'first': sd.FIRST_NYQ_ZONE, 'second': sd.SECOND_NYQ_ZONE}
DATA_MODES = {'adc': sd.ADC_DATA_MODE, 'ramp': sd.RAMP_DATA_MODE}
GAIN_LIMITS_DB = (-6, 15)
# larguras de banda de saida (MHz) conforme o reamostrador escolhido no FPGA
RESAMPLER_BANDWIDTHS_MHZ = (375.0, 320.0, 256.0)
MAX_CHANNELS = 4

CONFIG_SUFFIX = '.config.yaml'
SCRIPT_NAME = os.path.splitext(os.path.basename(os.path.abspath(__file__)))[0]

DEFAULT_CONFIG = collections.OrderedDict([
    ('skarab', collections.OrderedDict([
        ('ips', []),                    # Master primeiro, depois os slaves
        ('timeout', 1.0),
        ('retries', 3),
    ])),
    ('fpg', collections.OrderedDict([
        ('file', ''),                   # caminho do .fpg do design
        ('upload', True),               # False = apenas get_system_information()
    ])),
    ('adc', collections.OrderedDict([
        ('nyquist_zone', 'first'),      # first | second
        ('data_mode', 'adc'),           # adc | ramp
        ('channels_gain', [-6, -6, -6, -6]),
        ('ddc_centre_freq_hz', 1120000000),
        ('decimation_rate', 8),
        ('resampler', 0),               # 0=375 MHz, 1=320 MHz, 2=256 MHz
        ('software_pps', False),
    ])),
    ('spead', collections.OrderedDict([
        ('enabled', True),              # o firmware emite o stream SPEAD
        ('registers', collections.OrderedDict([
            ('dest_ip', None),          # ex.: '10.0.7.20' (None = nao escrever)
            ('dest_port', None),        # ex.: 8512
        ])),
    ])),
    ('registers', collections.OrderedDict([   # valores de runtime
        ('acc_len', 366210),
        ('fft_shift', 1023),
        ('shift', 0),
    ])),
    ('pulse_registers', [               # escrita 1 seguida de 0
        'rst_cpoge',
        'cnt_rst',
    ]),
    ('capture', collections.OrderedDict([
        ('acc_counter', 'acc_cnt'),
        ('blocks', ['mem_left_0_0', 'mem_left_0_1']),
        ('channel', 0),
        ('interleave', True),
        ('fftshift', True),
        ('poll_interval_s', 0.1),
        ('max_accumulations', 0),       # 0 = indefinido (Ctrl+C para sair)
    ])),
    ('runtime', collections.OrderedDict([
        ('prompt_before_capture', True),
        ('log_level', 'INFO'),
    ])),
])


# --------------------------------------------------------------------------- #
#  Configuracao: defaults do codigo < YAML < CLI                               #
# --------------------------------------------------------------------------- #
def default_config_path():
    """Caminho do YAML default: ../yaml/<design>.config.yaml."""
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.normpath(
        os.path.join(here, os.pardir, 'yaml', SCRIPT_NAME + CONFIG_SUFFIX))


def deep_merge(base, override):
    """Mescla `override` sobre `base`, preservando a ordem das chaves."""
    result = collections.OrderedDict(
        (key, copy.deepcopy(value)) for key, value in base.items())
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def cli_overrides(args):
    """Converte os argumentos de linha de comando em overrides de configuracao."""
    overrides = {}
    if args.skarab:
        overrides.setdefault('skarab', {})['ips'] = list(args.skarab)
    if args.fpg:
        overrides.setdefault('fpg', {})['file'] = args.fpg
    if args.no_upload:
        overrides.setdefault('fpg', {})['upload'] = False
    if args.acc_len is not None:
        overrides.setdefault('registers', {})['acc_len'] = args.acc_len
    if args.nyquist:
        overrides.setdefault('adc', {})['nyquist_zone'] = args.nyquist
    if args.data_mode:
        overrides.setdefault('adc', {})['data_mode'] = args.data_mode
    if args.resampler is not None:
        overrides.setdefault('adc', {})['resampler'] = args.resampler
    if args.ddc_freq is not None:
        overrides.setdefault('adc', {})['ddc_centre_freq_hz'] = args.ddc_freq
    if args.gain:
        overrides.setdefault('adc', {})['channels_gain'] = list(args.gain)
    if args.max_accumulations is not None:
        overrides.setdefault('capture', {})['max_accumulations'] = args.max_accumulations
    if args.no_prompt:
        overrides.setdefault('runtime', {})['prompt_before_capture'] = False
    if args.log_level:
        overrides.setdefault('runtime', {})['log_level'] = args.log_level
    return overrides


def load_config(args):
    """
    Carrega a configuracao efetiva (defaults < YAML < CLI).

    :return: (cfg, caminho do YAML usado ou None)
    """
    path = args.file or default_config_path()
    file_config = {}
    config_used = path if os.path.isfile(path) else None
    if config_used:
        if yaml is None:
            raise SystemExit(
                '  [erro] PyYAML nao esta disponivel neste interpretador (%s).\n'
                '         use o venv python2.7: make casperfpga27_reinstall'
                % sys.executable)
        with open(path, 'rb') as handle:
            file_config = yaml.load(handle.read(), Loader=OrderedLoader) or {}
        if not isinstance(file_config, dict):
            raise SystemExit('  [erro] %s: o YAML deve conter um mapa de chaves.' % path)
    elif args.file:
        raise SystemExit('  [erro] configuracao nao encontrada: %s' % path)

    cfg = deep_merge(deep_merge(DEFAULT_CONFIG, file_config), cli_overrides(args))

    # caminhos relativos no YAML sao resolvidos a partir da pasta do arquivo
    # (ex.: ../fpg/<design>.fpg dentro de pipelines/yaml/)
    if config_used and cfg['fpg']['file'] and not os.path.isabs(cfg['fpg']['file']):
        cfg['fpg']['file'] = os.path.normpath(os.path.join(
            os.path.dirname(os.path.abspath(config_used)), cfg['fpg']['file']))

    strict = not (args.print_config or args.dump_config or args.dry_run)
    validate_config(cfg, strict=strict)
    return cfg, config_used


def validate_config(cfg, strict=True):
    """
    Valida a configuracao efetiva.

    :param strict: True (execucao real) interrompe; False (print/dump/dry-run)
                   apenas avisa, para permitir inspecionar uma config em branco.
    """
    errors = []

    ips = cfg['skarab']['ips']
    if not isinstance(ips, list) or not ips:
        errors.append('skarab.ips precisa listar ao menos uma SKARAB '
                      '(a primeira e o Master)')

    if cfg['adc']['nyquist_zone'] not in NYQUIST_ZONES:
        errors.append('adc.nyquist_zone deve ser %s'
                      % ' ou '.join(sorted(NYQUIST_ZONES)))
    if cfg['adc']['data_mode'] not in DATA_MODES:
        errors.append('adc.data_mode deve ser %s' % ' ou '.join(sorted(DATA_MODES)))

    resampler = cfg['adc']['resampler']
    if not isinstance(resampler, int) or not 0 <= resampler < len(RESAMPLER_BANDWIDTHS_MHZ):
        errors.append('adc.resampler deve estar entre 0 e %d'
                      % (len(RESAMPLER_BANDWIDTHS_MHZ) - 1))

    gains = cfg['adc']['channels_gain']
    if not isinstance(gains, list) or len(gains) != MAX_CHANNELS:
        errors.append('adc.channels_gain precisa ter %d valores [ch0..ch3]' % MAX_CHANNELS)
    else:
        for index, gain in enumerate(gains):
            if not isinstance(gain, int) or not GAIN_LIMITS_DB[0] <= gain <= GAIN_LIMITS_DB[1]:
                errors.append('adc.channels_gain[%d] deve ser inteiro entre %d e %d dB'
                              % (index, GAIN_LIMITS_DB[0], GAIN_LIMITS_DB[1]))

    if not isinstance(cfg['adc']['ddc_centre_freq_hz'], (int, long)):
        errors.append('adc.ddc_centre_freq_hz deve ser inteiro (Hz)')

    blocks = cfg['capture']['blocks']
    if not isinstance(blocks, list) or not blocks:
        errors.append('capture.blocks precisa listar ao menos um bloco de memoria')

    if cfg['fpg']['upload'] and not cfg['fpg']['file']:
        errors.append('fpg.file e obrigatorio quando fpg.upload = true')
    elif cfg['fpg']['file'] and strict and not os.path.isfile(cfg['fpg']['file']):
        errors.append('fpg.file nao encontrado: %s' % cfg['fpg']['file'])

    if errors:
        if strict:
            raise SystemExit('  [erro] configuracao invalida:\n    - %s'
                             % '\n    - '.join(errors))
        for error in errors:
            LOG.warning('configuracao: %s', error)
    return errors


def coerce_register_value(value):
    """
    Converte valores do YAML no inteiro esperado pelo casperfpga.

    Aceita inteiros, booleanos (1/0), strings numericas ('0x20', '8512') e
    enderecos IPv4 ('10.0.7.20' -> 0x0a000714).
    """
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, (int, long)):
        return value
    if isinstance(value, float):
        return int(value)
    text = str(value).strip()
    parts = text.split('.')
    if len(parts) == 4 and all(part.isdigit() for part in parts):
        octets = [int(part) for part in parts]
        if any(octet > 255 for octet in octets):
            raise ValueError('endereco IPv4 invalido: %s' % text)
        return (octets[0] << 24) | (octets[1] << 16) | (octets[2] << 8) | octets[3]
    return int(text, 0)


def config_as_text(cfg, path_hint=''):
    """Serializa a configuracao efetiva (JSON se `path_hint` terminar em .json)."""
    if path_hint.endswith('.json'):
        return json.dumps(cfg, indent=2, sort_keys=True) + '\n'
    if yaml is None:
        raise SystemExit('  [erro] PyYAML nao esta disponivel neste interpretador')
    return yaml.safe_dump(ordered(cfg), default_flow_style=False,
                          allow_unicode=True, sort_keys=False)


def dump_config(cfg, path):
    """Grava a configuracao efetiva em YAML (ou JSON, se o nome terminar em .json)."""
    with open(path, 'wb') as handle:            # binario: portavel py2/py3
        handle.write(config_as_text(cfg, path).encode('utf-8'))


# --------------------------------------------------------------------------- #
#  SKARAB                                                                      #
# --------------------------------------------------------------------------- #
def get_skarabs(cfg):
    """Conecta nas SKARABs de `skarab.ips` (Master primeiro)."""
    skarabs = []
    for ip in cfg['skarab']['ips']:
        LOG.info('conectando na SKARAB %s', ip)
        try:
            skarabs.append(casperfpga.CasperFpga(
                ip, timeout=cfg['skarab']['timeout'],
                retries=cfg['skarab']['retries']))
        except Exception as exc:
            # falha tipica de operacao (IP errado, placa desligada, rede): sai
            # com mensagem limpa em vez de traceback do casperfpga
            message = ' '.join(str(exc).split()) or type(exc).__name__
            raise SystemExit('  [erro] nao foi possivel conectar na SKARAB %s: %s'
                             % (ip, message))
    return skarabs


def load_fpg(skarabs, cfg):
    """Programa o FPG (ou apenas le o memory map, quando fpg.upload = false)."""
    fpg_file = cfg['fpg']['file']
    for skarab in skarabs:
        if cfg['fpg']['upload']:
            LOG.info('%s: programando com %s', skarab.host, os.path.basename(fpg_file))
            skarab.upload_to_ram_and_program(fpg_file)
        else:
            LOG.info('%s: lendo o memory map de %s (sem reprogramar)',
                     skarab.host, os.path.basename(fpg_file))
            skarab.get_system_information(fpg_file)


def register_exists(skarab, name):
    """True quando o registrador existe no design carregado."""
    memory_devices = getattr(skarab, 'memory_devices', None)
    if not memory_devices:
        return True                     # sem memory map: tenta escrever
    return name in memory_devices


def write_registers(skarab, values, label='registradores'):
    """
    Escreve `{nome: valor}` na SKARAB, ignorando nomes ausentes no design.

    :return: (escritos, ignorados)
    """
    written, skipped = [], []
    for name, value in (values or {}).items():
        if value is None:
            continue                    # None = nao escrever (default do YAML)
        if not register_exists(skarab, name):
            skipped.append(name)
            continue
        skarab.write_int(name, coerce_register_value(value))
        written.append(name)
    if written:
        LOG.debug('%s: %s escritos: %s', skarab.host, label, ', '.join(written))
    if skipped:
        LOG.warning('%s: %s ignorados (ausentes no design): %s',
                    skarab.host, label, ', '.join(skipped))
    return written, skipped


def pulse_registers(skarabs, names):
    """Escreve 1 e em seguida 0 nos registradores de pulso (ex.: rst_cpoge)."""
    for name in names or []:
        for skarab in skarabs:
            if not register_exists(skarab, name):
                LOG.warning('%s: pulso ignorado (%s ausente no design)',
                            skarab.host, name)
                continue
            skarab.write_int(name, 1)
            skarab.write_int(name, 0)


def set_pps(skarabs, cfg):
    """Sincroniza os contadores UTC das SKARABs ao proximo PPS."""
    software_pps = bool(cfg['adc']['software_pps'])
    mask = 0x2 if software_pps else 0x0

    LOG.info('sincronizando ao PPS (%s)',
             'gerado por software' if software_pps else 'de hardware')
    frac_time = np.mod(time.time(), 1.0)         # evita iniciar colado no PPS
    if frac_time > 0.8:
        time.sleep(1.1 - frac_time)
        frac_time = np.mod(time.time(), 1.0)

    utc_time = int(time.time()) + 1              # sincroniza no proximo PPS
    for skarab in skarabs:
        skarab.write_int('utc_time', utc_time)
        skarab.write_int('sw_pps', mask)

    if software_pps:                             # aguarda a fronteira UTC
        time.sleep(1.0 - frac_time)
    for skarab in skarabs:                       # dispara a captura do PPS
        skarab.write_int('sw_pps', mask | 0x5)
    if not software_pps:                         # PPS de hardware: aguarda ocorrer
        time.sleep(1.0)
    for skarab in skarabs:                       # libera o LOAD_PPS
        skarab.write_int('sw_pps', mask)


def configure_spead(skarabs, cfg):
    """
    Aponta o stream SPEAD para o destino configurado.

    O firmware e quem emite o stream; aqui apenas escrevemos os registradores de
    destino (`spead.registers`) nas SKARABs que possuirem esses nomes.
    """
    if not cfg['spead']['enabled']:
        LOG.info('SPEAD desabilitado na configuracao (spead.enabled = false)')
        return
    registers = cfg['spead']['registers']
    if not any(value is not None for value in registers.values()):
        LOG.info('SPEAD: nenhum destino configurado (dest_ip/dest_port = null)')
        return
    LOG.info('configurando o destino do SPEAD: %s'
             % ', '.join('%s=%s' % item for item in sorted(registers.items())
                         if item[1] is not None))
    for skarab in skarabs:
        write_registers(skarab, registers, label='SPEAD')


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
        info = getattr(device, 'device_info', None)
        if not info or info.get('tag') not in ADC_YELLOW_BLOCK_TAGS:
            continue
        blocks.append({
            'name': getattr(device, 'name', name),
            'tag': info['tag'],
            'role': getattr(device, 'master_slave', None),
            'mezzanine_site': getattr(device, 'mezzanine_site', None),
            'device': device,
        })
    if not blocks:
        raise SystemExit('  [erro] nenhum Yellow Block de SKARAB ADC (%s) '
                         'no design carregado' % ', '.join(ADC_YELLOW_BLOCK_TAGS))
    blocks.sort(key=lambda block: 0 if block['role'] == 'Master' else 1)
    return blocks, blocks[0]['tag']


def get_adcs(skarabs, cfg):
    """
    Cria a lista de objetos de ADC (um por placa) e a lista de slaves.

    :return: (adcs, slaves, blocks, yb_type)
    """
    blocks, yb_type = discover_adc_yellow_blocks(skarabs[0])
    adcs = []
    for skarab in skarabs:
        for block in blocks:
            adcs.append(block['device'])
    slaves = adcs[1:] if len(adcs) > 1 else []
    return adcs, slaves, blocks, yb_type


def configure_adcs(adcs, slaves, cfg, yb_type):
    """Configura, sincroniza e habilita a saida de dados das placas ADC."""
    adc_cfg = cfg['adc']
    nyquist_zone = NYQUIST_ZONES[adc_cfg['nyquist_zone']]

    for adc in adcs:
        adc.enable_skarab_adc_dout(False)

    LOG.info('configurando %d ADC(s): nyquist=%s, decimacao=%s, reamostrador=%s',
             len(adcs), adc_cfg['nyquist_zone'], adc_cfg['decimation_rate'],
             adc_cfg['resampler'])
    for adc in adcs:
        adc.configure_skarab_adc(nyquist_zone, adc_cfg['decimation_rate'],
                                 adc_cfg['resampler'])

    LOG.info('sincronizando as placas ADC')
    adcs[0].sync_skarab_adc(slaves)

    LOG.info('aplicando modo de dados e ganhos por canal')
    for adc in adcs:
        adc.set_skarab_adc_data_mode(DATA_MODES[adc_cfg['data_mode']])
        for channel, gain in enumerate(adc_cfg['channels_gain']):
            adc.set_skarab_adc_channel_gain(channel, gain)

    actual_ddc_freq = None
    if yb_type == sd.YB_SKARAB_ADC4X3G_14:
        LOG.info('ajustando a frequencia central dos DDCs para %d Hz',
                 adc_cfg['ddc_centre_freq_hz'])
        for adc in adcs:
            for channel in range(MAX_CHANNELS):
                actual_ddc_freq = adc.configure_skarab_adc_ddcs(
                    channel, adc_cfg['ddc_centre_freq_hz'])[0]
    else:
        LOG.info('design em modo Bypass: DDC nao e configurado')

    clock_source = None
    system_info = getattr(adcs[0].parent, 'system_info', None)
    if system_info:
        clock_source = system_info.get('clk_src')
    LOG.info('fonte de clock do IP do usuario: %s', clock_source)

    # o reset do ADC depende da fonte de clock do IP do usuario; fazer o reset
    # depois do sync mantem as placas alinhadas em ambos os casos
    for adc in adcs:
        adc.reset_skarab_adc()

    adcs[0].sync_skarab_adc(slaves)
    for adc in adcs:
        adc.enable_skarab_adc_dout(True)

    return {
        'yb_type': yb_type,
        'clock_source': clock_source,
        'actual_ddc_centre_freq': actual_ddc_freq,
    }


# --------------------------------------------------------------------------- #
#  Captura                                                                     #
# --------------------------------------------------------------------------- #
def get_data(skarab, cfg):
    """
    Le uma acumulacao: contador + blocos de memoria, intercalando os blocos.

    :return: (numero da acumulacao, array de amostras)
    """
    capture_cfg = cfg['capture']
    acc_n = skarab.read_uint(capture_cfg['acc_counter'])

    chunks = []
    for block in capture_cfg['blocks']:
        size_bytes = skarab.memory_devices[block].length_bytes
        raw = skarab.read(block, size_bytes, 0)
        chunks.append(struct.unpack('>%dL' % (size_bytes // 4), raw))

    if capture_cfg['interleave'] and len(chunks) > 1:
        half = min(len(chunk) // 2 for chunk in chunks)
        samples = []
        for index in range(half):
            for chunk in chunks:
                samples.append(chunk[index])
        for chunk in chunks:                     # cauda, se os blocos nao casarem
            samples.extend(chunk[2 * half:])
        samples = np.array(samples, dtype=float)
    else:
        samples = np.array(chunks[0], dtype=float)

    if capture_cfg['fftshift']:
        samples = np.fft.fftshift(samples[::-1])
    return acc_n, samples


def report_accumulation(acc_n, samples, cfg):
    """Resume a acumulacao lida (substitui o plot da versao original)."""
    peak = float(np.amax(samples))
    index = int(np.argmax(samples))
    bandwidth_mhz = RESAMPLER_BANDWIDTHS_MHZ[cfg['adc']['resampler']]
    ddc_mhz = cfg['adc']['ddc_centre_freq_hz'] / 1.0e6
    freq_mhz = (-len(samples) / 2.0 + index) * (bandwidth_mhz / len(samples)) + ddc_mhz
    power_db = 10.0 * np.log10(peak) if peak > 0 else float('-inf')
    LOG.info('acc %s: %d amostras, pico %.2f dB em %.2f MHz (canal %s)',
             acc_n, len(samples), power_db, freq_mhz, cfg['capture']['channel'])


def capture(skarabs, cfg):
    """Le as acumulacoes novas ate `capture.max_accumulations` (0 = indefinido)."""
    capture_cfg = cfg['capture']
    limit = capture_cfg['max_accumulations']
    last_acc_n = None
    count = 0
    LOG.info('lendo acumulacoes (blocos: %s); Ctrl+C para encerrar',
             ', '.join(capture_cfg['blocks']))
    while True:
        acc_n, samples = get_data(skarabs[0], cfg)
        if acc_n != last_acc_n:
            last_acc_n = acc_n
            count += 1
            report_accumulation(acc_n, samples, cfg)
            if limit and count >= limit:
                LOG.info('limite de %d acumulacoes atingido', limit)
                break
        time.sleep(capture_cfg['poll_interval_s'])


# --------------------------------------------------------------------------- #
#  Relatorio                                                                   #
# --------------------------------------------------------------------------- #
def print_header(title):
    print('-' * len(title))
    print(title)
    print('-' * len(title))


def print_test_parameters(cfg, state, blocks):
    """Imprime os parametros da execucao (para a ficha de intervencao)."""
    adc_cfg = cfg['adc']
    print('---------------')
    print('TEST PARAMETERS')
    print('---------------')
    print('FPG file: %s' % (cfg['fpg']['file'] or '-'))
    print('Number of SKARABs: %d' % len(cfg['skarab']['ips']))
    print('SKARAB IP(s): %s' % ', '.join(cfg['skarab']['ips']))
    print('SKARAB ADC Yellow Block Names: %s'
          % ', '.join(block['name'] for block in blocks))
    print('SKARAB ADC Mezzanine Sites: %s'
          % ', '.join(str(block['mezzanine_site']) for block in blocks))

    yb_type = state.get('yb_type')
    if yb_type == sd.YB_SKARAB_ADC4X3G_14:
        print('SKARAB ADC Yellow Block type: 3 GHz, dec-by-4, DDC mode')
    elif yb_type == sd.YB_SKARAB_ADC4X3G_14_BYP:
        print('SKARAB ADC Yellow Block type: 2.8 GHz, full-bandwidth (Bypass)')

    print('Total Number of SKARAB ADCs: %d' % len(state.get('adcs', [])))

    clock_source = state.get('clock_source')
    if clock_source == 'sys_clk':
        print('User IP clock source: SYS_CLK')
    elif clock_source == 'adc_clk':
        print('User IP clock source: ADC_CLK')

    if yb_type == sd.YB_SKARAB_ADC4X3G_14:
        print('Specified DDC Centre Frequency: %d Hz' % adc_cfg['ddc_centre_freq_hz'])
        print('Actual DDC Centre Frequency: %s Hz'
              % state.get('actual_ddc_centre_freq'))

    print('SKARAB ADC data mode: %s'
          % ('ADC DATA' if adc_cfg['data_mode'] == 'adc' else 'Ramp'))
    for channel, gain in enumerate(adc_cfg['channels_gain']):
        print('Channel %d gain (dB): %s' % (channel, gain))
    print('Nyquist zone optimisation: %s' % adc_cfg['nyquist_zone'].capitalize())
    print('Resampler output bandwidth: %.0f MHz'
          % RESAMPLER_BANDWIDTHS_MHZ[adc_cfg['resampler']])
    for name, value in sorted(cfg['registers'].items()):
        print('Register %s = %s' % (name, value))


def describe_plan(cfg):
    """Descreve o que seria executado (usado no --dry-run)."""
    print('Configuracao efetiva:')
    print('  SKARAB(s)      : %s' % ', '.join(cfg['skarab']['ips']))
    print('  FPG            : %s (%s)'
          % (cfg['fpg']['file'] or '-',
             'programar' if cfg['fpg']['upload'] else 'apenas memory map'))
    print('  ADC            : nyquist=%s, modo=%s, decimacao=%s, reamostrador=%s'
          % (cfg['adc']['nyquist_zone'], cfg['adc']['data_mode'],
             cfg['adc']['decimation_rate'], cfg['adc']['resampler']))
    print('  Ganhos (dB)    : %s' % cfg['adc']['channels_gain'])
    print('  DDC            : %.0f Hz' % cfg['adc']['ddc_centre_freq_hz'])
    print('  Banda de saida : %.0f MHz'
          % RESAMPLER_BANDWIDTHS_MHZ[cfg['adc']['resampler']])
    print('  Registradores  : %s' % ', '.join(
        '%s=%s' % item for item in sorted(cfg['registers'].items())))
    print('  Pulsos         : %s' % ', '.join(cfg['pulse_registers']))
    print('  SPEAD          : %s'
          % ('habilitado' if cfg['spead']['enabled'] else 'desabilitado'))
    destinos = [(name, value) for name, value in sorted(cfg['spead']['registers'].items())
                if value is not None]
    if destinos:
        for name, value in destinos:
            print('      %-12s = %s' % (name, value))
    else:
        print('      (nenhum destino configurado)')
    print('  Captura        : blocos=%s, contador=%s, limite=%s'
          % (', '.join(cfg['capture']['blocks']), cfg['capture']['acc_counter'],
             cfg['capture']['max_accumulations'] or 'indefinido'))


def run(cfg):
    """Executa a sequencia completa de aquisicao."""
    state = {}
    print_header('SKARAB ADC SYNCHRONISED SAMPLING - UIRAPURU DECIMATION8/1K')

    # 1. SKARAB + FPG
    skarabs = get_skarabs(cfg)
    load_fpg(skarabs, cfg)

    # 2. ADCs
    adcs, slaves, blocks, yb_type = get_adcs(skarabs, cfg)
    state.update({'adcs': adcs, 'slaves': slaves, 'blocks': blocks,
                  'yb_type': yb_type})
    LOG.info('%d ADC(s) encontrados (%s)', len(adcs), yb_type)

    if cfg['runtime']['prompt_before_capture']:
        raw_input('Press Enter to continue with the ADC data captures')

    # 3. PPS, ADC e SPEAD
    set_pps(skarabs, cfg)
    state.update(configure_adcs(adcs, slaves, cfg, yb_type))
    configure_spead(skarabs, cfg)

    # 4. Registradores de runtime
    LOG.info('aplicando registradores: %s', ', '.join(sorted(cfg['registers'])))
    for skarab in skarabs:
        write_registers(skarab, cfg['registers'])
    pulse_registers(skarabs, cfg['pulse_registers'])

    print_test_parameters(cfg, state, blocks)

    # 5. Leitura das acumulacoes
    capture(skarabs, cfg)
    return state


# --------------------------------------------------------------------------- #
#  CLI / main                                                                  #
# --------------------------------------------------------------------------- #
def build_arg_parser():
    parser = argparse.ArgumentParser(
        prog=SCRIPT_NAME,
        description='Carrega o FPG, configura os ADCs da SKARAB e le as '
                    'acumulacoes. A configuracao vem do YAML default '
                    '(../yaml/%s%s); a CLI sobrepoe o arquivo.'
                    % (SCRIPT_NAME, CONFIG_SUFFIX))
    parser.add_argument('--file', metavar='ARQ',
                        help='arquivo YAML de configuracao (default: ../yaml/%s%s)'
                             % (SCRIPT_NAME, CONFIG_SUFFIX))
    parser.add_argument('--skarab', action='append', metavar='IP',
                        help='IP/hostname da SKARAB (repita para varias; a '
                             'primeira e o Master)')
    parser.add_argument('-b', '--fpg', metavar='ARQ', help='arquivo .fpg do design')
    parser.add_argument('--no-upload', action='store_true',
                        help='nao reprograma o FPGA (apenas le o memory map)')
    parser.add_argument('-l', '--acc-len', dest='acc_len', type=int,
                        help='comprimento da acumulacao (registrador acc_len)')
    parser.add_argument('--nyquist', choices=sorted(NYQUIST_ZONES),
                        help='zona de Nyquist para otimizacao do ADC')
    parser.add_argument('--data-mode', dest='data_mode', choices=sorted(DATA_MODES),
                        help='modo dos dados do ADC (adc|ramp)')
    parser.add_argument('--resampler', type=int,
                        help='reamostrador do FPGA: 0=375, 1=320, 2=256 MHz')
    parser.add_argument('--ddc-freq', dest='ddc_freq', type=int,
                        help='frequencia central dos DDCs (Hz)')
    parser.add_argument('--gain', type=int, nargs=4,
                        metavar=('CH0', 'CH1', 'CH2', 'CH3'),
                        help='ganho por canal em dB (-6 a 15)')
    parser.add_argument('--max-accumulations', dest='max_accumulations', type=int,
                        help='encerra apos N acumulacoes (0 = indefinido)')
    parser.add_argument('--no-prompt', action='store_true',
                        help='nao espera o Enter antes da captura')
    parser.add_argument('--print-config', action='store_true',
                        help='imprime a configuracao efetiva (YAML) e sai')
    parser.add_argument('--dump-config', metavar='ARQ',
                        help='grava a configuracao efetiva em ARQ (.yaml/.json) e sai')
    parser.add_argument('--dry-run', action='store_true',
                        help='valida a configuracao e mostra os passos, sem hardware')
    parser.add_argument('--log-level', dest='log_level',
                        choices=('DEBUG', 'INFO', 'WARNING', 'ERROR'))
    return parser


def setup_logging(level):
    logging.basicConfig(format='%(asctime)s %(levelname)-7s %(message)s',
                        datefmt='%H:%M:%S', level=getattr(logging, level.upper()))
    logging.getLogger('casperfpga').setLevel(logging.WARNING)


def main(argv=None):
    args = build_arg_parser().parse_args(argv)
    # logging ativo desde o inicio: os avisos de validacao (--dry-run/--print-config)
    # precisam aparecer antes de a configuracao definir o nivel definitivo
    setup_logging(args.log_level or 'INFO')
    cfg, config_path = load_config(args)
    setup_logging(cfg['runtime']['log_level'])
    LOG.info('configuracao: %s', config_path or 'defaults do script')

    if args.print_config:
        print(config_as_text(cfg))
        return 0

    if args.dump_config:
        dump_config(cfg, args.dump_config)
        LOG.info('configuracao gravada em %s', args.dump_config)
        return 0

    if args.dry_run:
        describe_plan(cfg)
        LOG.info('--dry-run: nenhum hardware foi acessado')
        return 0

    try:
        run(cfg)
    except KeyboardInterrupt:
        print()
        LOG.info('interrompido pelo operador')
        return 130

    print_header('SKARAB ADC SYNCHRONISED SAMPLING AND SPECTROMETER TEST COMPLETE')
    return 0


if __name__ == '__main__':
    sys.exit(main())
