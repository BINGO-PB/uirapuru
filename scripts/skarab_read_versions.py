#!/usr/bin/env python2.7
# coding: utf-8
# =============================================================================
#  skarab_read_versions.py
#  ---------------------------------------------------------------------------
#  Leitura dos parâmetros/versões da SKARAB para documentação (ficha de
#  intervenção). O script apenas LÊ — não programa, não apaga, não altera nada.
#
#  Lê os oito valores exigidos pelo manual POP-SKARAB-ADC-001 (§3 e §6):
#      1. Virtex-7 FPGA firmware
#      2. Virtex-7 FPGA embedded software
#      3. Virtex-7 FPGA SoC
#      4. Spartan-3AN FPGA firmware
#      5. QSFP+ mezzanine embedded software   (não exposto pelo casperfpga)
#      6. QSFP+ mezzanine bootloader
#      7. ADC4x3G mezzanine 0 embedded software
#      8. ADC4x3G mezzanine 1 embedded software
#  e também a identificação da placa (IP/hostname/MAC) + hash do .fpg, quando
#  informado, além do estado da imagem (golden/multiboot/toolflow).
#
#  Saídas: Markdown (tabela pronta para a ficha) e JSON (automação/diff).
#
#  Códigos de saída: 0 = ok | 2 = alguma leitura falhou | 3 = falha de conexão
#
#  Requer o casperfpga da Peralex (instalado no venv python2.7):
#      make skarab_versions HOST=10.0.7.2
#      venvs/casperfpga27/bin/python scripts/skarab_read_versions.py 10.0.7.2 \
#          --serial 12345 --asset INPE-0007 --md docs/versoes.md \
#          --json data/versoes.json
#
#  Sem hardware disponível, use --mock para exercitar o relatório:
#      venvs/casperfpga27/bin/python scripts/skarab_read_versions.py 10.0.7.2 --mock
# =============================================================================

import argparse
import collections
import datetime
import hashlib
import json
import logging
import os
import socket
import sys

# --- casperfpga (obrigatório exceto em --mock) -------------------------------
try:
    import casperfpga
    from casperfpga import skarab_definitions as sd

    CASPERFPGA_IMPORT_ERROR = None
except ImportError as _exc:  # pragma: no cover - depende do ambiente
    casperfpga = None
    sd = None
    CASPERFPGA_IMPORT_ERROR = _exc

# --- referência do manual POP-SKARAB-ADC-001 §3 (registro histórico) ---------
REFERENCE = collections.OrderedDict(
    [
        ("virtex7_fpga_firmware", "6.2"),
        ("virtex7_fpga_embedded_software", "6.1"),
        ("virtex7_fpga_soc", "6.2"),
        ("spartan3an_fpga_firmware", "1.6"),
        ("qsfp_mezzanine_embedded_software", "1.3"),
        ("qsfp_mezzanine_bootloader", "1.1"),
        ("adc4x3g_mezzanine0_embedded_software", "2.1"),
        ("adc4x3g_mezzanine1_embedded_software", "2.1"),
    ]
)

VERSION_LABELS = collections.OrderedDict(
    [
        ("virtex7_fpga_firmware", "Virtex-7 FPGA firmware"),
        ("virtex7_fpga_embedded_software", "Virtex-7 FPGA embedded software"),
        ("virtex7_fpga_soc", "Virtex-7 FPGA SoC"),
        ("spartan3an_fpga_firmware", "Spartan-3AN FPGA firmware"),
        ("qsfp_mezzanine_embedded_software", "QSFP+ mezzanine embedded software"),
        ("qsfp_mezzanine_bootloader", "QSFP+ mezzanine bootloader"),
        (
            "adc4x3g_mezzanine0_embedded_software",
            "ADC4x3G mezzanine 0 embedded software",
        ),
        (
            "adc4x3g_mezzanine1_embedded_software",
            "ADC4x3G mezzanine 1 embedded software",
        ),
    ]
)

# Valores simulados (--mock): iguais à referência do manual §3.
MOCK_VERSIONS = collections.OrderedDict(
    [
        ("virtex7_fpga_firmware", "6.2"),
        ("virtex7_fpga_embedded_software", "6.1"),
        ("virtex7_fpga_soc", "6.2"),
        ("spartan3an_fpga_firmware", "1.6"),
        ("qsfp_mezzanine_embedded_software", None),
        ("qsfp_mezzanine_bootloader", "1.1"),
        ("adc4x3g_mezzanine0_embedded_software", "2.1"),
        ("adc4x3g_mezzanine1_embedded_software", "2.1"),
    ]
)

