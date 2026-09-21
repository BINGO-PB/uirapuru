# first_run — a primeira observação ponta a ponta

**Objetivo:** validar a costura inteira da pilha do telescope numa observação
só: o plano de controle configura a placa pelo **contrato de campo**, o stream
SPEAD é recebido, o SDHDF é escrito e o run mais os seus produtos ficam
registrados no catálogo.

## O que tem nesta pasta

| Arquivo | Para que serve |
|---|---|
| `first_run_dec8_1k.fpg` | o bitstream do run — cópia do design validado em 2026-09-20 (`uirapuru_decimation8_1k_fix.fpg`, md5 `f6130dea…`) |
| `first_run_dec8_1k.config.yaml` | o **device profile**: a verdade de hardware (IPs da placa, FPG, ADC, registradores, destino SPEAD) |
| `observation.toml` | o **plano único** do run: sessão, aquisição, runtime do control plane, série de observações, metadados SDHDF e a seção `[skarab]` |
| `observation_30min.toml` | o **elenco de 30 min** do mesmo run: plano idêntico com `duration_s = 1800` e nome de run próprio (`gnss_30min_b`) — é o que o notebook `notebooks/00_observation.ipynb` dirige |
| `observation_request.json` | a mesma requisição no formato do caminho de campo (payload do script Python 2.7) |
| `observation_metadata.json` | o mesmo conteúdo de `[metadata.*]` como template autônomo, para ferramentas que recebem um arquivo |
| `products/` | onde o SDHDF e os demais produtos do run são escritos (gerado; `.hdf` não é versionado) |

O plano e o profile não se repetem: `observation.toml` refere o profile por
nome (`[acquisition] device_profile`) e nunca repete IP, FPG ou registrador.

## Registrar o inventário e o modo no catálogo

O catálogo responde "com que placa e com que artefatos este arquivo foi
produzido" **por nome**: o recorder resolve `--backend` e `--mode` ao fechar o
run e nunca inventa linha de inventário — um typo tem de custar um aviso
visível, não um cadastro silencioso. Num banco vazio, nesta ordem:

```bash
cd src/uirapuru_telescope
export UIRAPURU_CATALOG_DB_URL='postgresql+psycopg://<usuario>:<senha>@127.0.0.1:5432/uirapuru'
uv run uirapuru-catalog db upgrade                 # 1. schema no head

# 2. o sítio e o telescópio (idempotentes; os mesmos parâmetros que o recorder usa)
uv run uirapuru-catalog add site --name Uirapuru \
    --latitude -7.2719 --longitude -36.8383 --elevation 550.0 --timezone America/Fortaleza
uv run uirapuru-catalog add facility --name Uirapuru --site-id 1

# 3. a placa, nomeada como `[acquisition] device`
uv run uirapuru-catalog add backend --facility-id 1 --name skarab_01 \
    --model skarab --hw-platform SKARAB:xc7vx690t --adc-variant ddc \
    --connection-type 40GbE --notes '<MAC, IPs e versões lidas com skarab stats>'

# 4. o design: bitstream + mapa de registradores + script + perfil, que juntos
#    definem o modo `first_run_dec8_1k` (= o `device_profile` do plano)
uv run uirapuru-catalog import design --name first_run_dec8_1k --facility-id 1 \
    --doc ../../pipelines/yaml/uirapuru_decimation8_1k_fix.yaml \
    --script ../../pipelines/python/uirapuru_decimation8_1k.py \
    --config first_run_dec8_1k.config.yaml

uv run uirapuru-catalog inventory   # a placa está registrada?
uv run uirapuru-catalog modes       # firmware x registradores x script x perfil
```

`import design` **recalcula** o sha256 do `.fpg` a partir do caminho que a
documentação de registradores carrega: se o bitstream mudou depois que o YAML
foi gerado, o import falha em vez de registrar evidência velha. A cópia deste
run é byte a byte igual ao design validado (mesmo md5), então o registro aponta
para o bitstream canônico — é para isso que o hash existe.

## Rodar simulado (sem hardware, na bingo-01)

```bash
cd src/uirapuru_telescope
export UIRAPURU_CATALOG_DB_URL='postgresql+psycopg://<usuario>:<senha>@127.0.0.1:5432/uirapuru'
uv run uirapuru_control skarab session \
    --plan ../../observations/first_run/observation.toml --simulate
```

