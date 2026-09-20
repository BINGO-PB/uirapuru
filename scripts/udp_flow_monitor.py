#!/usr/bin/env python3
"""udp_flow_monitor.py -- monitor de fluxo UDP (cliente de referencia do stream SKARAB).

Escuta um socket UDP e resume o que chega: pacotes, bytes, taxa, emissores e o
tamanho dos datagramas. No primeiro datagrama tenta decodificar o cabecalho
SPEAD-64, que e o que o firmware da SKARAB emite pela 40GbE.

Serve para (a) validar a sessao de aquisicao no terminal e (b) servir de
referencia para o cliente UDP da rotina de controle do SDHDF.

Uso:
    python3 udp_flow_monitor.py --bind 10.10.20.1 --port 8512 --duration 120
    python3 udp_flow_monitor.py --port 8512 --json            # resumo em JSON

Codigos de saida:
    0 = recebeu pelo menos um datagrama
    1 = erro de uso/socket
    3 = nada recebido no periodo (link, dest_ip/dest_port ou firewall)
"""

import argparse
import json
import socket
import struct
import sys
import time

SPEAD_MAGIC = 0x53


def human_bytes(value):
    for unit in ("B", "kB", "MB", "GB"):
        if value < 1000.0 or unit == "GB":
            return "%.1f %s" % (value, unit) if unit != "B" else "%d B" % value
        value /= 1000.0


def describe_packet(data):
    """Best effort: identifica o cabecalho SPEAD-64 no inicio do datagrama."""
    info = {"length": len(data)}
    if len(data) < 8:
        info["spead"] = False
        return info
    magic, version, ipw, hwa = data[0], data[1], data[2], data[3]
    info["spead"] = magic == SPEAD_MAGIC
    if magic == SPEAD_MAGIC:
        info["spead_version"] = version
        info["item_pointer_width"] = ipw + 1
        info["heap_address_width"] = hwa + 1
        info["heap_address"] = (
            struct.unpack(">Q", data[4:12])[0] if len(data) >= 12 else None
        )
    info["head_hex"] = " ".join("%02x" % byte for byte in data[:24])
    return info


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Monitor de fluxo UDP (stream SKARAB)."
    )
    parser.add_argument(
        "--bind",
        default="0.0.0.0",
        help="endereco local para escutar (default: 0.0.0.0)",
    )
    parser.add_argument(
        "--port", type=int, default=8512, help="porta UDP (default: 8512)"
    )
    parser.add_argument(
        "--duration", type=float, default=0, help="segundos de escuta (0 = ate Ctrl+C)"
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=1.0,
        help="intervalo do resumo, em segundos (default: 1.0)",
    )
    parser.add_argument("--json", action="store_true", help="resumo final em JSON")
    parser.add_argument("--quiet", action="store_true", help="so o resumo final")
    args = parser.parse_args(argv)

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind((args.bind, args.port))
    except OSError as exc:
        print(
            "erro: nao foi possivel escutar em %s:%d (%s)"
            % (args.bind, args.port, exc),
            file=sys.stderr,
        )
        return 1
    sock.settimeout(min(0.5, max(0.05, args.interval)))

    started = time.time()
    deadline = started + args.duration if args.duration > 0 else None
    total_packets = 0
    total_bytes = 0
    sources = {}
    sizes = []
    first = None
    window_packets = 0
    window_bytes = 0
    next_report = started + args.interval
    stopped = False

    print(
        "escutando udp %s:%d  (%.0fs%s)  --  Ctrl+C para sair"
        % (
            args.bind,
            args.port,
            args.duration or 0,
            "" if args.duration else ", sem limite",
        ),
        file=sys.stderr,
    )

    try:
        while not stopped:
            try:
                data, address = sock.recvfrom(65535)
            except (socket.timeout, TimeoutError):
                data = None
            if data is not None:
                total_packets += 1
                window_packets += 1
                total_bytes += len(data)
                window_bytes += len(data)
                key = "%s:%d" % (address[0], address[1])
                sources[key] = sources.get(key, 0) + 1
                if len(sizes) < 1000:
                    sizes.append(len(data))
                if first is None:
                    first = describe_packet(data)
                    print(
                        "  primeiro datagrama: %s" % json.dumps(first), file=sys.stderr
                    )

            now = time.time()
            if now >= next_report:
                elapsed = now - started
                rate_pps = window_packets / (now - next_report + args.interval)
                rate_bps = window_bytes / (now - next_report + args.interval)
                if not args.quiet:
                    print(
                        "[%6.1fs] %8d pacotes %10s  %10s/s  |  %d emissor(es)"
                        % (
                            elapsed,
                            total_packets,
                            human_bytes(total_bytes),
                            human_bytes(rate_bps),
                            len(sources),
                        ),
                        file=sys.stderr,
                    )
                window_packets = 0
                window_bytes = 0
                next_report += args.interval
                del rate_pps

            if deadline is not None and now >= deadline:
                stopped = True
    except KeyboardInterrupt:
        print(file=sys.stderr)

    elapsed = time.time() - started
    summary = {
        "bind": "%s:%d" % (args.bind, args.port),
        "elapsed_s": round(elapsed, 3),
        "packets": total_packets,
        "bytes": total_bytes,
        "packet_rate_pps": round(total_packets / elapsed, 1) if elapsed > 0 else 0.0,
        "byte_rate_bps": round(total_bytes / elapsed, 1) if elapsed > 0 else 0.0,
        "sources": sources,
        "packet_size_min": min(sizes) if sizes else None,
        "packet_size_max": max(sizes) if sizes else None,
        "first_packet": first,
    }

    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print("--- resumo ---")
        print("  periodo    : %.1f s" % elapsed)
        print(
            "  pacotes    : %d (%.1f pps)" % (total_packets, summary["packet_rate_pps"])
        )
        print(
            "  dados      : %s (%s/s)"
            % (human_bytes(total_bytes), human_bytes(summary["byte_rate_bps"]))
        )
        print(
            "  emissores  : %s"
            % (", ".join("%s (%d)" % item for item in sources.items()) or "nenhum")
        )
        if sizes:
            print("  tamanho    : %d .. %d bytes" % (min(sizes), max(sizes)))
        if first:
            print(
                "  SPEAD      : %s"
                % ("sim" if first.get("spead") else "nao identificado")
            )
            print("  primeiro   : %s" % first.get("head_hex"))

    if total_packets == 0:
        print(
            "  [aviso] nada chegou: confira o link 40GbE, o dest_ip/dest_port no "
            "design, o rp_filter/firewall desta maquina e se a placa esta mesmo "
            "transmitindo",
            file=sys.stderr,
        )
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