QSFP_SW_NOTE = (
    "não exposto pela API do casperfpga (Peralex/main); "
    "registrar manualmente a partir da documentação da Peralex"
)


# --------------------------------------------------------------------------- #
#  Utilitários                                                                 #
# --------------------------------------------------------------------------- #
def _to_text(value):
    """Normaliza bytes -> unicode (gravação em Python 2)."""
    if sys.version_info[0] == 2 and isinstance(value, str):
        return value.decode("utf-8")
    return value


def _write_text(path, text):
    """
    Grava o arquivo em UTF-8 de forma portável (Python 2 e 3).

    Não usa `encoding=` porque o `open()` do Python 2 não aceita esse argumento:
    o conteúdo é codificado explicitamente e escrito em modo binário.
    """
    text = _to_text(text)
    data = text.encode("utf-8") if not isinstance(text, bytes) else text
    with open(path, "wb") as fh:
        fh.write(data)


def _to_unicode(value):
    """Converte recursivamente bytes -> unicode (evita UnicodeDecodeError no json)."""
    if isinstance(value, dict):
        result = value.__class__()
        for key, item in value.items():
            result[_to_unicode(key)] = _to_unicode(item)
        return result
    if isinstance(value, (list, tuple)):
        return value.__class__(_to_unicode(item) for item in value)
    if sys.version_info[0] == 2 and isinstance(value, str):
        return value.decode("utf-8")
    return value


def _json_text(report):
    """JSON indentado em UTF-8, compatível com Python 2 e 3."""
    text = json.dumps(_to_unicode(report), indent=2, ensure_ascii=False)
    if sys.version_info[0] == 2:
        text = text if isinstance(text, unicode) else text.decode("utf-8")
        return text + "\n"
    return text + "\n"


def _md5_sha256(path):
    md5 = hashlib.md5()
    sha256 = hashlib.sha256()
    size = 0
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            md5.update(chunk)
            sha256.update(chunk)
    return collections.OrderedDict(
        [
            ("path", path),
            ("size_bytes", size),
            ("md5", md5.hexdigest()),
            ("sha256", sha256.hexdigest()),
        ]
    )


def _peek_fpg(path):
    """Leitura mínima do .fpg: variante do ADC e hash do arquivo (para a ficha)."""
    tags = set()
    try:
        with open(path, "rb") as fh:
            header = fh.readline().decode("latin-1").strip()
            if header != "#!/bin/kcpfpg":
                return {"error": "não parece um .fpg (primeira linha: %r)" % header}
            for raw in fh:
                line = raw.decode("latin-1").rstrip("\r\n")
                if line.strip() == "?quit":
                    break
                if line.startswith("?meta"):
                    fields = line.split(None, 4)
                    if len(fields) >= 3:
                        tags.add(fields[2])
    except OSError as exc:
        return {"error": str(exc)}

    variant = None
    if "xps:skarab_adc4x3g_14_byp" in tags:
        variant = "bypass"
    elif "xps:skarab_adc4x3g_14" in tags:
        variant = "ddc"

    info = collections.OrderedDict()
    info["variant"] = variant
    info["adc_yellow_blocks"] = sorted(t for t in tags if "skarab_adc" in t)
    try:
        info["file"] = _md5_sha256(path)
    except OSError as exc:
        info["error"] = str(exc)
    return info


def _lookup_mac(ip_address):
    """MAC pela tabela ARP do host de controle (best-effort)."""
    try:
        with open("/proc/net/arp", "r") as fh:
            fh.readline()  # cabeçalho
            for line in fh:
                fields = line.split()
                if len(fields) >= 4 and fields[0] == ip_address:
                    if fields[3] not in ("00:00:00:00:00:00", ""):
                        return fields[3]
    except OSError:
        pass
    return None


def _reverse_dns(ip_address):
    try:
        return socket.gethostbyaddr(ip_address)[0]
    except (OSError, socket.herror, socket.gaierror):
        return None