É o mesmo caminho de código do hardware, com a placa falsa: o `uirapuru_acquire
--simulate` emite SPEAD de verdade, o receiver lê, o recorder grava.

## Rodar no hardware

O passo a passo do ambiente na máquina da 40GbE (bingo-02) — incluindo a
armadilha do interpretador Python 2.7 que precisa do fork Peralex **e** de
PyYAML — está em
[`docs/plans/bingo02-field-deployment.md`](../../docs/plans/bingo02-field-deployment.md).

Só a máquina que está na rede da 40GbE alcança a placa e recebe o stream (a
SKARAB resolve ARP apenas em `10.10.20.0/24`), então o software da placa roda
na bingo-02 e o plano de controle o alcança por ssh:

1. sincronize o workspace para a bingo-02 (o `/share` não é montado lá);
2. instale o ambiente Python 3.12 lá (`uv`; as apps exigem ≥ 3.11) e rode
   `uv sync` naquele checkout — a bingo-02 tem acesso ao GitHub;
3. confira o alvo por ssh: `uv run uirapuru_control check-remote --plan …`;
4. descomente o bloco `[launcher]` de `observation.toml` (`kind = "ssh"`,
   `host = "192.168.10.1"`, `remote_repo`, `profile_dir`, `acquire_python` e
   `record_python` daquela máquina);
5. rode o mesmo comando **sem** `--simulate`.

O catálogo fica nesta máquina (container na `5432`), então o recorder da
bingo-02 precisa alcançá-lo em `192.168.10.100:5432` — o `--db-url` do plano
aponta para lá.

Antes de gastar uma janela de observação:

```bash
uv run uirapuru_control skarab stats   --plan ../../observations/first_run/observation.toml
uv run uirapuru_control skarab acquire --plan ../../observations/first_run/observation.toml --dry-run
```

O primeiro é somente leitura (identidade, links, design em execução); o
segundo imprime o payload e o argv exato sem encostar na placa.

## A janela de 30 minutos (o notebook)

O caminho guiado — plano e profile, pré-voo, execução, validação do SDHDF,
*waterfall* e as consultas ao catálogo — é `notebooks/00_observation.ipynb`, e
por padrão ele aponta para `observation_30min.toml`: mesmo hardware e mesmo
device profile do plano principal, com `duration_s = 1800` e o run
`gnss_30min_b`, para que a série curta não reescreva o produto da série de 2 h
(`gnss_2h_b`). A receita da máquina (bingo-02, 40GbE, kernel e DSN) está na
seção 7 do próprio notebook.

`observation_30min_c.toml` é a **segunda tomada** do mesmo elenco: mesmo
hardware, mesmo `device_profile` e as mesmas integrações de 1 s, com run próprio
(`gnss_30min_c`) para que nenhuma tomada reescreva o produto da outra. Ela roda
pelo `uirapuru_control skarab session` — o notebook continua apontando para a
primeira. As duas tomadas ficaram reprodutíveis: 1793 e 1792 amostras com
`dropped = 0`, cadência medida de **1,0006 s por amostra** e SDHDF válido.

> O `INTEGRATION_TIME` que o arquivo grava sai menor (~0,83 s) porque o recorder
> carimba o `UTC_START` no **primeiro flush** (`flush_seconds = 300`), não no
> começo da aquisição — a janela do arquivo começa ~300 s tarde e a divisão pelo
> número de amostras herda o erro. Está no backlog do `todo.md`.

## O que é sucesso

- `skarab stats` responde com a identidade da placa e os links (o `raw` deve
  mostrar a 1GbE e a 40GbE);
- o receiver conta quadros (> 0) durante a observação;
- `products/first_run.hdf` existe, valida como `bingo-1.0` e traz
  `beam_0/band_0/astronomy_data/data` com pelo menos uma linha;
- o catálogo tem o run ligado **à placa e ao modo**, o pass e o produto com o
  hash do arquivo:

```bash
uv run uirapuru-catalog runs                    # o run, completed, com o hash do SDHDF
uv run uirapuru-catalog run show --run first_run # status, pass e produto
uv run uirapuru-catalog verify                  # re-hasheia o SDHDF e os artefatos do modo
```

Anotado do run de 2026-09-21 (simulado, `--simulate`): 581 quadros, SDHDF
válido com `(581, 1, 1024, 1)` em `astronomy_data/data`, run `first_run`
ligado a `skarab_01` (ddc, 40GbE) e ao modo `first_run_dec8_1k`, e `verify`
com **6 verificações ok** — o arquivo, o bitstream, o mapa de registradores, o
script de controle e o perfil de execução.

