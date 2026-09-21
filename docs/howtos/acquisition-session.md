# Sessão de aquisição UIRAPURU — procedimento e evidências

**Documento:** POP-UIRAPURU-AQ-001 (minuta)
**Data do ensaio de referência:** 2026-09-20
**Objetivo:** descrever como executar (e automatizar) uma sessão de aquisição do design
`inpe_decimation8_1k_fix` no SKARAB do INPE e registrar as evidências obtidas.

> Este documento complementa [`adc-firmware-update.md`](adc-firmware-update.md)
> (POP-SKARAB-ADC-001, atualização de firmware dos ADCs) e
> [`instrument-network.md`](instrument-network.md) (rede de instrumentos).

## 1. Topologia usada

| Máquina | Interface | Endereço | Papel |
|---|---|---|---|
| bingo-01 | `enx00e04c103a38` | `192.168.10.100` | desenvolvimento/controle (workspace `/share/lbarosi/UIRAPURU`) |
| bingo-02 | `eth1Gb` | `192.168.10.1` | rede de instrumentos (DHCP/NAT na bingo-01) |
| bingo-02 | `eth40Gb2` | **`10.10.20.1`** | **recebe o stream SPEAD** (única na rede 40GbE) |
| SKARAB | 1GbE | `192.168.10.254` | controle (bulk read **não** responde por aqui) |
| SKARAB | 40GbE | **`10.10.20.101`** | controle pela 40GbE + saída do stream |

Regra prática: **registrador pequeno** funciona pelos dois IPs; **leitura em bloco
(BigReadWishbone), memory map vindo da placa e BRAM grande** só funcionam pela 40GbE.

## 2. Execução automatizada (um comando)

```bash
make session                 # monitor + aquisição + relatório
make session SESSION_MON=180 # monitor mais longo
```

O que o alvo faz (`scripts/uirapuru_session.sh`):

1. pré-checagem: venv py2.7 local, `.fpg`, YAML, acesso à bingo-02, python2.7 com
   casperfpga da Peralex na bingo-02;
2. lê a **config efetiva** (`--dry-run`) e descobre `dest_ip`, `dest_port` e `acc_len`;
3. sincroniza script/YAML/monitor/`.fpg` para `~/uirapuru/` na bingo-02;
4. sobe o monitor UDP **antes** da aquisição (senão perde o começo do stream);
5. executa `--acquire --no-upload -b <fpg>` contra `10.10.20.101`;
6. derruba o monitor e grava `data/sessao_<UTC>.json` com os dois resultados.

Códigos de saída: `0` aquisição ok **e** stream chegando · `1` aquisição ok sem
pacotes · `2` falha na aquisição · `3` falha de pré-checagem.

O alvo funciona tanto da bingo-01 (o desenho original, com `RX_HOST` remoto)
quanto **da própria bingo-02**, que é onde o projeto vive hoje: com
`RX_HOST=192.168.10.1` a máquina que recebe é esta mesma, e o `SESSION_PY2` tem
de apontar para o venv de campo do repositório — o do `/home/valmir` não tem
PyYAML e a sessão morre na pré-checagem (§5, item 6).

```bash
make session SESSION_PY2=/share/uirapuru/venvs/casperfpga27/bin/python
```

## 3. Receita de referência (script do INPE), independente da automação

```bash
# na bingo-02, no diretório do script+design
export V=/home/valmir/workspace/venv_skarab_control_py27_peralex
cd /home/valmir/tutorials_devel/skarab/tut_spec
$V/bin/python inpe_decimation8_1k_barosi.py 10.10.20.101 -l 100 -b inpe_decimation8_1k_fix_2026-09-15_1631.fpg
```

* `-l 100` é o valor usado nos ensaios que funcionaram (`acc_len` = 100).
* O script original abre janela (`matplotlib` + `fitsio`): por SSH, sem `$DISPLAY`,
  use a variante headless (`pipelines/python/inpe_decimation8_1k_barosi.py`, que troca
  o bloco de plot por leituras diretas de `acc_cnt` + BRAMs).