class Reader:
    """Leitor das versões/parâmetros da SKARAB (real ou simulado)."""

    def __init__(
        self, host, timeout=1.0, retries=3, mock=False, read_adc=True, logger=None
    ):
        self.host = host
        self.timeout = timeout
        self.retries = retries
        self.mock = mock
        self.read_adc = read_adc
        self.errors = collections.OrderedDict()
        self.notes = []
        self.fpga = None
        self.transport = None
        self.connected = False

    # -- infraestrutura ---------------------------------------------------- #
    def connect(self):
        if self.mock:
            self.connected = True
            self.notes.append("MODO SIMULADO (--mock): nenhum hardware foi acessado")
            return
        if casperfpga is None:
            raise SystemExit(
                "  [erro] casperfpga não encontrado neste interpretador (%s).\n"
                "         use o venv python2.7: make skarab_versions HOST=%s"
                % (sys.executable, self.host)
            )
        self.fpga = casperfpga.CasperFpga(
            self.host, timeout=self.timeout, retries=self.retries
        )
        self.transport = self.fpga.transport
        self.connected = True

    def _safe(self, key, function, label=None):
        """Executa uma leitura capturando a falha (a ficha registra o erro)."""
        if self.mock:
            return None
        try:
            return function()
        except Exception as exc:  # noqa: BLE001
            message = " ".join(str(exc).split())  # normaliza espaços
            self.errors[key] = "%s: %s" % (type(exc).__name__, message)
            if label:
                self.notes.append("falha ao ler %s (%s)" % (label, key))
            return None

    # -- leituras ----------------------------------------------------------- #
    def read_versions(self):
        version = collections.OrderedDict((key, None) for key in VERSION_LABELS)
        image_flags = collections.OrderedDict()

        if self.mock:
            version.update(MOCK_VERSIONS)
            image_flags.update(
                [
                    ("golden_image", False),
                    ("multiboot_image", False),
                    ("toolflow_image", True),
                ]
            )
            return version, image_flags

        if not self.connected:
            # sem conexão não faz sentido repetir a falha em cada leitura
            return version, image_flags

        def _virtex7():
            golden, multiboot, firmware = self.transport.get_virtex7_firmware_version(
                timeout=self.timeout, retries=self.retries
            )
            image_flags["golden_image"] = bool(golden)
            image_flags["multiboot_image"] = bool(multiboot)
            image_flags["toolflow_image"] = not (golden or multiboot)
            return firmware

        version["virtex7_fpga_firmware"] = self._safe(
            "virtex7_fpga_firmware", _virtex7, "Virtex-7 FPGA firmware"
        )
        version["virtex7_fpga_embedded_software"] = self._safe(
            "virtex7_fpga_embedded_software",
            lambda: self.transport.get_embedded_software_version(
                timeout=self.timeout, retries=self.retries
            ),
            "Virtex-7 FPGA embedded software",
        )
        version["virtex7_fpga_soc"] = self._safe(
            "virtex7_fpga_soc",
            lambda: self.transport.get_microblaze_hardware_version(),
            "Virtex-7 FPGA SoC",
        )
        version["spartan3an_fpga_firmware"] = self._safe(
            "spartan3an_fpga_firmware",
            lambda: self.transport.get_spartan_firmware_version(),
            "Spartan-3AN FPGA firmware",
        )
        version["qsfp_mezzanine_bootloader"] = self._safe(
            "qsfp_mezzanine_bootloader",
            self._read_qsfp_bootloader,
            "QSFP+ mezzanine bootloader",
        )

        # QSFP+ mezzanine embedded software: sem API no casperfpga (Peralex/main)
        version["qsfp_mezzanine_embedded_software"] = None
        self.notes.append("QSFP+ mezzanine embedded software: " + QSFP_SW_NOTE)

        if self.read_adc:
            for mezzanine in (0, 1):
                key = "adc4x3g_mezzanine%d_embedded_software" % mezzanine
                version[key] = self._safe(
                    key,
                    lambda m=mezzanine: self._read_adc_version(m),
                    "ADC4x3G mezzanine %d" % mezzanine,
                )
        else:
            self.notes.append("leitura das versões dos ADCs desabilitada (--no-adc)")

        return version, image_flags

    def _read_qsfp_bootloader(self):
        """O bootloader do QSFP+ vem no pacote de versão do software embarcado."""
        request = sd.GetEmbeddedSoftwareVersionReq()
        response = self.transport.send_packet(
            request, timeout=self.timeout, retries=self.retries
        )
        if response is None:
            return None
        packet = response.packet
        major = packet.get("qsfp_bootloader_version_major")
        minor = packet.get("qsfp_bootloader_version_minor")
        if major is None or minor is None:
            return None
        return "%d.%d" % (major, minor)

    def _read_adc_version(self, mezzanine_site):
        """
        Lê a versão do software embarcado do ADC4x3G da mezzanine indicada.

        Mesma sequência usada por `SkarabAdc.get_adc_embedded_software_version`,
        mas sem precisar do .fpg do design: o barramento I2C da mezzanine existe
        independentemente do bitstream carregado (interface = mezzanine + 1).
        """
        interface = mezzanine_site + 1
        self.transport.write_i2c(
            interface, sd.STM_I2C_DEVICE_ADDRESS, sd.ADC_FIRMWARE_MAJOR_VERSION_REG
        )
        major = self.transport.read_i2c(interface, sd.STM_I2C_DEVICE_ADDRESS, 1)
        self.transport.write_i2c(
            interface, sd.STM_I2C_DEVICE_ADDRESS, sd.ADC_FIRMWARE_MINOR_VERSION_REG
        )
        minor = self.transport.read_i2c(interface, sd.STM_I2C_DEVICE_ADDRESS, 1)
        if not major or not minor:
            return None
        return "%d.%d" % (major[0], minor[0])

    def read_extras(self):
        extras = collections.OrderedDict()
        if not self.connected:
            return extras
        if self.mock:
            extras["spartan_checksum"] = 0
            extras["spartan_checksum_read"] = False
            return extras
        checksum = self._safe(
            "spartan_checksum",
            lambda: self.transport.get_spartan_checksum(),
            "checksum do Spartan",
        )
        extras["spartan_checksum"] = checksum
        extras["casperfpga_version"] = getattr(casperfpga, "__version__", None)
        return extras


