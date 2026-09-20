# Console serial da SKARAB (CLI do Microblaze)

**Documento:** POP-UIRAPURU-SER-001 (minuta)
**Complementa:** [`acquisition-session.md`](acquisition-session.md) (aquisição) e
[`adc-firmware-update.md`](adc-firmware-update.md) (POP-SKARAB-ADC-001).

A SKARAB pode ser acessada por três caminhos: **1GbE** (controle, `192.168.10.254`),
**40GbE** (controle + dados, `10.10.20.101`) e a **console serial**. A serial é o único
caminho que continua respondendo quando a placa/mezanino travar — foi ela que resolveu o
ensaio de 2026-09-20.

## 1. Conexão

```bash
% minicom -D /dev/ttyUSBx        # 115200, 8N1, SEM flow control (nem HW nem SW)
```

Numeração dos adaptadores: **`ttyUSB(2 + 3*n)`** → 1ª SKARAB em `ttyUSB2`, a 2ª em
`ttyUSB5`, e assim por diante.

Para chegar ao prompt do CLI é preciso digitar **`?` a cada comando** (o CLI não mantém
prompt). O `?` imprime a lista de comandos disponíveis; o comando seguinte é executado.

> Não use pipe/scrollback sobre a serial para automatizar sem testar antes: cada comando
> exige o `?` anterior. O caminho de rede (casperfpga) continua sendo o preferido para
> operação normal.

## 2. Comandos disponíveis (do firmware embarcado)

```
log-level [trace|debug|info|warn|error|fatal|off]
log-select [general|dhcp|arp|icmp|igmp|lldp|ctrl|buff|hardw|iface|all]
bounce-link [0|1|2|3|4]
test-timer
get-config
get-mezz-inv
reset-fw
reboot-fpga [|flash|sdram]
stats
whoami
uname
uptime
dump [stack|heap]
if-map
igmp
peek [iface|dhcp]
wb-read [HEX]
arp-req [off|on|stat]
arp-proc [off|on|stat]
memtest
clr-link-mon-count
fan-runtime [lf|lm|lb|rb|fpga]
fan-pwm-avg [lf|lm|lb|rb|fpga]
help
```

## 3. Sintoma → comando

| Sintoma observado no caminho de rede | Comando serial | Efeito |
|---|---|---|
| toda leitura de registrador devolve a **constante `0x000F0000`**; escrita no design → `Wishbone timeout`; `configure_skarab_adc` → `TypeError: 'int' object has no attribute '__getitem__'` | `?` `reset-fw` | reinicia o firmware embarcado; as leituras voltam coerentes (foi o primeiro degrau que funcionou em 2026-09-20) |
| mezanino continua mudo no I2C depois do `reset-fw` | `?` `reboot-fpga flash` (ou `reboot-fpga`) | recarrega o FPGA **a partir da flash**: destrava o ADC e zera os registradores do design |
| ainda mudo (STM32 do mezanino pendurado) | power cycle do equipamento | único jeito de reiniciar o microcontrolador do mezanino |
| dúvida sobre **quais** mezzanines estão instaladas e em que slots | `?` `get-mezz-inv` | inventário das mezzanines — substitui a conferência física pedida pelo manual §4.1 |
| conferir mapeamento endereço↔interface de rede | `?` `if-map` | mapa das interfaces |
| link de rede caído (1GbE/40GbE) | `?` `bounce-link [0\|1\|2\|3\|4]` | derruba/reergue o link (0 = 1GbE; 1..4 = 40GbE 0..3) |
| estado geral, tempo ligado, identidade | `?` `stats` · `uptime` · `whoami` · `uname` | registro para a ficha de intervenção |
| ler/forçar endereço do Wishbone | `?` `wb-read [HEX]` | diagnóstico fino do barramento |
| ajustar verbosidade do log da placa | `?` `log-level …` · `log-select …` | depurar controle, ARP, DHCP, interfaces |

## 4. Escada de recuperação (ordem recomendada)

1. **Registrar** (`?` `stats`, `?` `get-mezz-inv`) e conferir as versões pela rede com
   `make skarab_versions HOST=<ip>` — o manual exige o registro antes de intervir (§3).
2. `?` `reset-fw` — esperar ~10 s; o casperfpga faz um novo *handshake* na próxima
   conexão (o `CasperFpga()` pode falhar na primeira tentativa: repetir).
3. `?` `reboot-fpga flash` — atenção: **substitui o design em execução** (volta o da
   flash). Confirmar depois com `--stats` (bitstream md5, data de build) e reprogramar se
   for outro design.
4. Power cycle — só resta isso quando o mezanino fica mudo depois dos degraus anteriores.

## 5. Cuidados

- **Não** interromper alimentação, rede ou o processo durante `reset-fw`/`reboot-fpga`.
- Depois de qualquer degrau, **reler as versões** (manual §3/§6) e registrar na ficha.
- `reboot-fpga` sem argumento e `reboot-fpga sdram` têm semânticas diferentes de
  `reboot-fpga flash`: use `flash` quando quiser o design gravado na placa.
- A serial é o **último** recurso: para operação normal, usar o caminho de rede.

## 6. Registro da intervenção de 2026-09-20

1. Sintomas pela rede: leituras sempre `0x000F0000`, `Wishbone timeout` ao escrever no
   design, e o script de aquisição morrendo em `configure_skarab_adc` com
   `TypeError: 'int' object has no attribute '__getitem__'`.
2. `reset-fw` pela serial → as leituras voltaram coerentes **nos dois IPs** (1GbE e
   40GbE) e a escrita passou a ser verificável.
3. `reboot-fpga flash` → o ADC voltou a responder/configurar; `make session` passou a
   fechar com **aquisicao ativa + stream chegando** (SPEAD v4) e a receita do INPE
   (`-l 100`) mediu 60,7 MB/s.
4. Evidências e números completos: [`acquisition-session.md`](acquisition-session.md) §4.
