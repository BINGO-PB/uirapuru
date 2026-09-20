# Teste do stream UDP (SPEAD)

**Documento:** POP-UIRAPURU-UDP-001 (minuta)

**Objetivo:** responder "os dados estão saindo da placa e chegando?" **sem tocar
no firmware**. É o teste que separa três suspeitos que se confundem no
diagnóstico: a placa (não está emitindo), a rede (o destino não é alcançável) e
o receptor (a porta não está escutando).

**Ferramenta:** `scripts/udp_flow_monitor.py` (Python 3). É também o cliente UDP
de referência para a rotina de controle do SDHDF.

## O que o monitor mede

Ele escuta um socket UDP e resume pacotes, bytes, taxa, emissores e o tamanho
dos datagramas. No **primeiro** datagrama tenta decodificar o cabeçalho
**SPEAD-64**, que é o que o firmware da SKARAB emite pela 40GbE: `magic` (`0x53`),
versão, largura do item pointer, largura do heap address, heap address e os
primeiros 24 bytes em hexadecimal — o suficiente para provar que o que chega é
SPEAD e não ruído.

| Opção | Padrão | O que faz |
|---|---|---|
| `--bind` | `0.0.0.0` | endereço local onde escutar (use o IP de destino do design) |
| `--port` | `8512` | porta UDP (tem que ser igual ao `dest_port` do design) |
| `--duration` | `0` | segundos de escuta (`0` = até `Ctrl+C`) |
| `--interval` | `1.0` | intervalo do resumo de progresso |
| `--json` | — | resumo final em JSON, no stdout |
| `--quiet` | — | imprime só o resumo final |

O progresso vai para o **stderr** e o resumo para o **stdout**, então
`--json > resumo.json` grava só o JSON.

```json
{
  "bind": "10.10.20.1:8512", "elapsed_s": 120.0,
  "packets": 68451, "bytes": 567281088,
  "packet_rate_pps": 570.4, "byte_rate_bps": 4727342.4,
  "sources": {"10.10.20.101": 68451},
  "packet_size_min": 8288, "packet_size_max": 8288,
  "first_packet": {"length": 8288, "spead": true, "spead_version": 4, "...": "..."}
}
```

| Saída | Significado |
|---|---|
| `0` | recebeu pelo menos um datagrama |
| `1` | erro de uso ou de socket (porta ocupada, endereço inexistente) |
| `3` | **nada recebeu** no período — link, `dest_ip`/`dest_port` ou firewall |

## Onde rodar

**Na máquina que o `dest_ip` do design aponta**, escutando no endereço dela na
rede da 40GbE. Na topologia de campo isso é a máquina que recebe o stream
(`10.10.20.1`); o `dest_ip`/`dest_port` vigente está no config do pipeline
(`pipelines/yaml/<design>.config.yaml`, seção `spead.registers`) e sai no campo
`spead_destinations` do relatório da sessão.

```
python3 udp_flow_monitor.py --bind 10.10.20.1 --port 8512 --duration 120
python3 udp_flow_monitor.py --bind 10.10.20.1 --port 8512 --json --quiet > resumo.json
```

## Receita do teste mínimo

O monitor precisa estar escutando **enquanto** a placa emite: a aquisição
(`make pipeline_run` / `make session`) é quem liga o stream, e ela termina
sozinha. Duas armadilhas já custaram tempo:

1. **Um monitor em segundo plano morre quando a sessão ssh fecha.** Não
   adianta subir o monitor num `ssh` e a aquisição em outro;
2. **`pkill -f udp_flow_monitor.py` mata o próprio shell remoto**, porque o
   padrão casa com a linha de comando do `bash -c` que rodou o comando. Use
   o truque do colchete: `pkill -f '[u]dp_flow_monitor.py'`.

Por isso o caminho validado roda **monitor e aquisição na mesma sessão ssh** —
é exatamente o que `make session` faz, e é a receita a preferir:

```bash
make session                  # monitor + aquisição + data/sessao_<UTC>.json
```

Para o teste manual, rode o monitor em `tmux`/`screen` na máquina do destino e
dispare a aquisição de outro terminal:

```bash
# terminal 1 (na máquina do destino, dentro de tmux/screen)
python3 udp_flow_monitor.py --bind 10.10.20.1 --port 8512 --interval 10 --quiet

# terminal 2 (onde está o toolchain de campo)
make pipeline_run ARGS="--skarab 10.10.20.101"
```

O teste se repete sem hardware quando o design já está carregado: a placa
emite assim que a aquisição enuncia o stream, e `--stop` desliga.

## Números de referência

Medidos na sessão validada de 2026-09-20 (ver
[Sessão de aquisição](acquisition-session.md)):

| | Valor |
|---|---|
| Datagrama | 8288 B, SPEAD v4 |
| Destino | `10.10.20.1:8512` (config do projeto); a receita de referência do INPE usa `:10000` |
| Taxa (sessão automatizada) | 68 451 pacotes, **56,7 MB/s** |
| Taxa (receita do INPE, `-l 100`) | 7 324 pacotes/s, **60,7 MB/s** (~486 Mb/s) |

Taxa muito abaixo disso, com a placa respondendo, costuma ser o `acc_len`: um
valor grande espaça os dumps a ponto de a janela do monitor não pegar nenhum.

## Diagnóstico

| Sintoma | Causa provável | O que fazer |
|---|---|---|
| exit `3`, zero pacotes, monitor escutando | `dest_ip` **fora** da rede da 40GbE: a SKARAB não resolve ARP por ela e nenhum pacote sai | usar um IP de `10.10.20.0/24` (de preferência `10.10.20.1`, a própria máquina que recebe) |
| exit `3` e a placa também não responde | placa travada | [Console serial](serial-console.md): escada de recuperação |
| exit `1`, "nao foi possivel escutar" | porta ocupada por outro monitor | `pkill -f '[u]dp_flow_monitor.py'` |
| pacotes chegam mas o `acc_cnt` não avança | relógio/ADC, não a rede | [Sessão de aquisição](acquisition-session.md) |
| pacotes chegam com `spead: false` | algo que não é o firmware está enviando nessa porta | conferir `dest_port` e quem mais usa a porta |

## Ordem de diagnóstico

1. **A placa está viva?** `make pipeline_stats ARGS="--skarab 10.10.20.101"`
   (somente leitura).
2. **A rede está levando?** este teste, com a placa emitindo.
3. **A aquisição completa funciona?** `make session` e leitura do
   `data/sessao_<UTC>.json`.

O monitor não diagnostica a placa: ele recebe o que ela emite. Se ele vê os
pacotes, o problema (se houver) está a montante — no ADC, no relógio ou no
`acc_len`.
