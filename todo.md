

# TODO — UIRAPURU / SKARAB

Atualizado em **2026-09-21**, depois da sessão que passou a gravar os quatro
produtos do payload no eixo de produto do SDHDF (commit `9604a2a`; ver
[`docs/adr/0012-sdhdf-metadata-contract.md`](docs/adr/0012-sdhdf-metadata-contract.md)
e [`docs/howtos/acquisition-session.md`](docs/howtos/acquisition-session.md)).

No mesmo dia a **série real de 30 minutos** correu ponta a ponta pela cadeia do
telescópio (run `gnss_30min_b`: 1 793 integrações, `dropped = 0`), o `catalog
verify` voltou a `missing=1` e a janela deixou o seu relatório de sessão — o MVP
parte 2 fechou.

Mais tarde na mesma data: uma **segunda tomada de 30 min** (`gnss_30min_c`: 1 792
integrações, `dropped = 0`, `verify` em `missing=1, ok=53`), a correção da **marca
de início** do recorder (abaixo) e o primeiro disparo da **janela de 3 h** — que
morreu em 56 s e expôs um defeito de receptor capaz de matar qualquer janela longa
(abaixo). Corrigido o defeito, a janela de 3 h foi reaberta como `gnss_3h_b`.

Legenda: `[x]` concluído · `[~]` parcial · `[ ]` pendente · 🐞 defeito conhecido

## Concluído

- [x] **Janela de 3 h completa (2026-09-21/22)**: `gnss_3h_c`, **10 793 integrações** em
      3h00m07s com `dropped=0 malformed=0 late=0 resyncs=0`, SDHDF válido (177 MB,
      `(10793, 4, 1024, 1)`), `UTC_START` no começo real e `INTEGRATION_TIME` de 1,000 s.
      As duas tentativas anteriores morreram (56 s e ~9 min) e ficaram registradas como
      aconteceram. Evidência completa em
      [`docs/plans/bingo02-field-deployment.md`](docs/plans/bingo02-field-deployment.md) §3.4

- [x] Clonar os repositórios Peralex em `repositories/` e criar o venv python2.7 com o
      casperfpga do repositório local → `make repositories`, `make skarab_py27_venv`
      (`venvs/casperfpga27`, casperfpga `0.1.dev952+main.68a0995`)
- [x] Script de leitura dos parâmetros da SKARAB para documentação (os 8 campos do
      manual POP-SKARAB-ADC-001 §3/§6) → `scripts/skarab_read_versions.py`,
      `make skarab_versions HOST=<ip>` (saída Markdown para a ficha + JSON)
- [x] Parsing do `.fpg` com AST para documentar registradores →
      `scripts/fpg_registers_doc.py`, `make pipeline_doc` (gera
      `pipelines/yaml/<design>.yaml` com `registers`, `constants`, `symbolic_values` e
      a análise do script Python do design)
- [x] Rede de instrumentos: DHCP + NAT em `192.168.10.0/24` → `mk/net.mk`, `net/`,
      `docs/howtos/instrument-network.md`
- [x] Script de aquisição enxuto com **contrato JSON** no stdout →
      `pipelines/python/uirapuru_decimation8_1k.py` (`--acquire`, `--stop`, `--stats`)
- [x] Monitor/cliente UDP de referência (descobre SPEAD, resumo em JSON) →
      `scripts/udp_flow_monitor.py`
- [x] **Sessão automatizada num comando** → `make session` (`mk/session.mk` +
      `scripts/uirapuru_session.sh`), relatório em `data/sessao_<UTC>.json`
- [x] **Evidência de aquisição real (2026-09-20)**: ADC configurado (DDC 1120 MHz pelo
      script do INPE), `acc_cnt` avançando, **SPEAD v4** chegando em `10.10.20.1`
      (72,4 kB/pacote; 19,7 MB/s na sessão automatizada e 60,7 MB/s na receita do INPE,
      com picos de ~36,8 dB em 970–1107 MHz nas BRAMs)
- [x] **Todos os produtos do payload no SDHDF (2026-09-21)**: o item `0x1800` carrega
      quatro produtos por canal (`xx`, `yy`, `re_xy`, `im_xy`) e o gravador escrevia um
      só — os produtos cruzados, onde mora a fase, ficavam pelo caminho. O quadro
      `URPU` passou a levar `nprod × ncanais` (cabeçalho `!4sQdII` com a contagem), a
      `data` recebe os quatro na **dimensão 1** (o eixo que o schema chama
      `PRODUCT_TYPE`, dimensionado por `NUMBER_OF_POLARISATIONS`, que o plano passou a
      declarar `4`) e quem os nomeia é o atributo `PRODUCT_TYPE` do próprio dataset. A
      seleção é da sessão (`[acquisition] payload_products`, que vira
      `--payload-products` nos dois lados; `flat` continua como diagnóstico). Ficou de
      fora, de propósito: `flags`/`weights` (template do engine) e o campo
      `POLARISATION_TYPE` — ver o backlog

