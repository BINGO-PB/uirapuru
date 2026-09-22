# Campo na bingo-02 — implantação e aprendizados

> Documento de planejamento (mantido em português por decisão do autor do
> pedido). Código, nomes de símbolos e mensagens de commit seguem inglês,
> conforme convenção do repositório (`AGENTS.md`).
>
> Status: **estrutura implantada e verificada, e as observações reais correram por
> este caminho** (§3.2, §3.3 e a janela de 3 h de §3.4). Das pendências deste
> plano, três já fecharam (§5.1, §5.2 e §5.5); o que resta está em "Pendências",
> com os pontos de decisão que precisam do autor. O §4.8 registra o defeito que a
> primeira tentativa de janela longa expôs, e os §5.7 e §5.8 o que ele deixou em
> aberto.

## 1. Por que a bingo-02

Só a máquina que está na rede da 40GbE alcança a placa e recebe o stream (a
SKARAB resolve ARP apenas em `10.10.20.0/24`, endereço `10.10.20.101`). O
`/share/lbarosi/UIRAPURU` da bingo-01 **não** é montado lá; o que as duas
máquinas compartilham é o `/share` da bingo-02, montado na bingo-01 em
`/share/share-bingo02`. Daí a cópia: o projeto roda na bingo-02 a partir de
`/share/uirapuru`, sem depender da bingo-01.

## 2. O que já está pronto (verificado)

| Peça | Estado | Como foi verificado |
|---|---|---|
| Repositório publicado | `BINGO-PB/uirapuru` (privado, `main`) | `git push` e `gh repo view` |
| Cópia do projeto no NFS | `/share/share-bingo02/uirapuru` = `/share/uirapuru` na bingo-02 | `git status` limpo **do lado da bingo-02** |
| Ambiente Python 3 na bingo-02 | `uv` 0.12.17 + Python 3.12.14 + `uv sync` do workspace | `uv run uirapuru_control --help` OK |
| Catálogo alcançável da bingo-02 | Postgres do container na bingo-01, porta 5432 | conexão TCP testada |
| Ambiente Python 2.7 de campo | cópia do venv validado da bingo-01 para `/share/lbarosi/UIRAPURU/venvs/` na bingo-02 | Python 2.7.15 + casperfpga `0.1.dev952` (fork Peralex) + PyYAML 5.4.1 + `bin/progska` |
| Placa streamando | último relatório real de sessão: 68 451 pacotes a 56.7 MB/s | `data/sessao_20260920T164343Z.json` |
| Leitura real da placa por este caminho | `skarab stats` OK, `exit 0`, `status ok` | §3.1 |

A cifra de 56.7 MB/s da linha "placa streamando" mede o **ensaio de taxa**, não
uma observação: `pipelines/yaml/uirapuru_decimation8_1k.config.yaml` traz
`acc_len: 100` (≈3 667 *dumps*/s ⇒ ~6 840 pps), enquanto o perfil das observações
traz `acc_len: 366210` (≈1 *dump*/s ⇒ ~2 pacotes de 8 288 B por segundo, 16,6 kB/s,
16 478 B por amostra). As duas cifras sempre foram coerentes — mediam configurações
diferentes —, e a cadência de uma janela de observação é a de **1 s** (§3.3).

O `uv sync` roda no **workspace** de `src/uirapuru_telescope` e resolve as
quatro aplicações *e* o `uirapuru_catalog` (que entra por path) — não é preciso
sincronizar `src/uirapuru_catalog` à parte.

## 3. Como rodar a partir da bingo-02

Tudo a partir da **raiz do repositório**, porque `[launcher] profile_dir`,
`[acquisition] device_profile` e `[skarab] payload` são caminhos relativos ao
diretório de trabalho do processo:

```bash
ssh lbarosi@192.168.10.1
cd /share/uirapuru
export UIRAPURU_CATALOG_DB_URL='postgresql+psycopg://<usuario>:<senha>@192.168.10.100:5432/uirapuru'

TOOLS=src/uirapuru_telescope/.venv/bin

# 1. pré-voo somente-leitura: identidade, links e design em execução
$TOOLS/uirapuru_control skarab stats --plan observations/first_run/observation.toml --json

# 2. o que a aquisição faria, sem tocar na placa
$TOOLS/uirapuru_control skarab acquire --plan observations/first_run/observation.toml --dry-run

# 3. a observação inteira (placa -> SPEAD -> SDHDF -> catálogo)
$TOOLS/uirapuru_control skarab session --plan observations/first_run/observation.toml --no-simulate
```

O plano de `observations/first_run/` já está com `[launcher] kind = "local"` e
`[skarab] python = "/home/valmir/workspace/venv_skarab_control_py27_peralex/bin/python"`
— que é o interpretador **da bingo-02** (ver §4: ele precisa de PyYAML).

O caminho guiado (o notebook `notebooks/00_observation.ipynb`) usa
`observations/first_run/observation_30min.toml`: mesmo hardware e mesmo device
profile, com `duration_s = 1800` e o run `gnss_30min_b`, para não reescrever o
produto da série de 2 h. A seção 7 daquele notebook é a receita passo a passo
(kernel, DSN, pré-voo e execução).

Enquanto essa decisão não é tomada, o caminho que funciona hoje é apontar o
plano para o venv do repositório:

```bash
P=/share/lbarosi/UIRAPURU/venvs/casperfpga27/bin/python
sed "s|^python = .*|python = \"$P\"|" \
    observations/first_run/observation.toml > /tmp/first_run.bingo02.toml
$TOOLS/uirapuru_control skarab stats --plan /tmp/first_run.bingo02.toml --json
```

### 3.1 O que a placa respondeu (2026-09-21, real)

Primeira leitura real por este caminho — `uirapuru_control skarab stats --json`
contra `10.10.20.101`, em 0,342 s, `exit_code 0`, `status ok`:

| Campo | Valor |
|---|---|
| `board.host` | `10.10.20.101` |
| `board.embedded_software_version` | `3.21.127` (a placa foi atualizada desde a sessão de 2026-09-20, que reportava `3.20.331`) |
| `board.ethernet_links.raw` | `0x000F0063` — 1GbE up e **40GbE link 0 up** |
| `design.build_date` | `15-Sep-2026 16:30:40` |
| `design.bitstream_md5` | `85030c0dcf9f659dede9dff27b773682` |
| `design.clock_source` | `adc_clk` |
| `design.adc_yellow_block_type` | `xps:skarab_adc4x3g_14` |
| `stream.register` | `acc_cnt` |
| `stream.first` → `stream.second` | `113213129` → `113214232` |
| `stream.running` | **`true`** — a placa está acumulando |
| `payload_sha256` | `5da5ef0af252…` (o perfil congelado de `observations/first_run/`) |

O `stream.running = true` é o dado que importa: o contador de acumulação anda,
ou seja, o ADC está configurado e o design acumula — o bloqueio de mezanino
registrado em 2026-09-20 saiu do caminho. A observação real pode ser tentada.

Único aviso, esperado: `a placa nao forneceu o memory map: usando
first_run_dec8_1k.fpg (pode nao refletir o design realmente carregado)` — o
casperfpga não conseguiu ler o `.fpg` da flash da placa e o script caiu para o
arquivo do perfil.

### 3.2 A observação real que passou (2026-09-21, 29 761 quadros)

Depois de o buffer do socket e o receptor serem corrigidos (§4.6 e o amendment do
[ADR-0010](../adr/0010-spead-acquisition-path.md)), a mesma sessão, no mesmo
plano e na mesma placa:

```
$TOOLS/uirapuru_control skarab session \
    --plan observations/first_run/observation.toml --no-simulate
```

| Medida | Valor |
|---|---|
| `skarab stats` (pré-voo) | `exit 0`, `status ok`, 40GbE l0 up, `acc_cnt` andando |
| Aquisição | `lifecycle=configured` → `acquiring` → `completed`, sem erro |
| Receptor | **29761 frames forwarded (89215 heaps)** |
| SDHDF | `SDHDF valid: True (0 issues)` · **122 MB** (`first_run_hw_3.hdf`) |
| Catálogo | run `first_run_hw_3` fechado com 1 produto |
| Log da sessão | 38 linhas / 5 KB (antes: 89 mil linhas / 9,7 MB) |