* Ele escreve o destino UDP com `DEST_IP_STR`/`DEST_PORT` — **esses valores têm de
  estar na rede da 40GbE** (ver §5).

## 4. Evidências do ensaio de 2026-09-20

| Verificação | Resultado |
|---|---|
| ADC configurado | DDC 1120 MHz (real 1120010375,98 Hz), ganhos −6 dB, modo ADC, 1ª zona |
| clock do IP do usuário | `ADC_CLK` ativo |
| contador de acumulação | `acc_cnt` avançando ~3750 acumulações/s com `-l 100` |
| BRAMs (espectro) | pico entre 36,74 e 36,93 dB em 970–1107 MHz |
| stream UDP | **SPEAD v4**, pacotes de 8288 B em `10.10.20.1:10000` |
| taxa medida | 73.242 pacotes / 10 s = 7.324 pps ≈ **60,7 MB/s (~486 Mb/s)** |

### 4.1 O ensaio de 2026-09-21 — a cadeia do telescope e o mesmo stream

Dois caminhos independentes foram exercitados no mesmo dia e **concordam na
taxa**, que é a evidência de que o stream que a placa emite é o que o receptor
do `uirapuru-telescope` consome.

**(a) A série de 30 minutos pela cadeia do telescope** —
`notebooks/00_observation.ipynb`, plano
`observations/first_run/observation_30min.toml`, run `gnss_30min_b`:

| Medida | Valor |
|---|---|
| Janela | 09:49:36 → 10:19:39 UTC (`duration_s = 1800`) |
| Receptor | **1 793 quadros, `dropped = 0`** em todas as amostras de telemetria |
| SDHDF | `observations/first_run/products/gnss_30min_b.hdf`, 29 545 058 B, `valid: True (0 issues)` |
| `astronomy_data` | `(1793, 4, 1024, 1)` `float32` — o eixo de produto traz `xx`, `yy`, `re_xy`, `im_xy` |
| Faixa / canais | 932,683 – 1307,317 MHz · 1024 canais · largura 366,2109375 kHz · centro 1120 MHz |
| Contagens | mín. 4,171e6 · máx. 1,652e7 · média 1,395e7 |
| Catálogo | run `gnss_30min_b` `completed`, 1 pass (`sky_1`), 1 produto, sha256 `6ff8c3ff17e5…`, *catalog and file agree* |

**(b) A sessão de campo** (`make session`) →
`data/sessao_20260921T164157Z.json`: ADC configurado (`adc_clk`, DDC
1120010375,98 Hz), destino `10.10.20.1:8512`, `acc_cnt` de 7 → 1112
(AVANCOU), **68 469 pacotes a 56,7 MB/s**.

A taxa de (b) é a mesma que a sessão de 2026-09-20 mediu (56,7 MB/s) e é ela
que entra na cadeia de (a): o que faltava em 2026-09-20 era o receptor saber
montar o quadro a partir desses pacotes.

Duas ressalvas aparecem no log de (a), ambas conhecidas e **não** regressões
deste ensaio: a escala de *ticks* do SPEAD continua sem resolução (o recorder
usa o relógio de parede e avisa — *the frames' own spacing (2.213 s) disagrees
with the session clock (0.833 s)*), e a etapa de aquisição **não configura a
placa** (`No module named uirapuru_acquire.skarab`), de modo que a gravação só
aconteceu porque a placa já estava configurada e acumulando.

**Correção (2026-09-21, medido depois):** o `skarab stats` do pré-voo **não**
confirma isso. O `stream.running` deu `false` com o stream chegando normalmente e
o `acc_cnt` ficou parado (`14 -> 14`, medido) enquanto 1
heap por segundo entrava na porta — é contador de acumulação, não indicador de
fluxo, e o aviso do `--acquire` (*o contador acc_cnt nao avancou… confira o
PPS/trigger*) é **falso alarme** neste design. O teste que decide é escutar
`10.10.20.1:8512`: o esperado é ~2 pacotes de 8 288 B por heap (numa janela de
observação, `packets = 2 × heaps`, ou seja ~2 pps = 1 amostra/s).