### Notas de escopo (origem deste projeto)

- Repositórios Peralex (clonados em `repositories/`): `mlib_devel`, `casperfpga`,
      `skarab_yb_docs`
- Índice de arquivos do bloco de firmware que a ficha de intervenção registra:
      Virtex-7 FPGA firmware · Virtex-7 FPGA embedded software · Virtex-7 FPGA SoC ·
      Spartan-3AN FPGA firmware · QSFP+ mezzanine embedded software ·
      QSFP+ mezzanine bootloader · ADC4x3G mezzanine 0 embedded software ·
      ADC4x3G mezzanine 1 embedded software
- Exemplo de YAML gerado pelo parser de `.fpg` (formato de referência):

```yaml
firmware:
  name: inpe_decimation8_1k_fix
  interface_version: 1

registers:
  acc_len:
    access: write
    width: 32
    default: 1024
    minimum: 1
    description: Comprimento da acumulação

  cnt_rst:
    access: pulse
    sequence: [0, 1, 0]
```

## Em andamento / parciais

- [~] Garantir que o venv do projeto seja compatível com o necessário para rodar o fpg
      do INPE: por CLI/headless funciona (tem `sd.FIRST_NYQ_ZONE` e PyYAML); **faltam
      `matplotlib` e `fitsio`** (o script original do INPE não roda nele sem eles) e o
      **`progska.so` exigir GLIBC 2.33** (na bingo-02 foi preciso recompilar)
- [~] Projeto será colocado em máquina ligada diretamente à SKARAB: **feito na bingo-02**
      (`eth40Gb2` = `10.10.20.1`, casperfpga py2 do time, monitor e aquisição rodando);
      falta padronizar o `/share` (não é montado lá — hoje o runner sincroniza por `scp`)
- [x] Operações de controle da SKARAB expostas na CLI do uirapuru-telescope: os verbos estão
      em `uirapuru_control` (`skarab acquire|stop|stats|session`, commits `8cd9e72`/`2860630`),
      o plano carrega `[skarab]`/`[launcher]` e o device profile da máquina de aquisição traz a
      verdade de hardware; o que resta é o *wrap* de domínio, no item da migração
- [~] Acesso à SKARAB por 1GbE, 40GbE ou serial `ttyUSB(2+3*n)`: medido e documentado em
      `docs/howtos/acquisition-session.md` (§1 e §5); falta a seção da console serial

## Backlog técnico (defeitos e ajustes conhecidos)

- [x] · **corrigido em 2026-09-20** (sessão registrou DDC 1120010375,98 Hz e 56,7 MB/s):
      antes, `configure_adcs` comparava o **tag** do yellow block (`xps:skarab_adc4x3g_14`) com o
      **enum** `sd.YB_SKARAB_ADC4X3G_14` → loga "design em modo Bypass: DDC nao e
      configurado" e deixa `adc.actual_ddc_centre_freq = None` (o script do INPE aplica
      1120 MHz). Afeta a qualidade dos dados.
- [ ] 🐞 `progska` com argumentos trocados (`progksa: can't open file '1988'`) → não
      programa o FPGA pela 40GbE; usar `--no-upload` (design já carregado) ou programar
      pela 1GbE.
      **O plano já respeita isso**: `[acquisition] upload_fpg = false` chega ao script como
      `--no-upload` (o caminho do `session` ignorava o campo e tentava reprogramar —
      corrigido com testes em 2026-09-21)
- [~] 🐞 **A aquisição não carrega o `.fpg`**: o processo que deveria programar a placa
      morria em `ModuleNotFoundError: No module named 'casperfpga'` (o `casperfpga` é do
      py2.7 de campo; o caminho do telescope roda em py3). **Decidido em 2026-09-21**: o
      interpretador que fala com a placa é o do plano (`[skarab] python`, o venv py2.7), ele
      viaja até o launcher (`uirapuru_control`) e é **validado antes da cadeia subir** no
      orquestrador — interpretador errado vira erro de uma linha, não um traceback dentro do
      filho (`--simulate` dispensa, porque a placa falsa é código py3). O **upload** em si
      continua dependendo do item do `progska` acima: hoje a sessão de campo usa
      `upload_fpg = false`
