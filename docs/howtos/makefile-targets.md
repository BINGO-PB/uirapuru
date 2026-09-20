# Alvos do Makefile

Referência do toolchain de campo: o que cada alvo faz, quais variáveis ele lê e
qual é a ordem em que costumam ser usados. O `Makefile` da raiz é fino — ele só
define `ROOT`, inclui os fragmentos e monta a ajuda — e cada preocupação vive
num fragmento de `mk/`:

| Fragmento | Preocupação |
|---|---|
| `mk/common.mk` | caminhos, ferramentas, parâmetros e o guard de encoding do Python 2 |
| `mk/repositories.mk` | clones Peralex em `repositories/` |
| `mk/venv.mk` | venv Python 2.7, `progska` e as tarefas do ambiente |
| `mk/docs.mk` | versões da SKARAB, registradores do `.fpg` e o site (mkdocs) |
| `mk/pipeline.mk` | configuração e execução do design de `pipelines/` |
| `mk/session.mk` | a sessão automatizada (monitor + aquisição + relatório) |
| `mk/net.mk` | DHCP e NAT da LAN de instrumentos |
| `mk/clean.mk` | limpeza de ambientes |

```bash
make help       # todos os alvos com a descrição, direto dos fragmentos
make modules    # só a lista dos fragmentos
make            # equivale a make help
```

O `make help` monta a lista varrendo `$(MAKEFILE_LIST)` e imprimindo o texto que
vem **depois de `## `** na linha do alvo. É por isso que todo alvo novo precisa
desse comentário: sem ele o alvo existe, mas desaparece da ajuda. Um fragmento
novo deve declarar o próprio `.PHONY` (`AGENTS.md` §9).

## Ambiente Python 2.7 (`mk/venv.mk`)

| Alvo | O que faz |
|---|---|
| `skarab_py27_venv` | cria `venvs/casperfpga27`, instala o `casperfpga` do clone local via `setup.py` (compilando) e instala o `progska` no `bin/` do venv |
| `py27_venv` | alias de `skarab_py27_venv` |
| `casperfpga27_verify` | testa o import de `casperfpga`/`progska` e a presença do binário `progska` |
| `casperfpga27_reinstall` | reinstala o `casperfpga` (setup.py + `progska`) a partir do clone local |
| `casperfpga27_python` | abre um shell Python 2.7 interativo do venv |
| `casperfpga27_info` | mostra como ativar o venv e informações do ambiente |
| `progska_build` | compila o `progska` (`repositories/casperfpga/progska`) |
| `progska_install` | compila e instala o `progska` no `bin/` do venv |
| `progska_clean` | remove os artefatos de build do `progska` (binário e `*.o`) |
| `progska_sysroot` | cria o ambiente de compilação portátil (`venvs/progska-sysroot`: sysroot 2.17 + gcc do conda-forge + libxcrypt) |
| `progska_portable` | compila `progska.so` e `progska` contra o sysroot e instala no venv — binários que rodam em qualquer host com glibc ≥ 2.17 |
| `casperfpga27_clean` | remove o venv |
| `py27_clean` | remove o venv **e** o ambiente semente do Python 2.7 |
| `all` | equivale a `skarab_py27_venv` |

### progska {#progska}

O `progska.so` (extensão Python) e o binário `progska` ficam ligados à `libc` de
quem os compila: **um binário copiado de outra máquina falha** com erro de
versão do GLIBC. Compilado na bingo-01 (glibc 2.39), o `.so` exige
**GLIBC_2.33** — a 2.33 passou a exportar `fstat` como símbolo real — e **não
carrega na bingo-02** (glibc 2.31):

```
ImportError: /lib/x86_64-linux-gnu/libc.so.6: version `GLIBC_2.33' not found
(required by .../casperfpga/progska.so)
```

### Compilar para rodar em todas as máquinas

`make progska_portable` compila contra o **sysroot 2.17** do conda-forge, com o
compilador do próprio conda, e instala os dois artefatos no venv:

```bash
make progska_portable
#   ambiente : venvs/progska-sysroot                 (criado na 1ª vez, ~600 MB)
#   compilador: venvs/progska-sysroot/bin/x86_64-conda-linux-gnu-cc
#   instalado: site-packages/casperfpga/progska.so e bin/progska
#   GLIBC exigido (limite do sysroot: 2.17):
#     progska.so   GLIBC_2.2.5 GLIBC_2.14
#     progska      GLIBC_2.2.5 GLIBC_2.14
```

Medido em 2026-09-20: o `.so` assim compilado **importa na bingo-02 (glibc
2.31)**, onde o compilado localmente falha, e o executável roda e imprime seu
`usage`. O resultado vale para qualquer host com **glibc ≥ 2.17**.

Duas armadilhas que o alvo já resolve, caso você compile à mão:

- o sysroot do conda-forge **não tem `crypt.h`** (o `crypt` saiu da glibc e
  virou `libxcrypt`): o ambiente instala o `libxcrypt` e o `-I` aponta para ele;
- o GCC 15 trata `implicit-function-declaration` como **erro** e o
  `_progska.c` chama `main` sem protótipo: a compilação usa `-std=gnu89`.

Variáveis: `PROGSKA_GLIBC` (padrão `2.17`), `PROGSKA_SYSROOT_ENV` (padrão
`venvs/progska-sysroot`), `PROGSKA_CONDA` (padrão: o `mamba`/`conda` do `PATH`).

### As alternativas

```bash
make progska_install          # compila no host atual (PREFIX no bin do venv, nunca /usr/local)
```

Sem conda, compile **na máquina mais antiga** disponível: a compatibilidade da
glibc é para frente, então um binário feito na bingo-02 (glibc 2.31) roda na
bingo-01 (2.39) — o contrário não.

À mão (fontes em `repositories/casperfpga/progska`):

```bash
gcc -shared -fPIC -O2 -w -I/usr/include/python2.7 -I. \
    _progska.c progska.c th.c netc.c -o progska.so -lpthread
