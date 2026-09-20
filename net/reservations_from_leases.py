#!/usr/bin/env python3
"""Gera reservas fixas (`dhcp-host=`) a partir dos leases DHCP atuais.

Serve para "congelar" o endereco que cada equipamento ja esta usando: o lease
dinamico vira uma reserva fixa, e o equipamento passa a receber sempre o mesmo
IP mesmo depois de reiniciar.

Le o arquivo de leases do dnsmasq (`expira mac ip nome client-id`), ignora os
que ja estao reservados e imprime as linhas no formato:

    dhcp-host=<mac>,<ip>,<nome>,infinite

O MAC sai sempre no formato do dnsmasq (minusculas, separado por ':'), aceitando
na entrada as notacoes `70:85:c2:de:0d:8a`, `70-85-c2-de-0d-8a`, `7085.C2DE.0D8A`
(Cisco) e `7085c2de0d8a` (hexa puro).

Uso:
    net/reservations_from_leases.py                       # leases padrao
    net/reservations_from_leases.py --leases ARQ
    net/reservations_from_leases.py --existing DIR --out net/reservations.d/20-descongelados.conf

Opcoes:
    --leases ARQ    arquivo de leases (padrao: /var/lib/dnsmasq-urapuru-lan/dnsmasq.leases)
    --existing DIR  arquivo/diretorio de reservas ja existentes (varios --existing)
    --out ARQ       grava o resultado (padrao: stdout)
    --pool INI,FIM  faixa dinamica para avisar sobre IPs dentro dela (pode repetir)
    --server IP     IP desta maquina (nunca vira reserva)
    --include-all   tambem gera reservas para IPs dentro da faixa dinamica/do servidor
"""

import argparse
import os
import re
import sys

DEFAULT_LEASES = "/var/lib/dnsmasq-urapuru-lan/dnsmasq.leases"
DEFAULT_EXISTING = ["/etc/dnsmasq-urapuru-lan.d"]
# O pool dinamico tem um BURACO no .163 (endereco que o SKARAB usa hoje, lease
# antigo) -> por isso sao duas faixas. Ajuste aqui se net/dnsmasq-urapuru-lan.conf
# voltar a ter uma faixa unica.
DEFAULT_POOLS = [
    "192.168.10.150,192.168.10.162",
    "192.168.10.164,192.168.10.199",
]
DEFAULT_SERVER = "192.168.10.100"

DHCP_HOST_RE = re.compile(r"^\s*dhcp-host\s*=\s*(.*)$")
HEX_RE = re.compile(r"^[0-9a-f]{12}$")


def _ip_to_int(text):
    parts = text.strip().split(".")
    if len(parts) != 4:
        return None
    try:
        octets = [int(p) for p in parts]
    except ValueError:
        return None
    if any(o < 0 or o > 255 for o in octets):
        return None
    value = 0
    for o in octets:
        value = (value << 8) | o
    return value


def normalise_mac(mac):
    """Normaliza um MAC para o formato do dnsmasq (minusculas, separado por ':').

    Aceita as notacoes mais comuns:
        70:85:c2:de:0d:8a      70-85-c2-de-0d-8a
        7085.C2DE.0D8A  (Cisco)        7085c2de0d8a  (hexa puro)

    Devolve None se a entrada nao tiver exatamente 12 digitos hexadecimais.
    """
    digits = re.sub(r"[^0-9a-f]", "", mac.strip().lower())
    if not HEX_RE.match(digits):
        return None
    return ":".join(digits[i : i + 2] for i in range(0, 12, 2))


def read_leases(path):
    """Le (mac, ip, nome) dos leases; tolera linhas de DHCPv6 (duid)."""
    entries = []
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for raw in handle:
            fields = raw.split()
            if len(fields) < 3 or fields[0] == "duid":
                continue
            _, mac, ip = fields[0], fields[1], fields[2]
            name = fields[3] if len(fields) > 3 and fields[3] != "*" else ""
            mac = normalise_mac(mac)
            if mac is None or _ip_to_int(ip) is None:
                continue
            entries.append((mac, ip, name))
    return entries