- [ ] 🐞 **Uma sessão deixa a placa parada e a sessão seguinte não a levanta**: o teardown
      desabilita a saída do ADC (`--stop`) e a etapa de aquisição do orquestrador não
      configura a placa (`No module named uirapuru_acquire.skarab`, o item `[~]` acima) —
      então a janela seguinte grava **zero quadros**. Hoje ela ao menos fecha o run como
      `ABORTED` e sai com 3 (o `[x]` da política de 0 quadros), mas o preço é a janela
      inteira perdida. Medido em 2026-09-21: o pré-voo da janela de 3 h achou a placa ociosa
      e foi preciso um `uirapuru_control skarab acquire --plan <plano>` **antes** de disparar
      a sessão. Consertar de um dos dois lados: a etapa de `acquire` configurar a placa, ou a
      sessão recusar-se a começar com o stream parado. **Junto disso, o indicador de pré-voo
      está errado**: `acc_cnt` não diz se o stream corre (medido `14 -> 14` enquanto 1 heap/s
      chegava na porta) e o `stream.running` do `skarab stats` deu **falso negativo** — o
      teste que decide é escutar `10.10.20.1:8512` (~2 pacotes de 8288 B por heap = ~2 pps =
      1 amostra/s)
- [ ] Levar ao BINGO_SDHDF as pendências do contrato de metadados (ADR-0012 §6): alargar
      `OBSERVATION_TYPE`/`RECEIVER`/`DATE`/`LABEL`, um campo que aceite
      `POLARISATION_TYPE` como **lista** (o `|S4` não cabe `xx,yy,re_xy,im_xy`), uma
      declaração da **origem** de cada canal (o canal gravado é composto por híbrido,
      `(H+V)/√2`), o `coerce_value(None)` → `b"None"`, e `flags`/`weights` dimensionados
      pelo que a banda realmente tem (hoje ficam no template `(1, 2, 1500, 1)` contra uma
      `data` de `(n, 4, 1024, 1)`)
- [x] Buffer do socket do receptor SPEAD: **corrigido em 2026-09-21**. O receptor pedia
      `SO_RCVBUF` de 64 MiB mas o `net.core.rmem_max` default da bingo-02 (212992 B)
      deixava o socket com **416 KiB** — menor que o payload de um heap (512 KB), então
      **todo** heap chegava incompleto e a sessão gravava **0 quadros**. Correção:
      `net/99-urapuru-40gbe.conf` (aplicado e persistido na bingo-02), o receptor passa a
      avisar no log quando o buffer concedido é pequeno demais, e o ajuste virou seção de
      `docs/howtos/udp-stream-test.md`
- [x] 🔴 Um datagrama corrompido **matava o receptor** (`MemoryError`) — corrigido em
      2026-09-21 (commit `15e1baf`). O `HeapAssembler.feed` dimensionava o buffer do heap com
      o `payload_offset` lido do próprio datagrama (`0x8003`) e nenhum limite o continha: um
      único immediate de 48 bits com um bit virado pede gigabytes de alocação. Medido no
      primeiro disparo da janela de 3 h: **53 quadros em 56 s** e o receptor morto (run 10,
      `gnss_3h`, produto de 1,0 MB registrado no catálogo); o que o reinício fez com isso
      está no item seguinte. Agora `parse_packet` recusa qualquer payload que passe de
      `MAX_HEAP_BYTES` — a área que a **própria placa** declara em `0x8002` (512 KiB) — e o
      datagrama vira `malformed`, contado e nunca levantado, como o docstring de `feed` já
      prometia. O contador também estava **invisível** (`SpeadStats` não o carregava e a
      linha periódica do receptor não o imprimia), então um stream doente não se distinguia
      de um sadio: ambos agora mostram `malformed=`. Medido depois, na placa: **2
      malformados no início** (logo após o `cnt_rst` do `acquire`), nenhum depois, com
      `dropped=0` e 1 quadro/s. **Causa raiz (commit `592d515`)**: este defeito, o do
      travamento silencioso e a perda de ~8% dos pacotes eram **um só** bug — `0x8004` é
      o *quarto* de 11 item pointers, então a caminhada da lista lia os **bytes do
      payload** como immediates. Agora ela para em `len(data) - payload_length`; medido
      depois: **301/301 datagramas aceitos** onde antes 8 de 481 eram recusados
