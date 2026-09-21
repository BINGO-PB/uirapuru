# E2E notebook + fake SKARAB SPEAD streamer — Plano de Implementação

> Documento de planejamento (mantido em português por decisão do autor do
> pedido). Código, nomes de símbolos e mensagens de commit seguem inglês,
> conforme convenção do repositório (`AGENTS.md`).
>
> **Status: rev.3 implementada.** As fases F1–F8 fecharam em 2026-09-15 (§6) e o
> notebook `notebooks/01_E2E_BINGO_SDHDF.ipynb` existe na raiz do repositório e está
> **executado** (as 5 células de código com saída gravada), contra o fake SKARAB do
> próprio caminho. Na mesma cadeia, o caminho guiado contra a **placa real** também
> já rodou: `notebooks/00_observation.ipynb`, plano
> `observations/first_run/observation_30min.toml` (ver
> [`bingo02-field-deployment.md`](bingo02-field-deployment.md) §3.3). O que resta são
> as perguntas abertas do §9.
>
> **Estado do cabeçalho original (rev.3, 2026-09-15):** item map INAF incorporado;
> aguardando aval para implementar — o aval foi dado e a implementação está feita.
>
> Os caminhos `notebooks/...` deste plano são relativos à **raiz do
> repositório**: é onde a pasta vive agora (`src/uirapuru_telescope/notebooks/`
> na época da rev.3).
>
> Rev.2 (fronteira py2.7, SPEAD real, arquivo único, `mode` sky/hot/warm/cold)
> **permanece**. A rev.3 muda só o **contrato de fio**:
> - o item map inventado da rev.2 foi **substituído pelo mapa do INAF**
>   (SPEAD-64-48) — §5.2;
> - flavor, ids de immediate (`0x8001`–`0x8004`) e o cabeçalho foram
>   **verificados experimentalmente** com `spead2 4.5.0` neste host;
> - consequência: o payload é **cru** (`0x1800`, palavras de 8192 B) e o
>   receptor **precisa** da Chunk API (§5.3);
> - **semântica do payload resolvida**: `0x1800` é **item de dados** (modo
>   endereçado, endereço `0`); payload = palavras **u32 `bin_pt=0`**, **8 por
>   ciclo (32 B/ciclo)**; evidência: modelo SYSGEN (o `.slx`, hoje **fora do
>   repo** — ver §5.2) + `struct.unpack('>…L', …)` no script do controlador
>   ⇒ `>u4` (a confirmar por `.pcap`).

## 1. Objetivo (brief original do autor — `notebooks/plan.md`)

- Usar o notebook `notebooks/01_E2E_BINGO_SDHDF.ipynb`.
- Usar os arquivos de configuração de `notebooks/observation_example/`.
- Rodar uma observação com `uirapuru_telescope`:
  - a aplicação deve iniciar um source **fake_skarab** que faz stream de dados
    via **UDP com protocolo SPEAD** (biblioteca `spead2`, ska-sa) **em
    background**, durante **2 minutos no modo observação** e **1 minuto no modo
    calibration**;
  - os dados são recebidos **também em background**, com informações de log na
    tela.
- O arquivo gerado é **registrado** (catálogo).
- Funcionalidades de **estrutura** e **metadados** são demonstradas.
- Termina com uma **exibição do waterfall**.

## 2. Decisões já tomadas pelo autor (2026-09-14)

| # | Decisão |
|---|---------|
| A1 | Plano detalhado **primeiro**; implementação depois da revisão. |
| A2 | O fake_skarab SPEAD vive como **módulo + CLI dentro do member `uirapuru_acquire`**. |
| A3 | O lado receptor usa um **novo adaptador `SpeadFrameSource`** (spead2 recv + item map) no `uirapuru_acquire`, reempacotando em `URPU` para o record (contrato acquire→record **intacto**). |
| A4 | **As durações ficam na configuração `observation.toml`** (`duration_s`), não hardcoded no notebook. |

## 3. Arquitetura alvo (rev.2, mantida na rev.3) — a decisão central

O comentário **[G8]** do autor redefine a fronteira do py2.7:

> "O mecanismo de controle da SKARAB (e **apenas da SKARAB**) deve rodar em
> py27 … O papel de `acquire` é o de receber e processar os dados para a
> cadeia downstream, e **sempre pode ser feito fora do ambiente restrito
> py27**."

Na rev.1 o pacote `uirapuru_acquire` **inteiro** estava sob o guard py2.7. A
rev.2 divide o membro em **duas camadas independentes** (mesma distribuição,
dois pontos de entrada).

> **Implementado em F1 (2026-09-15)** — a estrutura real preserva os
> subpacotes `adapters/`/`application/` dentro de `skarab/` (mantém a
> convenção hexagonal do `AGENTS.md` e minimiza o diff), e deixa `frame`/
> `ports` **no topo** como módulos compartilhados (o receptor py3 também usa
> `frame.pack_frame`). Desvio consciente do esboço flat da rev.2:

```
uirapuru_telescope/apps/uirapuru_acquire/
  pyproject.toml                      # 2 console scripts + extra [spead]
  src/uirapuru_acquire/
    __init__.py
    frame.py                          # COMPARTILHADO (py2.7-safe) — wire URPU
    ports.py                          # COMPARTILHADO (py2.7-safe)
    skarab/                           # CAMADA py2.7 (guard restrito)
      __init__.py
      ansi.py  config.py  daemon.py  logger.py
      uirapuru_acquire.py             # CLI do controlador (py2.7)
      adapters/
        bram_source.py  casperfpga_adapter.py  fake_skarab.py
        udp_stream_server.py  unix_stream_server.py
        spead_stream_server.py        # NOVO (F2) — emite SPEAD INAF
      application/
        acquire.py  factory.py
    receiver/                         # CAMADA py3
      spead_source.py                 # NOVO (F3) — Chunk API + stats
      npz_source.py                   # (backlog) consome *.npz de uma pasta
    uirapuru_acquire.py               # NOVO (F4) — CLI py3 do receptor
```

| Processo | Camada | Papel | Intérprete |
|----------|--------|-------|-----------|
| `uirapuru-skarab-control` | py2.7 | configura a SKARAB (FPG + registradores); no modo `--simulate` **emite o SPEAD** | py2.7 no campo; py3 aqui |
| `uirapuru-acquire` | py3 | **receptor SPEAD real** (chunks/ring buffer/stats) → downstream | py3 |
| `uirapuru-record` | py3 | acumula frames → SDHDF (`astronomy_data`/`calibrator_data`) + catálogo | py3 |
| `uirapuru_orchestrator` | py3 | sobe/rebaixa os três na ordem (control → acquire → record) | py3 |