## 5. Diagnóstico de falhas (o que já aconteceu e por quê)

1. **Placa/mezanino em estado travado** — sintomas: toda leitura de registrador devolve a
   constante `0x000F0000`, escrita no design dá `Wishbone timeout`, e o `configure_skarab_adc`
   morre com `TypeError: 'int' object has no attribute '__getitem__'` (é o `read_i2c`
   devolvendo `0`). **Não é limitação do caminho de rede**: resolve com
   reset por serial e, quando persistir, **reset de flash/firmware** da placa
   (comandos e escada de recuperação em [`serial-console.md`](serial-console.md)).
2. **Destino UDP fora da rede da 40GbE** — com `dest_ip = 192.168.10.1` o SKARAB não
   resolve ARP pela 40GbE e **nenhum pacote sai** (monitor vê 0). Use um IP da
   `10.10.20.0/24`, de preferência `10.10.20.1` (a própria máquina que recebe).
3. **Sonda de I2C feita cedo demais** — ler o firmware do mezanino (0x7E/0x7F) **antes**
   de inicializar o Yellow Block do ADC pode devolver "mudo" com o ADC bom. No
   `uirapuru_decimation8_1k.py` a sonda foi movida para depois de
   `enable_skarab_adc_dout(False)` e passou a ser apenas aviso, nunca bloqueio.
4. **Leitura em bloco indisponível pela 1GbE** — o `read(nome, >4 bytes)` com
   `use_bulk=True` dá `retransmit count exceeded` em ~60 s pela 1GbE e é instantâneo
   pela 40GbE. Foi o que quebrou o `read('mem_left_0_0', 1024*4, 0)` do script do INPE
   (que ainda pede 4096 bytes para uma BRAM de 2048).
5. **`matplotlib` sem display** — o script de referência termina com
   `matplotlib.pyplot.figure()` → `_tkinter.TclError: no display name`. Por SSH use a
   variante headless ou um servidor X virtual.
6. **Ambiente Python ambíguo (bingo-02)** — convivem `casperfpga 0.4.4.dev944`
   (`/usr/local/lib/python2.7/dist-packages`, é o `/bin/python`), `3.4.dev945+master...`
   e o venv `0.1.dev952+main.68a0995` (Peralex main, é o exigido pelos scripts:
   tem `sd.FIRST_NYQ_ZONE`). **Sempre** invoque o venv pelo caminho completo.
7. **`progska` com argumentos trocados** — ao reprogramar pela 40GbE neste fork o
   programa aborta com `progksa: can't open file '1988'`. Enquanto isso não for
   resolvido, use `--no-upload` (design já carregado) ou programe pela 1GbE.
8. **Sessão gravou 0 quadros** — o recorder encerra o run como **`aborted`** (não
   `completed`) e sai com o status **3**: o critério de sucesso do runbook é
   quadros > 0, e um arquivo vazio arquivado como observação concluída é uma mentira
   que o catálogo guarda. O arquivo continua registrado como produto — o que muda é
   o status do run. Confira o buffer do socket ([`udp-stream-test.md`](udp-stream-test.md))
   e o destino SPEAD (item 2).
9. **O recorder recusa o arquivo** — uma segunda execução com o mesmo nome encontra o
   SDHDF **já registrado** e para com o status **4** antes de escrever: o caminho é
   determinístico e o catálogo congelou o hash daquele arquivo, então sobrescrevê-lo
   cegaria o `verify`. Para acrescentar uma passada ao mesmo arquivo use `--append`
   (as integrações que já estão lá ficam); para começar de novo por cima, `--force`.