### O que ainda **não** entra pelo caminho automático

- **O snapshot do plano.** `session_run.request_id` só é preenchido por
  `uirapuru-catalog run open --plan`; o recorder não recebe o `observation.toml`,
  então o run nasce sem ele. Enquanto não houver esse encaminhamento, o plano
  versionado nesta pasta é a evidência do que foi pedido.
- **O `runtime_snapshot`** (defaults < perfil < CLI, com o sha256 do perfil) é a
  fase **F3** do [ADR-0011](../../docs/adr/0011-catalog-data-model.md), ainda
  não implementada. Até lá o perfil entra no catálogo como artefato do modo, com
  hash conferido por `verify`.

## Observação em partes: céu, depois a calibração

Uma calibração `hot`/`cold` **não** é obtida ao mesmo tempo que o céu: entre as
partes alguém mexe no receptor. As duas partes cabem no **mesmo** run e no mesmo
SDHDF, e quem diz que a observação ainda não terminou é o próprio run — que fica
`running`, e não `completed`, entre elas.

```bash
# 1. o céu (o recorder direto): a observação NÃO termina aqui
uirapuru_record --bind-port 8512 \
    --output observations/first_run/products/obs.hdf \
    --metadata observations/first_run/observation_metadata.json \
    --calibration-mode sky --leave-open --db-url "$UIRAPURU_CATALOG_DB_URL"

#    (operações manuais: pôr a carga hot no lugar do céu)

# 2. a calibração, no MESMO arquivo e no mesmo run; agora ele fecha
uirapuru_record --bind-port 8512 \
    --output observations/first_run/products/obs.hdf \
    --metadata observations/first_run/observation_metadata.json \
    --calibration-mode hot --db-url "$UIRAPURU_CATALOG_DB_URL"
```

Por que isso importa: o caminho do SDHDF é determinístico, então a segunda parte
acrescenta ao arquivo da primeira. Com o run fechado, o catálogo afirmaria
`completed` sobre uma observação que continua, e a calibração só entraria
forçando (`--append`/`--force`). Com o run aberto, o estado entre as partes diz a
verdade e a parte seguinte entra sem força.

O que `--leave-open` grava mesmo assim: o **produto** (o arquivo e o seu sha256) e
as colunas de cache do run. O que fica de fora é o **desfecho** — `utc_end`,
`t_exptime` e o `status` —, que só existem quando a observação termina
([ADR-0011 §17](../../docs/adr/0011-catalog-data-model.md)).

**Ainda não pelo caminho do plano.** `uirapuru_control skarab session` não repassa
`--leave-open` (nem `--append`) ao recorder: quem encaminha os argumentos de
gravação é o orquestrador, e esse repasse é o que falta para a observação em
partes caber num plano. O **manifesto de partes** com `--resume` continua não
existindo: hoje cada parte é uma execução dirigida à mão.

## Ordem dos canais nos produtos (2026-09-21)

O desenho **não** entrega os canais em ordem crescente de frequência: no array
cru as duas **bordas da banda ficam dobradas no meio** (canais ~511/512) e o
centro do DDC (1120 MHz) cai nas pontas. Foi medido no produto de céu de 2 h — a
depressão larga de ~47 MHz a 52 % da mediana é a dobra das duas transições do
DDC, que roda os 375 MHz inteiros (resampler 0) — e o decodificador passou a
aplicar a convenção do script de controle, `np.fft.fftshift(samples[::-1])` (ver
[ADR-0012](../../docs/adr/0012-sdhdf-metadata-contract.md) e o docstring de
`receiver/payload.py`).

Consequência para o que já está gravado, porque os arquivos **não** foram
reescritos:

| Arquivo | Estado |
| --- | --- |
| `products/first_run*.hdf` | guardam a **ordem plana** das palavras (256 canais x 4 produtos intercalados): os canais `≡2 mod 4` são o `re_xy` com sinal (≈2³²) e os `≡3 mod 4` o `im_xy` (verificado no `first_run_hw_3.hdf`). O comb de 4 canais que aparece no waterfall **não é céu**. |
| `products/gnss_2h.hdf`, `gnss_2h_b.hdf` | canais limpos (projeção `xx`), mas na ordem **não reordenada**: aplicar `np.fft.fftshift(x[::-1])` antes de qualquer leitura de frequência. |
| os próximos | já saem na ordem do eixo do SDHDF (932,683 → 1307,317 MHz). |