**Injeção de payload (modelo do autor).**
- *Local*: `control` faz o parsing da configuração e gera um **arquivo de
  payload** (temporário) ou argv, entregue ao script py2.7, que é executado
  via `subprocess`.
- *Remoto*: o mesmo, porém `control`/`orchestrator` **transferem** o payload
  (config + FPG) para a máquina remota antes de disparar o script py2.7 — o
  `SshLauncher` já existe e passa a transferir também o bitstream.
- O `acquire` **nunca** roda em py2.7: é sempre py3.

**Guard py2.7**: `tests/acquire/test_py27_syntax.py` varre
`src/uirapuru_acquire/skarab/` **+** os módulos compartilhados `frame.py` e
`ports.py` (hoje varria o pacote inteiro), e ganhou um teste que falha se o
escopo ficar vazio (`test_py27_scope_is_not_empty`).

## 3b. Lacunas da rev.1 (histórico — já endereçadas acima)

Pipeline hoje:

```
uirapuru_control run --plan observation.toml
  └─ scheduler ──> local_launcher ──> uirapuru_orchestrator --simulate
                                        ├─ uirapuru_record  (UDP :porta, frames URPU) ──> SDHDF + catálogo
                                        └─ uirapuru_acquire (controller + source + stream)
```

Lacunas:

- **G1** — No modo `spead` **simulado**, o `acquire` usa `FakeFrameSource`

  **interno** (gera e reempacota tudo em memória); **não há tráfego SPEAD real
  na rede**. No modo real, `SocketFrameSource` só **reencaminha datagramas
  crus** — não decodifica SPEAD.


    - [LB] fake_skarab_spead pode usar o fake_skarab existente + udp_streamer. Esta parte do código pode ser mantida em 2.7
    - Eu realmente quero implementar tráego SPEAD real

- **G2** — Nenhuma app emite/decodifica **SPEAD2**; `spead2` não está no venv
  nem nas dependências (`spead2 4.5.0` cp312 é instalável — rede OK).

    - [LB] possivelmente precisaremos rever o observation.toml. A configuração deve indicar devices, protocol, port...

- **G3** — O `record` grava **apenas** `beam_0/band_0/astronomy_data/data`; não
  existe caminho de **calibração** (`calibrator_data` + `CALIBRATION_MODE`, que
  o schema `bingo-1.0` já define).

  - [LB] Isto certamente não é o desejado. O arquivo de configuração pode conter explicitamente uma informação sobre a calibração, e o modo (HOT WARM COLD) e esta indicação trigger o record para calibration_data

- **G4** — `uirapuru_control.domain.plan.Observation` não tem noção de
  **observação vs calibração**, nem como levar o **template SDHDF rico** até o
  record: `build_observation_metadata` (**`application/launch.py`**) sintetiza
  um template **mínimo** quando `request.metadata` não tem `project`/
  `observation`. Ou seja: dirigido por TOML, o arquivo **perde** os metadados
  ricos de `observation_example/observation_request.json`.

  - [LB] Mas neste caso haverá um arquivo observation.toml com as informações relevantes.

- **G5** — `notebooks/observation_example/observation.toml` tem durações de
  sessão real (3600 s / 600 s) e **nenhuma marca de calibração**.
    - [LB] Este arquivo vai ser editado. O que precisamos decidir é como fazer a marca de calibração. Uma keywordk `mode`tomando valores sky, hot warm cold já serviria.

- **G6** — `notebooks/01_E2E_BINGO_SDHDF.ipynb` está **vazio** (0 células).
- **G7** — `matplotlib` **ausente** no venv → o waterfall precisa de decisão
  (dependência nova vs ASCII puro).

  - [LB] - incluir dependencia

- **G8** — `uirapuru_acquire` é **subset py2.7** (`tests/acquire/test_py27_syntax.py`
  varre o pacote **inteiro** com regex: proíbe f-string, anotação de tipo,
  keyword-only, `__future__ annotations`, walrus, `yield from`, `@dataclass`).
  Todo código novo nesse member precisa respeitar isso.

    - [LB] Estou em dúvida com relação ao escopo de acquire`. O mecanismo de controle da Skarab (e apenas da skarab) deve rodar em py27. Os casos de uso possíveis são:
        - local: a aplicação principal faz o parsing da configuração e gera uma configuração (em arquivo temporário ou cli) que é injetada na script de controle. Esta script é py27 e deve ser executada com subprocess ou outro mecanismo, rodando py27.
        - remoto: o funcionamento é o mesmo, mas envolve a transferencia do payload (configuração + fpg) para a máquina remota. Imagno que estas operações sejam feitas por control e orchestrator
        - O papel de acquire é o de receber e processar os dados para a cadeia downstream, e sempre pode ser feito fora do ambiente restrito py27
        - Uma possibilidade que parece que também não esta implementada é acquire consumir arquivos npz de uma pasta

## 4. Questões da rev.1 — resolução (rev.3)

| # | Questão (rev.1) | Resolução rev.2 |
|---|-----------------|-----------------|
| **D1** | Item map SPEAD | **Resolvido**: adotamos o **item map do INAF** (SPEAD-64-48) — §5.2, com flavor/ids/immediates verificados experimentalmente. |
| **D2** | Arquivo por observação × arquivo único | **Arquivo único** [LB]: a sessão grava `astronomy_data` (`sky`) e `calibrator_data` (`hot`/`warm`/`cold`) no **mesmo** `.hdf` — ver §5b. |
| **D3** | Como os metadados chegam ao record | **Sem `metadata_file`** [LB]: o próprio `observation.toml` carrega os metadados relevantes — ver §5.6. |
| **D4** | Marca de calibração | **`mode = "sky" \| "hot" \| "warm" \| "cold"`** [LB]; substitui o `kind` proposto. |
| **D5** | `SocketFrameSource` (raw) | **Explicado em §5.4**; proposta: **remover** (não decodifica SPEAD e produz 0 frames com sender SPEAD real). |
| **D6** | Waterfall | `matplotlib` como **dependência obrigatória** (extra `notebooks`), **sem fallback ASCII** [LB]. |
| **D7** | Durações | **Sem número mágico** [LB]: lidas do `observation.toml` (`duration_s` por `[[observations]]`). |

## 5. SPEAD — desenho do tráfego real (D1/D5/D6 da rev.1)

### 5.1 O que é o "item map" (explicação — D1)

SPEAD transmite **heaps**: cada heap é um pacote lógico com vários **itens**.
Cada item tem um **id numérico** e um valor (escalar ou array). Como o id não
é autoexplicativo, o transmissor envia periodicamente **descriptors** que
declaram, para cada id, **nome + shape + dtype**. Esse conjunto de declarações
é o **item map** — o contrato de fio entre sender e receiver.

```python
# sender (SPEAD-64-48, item map INAF)
flavour = spead2.Flavour(4, 64, 48, 0)  # header 0x53040206 (verificado)
group = spead2.send.ItemGroup()
group.add_item(0x9011, "centre_freq", "centre frequency", (), numpy.dtype(">u8"), value=centre_freq)
group.add_item(0x9600, "timestamp", "heap timestamp", (), numpy.dtype(">u8"), value=ts)
group.add_item(0x1800, "payload", "raw payload", (8192,), numpy.dtype(">u1"), value=words)
heap = spead2.send.Heap(flavour)
for item in group.values():  # escalares -> immediates no fio
    heap.add_item(item)