- [ ] 🐞 Uma aquisição que **crasha reinicia e reescreve o próprio produto**: a política de
      reinício do orquestrador (3 tentativas) reabre e re-fecha o run a cada tentativa, e cada
      ciclo reescreve o SDHDF e registra o produto de novo. Observado em 2026-09-21 junto com
      o item acima: `gnss_3h` (run 10) fechou como **`completed`** com 53 quadros numa janela
      de 56 s. É a mesma família do `[x]` "0 quadros → `ABORTED`", mas por outro caminho: ali
      o run não tem dado nenhum, aqui tem dado *insuficiente* — e "completed" esconde um
      receptor que morreu no meio. Decidir a política (não reiniciar depois do primeiro produto
      gravado? exigir `--force` para reiniciar por cima? registrar o número de reinícios no
      run?) é decisão do autor
- [x] 🔴 `uirapuru-catalog verify` na bingo-02 acusava `missing=9` (`firmware`,
      `register_map`, `control_software`, `config_profile` do modo `first_run_dec8_1k`)
      para os dois runs. **Resolvido em 2026-09-21**; a hipótese confirmou-se — o caminho
      gravado era absoluto da máquina que registrou (`/share/lbarosi/UIRAPURU/...`).
      O gerador passou a escrever os caminhos do `.fpg` e do script relativos à raiz
      (commit `54352af`) e o catálogo a gravar/resolver assim
      (`uirapuru_catalog.application.paths`). Faltava a metade que a reimportação não
      curava sozinha: `register_firmware` e `register_control_software` **não** atualizavam
      o `path` de uma linha já existente — só `register_register_map` e
      `register_config_profile` o faziam. Agora as quatro atualizam, com teste para as duas
      que faltavam. Na bingo-02: `make pipeline_doc` + `import design`, e o `verify` foi de
      `missing=33, ok=15` para **`missing=1, ok=47`**. O que resta é o produto
      `first_run.hdf`, cujo arquivo não está nesta árvore e cujo homônimo local tem outro
      sha256 (`d83105ef…` contra o `353c2c6c…` gravado): apontar o caminho para ele trocaria
      `missing` por `mismatch`, então fica como está (ver
      `docs/plans/bingo02-field-deployment.md` §5.6)
- [x] 🔴 Sessão com `exit 0` e **0 quadros** registrada como `completed` no catálogo: **feito
      em 2026-09-21**. A política é fechar o run como **`ABORTED`** — o arquivo continua
      registrado como produto, mas o run não finge sucesso —, o recorder sai com o status
      **3** e o aviso vai para o stderr: um wrapper distingue isso de um crash (1) ou de um
      erro de uso (2). Coberto por teste (run vazio e run normal)
- [x] Ruído no log do receptor — **já resolvido** quando o item foi pego, pela reescrita do
      receptor: `receiver/spead_packets.py` lê os datagramas com `socket.recv` + `HeapAssembler`
      e o `spead2` saiu do caminho de recepção (o docstring do módulo diz por quê: todo heap é
      "incompleto" para o `spead2`, e o payload de um heap incompleto não é alcançável pela API
      dele). Verificado em 2026-09-21: não existe mais nenhum produtor da mensagem
      `dropped incomplete heap …` no repositório, e os únicos logs de `receiver/` são o aviso de
      buffer na abertura, uma linha de abertura e a linha de estatísticas a cada 5 s — ~360
      linhas numa série de 30 min. As 89 mil linhas / 9,7 MB eram do receptor via `spead2`, com
      o buffer do socket cortado (ver o item do buffer acima)
- [ ] Cadência das estatísticas do receptor: `--stats-interval` existe na CLI do
      `uirapuru-acquire`, mas o orquestrador não o repassa e o plano não tem onde declará-lo,
      então toda sessão fica nos 5 s fixos (≈360 linhas numa série de 30 min). Dar ao operador
      esse controle — um campo em `[control]` do plano — é o que falta para uma série longa
      poder ser mais silenciosa
- [x] `acc_len`: **resolvido como erro de anotação, em 2026-09-21**. A afirmação de que
      `366210` dá um *dump* a cada ~98 s (que o `pipelines/yaml/uirapuru_decimation8_1k.config.yaml`
      repete e este item copiou) **não se sustenta**: duas tomadas independentes de 30 min com
      `acc_len: 366210` entregaram 1793 e 1792 amostras em ~1793 s de recepção real do
      receptor — **1,0006 s por amostra**, que é a integração de 1 s que o profile declara.
      O `100` é o oposto (3667 dump/s) e serve ao ensaio de taxa, não a uma observação. O que
      fazia a cadência *parecer* 0,832 s é o defeito da marca de tempo, no item abaixo