A taxa que entra é a que o monitor de referência sempre mediu (7 371 pps,
61,3 MB/s) — o que faltava era o receptor saber montar o quadro a partir dela.

### 3.3 A série de 30 minutos pelo notebook (2026-09-21, 1 793 integrações)

O caminho guiado — `notebooks/00_observation.ipynb`, **sem alterar uma linha do
notebook** (`SIMULATE = False`, o padrão) — foi executado com o kernel
`uirapuru` sobre o plano `observations/first_run/observation_30min.toml`:

| Medida | Valor |
|---|---|
| Janela | 09:49:36 → 10:19:39 UTC (`duration_s = 1800`) |
| Receptor | **1 793 quadros, `dropped = 0`** do início ao fim |
| SDHDF | `gnss_30min_b.hdf`, **29 545 058 B**, `SDHDF valid: True (0 issues)` |
| `astronomy_data` | `(1793, 4, 1024, 1)` `float32` · 932,683 – 1307,317 MHz |
| Contagens | mín. 4,171e6 · máx. 1,652e7 · média 1,395e7 |
| Catálogo | run `gnss_30min_b` `completed`, calib `sky`, 1 pass (`sky_1`), 1 produto, `catalog and file agree: True` |
| Modo | `first_run_dec8_1k` — firmware `7548f6d75e1f`, script `506c0ac33299` |

É o primeiro produto desta série a levar o **eixo de quatro produtos** (`xx`,
`yy`, `re_xy`, `im_xy`) e o eixo de frequência lido de dentro do arquivo; o
waterfall, o espectro médio e a potência total por integração saem na célula
final do próprio notebook.

Duas observações de operação que o ensaio confirmou, ambas já registradas no
ADR-0012 e **nenhuma delas regressão**:

- a etapa de aquisição **não configura a placa** (`No module named
  uirapuru_acquire.skarab`) — a gravação só acontece porque a placa já está
  configurada e acumulando. **O `stream.running` do pré-voo não serve para afirmar
  isso** (§4.8): ele deu `false` com o stream chegando normalmente, e `acc_cnt` é
  contador de acumulação, não indicador de fluxo — o que decide é escutar a porta
  (`10.10.20.1:8512`, ~2 pacotes de 8 288 B por heap). E como o **teardown de uma
  sessão desabilita a saída do ADC**, toda janela seguinte precisa de um `skarab
  acquire` explícito antes de disparar: em 2026-09-21 o pré-voo da janela de 3 h
  achou a placa ociosa e a sessão teria gravado **zero quadros**. Sessão não
  assistida continua sendo risco;
- a escala de *ticks* do SPEAD segue sem resolução, e o recorder registra o
  desacordo no log (*the frames' own spacing (2.213 s) disagrees with the
  session clock (0.833 s)*), usando o relógio de parede.

Reproduzir exige a DSN exportada **antes** de abrir o kernel (o notebook não
herda o que for exportado depois) — é o §4.5; as pendências que ainda cercam a
janela estão em §5.

### 3.4 A janela de 3 horas (2026-09-21/22, 10 793 integracoes)

Terceira tentativa da mesma tomada longa, depois de dois defeitos do receptor
serem encontrados e corrigidos (§4.8 e o commit `592d515` que achou a causa
comum): `gnss_3h` morreu em 56 s e `gnss_3h_b` em ~9 min, ambos registrados no
catálogo e em disco como aconteceram.