# --------------------------------------------------------------------------- #
#  Relatório                                                                   #
# --------------------------------------------------------------------------- #
def _status(value, reference):
    if not value:
        return "nao_lido"
    if not reference:
        return "sem_referencia"
    return "igual" if str(value) == str(reference) else "diferente"


def build_report(args):
    reader = Reader(
        args.host,
        timeout=args.timeout,
        retries=args.retries,
        mock=args.mock,
        read_adc=not args.no_adc,
    )
    try:
        reader.connect()
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        # registra a falha de conexão e segue montando o relatório (tudo
        # 'nao_lido'), para que a ficha documente a tentativa
        reader.errors["connect"] = "%s: %s" % (
            type(exc).__name__,
            " ".join(str(exc).split()),
        )
        reader.notes.append("não foi possível estabelecer conexão com a SKARAB")
    versions, image_flags = reader.read_versions()
    extras = reader.read_extras()

    ip_address = args.ip or args.host
    if not args.mock:
        try:
            ip_address = socket.gethostbyname(args.host)
        except (OSError, socket.gaierror):
            ip_address = args.host

    board = collections.OrderedDict()
    board["host"] = args.host
    board["ip"] = ip_address
    board["hostname"] = args.hostname or (
        None if args.mock else _reverse_dns(ip_address)
    )
    board["mac"] = args.mac or (None if args.mock else _lookup_mac(ip_address))
    board["serial"] = args.serial
    board["asset_tag"] = args.asset
    board["operator"] = args.operator
    board["station"] = args.station or socket.gethostname()

    if args.fpg:
        board["fpg"] = _peek_fpg(args.fpg)
        board["fpg"]["name"] = os.path.splitext(os.path.basename(args.fpg))[0]
    else:
        board["fpg"] = None

    table = collections.OrderedDict()
    for key, label in VERSION_LABELS.items():
        reference = None if args.no_reference else REFERENCE.get(key)
        value = versions.get(key)
        entry = collections.OrderedDict()
        entry["label"] = label
        entry["value"] = value
        entry["reference"] = reference
        entry["status"] = _status(value, reference)
        if key == "qsfp_mezzanine_embedded_software":
            entry["available"] = False
            entry["note"] = QSFP_SW_NOTE
        else:
            entry["available"] = value is not None
        if key.startswith("adc4x3g"):
            entry["target_version"] = args.adc_target
            entry["meets_target"] = (
                None if not value else str(value) == str(args.adc_target)
            )
        table[key] = entry

    adc_summary = collections.OrderedDict()
    adc_values = [
        versions.get("adc4x3g_mezzanine0_embedded_software"),
        versions.get("adc4x3g_mezzanine1_embedded_software"),
    ]
    adc_summary["mezzanines_with_version"] = sum(1 for v in adc_values if v)
    adc_summary["target_version"] = args.adc_target
    adc_summary["both_meet_target"] = bool(
        adc_values[0]
        and adc_values[1]
        and all(str(v) == str(args.adc_target) for v in adc_values)
    )

    warnings = []
    if reader.errors:
        warnings.append("algumas leituras falharam; ver a seção de erros")
    if not args.mock and not versions.get("virtex7_fpga_firmware"):
        warnings.append(
            "nenhuma versão foi lida — verificar rede/alimentação da SKARAB"
        )
    for key, entry in table.items():
        if entry["status"] == "diferente":
            warnings.append(
                "%s lido (%s) difere da referência do manual (%s) — "
                "apenas registrar, não rebaixar versões"
                % (entry["label"], entry["value"], entry["reference"])
            )
    if (
        args.read_adc_target_warning
        if hasattr(args, "read_adc_target_warning")
        else adc_values and not adc_summary["both_meet_target"]
    ):
        present = [v for v in adc_values if v]
        if present:
            warnings.append(
                "firmware do ADC não é o meta (%s): lido %s"
                % (args.adc_target, ", ".join(str(v) for v in present))
            )

    report = collections.OrderedDict()
    report["schema"] = "uirapuru.skarab.versions/1"
    report["generated_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    report["mock"] = bool(args.mock)
    report["mode"] = "somente leitura (nada é programado ou alterado)"
    report["board"] = board
    report["versions"] = table
    report["adc_summary"] = adc_summary
    report["image"] = image_flags
    report["extras"] = extras
    report["errors"] = reader.errors
    report["notes"] = reader.notes
    report["warnings"] = warnings
    return report


def render_markdown(report):
    board = report["board"]
    lines = []
    add = lines.append

    add("# SKARAB — parâmetros e versões")
    add("")
    add("| Item | Valor |")
    add("| --- | --- |")
    add("| Data/hora da leitura | %s |" % report["generated_at"])
    add("| Modo | %s |" % report["mode"])
    if report["mock"]:
        add("| ATENÇÃO | execução simulada (--mock): dados não são do hardware |")
    add("")

    add("## Identificação")
    add("")
    add("| Campo | Valor |")
    add("| --- | --- |")
    for key, label in (
        ("host", "Host informado"),
        ("ip", "Endereço IP"),
        ("hostname", "Hostname (DNS reverso)"),
        ("mac", "MAC"),
        ("serial", "Número de série"),
        ("asset_tag", "Patrimônio"),
        ("operator", "Operador"),
        ("station", "Estação de controle"),
    ):
        add("| %s | %s |" % (label, board.get(key) or "-"))
    fpg = board.get("fpg")
    if fpg:
        add("| .fpg | %s |" % fpg.get("name", "-"))
        add("| Variante do ADC (pelo .fpg) | %s |" % (fpg.get("variant") or "-"))
        if fpg.get("file"):
            add("| MD5 do .fpg | %s |" % fpg["file"]["md5"])
            add("| SHA-256 do .fpg | %s |" % fpg["file"]["sha256"])
    else:
        add("| .fpg | não informado (--fpg) |")
    add("")

    add("## Versões")
    add("")
    add("| Componente | Versão lida | Referência (manual §3) | Situação |")
    add("| --- | --- | --- | --- |")
    for entry in report["versions"].values():
        value = entry["value"] if entry["value"] is not None else "-"
        reference = entry["reference"] or "-"
        add(
            "| %s | %s | %s | %s |"
            % (entry["label"], value, reference, entry["status"].replace("_", " "))
        )
    add("")

    add("## ADCs (ADC4x3G)")
    add("")
    add("| Mezzanine | Versão lida | Meta | Atende |")
    add("| --- | --- | --- | --- |")
    for key, entry in report["versions"].items():
        if not key.startswith("adc4x3g"):
            continue
        mezzanine = key.split("mezzanine")[1].split("_")[0]
        value = entry["value"] if entry["value"] is not None else "-"
        meets = entry.get("meets_target")
        add(
            "| %s | %s | %s | %s |"
            % (
                mezzanine,
                value,
                report["adc_summary"]["target_version"],
                "-" if meets is None else ("sim" if meets else "não"),
            )
        )
    add("")

    if report["image"]:
        add("## Imagem no Virtex-7")
        add("")
        for key, value in report["image"].items():
            add("- %s: `%s`" % (key, value))
        add("")

    if report["extras"]:
        add("## Extras")
        add("")
        for key, value in report["extras"].items():
            add("- %s: `%s`" % (key, value))
        add("")

    if report["notes"]:
        add("## Observações")
        add("")
        for note in report["notes"]:
            add("- %s" % note)
        add("")

    if report["warnings"]:
        add("## Alertas")
        add("")
        for warning in report["warnings"]:
            add("- %s" % warning)
        add("")

    add("## Erros de leitura")
    add("")
    if report["errors"]:
        for key, message in report["errors"].items():
            add("- `%s`: %s" % (key, message))
    else:
        add("- nenhum")
    add("")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
#  CLI                                                                         #
# --------------------------------------------------------------------------- #
def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Lê e documenta os parâmetros/versões da SKARAB (somente leitura)."
    )
    parser.add_argument("host", help="IP ou hostname da SKARAB (ex.: 10.0.7.2)")
    parser.add_argument(
        "--md", metavar="ARQ", help="grava o relatório Markdown em ARQ (padrão: stdout)"
    )
    parser.add_argument("--json", metavar="ARQ", help="grava o relatório JSON em ARQ")
    parser.add_argument(
        "--fpg",
        metavar="ARQ",
        help="arquivo .fpg em uso (registra nome, variante e hash)",
    )
    parser.add_argument("--serial", help="número de série da SKARAB (ficha)")
    parser.add_argument("--asset", help="patrimônio/inventário da SKARAB (ficha)")
    parser.add_argument("--operator", help="operador responsável (ficha)")
    parser.add_argument("--station", help="estação de controle (padrão: hostname)")
    parser.add_argument("--hostname", help="hostname da SKARAB (se não houver DNS)")
    parser.add_argument("--ip", help="IP (se o valor posicional não for um IP)")
    parser.add_argument("--mac", help="MAC da SKARAB (se não estiver no ARP)")
    parser.add_argument(
        "--timeout",
        type=float,
        default=1.0,
        help="timeout das requisições em segundos (padrão: 1.0)",
    )
    parser.add_argument(
        "--retries", type=int, default=3, help="tentativas por requisição (padrão: 3)"
    )
    parser.add_argument(
        "--adc-target",
        default="2.3",
        help="versão meta do firmware do ADC (padrão: 2.3)",
    )
    parser.add_argument(
        "--no-adc", action="store_true", help="não lê as versões dos ADCs"
    )
    parser.add_argument(
        "--no-reference",
        action="store_true",
        help="não compara com as versões de referência do manual",
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="executa com dados simulados (não acessa hardware)",
    )
    parser.add_argument(
        "--debug", action="store_true", help="mostra os logs do casperfpga/tftpy"
    )
    parser.add_argument("--quiet", action="store_true", help="não imprime o resumo")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)

    if args.debug:
        logging.basicConfig(level=logging.DEBUG)
    else:
        # o probe de transporte emite vários avisos de time-out (tftpy) quando o
        # host não responde; sem --debug isso só polui o relatório
        logging.getLogger("tftpy").setLevel(logging.CRITICAL)

    if args.mock and casperfpga is None:
        pass  # mock não precisa do casperfpga
    elif casperfpga is None:
        raise SystemExit(
            "  [erro] casperfpga não está disponível neste interpretador.\n"
            "         interpretador: %s\n"
            "         motivo: %s\n"
            "         use: make skarab_versions HOST=%s"
            % (sys.executable, CASPERFPGA_IMPORT_ERROR, args.host)
        )

    report = build_report(args)
    markdown = render_markdown(report)

    if args.md:
        _write_text(args.md, markdown)
    else:
        print(markdown)

    if args.json:
        _write_text(args.json, _json_text(report))

    if not args.quiet:
        sys.stderr.write("\n  SKARAB %s\n" % args.host)
        for key, entry in report["versions"].items():
            sys.stderr.write(
                "    %-38s %-8s %s\n"
                % (
                    entry["label"][:38],
                    entry["value"] if entry["value"] else "-",
                    entry["status"],
                )
            )
        if report["errors"]:
            sys.stderr.write(
                "    [aviso] %d leitura(s) falharam\n" % len(report["errors"])
            )
        if args.md:
            sys.stderr.write("  Markdown: %s\n" % args.md)
        if args.json:
            sys.stderr.write("  JSON    : %s\n" % args.json)
        sys.stderr.write("\n")

    # código de saída: 0 ok | 2 falha de leitura | 3 falha de conexão
    if "connect" in report["errors"]:
        return 3
    return 0 if not report["errors"] else 2


if __name__ == "__main__":
    sys.exit(main())