stream.send_heap(heap)  # 0x8001..0x8004 automaticos

# receiver (chunk API — payload zero-copy)
cfg = spead2.recv.ChunkStreamConfig(items=[0x1800], max_chunks=8)
stream = spead2.recv.ChunkRingStream(thread_pool, spead2.recv.StreamConfig(), cfg)
stream.add_udp_reader(port, buffer_size=1 << 26)
```

Ou seja: a tabela de §5.2 é o **formato do INAF/SPEAD-64-48** (não uma
invenção nossa). Fake sender e receptor implementam **exatamente** esse
contrato.

### 5.2 Item map — **INAF / SPEAD-64-48** (decidido pelo autor)

Adotamos o item map do INAF (não mais o "item map" inventado da rev.2).

**Fatos verificados experimentalmente neste host** (probe de loopback com
`spead2 4.5.0`, pacote capturado e comparado):

| Verificação | Resultado |
|-------------|-----------|
| Flavour | `spead2.Flavour(4, 64, 48, 0)` reproduz o cabeçalho **`0x53040206`** — idêntico ao INAF. (`Flavour(4, 64, 40, 0)` daria `0x53040305`.) |
| Immediates `0x8001`–`0x8004` | São **gerados automaticamente** pelo spead2 no envio (48-bit immediates no fio) e consumidos no recebimento. Constantes lógicas: `spead2.HEAP_CNT_ID=0x0001`, `HEAP_LENGTH_ID=0x0002`, `PAYLOAD_OFFSET_ID=0x0003`, `PAYLOAD_LENGTH_ID=0x0004`. |
| Itens escalares (`0x9009`,`0x9011`,`0x9015`,`0x9027`,`0x9046`,`0x9600`) | Vão como **immediates** automaticamente (verificado: `0x9600` chegou com `is_immediate=True`). |
| `0x1800` (payload) | É o **dado** do heap; o heap fica com `8192 B` de payload por palavra. |
| `RawItem` | Expõe **apenas** `id`, `is_immediate`, `immediate_value` → **não é possível ler bytes de payload por `Heap`**; para payload é obrigatório usar a **Chunk API** (§5.3). |
| **Bit de immediate** | O bit `0x8000` do id **marca** a entrada como immediate (2 B id + 6 B valor). O spead2 **remove o bit ao decodificar**: `0x9009` chega como `0x1009` com `is_immediate=True`. Regra do receptor: `id_no_fio = item.id \| 0x8000` quando `item.is_immediate`. |
| **Dtype do immediate** | Só dtypes de **até 6 bytes** são inlinados. Com `>u8` o spead2 **silenciosamente** passa a escrever **ponteiros** para a área de dados (e o heap cresce). Usar `>u4` nos metadados — é o que preserva `0x1800 == 0`. |
| **Layout do pacote** | Verificado byte a byte em F2: 8 B de cabeçalho `530402060000000b` + **11 entradas de 8 B na ordem exata da tabela INAF** + 8192 B de payload = **8288 B**. |

**Layout verificado do datagrama** (emitido por `SpeadStreamServer` — mesma
ordem do INAF, inclusive as linhas sem nome):

```
off   8: 0x8001 = acc_n          heap counter
off  16: 0x8002 = 8192           heap length (só o payload é endereçado)
off  24: 0x8003 = 0              payload offset
off  32: 0x8004 = 8192           payload length
off  40: 0x9009 = 32768          timestamp scale
off  48: 0x9011 = centre_freq
off  56: 0x9015 = int_time
off  64: 0x9027 = sync_time
off  72: 0x9046 = 175000000      clock
off  80: 0x9600 = ticks          timestamp (32768 Hz desde sync_time)
off  88: 0x1800 = 0              item de dados endereçado: endereço 0 (INAF)
off  96: <8192 B de payload u32>
```

> **Assumido (validar por `.pcap` — P8)**: `0x9600` = ticks a 32768 Hz **desde
> `sync_time`** (convenção da cadeia CASPER). Epoch UNIX × 32768 não caberia em
> 32 bits; a forma relativa cabe por ~36 h de sessão. Se a referência INAF
> disser outra coisa, troca-se `_ticks()` e o dtype.

Mapa (capturado pelo autor):

| Ordem | Palavra SPEAD |  Item ID | Valor de 48 bits          | Interpretação no modelo                  |
| ----: | ------------- | -------: | ------------------------- | ---------------------------------------- |
|     0 | `spead0`      |        — | —                         | Cabeçalho principal `0x530402060000000B` |
|     1 | `spead1`      | `0x8001` | contador de heap          | Heap counter                             |
|     2 | —             | `0x8002` | `0x80000` = 524.288 B     | Tamanho total do heap                    |
|     3 | —             | `0x8003` | contador de pacote × 8192 | Offset do pacote dentro do heap          |
|     4 | `spead2`      | `0x8004` | `8192` B                  | Tamanho do payload deste pacote          |
|     5 | `spead3`      | `0x9011` | `centre_freq`             | Frequência central                       |
|     6 | `spead4`      | `0x9015` | `int_time`                | Comprimento da integração                |
|     7 | —             | `0x9009` | `32768`                   | Frequência do timestamp                  |
|     8 | —             | `0x9046` | `175000000`               | Frequência de referência/clock           |
|     9 | `spead5`      | `0x9027` | `sync_time`               | Instante de sincronização                |
|    10 | `spead6`      | `0x9600` | `timestamp`               | Timestamp do heap                        |
|    11 | `spead7`      | `0x1800` | `0`                       | **Item de dados** (modo endereçado, endereço/offset `0`) |

**Semântica do payload — RESOLVIDA** (correção do autor, 2026-09-15):

> "`0x1800` é o item de dados; o campo de **endereço 0** é que aponta para o
> início da área de dados do heap."

| Propriedade | Evidência no modelo SYSGEN | Conclusão |
|-------------|---------------------|-----------|
| Item de dados | `0x1800000000000000` | item ID `0x1800`, **modo endereçado**, endereço/offset `0` |
| Largura de entrada | sinais `din64` | acumuladores chegam com **64 bits** |
| Seleção de bits | `bit_sel_*` | cada acumulador é reduzido a **uma palavra de 32 bits** |
| Representação de transporte | `Reinterpret`, `arith_type=Unsigned`, `bin_pt=0` | payload = palavras de **32 bits sem sinal, bin_pt=0** (contagens cruas) |
| Barramento final | `bus_create` com 8 entradas | **8 palavras × 32 bits por ciclo = 256 bits = 32 bytes/ciclo** |
| Ordem de rede | não decidida pelo tipo do Simulink | exige `.pcap`/probe conhecido |

**Layout do payload — DECIDIDO (autor, 2026-09-20)**: cada ciclo do barramento
carrega **dois canais de quatro produtos cada** (os oito `vacc_barrel_*` do
modelo SYSGEN):

| Palavra | Conteúdo |
|--:|--------|
| 0 | `XX[k]` |
| 1 | `YY[k]` |
| 2 | `Re XY*[k]` |
| 3 | `Im XY*[k]` |
| 4 | `XX[k+1]` |
| 5 | `YY[k+1]` |
| 6 | `Re XY*[k+1]` |
| 7 | `Im XY*[k+1]` |

Ou seja: **`canais × 4 produtos`**, na ordem `[XX, YY, Re XY*, Im XY*]` por
canal. `XX`/`YY` são auto-correlações (contagens cruas, `bin_pt = 0`); os dois
cruzados são **produtos com sinal** — o transporte segue `unsigned`, mas os
mesmos 32 bits são relidos em complemento de dois.

> **Nota**: o `.slx` (`inpe_decimation8_1k_fix.slx`) e o `inpe_decimation8_1k.py`
> foram removidos do repositório; este layout vem da leitura do autor sobre o
> design atual (`uirapuru_decimation8_1k_fix.fpg`), não de um artefato versionado.

**Corroboração no código do controlador** (única fonte ainda no repo):
`Observations/Uirapuru_24h_31082026/uirapuru_decimation8_1k.py` lê as memórias
de acumulação com `struct.unpack('>%dL', raw)` → **palavras de 32 bits,
unsigned, big-endian** (`>L`). Com `capture.interleave: true` ele **intercala
`mem_left_0_0` e `mem_left_0_1` palavra a palavra** e depois aplica
`np.fft.fftshift(samples[::-1])`. Aponta para `payload_dtype = ">u4"`.

**Restam 3 pontos para o `.pcap` (P8)**: (1) ordem de bytes; (2) **canais por
heap** — `8192 B` = 2048 palavras = **512 canais** de quatro produtos, o que
**não** casa com `nchannels = 1024` do plano; (3) se o payload é a imagem crua
da memória de `mem_left_0_*` (precisando do mesmo interleave + `fftshift` do
script) ou já vem em ordem de canal.

**Consequências para o desenho** (mudam a rev.2):

1. **Não existe item de espectro `f32`** — o dado é **payload cru** (`0x1800`),
   palavras `u32` em blocos de **8192 B**. A conversão payload → espectro
   (`nchannels`) é responsabilidade explícita do `acquire` (§5.3), com dtype e
   número de canais vindos do `observation.toml`.
2. `acc_n` **não** é um item nosso: vem do **heap counter** (`0x8001`, exposto
   por `Heap.cnt`).
3. `timestamp` vem de `0x9600` escalado por `0x9009` (32768 Hz).
4. O bit de **immediate** (`0x8000`) é o que distingue `0x8001..0x8004` dos ids
   lógicos — nada a fazer: o flavour 64-48 já cuida disso.

> **Resta validar (P8)**: ordem de bytes (`>u4` vs `<u4`), canais por heap
> (`8192 B` = 512 canais vs `nchannels = 1024`) e a ordem de frequência contra
> o caminho BRAM (interleave + `fftshift`).



### 5.3 Receptor real (exigência do autor) — `SpeadFrameSource` — **✅ feito (F3)**

> "[LB] o receiver tem que ser real, com previsão de chunks, ringbuffer,
> statistics…"

**A Chunk API do spead2 NÃO é usável aqui** (verificado em F3): ela exige
`ChunkStreamConfig.place`, que só aceita **capsules** de callbacks compilados
(numba) — sem numba, `ValueError: chunk_config.place is not set`. Caminho
adotado: `recv.Stream` + **item map declarado localmente** + `ItemGroup.update`,
que também é o que o contrato INAF pede (o stream **não** leva descriptors).

| Requisito | Implementação verificada |
|-----------|--------------------------|
| **payload cru** | `0x1800` é declarado como item **endereçado** (`(payload_word_bytes,)` de `u1`) e o `spead2` monta os bytes a partir dos immediates de bookkeeping (`0x8003` offset / `0x8004` comprimento), que **nunca** chegam ao item group: `group["payload"].value` já é o payload remontado |
| **payload em bytes** | os bytes remontados são guardados **verbatim** (`last_payload()`) antes de qualquer decodificação |
| **payload → produtos** | `PayloadLayout.channels()` devolve os quatro produtos (`xx`, `yy`, `re_xy`, `im_xy`) por canal; `PayloadLayout.spectra()` projeta **todos** os produtos selecionados na sessão (uma linha por produto, na ordem escolhida) e `spectrum()` projeta um deles — ou a ordem crua — sozinho (ver `receiver/payload.py`) |
| **ids** | immediates são declarados com o id **lógico** (`id & ~0x8000`): o spead2 remove o bit ao decodificar (`0x9009` → `0x1009`). O payload mantém `0x1800` |
| **ring buffer** | `recv.RingStreamConfig(heaps=…, incomplete_keep_payload_ranges=True)` — **3º argumento do construtor** de `recv.Stream` (a property `ring_config` não tem setter) + `add_udp_reader(port, buffer_size=64 MiB)` |
| **chunks** | batching próprio: `chunk_frames` (default 64) heaps decodificados por `read_chunk()` antes de ir ao downstream |
| **statistics** | `stream.stats` (`packets`, `incomplete_heaps_evicted`, `single_packet_heaps`) + contadores próprios (`heaps`, `frames`, `chunks`, `dropped`) expostos em `stats()` |
| **heaps incompletos** | `IncompleteHeap` é **consumido do ring, contabilizado e descartado** (nunca propagado); o `stream.stats` também conta |
| **parada** | `close()` para o stream e o `ThreadPool` |

- **payload → espectro**: os bytes do item endereçado são guardados como estão
  e decodificados por `receiver/payload.py::PayloadLayout`; o `acquire` projeta
  `nchannels` de **cada produto selecionado** (`--payload-products`, default:
  os quatro) e o quadro `URPU` leva todos, um por linha.
  *(ordem de bytes, canais por heap e ordem contra o BRAM a validar — P8)*
- Por heap: `acc_n` = `heap.cnt`; `timestamp` = `sync_time (0x9027) + ticks
  (0x9600) / escala (0x9009)`.
- Porta de escuta: vem do `observation.toml` (§5.6), não hardcoded.
- Formato **downstream** para o `record`: mantém-se o `URPU` atual (A3).

### 5.4 O que é o `SocketFrameSource` e por que ele sai (D5)

O `SocketFrameSource` atual é o adaptador "real" do modo `spead`: ele apenas
faz `recvfrom` e **repassa os bytes crus** ao record, **sem decodificar
SPEAD**. Com um sender SPEAD de verdade, o record receberia datagramas SPEAD e
`unpack_frame` (magic `URPU`) falharia → **0 frames**. Ele é "real" só no nome.
Proposta: **remover** `SocketFrameSource`; `SpeadFrameSource` passa a ser a
única fonte SPEAD (o `mode = "bram"` continua existindo para o caminho de
registradores da meia-ância).

### 5.5 Fake SKARAB que emite SPEAD real (G1)

Reaproveita o que já existe e troca **apenas o streamer** ([LB]:

> "fake_skarab_spead pode usar o fake_skarab existente + udp_streamer. Esta
> parte do código pode ser mantida em 2.7").

```
FakeSkarabController ──next_spectrum()──> FakeFrameSource ──URPU bytes──> SpeadStreamServer
   (já existe)                             (já existe)                    (NOVO, spead2.send)
                                                                                │
                                                      heaps SPEAD-64-48 / UDP :spead_port
                                                      (0x8001..0x8004 auto + INAF items)
                                                                                ▼
                                                          uirapuru-acquire (receptor real)