| Medida | Valor |
|---|---|
| Janela | 23:20:29 → 02:20:36 UTC (`duration_s = 10800`; 3h00m07s) |
| Receptor | **10 793 quadros**, `dropped = 0` e **`malformed = 0`, `late = 0`, `resyncs = 0`** na janela inteira |
| SDHDF | `gnss_3h_c.hdf`, **177 028 508 B**, `SDHDF valid: True (0 issues)` |
| `astronomy_data` | `(10793, 4, 1024, 1)` `float32`, os quatro produtos no `PRODUCT_TYPE` |
| Eixo de frequência | 933,0 – 1307,0 MHz · 1024 canais · 366,2 kHz por canal |
| Flushes | 36 chunks de 300 s; o primeiro com 301 quadros, em 23:25:37 |
| `UTC_START` | **23:20:35** — o começo real, não o primeiro flush |
| `INTEGRATION_TIME` | **1,000463 s** (com a marca atrasada saía 0,832 s) |
| Contagens | `xx` mediana 1,235e9 · `yy` 9,29e8 · `re_xy` −1,45e6 · `im_xy` mediana −1,3e4 |
| Quadros truncados | **0 de 10 793** com metade da banda zerada (eram ~8% antes do `592d515`) |
| Saturação | 120 amostras de 11 052 032 em `xx` (0,001%), em 118 quadros; `yy` nenhuma |

Três leituras que esta janela fecha, cada uma contra um defeito medido:

- **nenhum quadro truncado**: a perda de ~8% era o parser lendo os bytes do
  payload como pointers (`592d515`) — não a placa, cujo stream está são;
- **`UTC_START` no começo**: o carimbo do primeiro flush atrasava a referência de
  tempo em ~300 s (`2dfdd73`), e com ela o `UTC_END` e o `INTEGRATION_TIME`;
- **zero anomalias de stream** nas três horas, contra 13–18 `malformed` nos
  primeiros 90 s da tomada anterior.

Uma diferença que a janela expôs e que precisa de interpretação do autor: as
contagens são ~88x as da série de 30 min de §3.3 (`xx` mediana 1,235e9 contra uma
média de 1,395e7). Mesmo `acc_len`, mesmo DDC e mesma integração de 1 s — o que
mudou foi o nível de entrada, não a cadeia. Não há saturação, mas vale registrar o
que mudou na entrada entre as duas tomadas.

## 4. Aprendizados que custaram tempo

### 4.1 O interpretador de campo precisa do fork Peralex **e** de PyYAML

| Ambiente na bingo-02 | casperfpga | PyYAML | Resultado |
|---|---|---|---|
| `/home/valmir/workspace/venv_skarab_control_py27_peralex` | fork Peralex (`0.1.dev952+main`) | **ausente** | `exit 2`: *PyYAML indisponivel e o payload nao e JSON valido* |
| conda `casperenv` | **upstream 3.3** | 5.4.1 | `AttributeError: 'module' object has no attribute 'FIRST_NYQ_ZONE'` |
| `/share/lbarosi/UIRAPURU/venvs/casperfpga27` (copiado) | fork Peralex `0.1.dev952` | 5.4.1 | **funciona** (é o que produziu a leitura de §3.1) |

Ou seja: o script de campo usa API do **fork Peralex** (`FIRST_NYQ_ZONE` e
companhia), então casperfpga upstream não serve; e ele lê o profile YAML, então
PyYAML é obrigatório. Três correções possíveis, **a decisão é do autor**:

1. `pip install pyyaml` no venv do `/home/valmir` — é o caminho mais limpo a
   longo prazo (é o venv de campo "de verdade"), mas ele não tem permissão de
   escrita para o usuário `lbarosi`; um comando resolve;
