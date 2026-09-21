# Campo na bingo-02 — implantação e aprendizados

> Documento de planejamento (mantido em português por decisão do autor do
> pedido). Código, nomes de símbolos e mensagens de commit seguem inglês,
> conforme convenção do repositório (`AGENTS.md`).
>
> Status: **estrutura implantada e verificada; a observação real ainda não
> rodou por este caminho**. O que falta está em "Pendências", com os pontos de
> decisão que precisam do autor.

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

## 5. Pendências (o que a próxima janela retoma)

### 5.1 Sessão fechada: reforçar no **arquivo**, não só no banco

Hoje o catálogo recusa registrar um run fechado (`RunAlreadyClosedError`), mas o
caminho do SDHDF é determinístico (`<output_dir>/<sessão>.hdf`): a segunda
execução **sobrescreve** o arquivo cujo hash o catálogo travou, e o registro
passa a apontar para bytes que não existem mais (`catalog verify` acusa
`mismatch`). O pedido do autor é que a recusa seja da cadeia inteira, não só da
linha no banco — o lugar natural é o recorder, antes de criar/truncar o
arquivo, com uma saída deliberada (`--force`/`--append`) para quem sabe o que
está fazendo.

### 5.2 Observação explicitamente aberta (passes não simultâneos)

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

O caminho está percorrido de ponta a ponta (§3.2): **29 761 quadros**, SDHDF
válido de 122 MB e o run no catálogo. O que falta é só a parte documental —
levar o JSON do `stats`, o resumo da sessão e a estrutura do SDHDF para os docs
(dos três, a estrutura do arquivo é a que ainda não está escrita em lugar
nenhum).

### 5.5 `exit 0` com 0 quadros: um run não deveria virar `completed`

A sessão de 2026-09-21 gravou `completed` com 0 quadros porque nada no caminho
verifica o critério de sucesso do runbook ("o receiver conta quadros > 0").
Um SDHDF vazio, registrado no catálogo com hash e produto, é pior que uma
falha: ele parece evidência. Decidir a política — aviso alto, `ABORTED`, ou um
campo de contagem que o `verify` recuse — é decisão do autor, e o lugar
técnico é o recorder no fechamento (mesma vizinhança da §5.1).

### 5.6 `catalog verify` acusa `missing` nos artefatos do modo

`uirapuru-catalog verify` (na bingo-02, rodado da raiz do repo e de
`src/uirapuru_telescope`) reporta `missing=9`: `firmware`, `register_map`,
`control_software` e `config_profile` do modo `first_run_dec8_1k`, para os dois
runs. `catalog modes` mostra os hashes, então o registro existe — o que não
resolve é o **caminho** gravado (a hipótese a confirmar é que o
`import design` tenha registrado caminhos absolutos da bingo-01, ausentes na
bingo-02). Vale checar as linhas do banco e, se for isso, registrar o caminho
relativo ao repositório.

## 6. Onde continuar

- Runbook da observação: [`observations/first_run/README.md`](https://github.com/BINGO-PB/uirapuru/blob/main/observations/first_run/README.md)
- Passo a passo no notebook: [`00_observation.ipynb`](https://github.com/BINGO-PB/uirapuru/blob/main/notebooks/00_observation.ipynb)
- Modelo de dados e política do catálogo: [ADR-0011](../adr/0011-catalog-data-model.md)
- Caminho de aquisição SPEAD e a fronteira 2.7 × 3: [ADR-0010](../adr/0010-spead-acquisition-path.md)
- Lista viva de pendências: [`todo.md`](https://github.com/BINGO-PB/uirapuru/blob/main/todo.md)