```

- `SpeadStreamServer` implementa o **mesmo port `StreamServer`** e recebe os
  bytes `URPU`; `frame.unpack_frame` (já existe) dá o `(acc_n, ts, spectra)`
  (2-D: `nprodutos × ncanais`, a partir de 2026-09-21), que é convertido em:
  payload de **8192 B** (item `0x1800`) + immediates
  (`0x9011` centre freq, `0x9015` int time, `0x9009` escala, `0x9046` clock,
  `0x9027` sync, `0x9600` timestamp); `Heap(Flavour(4, 64, 48, 0))`.
- Como `0x8001..0x8004` são automáticos, **o sender não precisa se preocupar**
  com o empacotamento de heap — só com o payload e os valores dos itens INAF.
- Escrito no **subset py2.7** (vive em `skarab/`), portanto serve tanto ao
  runtime de campo (spead2 1.x) quanto ao venv py3.12 (spead2 4.x).
- O sinal sintético continua em `FakeSkarabController.next_spectrum()`.

### 5.6 `observation.toml` — fonte de verdade única (rev. 4, 2026-09-19)

`observation.toml` é a **única fonte de verdade** de uma sessão: sessão,
decisões de aquisição, runtime do control plane, série de observações e
metadados SDHDF. O **hardware** não está aqui — vive no **YAML de perfil de
dispositivo**, na máquina de aquisição, referenciado por
`[acquisition] device_profile`.

```toml
version = "1.0"