2. recriar o venv dentro do repositório na bingo-02 com
   `make repositories && make skarab_py27_venv && make progska_portable`
   (autocontido e reproduzível, ~30 min — e fecha a pendência "reimplantar o
   venv de campo na bingo-02");
3. manter a cópia funcional de hoje,
   `/share/lbarosi/UIRAPURU/venvs/casperfpga27/bin/python` (a que produziu a
   leitura de §3.1), sabendo que ela mora fora do repositório e depende do
   `py27-seed` no mesmo caminho absoluto.

### 4.2 Um virtualenv py2.7 não muda de caminho

`venvs/casperfpga27` é um virtualenv 16 sobre um Python 2.7 do conda: a pasta
`lib/python2.7/` aponta com **symlinks absolutos** para a stdlib do seed
(`venvs/py27-seed`) e o binário carrega o prefixo embutido. Copiar o venv para
outro caminho dá `ImportError: No module named logging`. A cópia tem de manter
os **dois** no mesmo caminho absoluto — é por isso que ela foi para
`/share/lbarosi/UIRAPURU/venvs/` na bingo-02, e não para dentro de
`/share/uirapuru/venvs/`.

### 4.3 NFS da bingo-02: `chgrp` não é permitido

Um `rsync -a` termina com `code 23` e uma lista de
`chgrp ... Operation not permitted`. O conteúdo é copiado; o que falha é
preservar dono/grupo. Use `rsync -rltD --no-group --no-owner`.

### 4.4 O que **não** se copia

`venvs/`, `repositories/` e `site/` são regeneráveis na máquina de destino
(`make repositories`, `uv sync`, `make docs_build`). Também ficam de fora os
caches de ferramenta: o `.mypy_cache` do repositório sozinho tem ~100 MB (59 MB
na raiz + 24 MB e 18 MB dentro de `src/`).

### 4.5 O kernel do notebook não é o ambiente do terminal

O kernel do Jupyter não herda variáveis exportadas no terminal — o
`UIRAPURU_CATALOG_DB_URL` tem de ser exportado antes de abrir o kernel (ou
injetado na sessão), e o interpretador precisa ser o de
`src/uirapuru_telescope/.venv`. Configure o kernel e o notebook falha **cedo**
com a mensagem do que falta (célula 3).

### 4.6 O buffer do socket cortado pelo kernel: uma sessão com 0 quadros

A primeira sessão real (2026-09-21) **fechou** com `exit 0` e registrou o run
`first_run_hw` no catálogo — com **0 quadros**. O log dizia, 93 mil vezes,
`dropped incomplete heap N (16384/524288 bytes of payload)`: o receptor pedia
`SO_RCVBUF` de 64 MiB, mas o kernel concede no máximo
`net.core.rmem_max` — e o default da bingo-02 (212992 B) deixa o socket com
**416 KiB**, menor que o payload de **um** heap SPEAD (512 KiB). Nenhum heap
podia completar.

O kernel não avisa: um `getsockopt` mostra o valor real, e foi assim que o
número apareceu (`pedido 67108864 → concedido 425984`). A correção é
`net/99-urapuru-40gbe.conf` (256 MiB de `rmem_max`, `rmem_default` de 4 MiB e
`netdev_max_backlog` de 250 mil), aplicada na máquina que **recebe** o stream.
O receptor passou a conferir o buffer concedido na abertura do socket e a
avisar quando ele é pequeno demais (seção *Preparar a máquina que recebe* de
[Teste do stream UDP](../howtos/udp-stream-test.md)).

Duas lições de operação:

- **`exit 0` não é sucesso.** O estado gravado foi `completed` com 0 quadros; o
  critério do runbook ("o receiver conta quadros > 0") não é verificado em
  lugar nenhum ainda (pendência §5.5);
- **o log do `spead2` é do próprio `spead2`**, ecoado pelo controle: 89 mil
  linhas / 9,7 MB numa sessão de 30 s, todas em INFO. Vale disciplinar o nível
  de log do receptor para o resumo não se perder no ruído.

### 4.7 O que era para ser o venv de campo: dois defeitos do próprio repo

A decisão de recriar o venv de campo com `make` (opção 2 do §4.1) expôs dois
defeitos que valem para qualquer máquina:

1. **PyYAML** não está no `requirements.txt` do casperfpga, e
   `scripts/setup_casperfpga27_venv.sh` só o instalava quando aquele install
   **falhava** — ou seja, no caminho feliz o venv saía sem PyYAML e o script
   de campo morria em `--payload` (`PyYAML indisponivel...`, exit 2). Agora há
   um passo explícito (`PIPELINE_REQS`) e o `verify` importa `yaml`;
2. **`make progska_portable`** procurava os headers do Python 2.7 no seed do
   conda (`venvs/py27-seed`), que **não existe** quando o venv nasce sobre o
   `/usr/bin/python2.7` do sistema (a bingo-02 tem python2.7 e python2.7-dev).
   Os includes agora saem do próprio interpretador do venv, e o `pyconfig.h`
   por arquitetura do Debian é copiado para dentro do include do sysroot —
   expor `/usr/include` não serve, porque traz a glibc do host e quebra em
   `bits/libc-header-start.h`.

### 4.8 Um datagrama corrompido matava o receptor — e o reinício reescrevia o produto

O primeiro disparo da janela de 3 h morreu em **56 s**, com o `exit 0` de sempre:
53 quadros recebidos (1/s, correto) e então, no meio de um datagrama,

```
spead_packets.py, in feed:  buffer.extend(bytes(end - len(buffer)))  ->  MemoryError
```

O `HeapAssembler` dimensionava o buffer do heap com o `payload_offset` lido do
**próprio datagrama** (`0x8003`) e nada o continha. Os immediates são de 48 bits,
então basta um bit virado para o pacote pedir gigabytes — e a promessa do próprio
método (*a malformed one is counted, never raised*) valia para todo caminho menos
esse.

Medido depois do conserto, na placa: **2 datagramas malformados nos primeiros
segundos** da janela (logo depois do `cnt_rst` do `acquire`, que reconfigura o
emissor) e mais alguns **esporádicos** ao longo dela — todos contados e
descartados, com `dropped = 0` e a cadência de 1 quadro/s intacta (a contagem
final está em §3.4). A janela anterior não sobreviveu ao primeiro deles; esta
contou cada um e seguiu.

A correção (commit `15e1baf`) põe o limite onde o erro **pode** ser levantado:
`parse_packet` recusa qualquer payload que passe de `MAX_HEAP_BYTES` — a área que
a **própria placa** declara no `0x8002` (512 KiB) —, e o datagrama vira
`malformed`, contado e descartado. O limite é seguro em qualquer caso de
fatiamento (`end ≤ max(payload_length, len(data))`, e ambos são limitados).

Duas lições que valem além deste caso:

- **o defeito era invisível**: `SpeadStats` não carregava o contador de
  malformados e a linha periódica do receptor não o imprimia, então um stream
  doente não se distinguia de um são. Agora ambos mostram `malformed=`;
- **o reinício reescrevia o produto**: com 3 tentativas automáticas, cada ciclo
  reabria e re-fechava o run e regravava o SDHDF. O run 10 (`gnss_3h`) ficou
  `completed` com 53 quadros e 56 s de janela — é o §5.7.

## 5. Pendências (o que a próxima janela retoma)

### 5.1 Sessão fechada: reforçar no **arquivo**, não só no banco — **resolvido**

**Resolvido em 2026-09-21.** A recusa passou a ser da cadeia inteira: o
`SdhdfSink` confere o arquivo **antes de criá-lo ou truncá-lo**
(`_guard_existing_file`, `adapters/sdhdf_writer.py`) e levanta `FileExistsError`,
que o `uirapuru_record` traduz no status de saída **4**. Quem sabe o que está
fazendo tem duas saídas deliberadas: `--append` (acrescenta este *pass* ao
arquivo, e as integrações já escritas ficam) e `--force` (começa uma sessão nova
por cima). Um arquivo que **não** é de um run fechado e registrado (uma sessão
interrompida, ou um run deixado aberto de propósito — §5.2) é retomado, não
recusado. O que resta é o **momento** em que a guarda corre: §5.8.

O problema, como foi pedido:

Hoje o catálogo recusa registrar um run fechado (`RunAlreadyClosedError`), mas o
caminho do SDHDF é determinístico (`<output_dir>/<sessão>.hdf`): a segunda
execução **sobrescreve** o arquivo cujo hash o catálogo travou, e o registro
passa a apontar para bytes que não existem mais (`catalog verify` acusa
`mismatch`). O pedido do autor é que a recusa seja da cadeia inteira, não só da
linha no banco — o lugar natural é o recorder, antes de criar/truncar o
arquivo, com uma saída deliberada (`--force`/`--append`) para quem sabe o que
está fazendo.

### 5.2 Observação explicitamente aberta (passes não simultâneos) — **resolvido**

**Resolvido em 2026-09-21.** O caminho de uso existe agora, nas três camadas: o
catálogo ganhou `close_run(..., leave_open=True)`, que registra o arquivo (hash,
produtos e o cache `sdhdf_*`) mas **não** fecha o run — ele segue `RUNNING`, sem
`utc_end` e sem `t_exptime` (commits `07615cf` e `24b6046`); o recorder expõe isso
como `--leave-open` (config `record.leave_open`, commit `826a205`), com testes dos
dois lados; e a execução seguinte reconhece o arquivo pelo `utc_end is None`
registrado e o retoma em vez de recusá-lo (§5.1).

O problema, como foi pedido:

Uma observação pode reunir dados que **não** são obtidos ao mesmo tempo — uma
calibração `hot`/`cold` depois do céu, por exemplo. O modelo do catálogo já
previu isso (`run_pass` é uma série e o ADR-0011 §14 registra o *append*
forçado, com merge de produtos), mas falta o caminho de uso: manter o run
aberto entre execuções e acrescentar o novo pass ao **mesmo** SDHDF, em vez de
exigir um novo nome de sessão.

### 5.3 Esclarecer o papel do `acquire` e do cliente SPEAD

Na cadeia atual quem inicia os processos é o **orquestrador**, e o cliente
SPEAD é o receptor Python 3 (`uirapuru-acquire`), que entrega quadros URPU ao
recorder. A confusão vem do nome: `uirapuru_acquire` é um **pacote com duas
camadas** — `skarab/` (Python 2.7, fala com a placa) e `receiver/` (Python 3,
cliente SPEAD) — e `docs/api/index.md` descreve as duas numa linha só. A
documentação (e a página de design) precisa deixar explícito quem *spawna* o
quê e por qual adaptador, além de fixar o vocabulário: `uirapuru-skarab-control`
(placa, py2.7) × `uirapuru-acquire` (SPEAD, py3).

### 5.4 Testes reais e outputs nos docs

Depois do pré-voo em §3: rodar a observação real com o bitstream
`observations/first_run/first_run_dec8_1k.fpg` e trazer para os docs os
**outputs reais** — o JSON do `stats`, o resumo da sessão, a estrutura do SDHDF
e o run no catálogo.

O caminho está percorrido de ponta a ponta — **29 761 quadros** em §3.2 e
**1 793 integrações** na série de 30 min de §3.3, com SDHDF válido e o run no
catálogo. Da parte documental, o JSON do `stats` e o resumo da sessão estão em
§3.2/§3.3 e em [`acquisition-session.md`](../howtos/acquisition-session.md)
§4.1; falta a **estrutura do SDHDF** (os datasets, o `flags`/`weights` do
template e o eixo de produto), que ainda não está escrita em lugar nenhum.

### 5.5 `exit 0` com 0 quadros: um run não deveria virar `completed` — **resolvido**

**Resolvido em 2026-09-21**: a política escolhida foi **`ABORTED`**.
`_run_status(frames)` (`adapters/sdhdf_writer.py`) devolve `RunStatus.ABORTED`
quando não entrou **nenhuma** integração, o recorder sai com um status próprio
(**3**, `EXIT_NOTHING_RECORDED`) e o aviso vai para o stderr — um *wrapper*
distingue isso de um crash (1) ou de um erro de uso (2). O arquivo continua
registrado como produto (existe e é auditável), mas o run não finge sucesso.
Coberto por teste, com o caso vazio e o caso normal.

O problema, como foi pedido:

A sessão de 2026-09-21 gravou `completed` com 0 quadros porque nada no caminho
verifica o critério de sucesso do runbook ("o receiver conta quadros > 0").
Um SDHDF vazio, registrado no catálogo com hash e produto, é pior que uma
falha: ele parece evidência. Decidir a política — aviso alto, `ABORTED`, ou um
campo de contagem que o `verify` recuse — é decisão do autor, e o lugar
técnico é o recorder no fechamento (mesma vizinhança da §5.1).

### 5.6 `catalog verify` acusa `missing` nos artefatos do modo — **resolvido**

`uirapuru-catalog verify` reportava `missing=9` (e `missing=33` depois que os
runs de campo entraram): `firmware`, `register_map`, `control_software` e
`config_profile` do modo `first_run_dec8_1k`. A hipótese estava certa — o
`import design` havia registrado os **caminhos absolutos da bingo-01**
(`/share/lbarosi/UIRAPURU/…`), que não existem na bingo-02.

O que fechou o caso, em 2026-09-21:

1. `make pipeline_doc` regenerou o YAML com os caminhos relativos à raiz
   (commit `54352af`), e o `register_map` voltou a ser encontrado;
2. o `import design` sozinho **não** bastava: `register_firmware` e
   `register_control_software` não atualizavam o `path` de uma linha já
   existente — só `register_register_map` e `register_config_profile` o faziam.
   Agora as quatro atualizam, com teste para as duas que faltavam;
3. `import design` + `verify` → **`missing=1, ok=47`** (antes: `missing=33,
   ok=15`); depois das tomadas seguintes o mesmo comando dá **`missing=1,
   ok=71`** — a janela de 3 h de §3.4 acrescentou o run, o pass e o produto dela.

O único `missing` que resta é o produto `first_run.hdf`, registrado na
bingo-01: o arquivo daquele produto **não está nesta árvore**, e o
`first_run.hdf` que existe aqui tem outro sha256 (`d83105ef…` contra o
`353c2c6c…` gravado). Corrigir o caminho apontaria o registro para um arquivo
diferente e trocaria `missing` por `mismatch` — uma afirmação falsa. O
`missing` é a resposta honesta, e é assim que fica.

### 5.7 O reinício automático reescreve o produto de uma aquisição que morreu

A política de reinício do orquestrador (3 tentativas) reabre e re-fecha o run a
cada ciclo, reescrevendo o SDHDF e registrando o produto de novo. Medido em
2026-09-21 junto com o defeito do §4.8: o run 10 (`gnss_3h`) fechou como
**`completed`** com 53 quadros numa janela de 56 s — a mesma família do §5.5,
por outro caminho: ali o run não tem dado nenhum, aqui tem dado *insuficiente*, e
a palavra "completed" esconde um receptor que morreu no meio.

Decisão do autor: não reiniciar depois do primeiro produto gravado, exigir
`--force` para reiniciar por cima, ou registrar o número de reinícios no run.

### 5.8 A guarda do arquivo chega 5 minutos tarde

O §5.1 recusa corretamente um arquivo já registrado, mas a guarda corre no
**primeiro flush** (`flush()` é quem chama `_ensure_file()`, e o primeiro flush
só acontece `flush_seconds` depois do primeiro quadro — 300 s no perfil de
campo). Uma sessão que seria recusada ainda consome 5 min de placa antes de
descobrir. Conferir no **construtor** do sink fecha isso — e é onde a marca de
início da observação passou a ser capturada (commit `2dfdd73`).

## 6. Onde continuar

- Runbook da observação: [`observations/first_run/README.md`](https://github.com/BINGO-PB/uirapuru/blob/main/observations/first_run/README.md)
- Passo a passo no notebook: [`00_observation.ipynb`](https://github.com/BINGO-PB/uirapuru/blob/main/notebooks/00_observation.ipynb)
- Modelo de dados e política do catálogo: [ADR-0011](../adr/0011-catalog-data-model.md)
- Caminho de aquisição SPEAD e a fronteira 2.7 × 3: [ADR-0010](../adr/0010-spead-acquisition-path.md)
- Lista viva de pendências: [`todo.md`](https://github.com/BINGO-PB/uirapuru/blob/main/todo.md)