```

Nunca canalize o `gcc` para um `| head`: o SIGPIPE mata o build e o `.so` não sai.

## Pipeline de aquisição (`mk/pipeline.mk`)

Convenção: `pipelines/{slx,fpg,python,yaml}`. O script do pipeline é
`PIPELINE_SCRIPT` e o config default é `PIPELINE_CONFIG`.

| Alvo | O que faz |
|---|---|
| `pipeline_doc` | gera `pipelines/yaml/<design>.yaml` a partir do `.fpg`, cruzando com o script Python do design |
| `pipeline_config` | mostra a configuração efetiva do payload (`--print-config`) |
| `pipeline_check` | valida o payload **sem hardware** (`--dry-run`) e resume o resultado |
| `pipeline_run` | configura a placa e enuncia o stream UDP (a ação `--acquire`) |
| `pipeline_stats` | ping de informações da SKARAB — **somente leitura**, não reprograma |
| `pipeline_stop` | encerra a operação (desabilita a saída dos ADCs); não reprograma |

Todos aceitam `ARGS="..."`, repassado ao script. Por exemplo:

```bash
make pipeline_run ARGS="--skarab 10.10.20.101 --fpg pipelines/fpg/inpe_decimation8_1k_fix.fpg"
make pipeline_stats ARGS="--skarab 192.168.10.254"
```

`pipeline_stop` e `pipeline_stats` trabalham sobre o design que **já está** na
placa; `pipeline_run` é o único que programa.

## Sessão automatizada (`mk/session.mk`)

| Alvo | O que faz |
|---|---|
| `session` | sincroniza os arquivos na máquina da 40GbE, sobe o monitor UDP no destino que o design usa, executa a aquisição e junta tudo em `data/sessao_<UTC>.json` |

Os padrões são específicos do arranjo de campo (bingo-01 → bingo-02) e devem ser
ajustados por máquina:

| Variável | Padrão | O que é |
|---|---|---|
| `SESSION_SKARAB` | `10.10.20.101` | IP de controle da placa pela 40GbE |
| `SESSION_RX` | `lbarosi@192.168.10.1` | máquina que recebe o stream (ssh) |
| `SESSION_PY2` | `/home/valmir/workspace/venv_skarab_control_py27_peralex/bin/python` | Python 2.7 com `casperfpga` na máquina RX |
| `SESSION_FPG` | `inpe_decimation8_1k_fix_2026-09-15_1631.fpg` | `.fpg` já carregado (só para ler o memory map) |
| `SESSION_MON` | `130` | duração do monitor, em segundos |

```bash
make session SESSION_RX=usuario@10.10.20.1 SESSION_MON=180
```

O procedimento e a leitura do relatório estão em
[Sessão de aquisição](acquisition-session.md).

## Documentação (`mk/docs.mk`)

| Alvo | O que faz |
|---|---|
| `docs_venv` | cria `venvs/docs` a partir de `docs/requirements.txt` |
| `docs_build` | constrói o site em `site/` (`mkdocs build --clean`) |
| `docs_serve` | serve localmente, com recarregamento automático |
| `docs_clean` | remove `site/` e `venvs/docs` |
| `fpg_doc` | documenta os registradores de um `.fpg` em YAML (sem cruzar com o script) |
| `fpg_doc_full` | idem, incluindo constantes de projeto e valores simbólicos |
| `skarab_versions` | lê e documenta as 8 versões da SKARAB (`HOST=<ip>`) |
| `skarab_versions_mock` | testa o relatório de versões sem hardware (`--mock`) |

## Rede de instrumentos (`mk/net.mk`)

DHCP + NAT da LAN `192.168.10.0/24`. Os alvos de instalação pedem `sudo`.

| Alvo | O que faz | Precisa de root |
|---|---|---|
| `net_check` | valida a configuração (sintaxe dos scripts, arquivos) | não |
| `net_status` | estado dos serviços de DHCP/NAT | não |
| `net_leases` | lista os leases ativos (quem já pegou endereço) | não |
| `net_reservations` | gera `dhcp-host=` a partir dos leases atuais (congela os IPs) | não |
| `net_skarab_renew` | força um SKARAB a renovar o DHCP, para adotar a reserva | não |
| `net_install` | instala e ativa o DHCP e o NAT | sim |
| `net_uninstall` | desativa e remove o que foi instalado | sim |
| `net_nat_up` / `net_nat_down` | aplica / remove as regras de NAT | sim |
| `net_nat_status` | mostra as regras ativas | não |

O procedimento e o diagnóstico estão em
[Rede de instrumentos](instrument-network.md).

## Repositórios e limpeza

| Alvo | O que faz |
|---|---|
| `repositories` | clona (se necessário) os repositórios Peralex em `repositories/` |
| `modules` | lista os fragmentos de `mk/` |
| `help` | mostra a ajuda |

## Variáveis

Definidas em `mk/common.mk` e sobrescrevíveis na linha de comando
(`make pipeline_run ARGS="..."`); as variáveis específicas de um fragmento
aparecem nas seções acima.

| Variável | Padrão | Efeito |
|---|---|---|
| `PYTHON3` | `python3` | interpretador Python 3 usado pelas ferramentas de campo e pelos docs |
| `ARGS` | — | argumentos extras repassados ao script do alvo |
| `VENV_NAME` | `casperfpga27` | nome do venv dentro de `venvs/` |
| `FORCE` | `0` | `FORCE=1` recria o venv do zero |
| `WITH_REQUIREMENTS` | `1` | `WITH_REQUIREMENTS=0` instala só o mínimo para importar `casperfpga` |
| `PY27_PYTHON` | — | usa um `python2.7` já existente em vez de criar a semente |
| `CONDA_BIN` | — | `conda`/`mamba` usados para criar a semente do Python 2.7 |
| `SEED_ENV_DIR` | — | diretório da semente do Python 2.7 |
| `HOST` | — | IP/nome da SKARAB (`skarab_versions`, `net_skarab_renew`) |
| `LINK_ID` | `0` | interface do SKARAB no `net_skarab_renew` (`0` = 1GbE, `1` = 40GbE) |
| `FPG` | `.fpg` de teste do `mlib_devel` | bitstream documentado por `fpg_doc`/`pipeline_doc` |
| `PY` | script do design | script Python do design para o `pipeline_doc` |
| `PIPELINE_SCRIPT` | `pipelines/python/uirapuru_decimation8_1k.py` | script do pipeline |
| `PIPELINE_CONFIG` | `pipelines/yaml/uirapuru_decimation8_1k.config.yaml` | config default do pipeline |
| `LAN_IF` / `WAN_IF` | `enx00e04c103a38` / `enp5s0` | interface da LAN de instrumentos / da saída |
| `LAN_IP` | `192.168.10.100` | endereço desta máquina na LAN de instrumentos |
| `DHCP_POOL_A` / `DHCP_POOL_B` | `192.168.10.150-162` / `192.168.10.164-199` | faixas do pool (o `.163` fica de fora) |
| `LEASES` | `/var/lib/dnsmasq-urapuru-lan/dnsmasq.leases` | arquivo de leases lido por `net_leases`/`net_reservations` |
| `OUT` | — | destino das reservas geradas por `net_reservations` |
| `SUDO` | `sudo` | como os alvos de rede obtêm root |
| `SESSION_*` | ver acima | parâmetros da sessão automatizada |
| `DOCS_VENV` | `venvs/docs` | ambiente da documentação |
| `PROGSKA_GLIBC` | `2.17` | glibc mínima que o `progska_portable` garante (o sysroot do conda-forge) |
| `PROGSKA_SYSROOT_ENV` | `venvs/progska-sysroot` | ambiente com o sysroot e o compilador do conda |
| `PROGSKA_CONDA` | `mamba`/`conda` do `PATH` | quem cria o ambiente do sysroot |

## Receitas

```bash
# ambiente do zero
make repositories && make skarab_py27_venv && make casperfpga27_verify

# recompilar o progska neste host (o binário não é portável)
make progska_install

# documentar um design novo
make pipeline_doc FPG=pipelines/fpg/meu_design.fpg

# validar antes de encostar na placa
make pipeline_check

# ler a placa (somente leitura)
make pipeline_stats ARGS="--skarab 10.10.20.101"

# sessão completa, com o relatório em data/
make session

# adotar a reserva de DHCP de uma placa recém-chegada
make net_skarab_renew HOST=192.168.10.163

# site da documentação
make docs_serve
```