- [x] 🐞 **Corrigido em 2026-09-21** (commit `2dfdd73`): o recorder carimbava o início da
      observação **no primeiro flush**, não no começo da aquisição: com `flush_seconds = 300`,
      o `UTC_START` do SDHDF chegava ~300 s atrasado, e
      com ele o `UTC_END`, o `INTEGRATION_TIME`, o `t_exptime` e o `utc_start`/`utc_end` do
      run no catálogo. Medido nas duas tomadas de 30 min de 2026-09-21: a recepção correu de
      19:37:56,738 a 20:07:49,758 (1793 s) com 1792 quadros, mas o `metadata/history` mostra
      o `chunk 1` (302 quadros) em 19:42:59 — exatamente o `UTC_START` gravado. O desvio é
      **sistemático** (as duas tomadas dão +302 s e +303 s). Consequências: a referência de
      tempo do produto científico está errada em ~5 min, o `INTEGRATION_TIME` sai 0,832 s em
      vez de 1,000 s (é a janela truncada dividida pelo número de amostras) e o aviso do
      ADR-0012 *the frames' own spacing (2.213 s) disagrees with the session clock (0.832 s)*
      compara duas cifras **ambas** erradas. A correção é a prevista: o sink captura o
      instante de início na própria **construção** (antes de o receptor abrir o socket, o que
      o recorder é spawnado antes do stream), e o teste que cobre isso **falha** contra o
      comportamento antigo — com uma espera de 2 s, o carimbo caía em `22:39:36`, fora da
      janela que termina em `22:39:34`
- [ ] 🐞 `scripts/inpe_verify.py`: a sonda de I2C roda **antes** de inicializar o yellow
      block do ADC e pode dar "mudo" com o ADC bom (no `uirapuru_decimation8_1k.py` já foi
      movida para depois do `enable_skarab_adc_dout(False)` e virou aviso)
- [x] Portabilidade do `progska.so`: **resolvido** com `make progska_portable` — compila a
      extensão e o executável contra o sysroot 2.17 do conda-forge, então o binário só
      exige GLIBC_2.2.5/2.14 e roda em qualquer host com glibc ≥ 2.17 (validado na
      bingo-02, onde o compilado localmente falhava com `GLIBC_2.33 not found`).
      **Venv de campo da bingo-01 já atualizado** (`progska.so` passou de GLIBC_2.33 para
      2.14 e `bin/progska` de 2.34 para 2.14; backups em `*.pre-portable`).
      **Reimplantado na bingo-02 em 2026-09-21** no venv do próprio repo (o alvo quebrava
      lá: procurava os headers do py2.7 no seed do conda, inexistente quando o venv nasce
      sobre o `/usr/bin/python2.7`; ver `mk/venv.mk`).
      Alternativa manual: `gcc -shared -fPIC -O2 -w -I/usr/include/python2.7 -I. _progska.c progska.c th.c netc.c -o progska.so -lpthread`
      — nunca canalizar o `gcc` para `| head` (SIGPIPE mata o build). Ver
      `docs/howtos/makefile-targets.md#progska`.
- [x] Escada de recuperação de placa travada (sintomas: leitura sempre `0x000F0000`,
      `Wishbone timeout`, `TypeError: 'int' object has no attribute '__getitem__'` no
      ADC): `reset-fw` → `reboot-fpga flash` → power cycle — está em
      [`docs/howtos/serial-console.md`](docs/howtos/serial-console.md) §4 (ordem
      recomendada, com o que fazer se cada degrau não resolver) e linkada do §5 do
      runbook de aquisição
- [x] Console serial (Microblaze): documentado em `docs/howtos/serial-console.md`
      (conexão, lista de comandos, tabela sintoma→comando e escada de recuperação;
      linkado do §5 e §7 de `docs/howtos/acquisition-session.md`) —
      comandos úteis (`reset-fw`, `reboot-fpga [flash|sdram]`, `get-mezz-inv`, `if-map`,
      `bounce-link`, `stats`) com o *quando usar* de cada um
- [ ] Ambientes Python na bingo-02: convivem casperfpga `0.4.4.dev944` (`/bin/python`,
      **sem** `FIRST_NYQ_ZONE`), `3.4.dev945+master…` e o venv do time
      (`0.1.dev952+main.68a0995`). Padronizar/invocar sempre pelo caminho completo

## Integração com o uirapuru-telescope (migração)

