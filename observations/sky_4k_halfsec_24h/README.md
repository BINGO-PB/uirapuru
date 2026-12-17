# sky_4k_halfsec_24h — a janela de 24 h a 0,5 s que substitui a de 2026-10-08

**Objetivo:** 24 h contínuas de céu com o design de **4096 canais** e **integração
de 0,5 s** (`acc_len 45776`), as duas polarizações de volta — canal 0 = H →
`xx`, canal 1 = V → `yy`. É a mesma ciência da janela `sky_24h_4k` de 2026-10-08,
com o dobro da cadência; a referência fria `term_xy_15min` já medida é reusada.

| Arquivo | Para que serve |
|---|---|
| `sky_4k_halfsec.config.yaml` | device profile **congelado**: o perfil de 2026-10-07 (`sky_4k_v1_1946_10min`) com `acc_len` 91553 → **45776** (0,5 s) |
| `observation_sky_24h_halfsec.toml` | o plano da janela: 86 400 s, 4096 canais, 0,5 s, `[record] flush_seconds = 300` |
| `products/` | onde o SDHDF é escrito (gerado; não versionado) |
| `README.md` | este runbook |

## Por que uma janela nova (o que falhou em 2026-10-09)

A janela `sky_24h_4k` (campanha `term_xy_sky_24h`) morreu às **~18,3 h de 24 h**,
em `2026-10-09T14:26:15Z`. Duas falhas em cadeia:

1. **OOM killer** — o gravador antigo **relia e reescrevia o arquivo inteiro** a
   cada dump, retendo todos os quadros em memória. O pico era ~3× o tamanho do
   arquivo: aos 4,27 GB, o `python3` do recorder chegou a 12,5 GB de RSS e foi
   morto (`Out of memory: Killed process 460600`). O swap estava 100% cheio.
2. **Os reinícios não religavam** — `UnixStreamReceiver.open()` fazia `bind` no
   socket unix sem remover o arquivo de socket antigo, então as 3 tentativas de
   reinício morreram em `OSError Errno 98 Address already in use`, e o `acquire`
   com `ConnectionRefusedError`. Uma única morte do recorder era irreversível.

O pedido original — *"garantir que os dumps ocorram regularmente"* — colidia com
o desenho: a 0,5 s o arquivo chega a ~11,3 GB e cada dump reescrevia tudo
(O(N²) no tempo e na memória). A 0,5 s seria **impossível** dentro dos 21 GB da
bingo-02.

## O que mudou para esta janela

- **Gravador incremental (engine `BINGO_SDHDF`).** O arquivo é criado com o
  waterfall e as tabelas de proveniência **redimensionáveis** (`maxshape` +
  storage em chunks), e cada dump **acrescenta só os quadros novos** — nada do
  que já está no disco é relido ou reescrito. As informações de fechamento
  (`UTC_END`, contagem de integrações, `INTEGRATION_TIME`, software) são
  carimbadas em linhas de tabela **no lugar**. Memória limitada pelo intervalo
  de flush, não pela duração da sessão. Implementado no engine via
  `create_streaming` / `append_integrations` / `append_history` / `stamp_row` /
  `overwrite_dataset` / `set_dataset_attribute` (branch `feat/streaming-writer`,
  PR aberto).
- **Socket unix robusto a reinício.** O `UnixStreamReceiver` dá `unlink` no
  caminho antes do `bind` — uma morte passageira do recorder deixa de ser uma
  janela perdida.
- **Cadência de dump pelo plano.** `[record] flush_seconds` chega ao gravador
  (`--flush-seconds`), então o operador controla a frequência dos dumps.

## Como rodar

Da raiz do repositório, na bingo-02, com a DSN do catálogo no ambiente (`.env`):

```bash
cd /share/uirapuru
set -a; . ./.env; set +a
TOOLS=src/uirapuru_telescope/.venv/bin
mkdir -p /tmp/uirapuru_logs observations/sky_4k_halfsec_24h/products
```

