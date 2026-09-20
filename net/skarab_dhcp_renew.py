#!/usr/bin/env python2.7
"""Zera a maquina de estado DHCP de um SKARAB (para ele adotar a reserva nova).

O MicroBlaze do SKARAB e cliente DHCP na 1GbE. Como o lease antigo pode estar
valido por horas, mudar a reserva no servidor nao basta: e preciso forcar a
placa a pedir endereco de novo. Este script faz exatamente isso, via casperfpga
(katcp), sem desligar a placa.

    link_id 0 = 1GbE      link_id 1 = 40GbE

Uso (precisa do venv Python 2.7):
    venvs/casperfpga27/bin/python net/skarab_dhcp_renew.py 192.168.10.163
    make net_skarab_renew HOST=192.168.10.163

Observacao: o arquivo e ASCII puro de proposito. Um formatador do ambiente
remove a linha `# coding: utf-8` (PEP 263) ao salvar, e o Python 2.7 quebra
com SyntaxError se houver caractere nao-ASCII sem ela.
"""

import sys

try:
    import casperfpga
except ImportError as exc:
    print("  [erro] casperfpga nao disponivel: %s" % exc)
    print("         use o venv: make net_skarab_renew HOST=<ip>")
    sys.exit(2)


def main(argv):
    if len(argv) < 2 or argv[1] in ("-h", "--help"):
        print(__doc__)
        return 2

    host = argv[1]
    link_id = int(argv[2]) if len(argv) > 2 else 0

    print("  conectando em %s" % host)
    fpga = casperfpga.CasperFpga(host)

    transport = getattr(fpga, "transport", None)
    if transport is None or not hasattr(transport, "reset_dhcp_state_machine"):
        print("  [erro] %s nao e um SKARAB (sem maquina de estado DHCP)" % host)
        return 3

    print("  placa    : %s" % getattr(transport, "host", host))
    print("  link_id  : %d (%s)" % (link_id, "1GbE" if link_id == 0 else "40GbE"))

    try:
        monitor = transport.get_dhcp_link_mon_timeout()
        print("  link monitor timeout: %.1f s" % monitor)
    except Exception as exc:
        print("  [aviso] nao foi possivel ler o link monitor timeout: %s" % exc)

    print("  zerando a maquina de estado DHCP (a placa vai pedir endereco de novo)")
    transport.reset_dhcp_state_machine(link_id=link_id)

    print("  [ok] pedido enviado")
    print("       confira o novo IP em alguns segundos:")
    print("         make net_leases                      # leases do nosso DHCP")
    print("         ip neigh show dev enx00e04c103a38    # vizinhos vistos")
    print("       o esperado e a placa aparecer no endereco da reserva")
    print("       (06:50:02:0f:04:00 -> 192.168.10.254)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