- [x] Integrar o projeto original com o uirapuru-telescope que está sendo migrado
      (costura pronta: contrato JSON do `uirapuru_decimation8_1k.py`, `data/sessao_*.json`
      e `make session`)
      → feito por essa costura: o plano vira o payload do script de campo, `[skarab]`/`[launcher]`
      levam profile e artefatos ao catálogo (commit `75748c2`) e a sessão real de 2026-09-21
      correu por esse caminho (ver o MVP, parte 2)
- [~] Modelos e operações da SKARAB como **um backend** do uirapuru-telescope, entre
      outras possibilidades: modelo em `domain`, código específico da SKARAB em
      `infrastructure`, interação via *ports & adapters*
      → metade feita: `uirapuru_acquire/skarab/` já é o adaptador (py2.7, atrás do contrato JSON
      e do `--simulate`); falta o lado do telescope — hoje o plano nomeia o profile e o script,
      sem modelo da placa no `domain`
- [x] Expor as operações de controle (acquire/stop/stats/session) na CLI do
      uirapuru-telescope
      → `uirapuru_control skarab acquire|stop|stats|session` (`8cd9e72`/`2860630`), com testes do
      plano e do launcher; mesmo item que o `[x]` do “Em andamento”
- [ ] Revisar os contratos do projeto SDHDF à luz do YAML de registradores gerado
      (`pipelines/yaml/uirapuru_decimation8_1k_fix.yaml`)
      → o que já saiu dessa revisão: ADR-0012 (§5-§6) e o item do backlog para o BINGO_SDHDF

## Console serial da SKARAB (CLI do Microblaze)

% minicom -D /dev/ttyUSBx

115200, 8N1, no HW or SW flow control

Command Line Interpreter
A basic Command Line Interpreter (CLI) is provided by the running Microblaze via the serial console. This provides a useful interface for debugging.

CLI Commands
To get the CLI prompt, type '?' over the serial connection. This has to be done each time a command is to be entered. This will display the following list of available commands:

usage:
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


- [x] Vamos fazer o wiring de uirapuru-telescope com o conteúdo do repo
      → os verbos de campo (`acquire`/`stop`/`stats`/`session`) estão na CLI do `uirapuru_control`
      (`skarab`, commits `8cd9e72`/`2860630`), o plano carrega `[skarab]` e `[launcher]`, e o
      `[acquisition] device`/`device_profile` chegam ao catálogo como `backend`/`backend_mode`
      (commit `75748c2`)
- [x] fazer uma limpeza em arquivos desnecessários ou legados, deixando o repo em estado limpo
      (`docs/x.yaml` era uma geração órfã do `make fpg_doc`; o `.docx` do manual foi para
      `assets/docs/`; caches e `*.pyc` efêmeros removidos; `site/` do mkdocs ignorado)
- [x] Acrescentar os arquivos obrigatórios de repo, readme, licence, contributing, manifest
      → `README.md`, `LICENSE` (MIT, com o escopo do material de terceiros),
      `CONTRIBUTING.md`, `AGENTS.md` (citado em 10 lugares e **inexistente** no repo) e
      `MANIFEST.in`
- [x] uirapuru-catalog deve receber configuração do banco de dados, que está rodando como container de bingo-01
      → banco `uirapuru` no container `postgres_container` (Postgres 16, porta 5432), schema no
      head por `uirapuru-catalog db upgrade`; sítio, facility, placa (`skarab_01`) e o modo
      `first_run_dec8_1k` registrados. A DSN entra por `UIRAPURU_CATALOG_DB_URL` (nunca
      versionada, ver AGENTS.md §8) e o passo a passo está no runbook `observations/first_run/`
- [x] Avaliar possibilidade de compilar progska em bingo-01 com GLIB vindo de conda environment para garantir funcionalidade em todas as máquinas
      → sim: `make progska_portable` (sysroot `2.17` do conda-forge + `libxcrypt`);
      validado na bingo-02 — ver `docs/howtos/makefile-targets.md#progska`
- [x] Estruturar DOCS para que contenha seções: Introduction, Installation, Quick Start, HowTos, API e Design Considerations
      → site MkDocs (`mkdocs.yml`, `make docs_build`/`docs_serve`), runbooks em
      `docs/howtos/`, páginas de API e de design em `docs/api/` e `docs/design/`