> **Dependência do engine.** Esta janela precisa do gravador incremental, que
> vive na branch `feat/streaming-writer` do `BINGO_SDHDF` (PR aberto). O
> `pyproject.toml` a fixa pelo sha `917d6eca…` e o `uv.lock` já está atualizado.
> Confirme que o venv tem a API nova antes de rodar:
> `$TOOLS/python -c "from bingo_sdhdf import factory; print(hasattr(factory,'create_streaming'))"`
> (precisa imprimir `True`; se não, `uv sync --directory src/uirapuru_telescope` —
> **atenção**: o `uv sync` reescreve os caminhos do venv compartilhado para o
> caminho desta máquina).

### Pré-voo

```bash
ps aux | grep -E "uirapuru_(control|record|acquire)|orchestrator" | grep -v grep
ss -lun | grep -E "8512|9100"
ping -c 2 10.10.20.101

# o design 4k de 2026-10-07 já está carregado? o plano NÃO reprograma (upload_fpg=false)
$TOOLS/uirapuru_control skarab stats --plan observations/sky_4k_halfsec_24h/observation_sky_24h_halfsec.toml

# o que a aquisição faria, sem tocar na placa (argv com --no-upload)
$TOOLS/uirapuru_control skarab acquire --plan observations/sky_4k_halfsec_24h/observation_sky_24h_halfsec.toml --dry-run

# a placa está emitindo? o esperado é ~2 datagramas de 8288 B por heap, 65 536 B,
# ~2 heaps/s (0,5 s por integração)
$TOOLS/python scripts/spead_heap_capture.py --duration 20
```

> O `acc_cnt` do `stats` **não** decide se o stream corre (medido `14 → 14` com o
> stream fluindo). O teste decisivo é a sonda do fio acima.

### A janela

```bash
$TOOLS/uirapuru_control skarab session \
    --plan observations/sky_4k_halfsec_24h/observation_sky_24h_halfsec.toml \
    --db-url "$UIRAPURU_CATALOG_DB_URL" --no-simulate
```

A sessão sobe a cadeia (control → orquestrador → recorder + acquire) e fica até o
fim da janela de 86 400 s.

## Como acompanhar

```bash
tail -f /tmp/uirapuru_logs/sky_24h_halfsec.log
$TOOLS/uirapuru-catalog runs | head -3
```

A cada 5 s o receptor imprime a linha que decide a saúde da janela:
`heaps=… frames=… chunks=… dropped=… malformed=… late=… resyncs=… packets=…`.
Com três contadores em zero e `frames` subindo ~2/s (0,5 s), a janela está sã.

A cada **300 s** o gravador faz um **dump** — `flushed chunk N (…)` no log — e o
SDHDF cresce. Para inspecionar o desenvolvimento enquanto a janela corre:

```bash
$TOOLS/python - <<'EOF'
from bingo_sdhdf import factory
doc = factory.read_sdhdf("observations/sky_4k_halfsec_24h/products/sky_24h_halfsec.hdf", lazy=True)
data = doc.find("beam_0/band_0/astronomy_data/data")
print("integrações até agora:", data.shape)
EOF
```

## O que é sucesso

- ~172 800 integrações (`astronomy_data (≈172800, 4, 4096, 1)`), `dropped=0
  malformed=0 late=0 resyncs=0`;
- o arquivo cresce até ~11,3 GB **sem** pico de memória (o recorder fica limitado
  ao intervalo de flush, não à duração);
- no fechamento: `UTC_END` preenchido, `band_parameters.NUMBER_OF_INTEGRATIONS`
  ≈ 172 800, run `sky_24h_halfsec` `completed` no catálogo;
- vigiar o **teto do u32**: a 0,5 s o `xx` acumula metade da contagem de 1 s
  (~3,9e8, 9% de 2³²), com folga para o trânsito solar.