O reordenamento corrige a *ordem*; o **sinal** do eixo (qual metade é a
ascendente) continua sendo convenção — a dobra não decide isso, porque uma
reversão move ~1 canal. Fecha-se com um tom CW conhecido ou com as alocações
GNSS/DME em 1164–1240 MHz.

## Os quatro produtos do payload agora vão ao arquivo (2026-09-21)

O item `0x1800` carrega **quatro produtos por canal** (`xx`, `yy`, `re_xy`,
`im_xy`) e o gravador antigo deixava três deles no chão. A partir de agora o
recorder escreve **todos** no **eixo de produto** de `data` — dimensão 1 do
SDHDF, a que o schema chama `PRODUCT_TYPE` e que
`band_parameters.NUMBER_OF_POLARISATIONS` dimensiona (o plano declara `4`) — e
nomeia as linhas no atributo `PRODUCT_TYPE` do próprio dataset
(`xx,yy,re_xy,im_xy`). A dimensão 3 (`NUMBER_OF_BINS`) continua sendo *phase
bin* e fica em 1.

O que isso muda para quem lê o arquivo: `data` tem forma
`(integrações, 4, canais, 1)` e não mais `(integrações, 1, canais, 1)`; a linha 0
é o `xx` de sempre, e as linhas 1–3 são o `yy` (a carga de referência), o
`re_xy` e o `im_xy`. Os produtos já gravados **não** foram reescritos: os
arquivos antigos têm uma dimensão só, e o `PRODUCT_TYPE` deles não diz nada.

A seleção é da sessão (`[acquisition] payload_products` no plano, default: os
quatro) e viaja até os dois lados — `uirapuru-acquire` (o que projetar) e
`uirapuru-record` (os nomes a declarar). `flat` continua existindo como
diagnóstico (as palavras cruas, uma linha só) e não se combina com nomes.

Pendência do engine, registrada no ADR-0012: `flags`/`weights` ainda saem com as
dimensões do template (`(1, 2, 1500, 1)`), e `POLARISATION_TYPE` é `|S4` — não
descreve `xx,yy,re_xy,im_xy`.

## Notas que já custaram tempo

- **Um nome de run é de uma execução só.** Repetir a sessão com o mesmo
  `[session] name` falha com `RunAlreadyClosedError` (`run 'first_run' is
  closed`): o run fechado não aceita mais dados, por desenho — o arquivo e o run
  têm o mesmo nome, então uma nova observação usa outro nome de sessão. Como o
  caminho do SDHDF é determinístico (`<output_dir>/<sessão>.hdf`), a segunda
  execução **reescreve** o arquivo cujo hash o catálogo travou: o registro não
  muda e `catalog verify` passa a acusar `mismatch` entre o hash gravado e o
  arquivo em disco (é o que a checagem existe para pegar).
- **`profile_dir` aponta para esta pasta.** O lado da placa lê o perfil por
  `<launcher.profile_dir>/<device_profile>.config.yaml`; com `kind = "local"` o
  diretório é `observations/first_run`, ou seja, exatamente o perfil congelado
  que o plano nomeia — e não o `pipelines/yaml/` compartilhado. Num run por ssh
  esse caminho é o da outra máquina.
- **`acc_len = 100`.** O profile diz 100: com o valor antigo do YAML (`366210`)
  o *dump* leva ~98 s e a sessão não vê pacote nenhum.
- **O destino do SPEAD tem de estar em `10.10.20.0/24`.** Com um IP da rede de
  controle a placa não resolve ARP pela 40GbE e nenhum pacote sai — sem erro em
  lugar nenhum (ver [Teste do stream UDP](../../docs/howtos/udp-stream-test.md)).
- **O recorder demora para escutar.** Ele monta o vínculo com o catálogo e cria
  o SDHDF antes de abrir a porta: ~1 s com o schema já provisionado, ~5 s para
  provisioná-lo. O orchestrator espera essa porta de verdade antes de subir a
  placa, então nada é perdido — mas uma observação mais curta que esse
  *startup* não grava.
- **A placa não responde `ping`.** O Microblaze ignora ICMP; use
  `skarab stats` ou o ARP (`arp -an | grep 192.168.10`) para saber se ela está
  viva.