- [x] Documentar alvos do makefile → `docs/howtos/makefile-targets.md` (alvos, variáveis e receitas)
- [x] Documentar teste udp → `docs/howtos/udp-stream-test.md`
- [x] MVP (parte 1): criar pasta /observations/first_run com todos os arquivos de configuração necessários, realizar uma observação com fpg inpe_decimation (copiado e renomeado como first_run_dec8_1k.fpg) com registro completo dos dados de uirapuru_catalog, recepção de dados por cliente spead, geração de hdf5 e registro no banco de dados.
      → feito simulado (o mesmo caminho de código do hardware, com a placa falsa): 581 quadros
      por SPEAD, SDHDF válido `(581, 1, 1024, 1)`, run `first_run` ligado a `skarab_01` e ao modo
      `first_run_dec8_1k`, produto com hash no banco e `catalog verify` com 6 verificações ok
- [x] MVP (parte 2): a mesma observação no hardware (bingo-02 + SKARAB). **Fechado em
      2026-09-21**: o ambiente de campo está de pé **dentro do repo**
      (`/share/uirapuru/venvs/casperfpga27`, py2.7.18 + fork Peralex + PyYAML + progska
      portátil), o pré-voo passa (`skarab stats` exit 0, `acquire --dry-run` com
      `problem: null`) e a sessão real correu ponta a ponta. A série de 30 minutos pelo
      notebook (plano `observations/first_run/observation_30min.toml`, run `gnss_30min_b`)
      gravou **1 793 integrações com `dropped = 0`** num SDHDF de 29 545 058 B
      (`valid: True (0 issues)`, `astronomy_data` `(1793, 4, 1024, 1)`) e fechou o run no
      catálogo com produto e hash conferindo (*catalog and file agree*). Os outputs reais
      estão em `docs/plans/bingo02-field-deployment.md` §3.2/§3.3 e em
      `docs/howtos/acquisition-session.md` §4.1
- [x] Construção de notebook 00_observation.ipynb indicando como fazer a configuração, rodar, verificar funcionamento e propriedades da skarab, permitindo visualização dos dados no final e registros do banco
      → `notebooks/00_observation.ipynb`: o plano e o device profile, o
      pré-voo (`stats`, `acquire --dry-run`) e as propriedades da SKARAB, a execução
      (`skarab session`), a validação/estrutura/metadados do SDHDF, waterfall + espectro médio
      + potência total e as consultas ao catálogo (run, pass, produto, modo e artefatos).
      Validado de ponta a ponta com o run simulado e, em 2026-09-21, **com o run real**
      (`gnss_30min_b`: 1 793 quadros, `dropped = 0`, SDHDF válido) — sem precisar alterar uma
      linha do notebook, porque `SIMULATE = False` já é o padrão. Os outputs ficam
      versionados, com a **DSN redigida** (a célula que transmite o log da cadeia troca as
      credenciais por `***`)
- [x] Publicar o repositório na organização BINGO-PB
      → `BINGO-PB/uirapuru` (privado, como os demais da organiza\u00e7\u00e3o), `main` publicado; o repo local
      ganhou o remote `origin` (`git@github.com:BINGO-PB/uirapuru.git`)
- [x] Copiar o projeto para a bingo-02 via `/share/share-bingo02`
      → `/share/uirapuru` na bingo-02 (verificado por `git status` limpo do lado de lá), com `uv` +
      Python 3.12 + `uv sync` (as quatro aplica\u00e7\u00f5es e o cat\u00e1logo) e o venv py2.7 de campo copiado; o
      passo a passo, os aprendizados e o roteiro de retomada est\u00e3o em
      `docs/plans/bingo02-field-deployment.md`
- [x] Sessão fechada: recusar a sobrescrita do **arquivo** na própria cadeia, não só a linha nova no
      banco — o caminho do SDHDF é determinístico, então a segunda execução sobrescreve o arquivo cujo
      hash o catálogo travou (e `verify` passa a acusar `mismatch`). **Feito em 2026-09-21**: o sink
      consulta o catálogo e **recusa** (status **4**, nada é escrito) quando o arquivo pertence a um
      run fechado já registrado; `--append` acrescenta a passada ao mesmo arquivo (as integrações que
      já estão nele ficam, e a contagem do band passa a somá-las) e `--force` começa de novo por cima,
      ambos deliberados e mutuamente exclusivos. É a outra face do item da observação aberta
      (abaixo): um recusa a sobrescrita, o outro abre o caminho de acrescentar