[session]
name = "uirapuru_first_light"
output_dir = "notebooks/_e2e_data"

# --- acquisition ------------------------------------------------------------
[acquisition]
device_profile   = "uirapuru_decimation8_1k"  # <device_profile>.config.yaml
source           = "spead"     # spead | bram
stream_transport = "udp"       # acquire -> record
spead_host       = "127.0.0.1" # dest_ip: quem roda uirapuru-acquire
spead_port       = 9999        # dest_port: porta que o receptor abre
upload_fpg       = true

# --- control plane (absorve o antigo uirapuru_control.toml, removido) -------
[control]    # log_dir / state_path / pid_file / verbose
[scheduler]  # poll_interval_s / stop_timeout_s / max_restarts / backoff
[launcher]   # kind local|ssh + host/user/identity_file/remote_repo/...
[metrics]    # host / port
[telemetry]  # kind / socket_path

[[observations]]
id         = "01"
name       = "uirapuru_first_light_01"
mode       = "sky"            # sky | hot | warm | cold
duration_s = 120.0            # duração lida pelo notebook (D7)
...

[[observations]]
id         = "02"
name       = "uirapuru_first_light_hot"
mode       = "hot"            # -> calibrator_data
duration_s = 60.0
```

Regras que fecham o contrato:

- **um fato, um dono**: `[acquisition] spead_host/spead_port` são o destino do
  stream (o perfil YAML traz `spead.registers.dest_ip/dest_port` como slots
  `null` que o run preenche); IPs da placa, FPG, registradores e ADC **só** no
  YAML;
- `[hosts.*]` e `[devices.*]` foram **removidos** — `parse_observation_plan`
  rejeita os dois com a mensagem de substituição;
- o antigo bloco `[spead]` (contrato de fio) **não** volta ao TOML: o que é
  contrato de placa (flavour/item map) são constantes do emissor/receptor, e o
  que é provisório de decodificação (`payload_dtype`, ordem das 8 palavras) é
  parâmetro do `PayloadLayout` no receptor (§5.3), não configuração de sessão.
- **metadados**: `[metadata.*]` deve carregar apenas o que **não** é derivável
  (projeto, observador, telescópio, receptor). A derivação do resto
  (`FFT_LENGTH`, `CHANNEL_WIDTH`, `NUMBER_OF_CHANNELS`, `BITSTREAM_NAME`) é a
  **Etapa 3, pendente**: hoje os exemplos ainda trazem esses campos em
  `[metadata.instrument]`/`[metadata.band]`.

## 5b. Calibração — arquivo único, disparado por `mode` (G3/D2/D4)

Comentário [G3]:

> "O arquivo de configuração pode conter explicitamente uma informação sobre a
> calibração, e o modo (HOT WARM COLD), e esta indicação trigger o record para
> calibration_data".

Mapeamento:

| `mode` do TOML | `CALIBRATION_MODE` (`primary_header`) | Nó de dados escrito |
|----------------|--------------------------------------|---------------------|
| `sky` | `OFF` | `beam_0/band_0/astronomy_data/data` |
| `hot`, `warm`, `cold` | `ON` | `beam_0/band_0/calibrator_data/data` |

- **Arquivo único** (D2): todas as `[[observations]]` da `[session]` usam o
  **mesmo** `--output`; a passagem `sky` cria o arquivo, a passagem
  `hot/warm/cold` faz *read-modify-write* e acrescenta `calibrator_data`
  (mesmo padrão já usado por `record_history`).
- **Registro do load**: o schema `bingo-1.0` **não tem** campo para
  hot/warm/cold (só `CALIBRATION_MODE` ON/OFF e `NOISE_DIODE_TEMPERATURE`).
  Proposta: registrar o load numa linha de `metadata/history`
  (`process="uirapuru_record"`, `description="calibration load: HOT"`) e no
  nome do registro do catálogo — sem inventar campo fora do schema.
  *(confirmar — §9, P4)*
- Alavancas: `uirapuru_control` → `uirapuru_orchestrator --mode hot` →
  `uirapuru_record --calibration` (e `uirapuru-skarab-control --mode hot`).

## 6. Fases de implementação

### F1 — Split do membro em camadas (py2.7 × py3) — **✅ FEITO (2026-09-15)**

- **Movido** (`git mv`, renames preservados) para `skarab/`: `ansi.py`,
  `config.py`, `daemon.py`, `logger.py`, `uirapuru_acquire.py` (CLI) e os
  subpacotes `adapters/` e `application/`. Ficaram no topo, compartilhados com
  o receptor: `frame.py`, `ports.py` (+ `__init__.py` reescrito).
- Headers (`AGENTS.md` §2) e imports reescritos para `uirapuru_acquire.skarab.*`;
  criado `skarab/__init__.py` documentando a fronteira.
- `tests/acquire/test_py27_syntax.py`: escopo = `skarab/` + `frame.py` +
  `ports.py`; novo `test_py27_scope_is_not_empty` (o guard não pode passar
  varrendo nada).
- `uirapuru_acquire/pyproject.toml`: script →
  `uirapuru_acquire.skarab.uirapuru_acquire:main` (o **rename** para
  `uirapuru-skarab-control` fica no F4, junto com a CLI py3 e o extra `spead`).
- Wiring tocado: `uirapuru_orchestrator._ACQUIRE_MODULE`, entrada da matrix
  `uv-build` no `ci.yml`, `docs/reference/requirements-traceability.md`.
- **Gates**: `pytest` exit=0 (34 testes em `tests/acquire`), `pre-commit`
  Passed (ruff, ruff-format, check-module-header, …).

### F2 — `SpeadStreamServer`: SPEAD real no lado do sender (py2.7-safe) — **✅ FEITO (2026-09-15)**

- **Novo** `src/uirapuru_acquire/skarab/adapters/spead_stream_server.py::SpeadStreamServer`
  (implementa o port `StreamServer` já existente):
  `open(host, port, buffer_size)` cria `spead2.send.UdpStream` +
  `Heap(Flavour(4, 64, 48, 0))`; `send(frame)` faz `unpack_frame(frame)` (URPU,
  já existe) → payload `0x1800` (palavras de 8192 B) + itens INAF (`0x9011`,
  `0x9015`, `0x9009`, `0x9046`, `0x9027`, `0x9600`) → `send_heap`; `close()`
  encerra. `0x8001..0x8004` são automáticos (§5.2).
- Selecionável no CLI (`--stream spead|urpu`) — **a seleção fica no F4**; default
  `spead` quando `--simulate`.
- `UdpStreamServer`/`UnixStreamServer` (URPU) permanecem para os outros caminhos.
- **Feito**: extra `spead = ["spead2>=4"]` no `pyproject` do member; 4 testes de
  conformidade em `tests/acquire/test_spead_stream_server.py` (cabeçalho de 8 B,
  immediates de bookkeeping, **layout completo do pacote na ordem INAF** e
  leitura pelo receptor real via `spead2.recv.Stream`).

### F3 — `SpeadFrameSource`: receptor real (py3) — **✅ FEITO (2026-09-15)**

- **Novo** `src/uirapuru_acquire/receiver/spead_source.py` (feito):
  - `recv.Stream(tp, StreamConfig(), RingStreamConfig(heaps=…))` +
    `add_udp_reader(port, buffer_size=64 MiB)`;
  - item map declarado **localmente** (`ItemGroup` + `logical_id()` para os
    immediates; `0x1800` para o payload) — **a Chunk API foi descartada**
    (exige numba, §5.3);
  - `read_chunk()` decodifica até `chunk_frames` heaps por chamada (o
    *chunking* próprio) e `receive()` serve frame a frame, reenchendo o chunk;
  - `acc_n` = `heap.cnt`; `timestamp` = `sync_time + ticks / escala`;
  - **payload → espectro** por `numpy.frombuffer(..., dtype=payload_dtype)`;
  - `stats()` → `SpeadStats(heaps, packets, incomplete_heaps,
    single_packet_heaps, frames, chunks, dropped)`;
  - `IncompleteHeap` consumido do ring, contabilizado e **descartado**;
  - reempacota em `URPU` (`frame.pack_frame`) para o downstream.
- **Removido** `SocketFrameSource` (§5.4) — **pendente** (feito no F4, junto com
  a seleção de fonte na CLI).
- **Novo** `src/uirapuru_acquire/receiver/payload.py` (feito) — layout do item
  de dados endereçado `0x1800`, **decidido** em 2026-09-20: cada ciclo carrega
  **dois canais de quatro produtos** (`XX`, `YY`, `Re XY*`, `Im XY*`), isto é
  `canais × 4 produtos`. `PayloadLayout` guarda só o `word_dtype` (a ordem de
  bytes ainda depende do `.pcap`); `words()` dá a visão crua do barramento,
  `channels()` devolve os quatro produtos (cruzados relidos como `>i4`),
  `n_channels()` conta os canais, `spectra()` projeta **todos** os produtos
  selecionados (uma linha por produto, na ordem pedida) e `spectrum()` projeta
  um só (ou a ordem crua) — de 2026-09-21 o quadro `URPU` leva todos os produtos
  da sessão (`--payload-products`, default: os quatro).
- **Pendência (P8)**: restam 3 pontos — ordem de bytes, canais por heap
  (`8192 B` = 512 canais **vs** `nchannels = 1024` do plano) e se o payload
  precisa do interleave + `fftshift` do caminho BRAM. O **emissor fake ainda
  escreve payload plano** (pol-major), então o E2E exercita a plumagem e não o
  layout de canal/produto — fechar isso depende de reconciliar o 512 × 1024.
  `tests/acquire/test_spead_payload_inaf_pending.py` fica `skip` até a captura
  chegar em `tests/acquire/data/` (ver o README do diretório). O `[spead]` do
  `observation.toml` (§5.6) ainda **não** é lido por `plan.py`: hoje os
  parâmetros provisórios só existem no construtor e na CLI do receptor.
- **Novo** `receiver/npz_source.py` — **backlog** (§9, P5): consome `*.npz` de
  uma pasta como fonte alternativa.
- **Testes** `tests/acquire/test_spead_source.py` (5): round-trip real
  emissor→receptor (acc_n/timestamp/espectro), batching por chunk, escala do
  timestamp vinda do stream, **payload cru preservado em bytes** (item
  endereçado `0x1800`) e projeção por componente. Mais
  `tests/acquire/test_spead_payload.py` (11) para o layout em si.

### F4 — `uirapuru-acquire` (py3) + orquestrador de 3 filhos — **✅ FEITO (2026-09-15)**

- **Alterado** `src/uirapuru_acquire/uirapuru_acquire.py` (py3) — passa a ser a
  CLI do **receptor**: `--spead-port`, `--chunk-frames`, `--output-host/port`,
  `--transport udp|unix`; entrega `URPU` ao record e loga estatísticas.
- **Alterado** `uirapuru_orchestrator.py`: sobe **três** processos —
  `uirapuru-skarab-control` (payload injetado; `--simulate` no E2E) →
  `uirapuru-acquire` (receptor) → `uirapuru-record`; teardown na ordem inversa.
- **Alterado** `uirapuru_control`: `application/launch.py` +
  `adapters/local_launcher.py` + `adapters/ssh_launcher.py` geram e
  **transferem** o payload do controlador (config + FPG): local = arquivo
  temporário; remoto = `scp`/stdin via `SshLauncher`.

### F5 — Plano: `observation.toml` revisto (`uirapuru_control`) — **✅ FEITO (2026-09-15)**

- **Alterado** `domain/plan.py`:
  - `[session]` → `Session(name, output_dir)` (identidade do **arquivo único**);
  - `SkarabDevice` += `spead_port: int`, `stream_transport: Literal["udp","unix"]`;
  - `Observation` += `mode: Literal["sky","hot","warm","cold"] = "sky"`;
  - `ObservationPlan` += `metadata: dict` (grupos SDHDF de §5.6).
- **Alterado** `domain/models.py` (`ObservationRequest`/`AcquisitionSpec`):
  `mode`, `spead_port` e o `output_path` da **sessão** (não por observação).
- **Alterado** `application/launch.py`: `build_observation_metadata` passa a
  usar o `[metadata]` do plano (fim do template mínimo improvisado) e a
  repassar `mode`/`spead_port` aos filhos.

### F6 — Record: arquivo único (`astronomy_data` + `calibrator_data`) — **✅ FEITO (2026-09-15)**

- **Alterado** `adapters/sdhdf_writer.py`: `SdhdfRecordSink(..., mode="sky")`.
  - `sky` → escreve `beam_0/band_0/astronomy_data/data`;
  - `hot|warm|cold` → escreve `beam_0/band_0/calibrator_data/data`
    (`dimension_labels ["time","None","frequency","bin"]`) e marca
    `CALIBRATION_MODE=ON`; passagem de calibração faz *read-modify-write* no
    arquivo já existente (mesmo padrão de `record_history`);
  - o load vai para uma linha de `history` (§5b).
- **Alterado** `uirapuru_record.py`: flag `--mode sky|hot|warm|cold`.
- **Alterado** `uirapuru_orchestrator.py`: `--mode` repassado aos dois filhos.
- Catálogo: **um** registro por **sessão** (arquivo único) com seus produtos.

### F7 — Notebook `01_E2E_BINGO_SDHDF.ipynb` — **✅ FEITO (2026-09-15)**

O notebook foi executado de ponta a ponta com `observation_quick.toml` (12 s
sky + 6 s hot): 219 + 101 integrações, SDHDF válido, registrado no catálogo, e
o waterfall mostrando a **linha de 21 cm derivando** (sky) contra o
**contínuo achatado** da carga hot.

Estrutura (células) — **tudo lido do `observation.toml`** (sem número mágico):

1. **Setup** — raiz do repo, `sys.path`, imports; carregar
   `notebooks/observation_example/observation.toml` e **exibir** durações,
   `mode` de cada observação, device/porta SPEAD e o `[metadata]`.
2. **SPEAD** — diagrama do item map (§5.2) e do fluxo
   `skarab-control → acquire → record`.
3. **Fonte falsa em background** — `subprocess.Popen` de
   `uirapuru-skarab-control --simulate --stream spead ...` seguindo o schedule
   do plano (sky 120 s, hot 60 s); log em arquivo + *tail* na célula.
4. **Sessão** — `uirapuru_control run --plan ...` em subprocesso: o
   orquestrador sobe receptor + record; obs 01 (`sky`) e obs 02 (`hot`)
   escrevem no **mesmo** arquivo (§5b); logs das duas pontas exibidos
   (requisito "recebidos em background com log").
5. **Registro** — consultar o catálogo (`uirapuru_catalog`): run, passes,
   produtos, `utc_start/utc_end`, hashes.
6. **Estrutura** — `visualize_sdhdf` (árvore) + `h5py` do arquivo gerado.
7. **Metadados** — atributos SDHDF, tabelas (`primary_header` com
   `CALIBRATION_MODE`, `instrument_configuration`,
   `controller_configuration`), `history`/`software_versions`.
8. **Validação** — `validate_sdhdf(version="bingo-1.0")` (0 erros).
9. **Waterfall** — `matplotlib` (`imshow`, escala log) do `astronomy_data` e do
   `calibrator_data` no mesmo eixo de frequência (**sem fallback ASCII**).

### F8 — Testes, wiring e documentação — **✅ FEITO (2026-09-15)**

Além do previsto, a sessão E2E revelou (graças ao *pump* de logs
dos filhos no control) **três defeitos reais**, todos corrigidos:

1. o `record` importava `uirapuru_acquire.logger` (movido para `skarab/` no F1)
   dentro de um `try/except ImportError` — falhava **em silêncio**;
2. a 2ª passagem era recusada pelo catálogo
   (`ObservationAlreadyClosedError`): uma sessão = uma observação, então a
   passagem de calibração reabre a sessão (`force=True`);
3. `DatasetNode.set_attribute` não existe — o marcador de calibração agora é
   escrito via as *rows* da `primary_header`.

Também: os launchers locais passaram a **ecoar a saída dos subprocessos**
(antes `stdout=DEVNULL`, o que escondia tudo) e o sinal sintético da placa
falsa ganhou física de drift scan (bandpass + ruído + linha que deriva;
carga hot levanta o contínuo e não tem linha).

- **Testes novos** (nomes finais)
  - `tests/acquire/test_spead_stream_server.py` — item map, tamanho do pacote
    (`8288 B`), ordem dos immediates e conformidade de cabeçalho
    `0x53040206` (SPEAD-64-48).
  - `tests/acquire/test_spead_source.py` — `SpeadStreamServer` →
    `SpeadFrameSource` em loopback: payload decodificado, ids lógicos,
    `stats()` e heap incompleto descartado.
  - `tests/acquire/test_factory.py` — pipeline `bram` (URPU direto) ×
    `spead` (fake board + emissor SPEAD) × `spead` real.
  - `tests/control/unit/test_control_plan.py` — `mode`, `spead_port`,
    `[session]`, `[metadata]`.
  - `tests/record/test_calibration_sink.py` — `sky` + `hot` no **mesmo**
    arquivo (`astronomy_data` + `calibrator_data`) e `CALIBRATION_MODE`.
  - `tests/integration/` E2E SPEAD real (poucos segundos) → SDHDF válido +
    registrado.
- **Wiring**
  - `spead2` no extra `spead` do member e no venv/CI (testes de `acquire` +
    E2E); `matplotlib` no extra `notebooks` do raiz.
  - `pre-commit`: `check-module-header` cobre os módulos novos; mypy cobre
    `receiver/` e a CLI py3, **não** `skarab/`.
- **Docs** *(F8c — ✅ feito 2026-09-15)*
  - `docs/adr/0010-spead-acquisition-path.md` — novo ADR: item map SPEAD-64-48
    (immediates de 48 bits, ids lógicos, payload `>u4`/8192 B), divisão
    py2.7 × py3, orquestrador de 3 filhos e semântica de sessão/calibração.
  - `docs/user-guide/control-quickstart.md` += `[session]`, `source`,
    `spead_port`, `mode` (hot/warm/cold → `calibrator_data`), fake SKARAB e
    ponteiro para o notebook.
  - `docs/api/reference.md` + `mkdocs.yml` — referência mkdocstrings de
    `receiver.spead_source`, `skarab.adapters.spead_stream_server`,
    `frame`/`ports`/`*_stream_server`.
  - `examples/observation.toml` alinhado ao novo esquema (`[session]`,
    `source`, `mode`, caminho do controlador em `skarab/`).
  - Célula markdown do notebook com os comandos manuais equivalentes
    (control plane + os 3 processos).
  - `CHANGELOG.md` (`## [Unreleased]` → `### Added`/`### Changed`).
  - `.promps/barosil.md` (BINGO_SDHDF repository) (sprint + hash) — **pendente**: o hash é do commit
    do autor (o agente não commita).
  - Portas: `pre-commit run` ✅, `pytest` ✅ (exit 0), `mkdocs build` ✅
    (rc 0; só os 4 avisos de link pré-existentes).