def read_existing(paths):
    """MACs e IPs que ja aparecem em reservas (arquivos ou diretorios)."""
    macs, ips = set(), set()
    files = []
    for path in paths:
        if os.path.isdir(path):
            for name in sorted(os.listdir(path)):
                if name.endswith(".conf"):
                    files.append(os.path.join(path, name))
        elif os.path.isfile(path):
            files.append(path)

    for path in files:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                for raw in handle:
                    match = DHCP_HOST_RE.match(raw)
                    if not match:
                        continue
                    fields = match.group(1).split(",")
                    if fields and normalise_mac(fields[0]):
                        macs.add(normalise_mac(fields[0]))
                    for field in fields[1:]:
                        if _ip_to_int(field) is not None:
                            ips.add(field.strip())
                            break
        except OSError as exc:
            print("aviso: nao foi possivel ler %s: %s" % (path, exc), file=sys.stderr)
    return macs, ips, files


def suggest_name(ip):
    return "equip-%s" % ip.rsplit(".", 1)[-1]


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Gera dhcp-host= a partir dos leases do dnsmasq."
    )
    parser.add_argument(
        "--leases",
        default=DEFAULT_LEASES,
        help="arquivo de leases (padrao: %s)" % DEFAULT_LEASES,
    )
    parser.add_argument(
        "--existing",
        action="append",
        default=None,
        help="arquivo/diretorio de reservas existentes (pode repetir)",
    )
    parser.add_argument("--out", default=None, help="grava em arquivo (padrao: stdout)")
    parser.add_argument(
        "--pool",
        action="append",
        default=None,
        help="faixa dinamica INI,FIM (pode repetir; padrao: %s)"
        % "; ".join(DEFAULT_POOLS),
    )
    parser.add_argument(
        "--server",
        default=DEFAULT_SERVER,
        help="IP desta maquina (padrao: %s)" % DEFAULT_SERVER,
    )
    parser.add_argument(
        "--include-all",
        action="store_true",
        help="nao descartar IPs da faixa dinamica/do servidor",
    )
    args = parser.parse_args(argv)

    if not os.path.isfile(args.leases):
        print("erro: leases nao encontrados: %s" % args.leases, file=sys.stderr)
        print(
            "      (o arquivo e criado no primeiro DISCOVER; veja make net_status)",
            file=sys.stderr,
        )
        return 1

    pools = []
    for item in args.pool or DEFAULT_POOLS:
        fields = item.split(",")
        if len(fields) != 2:
            print("erro: --pool espera INI,FIM (recebido: %s)" % item, file=sys.stderr)
            return 2
        begin, end = _ip_to_int(fields[0]), _ip_to_int(fields[1])
        if begin is None or end is None:
            print("erro: --pool com IP invalido: %s" % item, file=sys.stderr)
            return 2
        pools.append((begin, end))

    existing_macs, existing_ips, files = read_existing(
        args.existing if args.existing is not None else DEFAULT_EXISTING
    )

    leases = read_leases(args.leases)
    if not leases:
        print("nenhum lease utilizavel em %s" % args.leases, file=sys.stderr)
        return 0

    lines, skipped = [], []
    seen = set()
    for mac, ip, name in sorted(leases, key=lambda e: _ip_to_int(e[1])):
        if mac in seen:
            continue
        seen.add(mac)

        if mac in existing_macs:
            skipped.append((ip, mac, "ja reservado (MAC presente nas reservas)"))
            continue
        if ip in existing_ips:
            skipped.append((ip, mac, "ja reservado (IP presente nas reservas)"))
            continue

        value = _ip_to_int(ip)
        if not args.include_all:
            if ip == args.server:
                skipped.append((ip, mac, "e o IP deste servidor"))
                continue
            if any(begin <= value <= end for begin, end in pools):
                skipped.append((ip, mac, "esta dentro da faixa dinamica"))
                continue

        lines.append(
            "dhcp-host=%s,%s,%s,infinite" % (mac, ip, name or suggest_name(ip))
        )

    out = []
    if not lines:
        out.append("# nenhuma reserva nova: todos os leases ja estao fixados")
    else:
        out.append("# Reservas geradas a partir de %s" % args.leases)
        out.append("# Equipamentos que hoje usam lease dinamico e ficam com o IP fixo.")
        out.extend(lines)

    text = "\n".join(out) + "\n"
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(text)
        print("escrito: %s (%d reserva(s))" % (args.out, len(lines)))
    else:
        sys.stdout.write(text)

    for ip, mac, reason in skipped:
        print("# ignorado: %-15s %s -> %s" % (ip, mac, reason), file=sys.stderr)
    if files:
        print("# reservas consideradas: %s" % ", ".join(files), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