10. **`ModuleNotFoundError: No module named 'casperfpga'`** — o processo que fala com
   a placa rodou no Python 3. O interpretador de campo é o do plano (`[skarab] python`,
   o venv py2.7) e o orquestrador **checa antes de subir a cadeia**, apontando qual
   interpretador falhou; `--acquire-python` o escolhe e `--simulate` (placa falsa, que
   é código Python 3) dispensa a checagem.
11. **Sessão rodando na própria máquina que recebe o stream** — com `RX_HOST`
   apontando para esta máquina (é o caso da bingo-02, onde o projeto vive hoje) o log
   do monitor e o JSON da aquisição são copiados de um caminho `/tmp` **para o mesmo
   caminho**, e o `>` do `cat` truncava o arquivo antes da leitura. Sintoma: a
   aquisição fecha com `aquisicao_rc=0` mas o relatório sai com `sem dados do
   monitor`, `ADC configurado....... None` e veredito `ATENCAO: aquisicao falhou`.
   A cópia passou a ir por um arquivo temporário (`fetch_remote` no runner), que é o
   que preserva a evidência também nesse caso.
12. **A sessão seguinte não levanta a placa** — o teardown de uma sessão desabilita a
   saída do ADC (`--stop`) e a etapa de aquisição do orquestrador **não** configura a
   placa (item 10 e a correção do §4.1), então a janela seguinte grava **zero quadros**
   e fecha o run como `aborted` (item 8). Antes de disparar uma sessão, confirme que a
   placa emite (escutando `10.10.20.1:8512`) e, se não emitir, levante-a com
   `uirapuru_control skarab acquire --plan <plano>` — medido em 2026-09-21, foi o que
   impediu uma janela de 3 h de ser gravada vazia.
13. **O receptor morria com `MemoryError`** — um único datagrama com o immediate
   `0x8003` (offset do payload) corrompido pedia gigabytes de buffer e derrubava a
   aquisição em ~1 min (53 quadros em 56 s, com reinício automático reescrevendo o
   produto). Corrigido em 2026-09-21 (commit `15e1baf`), com o limite posto no
   `parse_packet`: se voltar a acontecer, a linha periódica do receptor traz
   `malformed=` — o número de datagramas recusados — e a cadência de quadros não é
   afetada.

## 6. Checklist antes da sessão

- [ ] SKARAB ligada, `10.10.20.101` responde ping a partir da bingo-02
- [ ] design `inpe_decimation8_1k_fix` carregado (bitstream md5 `85030c0d…`)
- [ ] mezanino ADC que o design espera presente e com firmware compatível (2.3+)
- [ ] `dest_ip`/`dest_port` do YAML na rede `10.10.20.0/24`
- [ ] ninguém usando a placa (o `--acquire` reconfigura o ADC e os contadores)
- [ ] a placa está **emitindo** — quem escuta `10.10.20.1:8512` vê ~2 pacotes de
      8 288 B por segundo (o `acc_cnt` do `stats` **não** responde isso: §4.1); se
      não estiver, `uirapuru_control skarab acquire --plan <plano>` **antes** da sessão
      (§5, item 12)
- [ ] monitor UDP subindo **antes** da aquisição

## 7. Artefatos

| Arquivo | Papel |
|---|---|
| `scripts/uirapuru_session.sh` | runner da sessão (monitor + aquisição + relatório) |
| `mk/session.mk` | alvo `make session` |
| `pipelines/python/uirapuru_decimation8_1k.py` | configuração/enunciado do stream (contrato JSON) |
| `scripts/udp_flow_monitor.py` | monitor/cliente UDP de referência (py3) |
| `scripts/inpe_run_tolerant.py` | lançador que desativa a verificação pós-escrita (útil em placa travada) |
| `scripts/skarab_diff_probe.py` | sonda A/B dos dois IPs (registradores, BRAM, I2C, links) |
| `scripts/skarab_read_versions.py` | ficha de versões da SKARAB (manual §3/§6) |
| [`serial-console.md`](serial-console.md) | console serial: conexão, comandos e escada de recuperação |
| `data/sessao_<UTC>.json` | relatório de cada sessão automatizada |