- [~] Observação explicitamente **aberta**: manter o run aberto entre execuções e acrescentar passes ao
      mesmo SDHDF (uma calibração hot/cold não é obtida ao mesmo tempo que o céu). **Metade feita em
      2026-09-21**: `close_run` ganhou `leave_open` (porta e adaptador SQL do catálogo) e o recorder
      ganhou `--leave-open` — o produto e o sha256 do arquivo ficam registrados e o run **continua
      `running`**, com `utc_end`/`t_exptime` limpos, de modo que o estado entre as partes diz a verdade
      e a parte seguinte entra sem `--append`/`--force` (o `SdhdfRecordSink` já lia `utc_end is None`
      para distinguir o arquivo *retomado* do *sobrescrito*). Testes nos dois lados e a decisão no
      ADR-0011 §17; o uso em `observations/first_run/README.md`. **Falta o caminho de uso completo**: o
      manifesto de observação composto por partes e o `--resume` que o retoma depois de uma parada, que
      é o que dispensa dirigir cada parte à mão
- [x] Docs: esclarecer **quem spawna o cliente SPEAD** e o vocabulário das camadas —
      `uirapuru_acquire` é um pacote com `skarab/` (py2.7, fala com a placa) e `receiver/`
      (py3, cliente SPEAD, spawnado pelo orquestrador via launcher); `docs/api/index.md`
      descreve as duas numa linha só
      → **feito em 2026-09-21**: `docs/api/index.md` ganhou a seção “as duas camadas do
      `uirapuru_acquire` (quem inicia quem)”, com a tabela camada × runtime × quem spawna, e
      o runbook de aquisição passou a listar os diagnósticos novos (0 quadros → status 3,
      arquivo já registrado → status 4, interpretador da placa)
- [x] Testes reais na bingo-02 a partir de `/share/uirapuru` — pré-voo
      → `skarab stats` contra a placa real funcionou: `exit 0`, `status ok`, `acc_cnt`
      `113213129 -> 113214232` com `stream.running = true` (o ADC está configurado e o design
      acumula; o bloqueio do mezanino saiu do caminho). Evidência e o ambiente em
      `docs/plans/bingo02-field-deployment.md` §3.1
- [x] Decidir o interpretador de campo canônico na bingo-02 (o plano apontava para o venv do
      `/home/valmir`, que tem o fork Peralex mas **não** tem PyYAML) → **opção (b), feita em
      2026-09-21**: `make repositories && make skarab_py27_venv && make progska_portable`
      dentro do repo, venv em `/share/uirapuru/venvs/casperfpga27` (py2.7.18 + fork Peralex
      `0.1.dev952` + PyYAML 5.4.1 + progska portátil), e `[skarab] python` do plano aponta
      para lá. O venv py2.7 **só funciona pelo caminho em que foi criado** — invocar sempre
      por `/share/uirapuru/venvs/casperfpga27/bin/python`, nunca pelo caminho da bingo-01
      (`/share/share-bingo02/...`), senão dá `ImportError: No module named logging`
- [x] Relatório da janela de 2026-09-21 (AGENTS.md §8) — `make session` rodado **na própria
      bingo-02** (`SESSION_PY2=/share/uirapuru/venvs/casperfpga27/bin/python`) gerou
      `data/sessao_20260921T164157Z.json`: ADC configurado (`adc_clk`, DDC 1120010375,98 Hz),
      destino `10.10.20.1:8512`, `acc_cnt` de 7 → 1112 e **68 469 pacotes a 56,7 MB/s**.
      Exigiu corrigir o runner: com `RX_HOST` apontando para esta mesma máquina, origem e
      destino da cópia eram o mesmo `/tmp/...` e o `>` do `cat` truncava a evidência antes da
      leitura — a aquisição fechava com `aquisicao_rc=0` e o relatório saía com `sem dados do
      monitor` e veredito `ATENCAO: aquisicao falhou`. A cópia passou a ir por arquivo
      temporário (`fetch_remote` em `scripts/uirapuru_session.sh`)
- [ ] mecanismo para apagar registro do banco de dados
- [ ] procedimento de freeze dos assets da observação, copiando os arquivos para pasta (possivelmente protegida)
# Notas sobre DOCS

## Introduction

- Include section about Uirapuru in appendix: Mapa OSM, foto, descrição do feixe, possíveis backends.

    - backends:
        - SKARAB: fpg + config
        - USRP: gnuradio + config
        - Callisto: config

- Remover net/ do projeto, isto é devops, não aplicattion

- make deve fazer venv para rodar uirapuru-telescope

- pipeline_run desacoplado da skarab


- make session usa UDP client, não SPEAD, certo?

- endpoint para enviar comandos seriais a skarab via uirapuru-telescope

- Garantir validação científica dos dados declarados em observations.toml com a implmentação yaml.

- Estimativa de tamanho de arquivos gerados e verificação de espaço disponível em disco.