## 7. Riscos e gotchas conhecidos

1. **Subset py2.7 só em `skarab/`** (rev.2): sem f-strings/anotações/dataclass
   nessa camada; o guard `test_py27_syntax.py` passa a varrer só ela.
2. **`spead2` API 1.x (campo) vs 4.x (venv)**: usar apenas `ItemGroup`,
   `send.UdpStream`, `recv.Stream.add_udp_reader` e `get_heap`, presentes em
   ambas. Descriptors reenviados periodicamente.
3. **UDP em loopback**: perda de datagramas em rajada → validar com `rate_hz`
   moderado (ex. 20 Hz) e `SO_RCVBUF` grande; heaps incompletos são
   contabilizados/descartados, nunca propagados.
4. **Sessão de 3 min** (120 s sky + 60 s hot): o notebook **lê as durações do
   TOML** (D7). Para iteração, um TOML curto alternativo
   (`notebooks/observation_example/observation_quick.toml`) evita editar o
   canônico. *(proposta — §9, P6)*
5. **`metadata/history` é o único lugar honesto para o load** (hot/warm/cold),
   já que o schema só tem `CALIBRATION_MODE` ON/OFF. O notebook deve **ler de
   volta** o que foi escrito (e não o que foi pedido).
6. **`create_all` não altera tabelas existentes** (catálogo) — sem impacto aqui.
7. **Notebook `.ipynb` frágil a edição manual**: gerar via script Python +
   `json.dump` (padrão de `acquisition_streaming.ipynb`) e validar executando
   as células com o `.venv`.
