#!/usr/bin/env python
"""inpe_run_tolerant.py -- roda o inpe_decimation8_1k_barosi.py pela 40GbE.

Pela 40GbE o casperfpga CONECTA e a placa ACEITA as escritas, mas toda leitura
de registrador volta a constante 0x000F0000. Como o `write_int` verifica o que
escreveu lendo de volta, ele aborta com ValueError
("Verification of write to utc_time at offset 0 failed ... got back 0x000f0000").

Este lancador instala um `CasperFpga.write` tolerante: quando a verificacao
falha, cai para `blindwrite` (mesmo conteudo, sem conferir). Nada mais e
alterado - nem o script de verificacao, nem a biblioteca casperfpga instalada.

Uso (na bingo-02):
    python2 inpe_run_tolerant.py <script.py> <args do script...>
    python2 inpe_run_tolerant.py --strict  <script.py> <args...>
"""
#  ATENCAO: nao usar `from __future__ import print_function` aqui. O execfile
#  herda as future-flags do chamador, o que faria o `print 'texto'` (sintaxe do
#  Python 2) do script alvo virar SyntaxError.

import os
import sys

import casperfpga

STRICT = "--strict" in sys.argv


def install_tolerant_write():
    """Troca a verificacao pos-escrita por blindwrite."""
    original_write = casperfpga.CasperFpga.write

    def tolerant_write(self, device_name, data, offset=0, **kwargs):
        try:
            return original_write(self, device_name, data, offset, **kwargs)
        except Exception as exc:
            sys.stderr.write(
                "  [aviso] escrita em %s nao passou na "
                "verificacao (%s): escrevendo as cegas\n"
                % (device_name, type(exc).__name__)
            )
            return self.blindwrite(device_name, data, offset)

    casperfpga.CasperFpga.write = tolerant_write


def main():
    args = [item for item in sys.argv[1:] if item != "--strict"]
    if not args:
        sys.stderr.write("  uso: python2 inpe_run_tolerant.py <script.py> [args...]\n")
        return 2
    target = args[0]
    if not os.path.exists(target):
        sys.stderr.write("  [erro] %s nao existe\n" % target)
        return 2

    if not STRICT:
        install_tolerant_write()
        print("  [tolerant] verificacao pos-escrita desativada (blindwrite)")

    sys.argv = [target] + args[1:]
    execfile(target, {"__name__": "__main__", "__file__": target})
    return 0


if __name__ == "__main__":
    sys.exit(main())