8. **Orquestrador com 3 filhos**: a ordem de subida é crítica (record bind →
   acquire bind SPEAD → controlador emite); o `settle` atual de 0,5 s pode não
   bastar com dois sockets → tornar configurável e/ou esperar um "ready" logado.

## 8. Ordem de execução (após aval) — histórico, aval dado em 2026-09-15

```
F1 (split py2.7 × py3) → F2 (SpeadStreamServer) → F3 (SpeadFrameSource)
   → F8a (testes de loopback SPEAD) → F4 (CLI acquire + orquestrador 3 filhos)
   → F5 (plano: session/mode/spead_port/metadata) → F6 (record: arquivo único)
   → F8b (E2E + wiring CI/deps) → F7 (notebook) → F8c (docs/ADR/CHANGELOG/barosil)
```

Cada fase: `pre-commit run --all-files` (após `git add`), `pytest`, `mkdocs build`.

## 9. Perguntas abertas (rev.3)

| # | Pergunta | Proposta |
|---|----------|----------|
| **P1** | Split: subpacote `skarab/` dentro do mesmo member, ou um **novo member** `uirapuru_skarab`? | Subpacote `skarab/` no member atual (menos scaffolding; 1 distribuição, 2 CLIs). |
| **P2** | O `uirapuru-skarab-control` (py2.7) também **emite o SPEAD** no modo `--simulate`, ou o fake sender é um app separado? | O **próprio** `uirapuru-skarab-control --simulate --stream spead` (é o "fake_skarab + udp_streamer" que você citou). |
| **P3** | Como o fake sender segue o schedule (sky 120 s → hot 60 s)? | Ele recebe o **plano** (`--plan observation.toml`) e segue as `[[observations]]`; alternativa: `--phases sky:120,hot:60`. |
| **P4** | O load (hot/warm/cold) não existe no schema: registrar em `history` (proposta) ou **adicionar campo** ao `bingo-1.0`? | `history` + nome do produto (sem tocar no schema). |
| **P5** | `acquire` consumir `*.npz` de uma pasta: agora ou backlog? | **Backlog** (fica o stub `receiver/npz_source.py` documentado). |
| **P6** | TOML curto para iteração (`observation_quick.toml`)? | Sim, adicional — o canônico permanece com 120 s/60 s. |
| **P7** | Transporte acquire→record no E2E: manter **URPU/UDP** (proposta) ou também SPEAD? | Manter URPU (o SPEAD real fica entre o fake SKARAB e o acquire). |
| **P8** | Semântica de `0x1800` **resolvida** (item de dados; endereço `0` = início da área de dados) e **layout decidido** (4 produtos por canal, 2 canais por ciclo). Restam **3 pontos**: ordem de bytes (`>u4` vs `<u4`), nº de canais por heap (**512** pelo layout **vs** `nchannels = 1024` do plano) e se o payload precisa do interleave + `fftshift` do caminho BRAM. | O script do controlador aponta `>u4`; validar por `.pcap`/probe de hardware. |
| **P9** | O `.slx`/`inpe_decimation8_1k.py` originais **saíram do repo**: o layout de 4 produtos por canal vem da leitura do autor sobre o design atual. | Sem artefato versionado para reconfirmar; o `.pcap` (P8) passa a ser a validação. |

[LB] O schedule é mantido pelo orchestrator
