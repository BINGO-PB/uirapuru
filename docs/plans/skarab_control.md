# Skarab Control — Plano de Implementação

> Documento de planejamento (mantido em português por decisão do autor do
> pedido). Código, nomes de símbolos e mensagens de commit seguem inglês,
> conforme convenção do repositório (`AGENTS.md`).
>
> Status: **Fases 1–7 entregues; Fase 8 em andamento — CI (jobs control/docs +
> smoke do wheel) ✅, ADR-0007 ✅, docs de operação + runbook de campo ✅,
> mkdocs build ✅ — restam peer review do runbook e validação em campo
> (Fase 8b, hardware: casperfpga py2.7 + SPEAD real na máquina da LAN)**.
> Revisão do autor incorporada (seção 4): pacote/CLI `uirapuru_control`,
> Python mínimo 3.11+ (distribuição inteira), persistência de estado +
> recuperação segura.

## 1. Contexto (brief original)

Aplicação **Python** que controla observações com o backend SKARAB do
radiotelescópio Uirapuru/BINGO, com base no fluxo de controle em
`Observations/Uirapuru_24h_31082026/skarab_control_flow.md`:

- Aplicação python baseada em `Observations/Uirapuru_24h_31082026/skarab_control_flow.md`
- Inicialmente CLI `typer`/`click` com configurações via TOML
- Roda aplicação em máquina da LAN via SSH com payload de configuração
- Aplicação principal mantém scheduler
- Aplicação principal recebe telemetria
- Aplicação principal cria outro processo para a aquisição de software
- Scheduler cuida do ciclo de vida da aquisição e do controlador da SKARAB
- Serviço de métricas é iniciado junto com o scheduler

## 2. Documentos de referência revisados

- `Observations/Uirapuru_24h_31082026/skarab_control_flow.md` — diagrama de
  sequência com os papéis (Usuário, Controller Server, Control Software,
  Skarab Controller, Scheduler, Configurator, Acquisition Software, Data
  Server, Monitor, Dashboard) e os fluxos de sucesso **e de falha**
  (configuração falha → aborta; perda de link/timeout de pacotes → stop
  forçado).
- `Observations/Uirapuru_24h_31082026/ObservationSpecification.md` — objetivo
  científico (First Light), cadeia do receptor e backend digital.
- `Observations/Uirapuru_24h_31082026/observation_metadata.json` e
  `refs/observation_metadata.json` — metadados de observação (Uirapuru e
  BINGO) aceitos por `bingo_sdhdf.factory.init_observation`.
- `.promps/todo.md` (BINGO_SDHDF repository) (§ Acquisition System e NEXT SPRINT) e
  `.promps/implementation_plan.md` (BINGO_SDHDF repository) (fases 11–13) — histórico e escopo das
  apps Uirapuru.
- `docs/adr/0005-acquisition-system.md` e `docs/adr/0006-sdhdf-next-sprint.md`
  — decisões de arquitetura das apps de aquisição.
- Código real: `uirapuru_acquire/` (controlador + fontes BRAM/SPEAD +
  transportes UDP/unix), `uirapuru_record/` (receptor → SDHDF chunked +
  catálogo), `uirapuru_orchestrator/` (coordena acquire+record),
  `src/bingo_operations/` (CLI typer + catálogo), `src/bingo_sdhdf/` (engine
  SDHDF), `AGENTS.md`, `pyproject.toml`.

## 3. Interpretação do fluxo e mapeamento de papéis

O diagrama de sequência separa dois planos:

- **Plano de controle** (o que esta aplicação implementa): Control Software,
  Scheduler, Configurator (orquestração da configuração), Monitor e o
  Controller Server (interface com o operador/dashboard).
- **Plano de dados/aquisição** (o que **já existe** e será reutilizado):
  Skarab Controller + Acquisition Software + Data Server =
  `uirapuru_acquire` + `uirapuru_record`/`uirapuru_orchestrator`, com a
  gravação SDHDF e o registro no catálogo `bingo_operations` no fechamento.

Leitura acordada dos bullets do brief:

| Brief (contexto) | Componente proposto |
|---|---|
| CLI `typer` + config TOML | `uirapuru_control.cli` (comando `uirapuru_control`) + `config.py` |
| Aplicação roda na máquina da LAN via SSH com payload de configuração | `ProcessLauncherPort` com adaptadores `LocalSubprocessLauncher` (mesma máquina) e `SshLauncher` (máquina da LAN); payload TOML/JSON serializado |
| Aplicação principal mantém scheduler | `application/scheduler.py` — caso de uso central |
| Scheduler cuida do ciclo de vida da aquisição e do controlador da SKARAB | máquina de estados em `domain/states.py` dirigindo configuração → aquisição → parada (e falhas) |
| Aplicação principal cria outro processo para a aquisição de software | launcher spawna `uirapuru_orchestrator`/`uirapuru_record` (AS+Data Server) |
| Aplicação principal recebe telemetria | `TelemetrySourcePort` + ingestão em `application/telemetry.py` |
| Serviço de métricas iniciado junto com o scheduler | `MetricsServerPort` + `adapters/http_metrics.py` (HTTP `GET /status`, polling do Dashboard) |

```mermaid
flowchart LR
    OP[Operador/Dashboard] -->|CLI skarabctl · HTTP polling| CTRL[Skarab Control<br/>plano de controle]
    subgraph CTRL[Skarab Control — máquina de controle]
        CLI[CLI typer] --> SCH[Scheduler]
        SCH --> ST[domain/ máquina de estados]
        SCH --> LC[Launcher local/ssh]
        SCH --> TM[Ingestão de telemetria]
        TM --> MON[Métricas HTTP /status]
    end
    LC -->|ssh + payload de configuração| AQ
    subgraph AQ[Máquina de aquisição — LAN, junto ao SKARAB]
        AC[uirapuru_acquire<br/>controlador/configurador SKARAB]
        OR[uirapuru_orchestrator] --> RC[uirapuru_record<br/>Data Server → SDHDF]
        RC --> CAT[bingo_operations<br/>catálogo]
    end
    AC -->|SPEAD/UDP ou unix| RC
    RC -.telemetria.-> TM
```

> Nota de topologia: em **modo local** (desenvolvimento/`--simulate`) o
> launcher roda os subprocessos na própria máquina; em **modo ssh** o Skarab
> Control (ou o processo de aquisição) roda na máquina da LAN, acessada com
> payload de configuração. Ambas as leituras do brief são cobertas pelo mesmo
> port.

## 4. Decisões de arquitetura e questões em aberto

- **D1 — Pacote novo em `src/`.** ✅ Revisado (LB: **PACOTE `uirapuru_control`**).
  Implementar como **`src/uirapuru_control/`**, empacotado na mesma
  distribuição `bingo-sdhdf` (adicionar `"src/uirapuru_control"` em
  `[tool.hatch.build.targets.wheel].packages`, `uirapuru_control` em
  `[tool.mypy].packages`, script
  `uirapuru_control = "uirapuru_control.cli.main:app"`). Arquitetura hexagonal
  (ADR-0001): `domain/` não importa adaptadores; `application/` depende só de
  `ports/`.
- **D2 — Integração explícita com as apps Uirapuru.** ✅ Revisado (LB:
  "integração sempre que possível"). Os papéis de Skarab
  Controller/Configurator/AS/Data Server **não** são reimplementados: são
  invocados como subprocessos (`uirapuru_orchestrator.py` etc.) atrás de
  ports. A Fase 6 formaliza o acoplamento operacional.
- **D3 — Launcher com dois modos** (`local`/`ssh`) selecionados por config,
  atrás de `ProcessLauncherPort`. SSH via binário do sistema (`ssh`/`scp`),
  sem dependência nova; `--check-remote`/`--dry-run` para validar sem rodar.
  ✅ Revisado (LB): aprovado.
- **D4 — Scheduler inicia o serviço de métricas junto** (mesma composição
  root), expondo HTTP com a biblioteca padrão (`http.server.
  ThreadingHTTPServer`) — sem dependência de framework web.
  ✅ Revisado (LB): aprovado.
- **D5 — Telemetria inicial por unix socket** (mesma máquina); no modo remoto
  o payload instrui o processo a reportar por canal configurável (unix/UDP),
  reaproveitando os transportes já existentes.
  ✅ Revisado (LB): aprovado.
- **D6 — CLI `typer` + config TOML validada com Pydantic** (padrão de
  `bingo_operations`). ✅ Revisado: **Python mínimo 3.11+** — a distribuição
  inteira sobe para `requires-python >= "3.11"` (CI 3.11–3.13) e usa
  `tomllib` nativo (sem fallback `tomli`).

Questões **resolvidas na revisão (LB)**:
1. **Nome do executável/pacote:** `uirapuru_control` (pacote
   `src/uirapuru_control`, import `uirapuru_control`).
2. **Python mínimo:** 3.11+ — distribuição inteira em `>=3.11` (CI 3.11–3.13),
   `tomllib` nativo.
3. **Persistência de estado:** sim — persistência + **recuperação segura**
   (safe recovery) de observações interrompidas; detalhado na Fase 7.
4. **Monitor HTTP:** evolui no futuro (stdlib hoje); sem decisão sobre
   FastAPI/outro ainda.

## 5. Plano linear de implementação (fases com validação)

As fases são **lineares**: cada uma tem pré-requisito, entregas e um **gate
de validação** (critérios de saída) antes de seguir. Nada da fase N começa
antes do gate da fase N−1 estar verde.

---

### Fase 1 — Fundação: pacote, configuração e CLI esqueleto

**Pré-requisito:** decisões D1/D6 e questões 1–2 **resolvidas** (pacote
`uirapuru_control`, Python 3.11+). ✅

**Entregas:**
- `src/uirapuru_control/` com estrutura hexagonal e docstrings de módulo no
  padrão do `AGENTS.md` §2 (caminho relativo + `# BINGO Collaboration`).
- `config.py` — seções tipadas (Pydantic, `frozen=True`): `control`,
  `scheduler`, `launcher`, `metrics`, `telemetry`; loader TOML (`tomllib`
  nativo, Python ≥ 3.11) + merge defaults → arquivo → CLI.
- `cli/main.py` — app `typer` `uirapuru_control` com `run` (esqueleto),
  `--config`, `--check-remote` (reservado), `status` (reservado); exemplo TOML
  em `examples/uirapuru_control.toml`.
- `pyproject.toml` — wheel packages (+`src/uirapuru_control`),
  `[project.scripts]`, `[tool.mypy]`, per-file `B008` para `cli/main.py`,
  `requires-python >= "3.11"`; `.github/workflows/ci.yml` — matriz 3.11–3.13
  (remove 3.10).
- `tests/control/unit/test_control_config.py`,
  `tests/control/unit/test_control_cli.py` (basenames únicos — colisão de
  basename com `tests/acquire/test_config.py`/`tests/operations/test_cli.py`).

**Validação (gate da Fase 1):** — ✅ gate verde em 2026-09-04
- [x] `ruff check .` e `ruff format --check .` limpos com o novo código.
- [x] `mypy src` (strict) sem erros (novo pacote incluído).
- [x] `pytest tests/control` verde; `pre-commit run --all-files` verde
      (hook `check-module-header` cobrindo `src/` e `tests/`).
- [x] `python -m build` gera wheel **contendo** `uirapuru_control`; smoke:
      `uirapuru_control --help` e `uirapuru_control run --config
      examples/uirapuru_control.toml --dry-run` imprimem a config resolvida.
- [x] Merge de config verificado por teste (defaults < arquivo < CLI).

---

### Fase 2 — Domínio: modelos e máquina de estados do ciclo de vida

**Pré-requisito:** Fase 1 (gate verde).

**Entregas:**
- `domain/states.py` — `ControlState` (enum) + transições válidas derivadas do
  fluxo: `IDLE → CONFIGURING → CONFIGURED → ACQUIRING → STOPPING →
  COMPLETED`; ramos de falha: `CONFIGURING → ABORTED` (fpg inválido /
  registrador não responde), `ACQUIRING → STOPPING` forçado (perda de link /
  timeout de pacotes) e `ERROR`. `TransitionError` para transições ilegais.
- `domain/models.py` — Pydantic `frozen`: `ObservationRequest` (parâmetros da
  observação no formato de `observation_metadata.json` + agenda), `AcquisitionSpec`
  (payload efetivo para o processo de aquisição), `TelemetrySample`
  (frames, taxa, drops, estado do link, UTC, estado do AS), `MetricsSnapshot`
  (acumulado), `ObservationResult`.
- `domain/schedule.py` — agenda simples (lista ordenada de
  `ObservationRequest` com duração/UTC) ou delegada ao scheduler na Fase 3.
- Garantia arquitetural: `domain/` não importa `adapters/` (teste de
  arquitetura simples ou revisão por grep).

**Validação (gate da Fase 2):** — ✅ gate verde em 2026-09-04
- [x] Testes de transição: **todas** as arestas válidas e inválidas da
      máquina de estados, incluindo os dois ramos de falha do diagrama.
- [x] `ObservationRequest` válido a partir de um JSON/TOML de exemplo
      (espelho Uirapuru) e rejeição de payloads inválidos (Pydantic).
- [x] Serialização `ObservationRequest → AcquisitionSpec` → payload de volta
      (round-trip) com campos obrigatórios preservados.
- [x] Rastreabilidade: cada aresta do `skarab_control_flow.md` mapeada para
      pelo menos um teste (tabela na seção 6).
- [x] `domain/` sem imports de `adapters/` (grep falha intencionalmente).

---

### Fase 3 — Scheduler: ciclo de vida da aquisição e do controlador

**Pré-requisito:** Fase 2 (gate verde).

**Entregas:**
- `ports/launcher.py` — `ProcessLauncherPort` (spawn, stop graceful/forçado,
  poll de status, código de saída).
- `ports/telemetry.py` — `TelemetrySourcePort` (iniciar/receber/parar) e
  `TelemetrySinkPort` (acumulador).
- `ports/clock.py` — `ClockPort` (tempo determinístico em teste).
- `application/scheduler.py` — `Scheduler`: aplica a máquina de estados da
  Fase 2, agenda a observação, comanda a configuração do controlador SKARAB
  (via port), inicia o processo de aquisição, observa telemetria, decide
  parada normal, stop forçado por perda de link e aborto por falha de
  configuração; produz `ObservationResult`.
- Fakes de teste (launcher, telemetria, clock) — **nenhum** I/O real aqui.

**Validação (gate da Fase 3):** — ✅ gate verde em 2026-09-04
- [x] Ciclo feliz com fakes: schedule → configurar → adquirir → stop →
      `COMPLETED`.
- [x] Falha de configuração → `ABORTED` sem iniciar aquisição.
- [x] Perda de link/timeout durante aquisição → stop forçado + resultado de
      erro, sem travar.
- [x] Idempotência: start/stop duplos não corrompem o estado; shutdown
      ordenado.
- [x] Scheduler não referencia adaptadores concretos (injeção por
      composição root); teste com fakes prova dependência só de ports.

---

### Fase 4 — Telemetria e serviço de métricas (Monitor)

**Pré-requisito:** Fase 3 (gate verde).

**Entregas:**
- `ports/metrics.py` — `MetricsStorePort` (registrar/ler snapshot) e
  `MetricsServerPort` (start/stop/serve).
- `application/metrics.py` — ingestão de `TelemetrySample` e agregação
  (contadores, janela de taxa de frames, drops, último erro, estado).
- `application/telemetry.py` — laço que consome `TelemetrySourcePort` e grava
  no `MetricsStore`.
- `adapters/http_metrics.py` — `ThreadingHTTPServer` com `GET /status` (JSON:
  estado + telemetria acumulada) e `GET /health`.
- `adapters/unix_telemetry.py` — servidor de datagramas AF_UNIX que entrega
  `TelemetrySample` (mesma máquina; formato a alinhar com `frame.py`).
- Composição root: o mesmo `factory`/CLI inicia **scheduler + métricas juntos**
  (D4) e para ambos no shutdown.

**Validação (gate da Fase 4):** — ✅ gate verde em 2026-09-04
- [x] Integration: scheduler + AS fake em thread, N amostras de telemetria →
      `GET /status` retorna JSON com estado e métricas esperadas; `/health`
      → 200.
- [x] Acumulação correta: contadores e taxa dentro de janela após sequência
      de amostras (teste com `ClockPort` fake).
- [x] Shutdown limpo: parar o scheduler derruba o servidor HTTP sem
      exceções/porta presa.
- [x] Servidor de telemetria unix: envio → recepção → `TelemetrySample`
      decodificado (round-trip).

---

### Fase 5 — Launcher: processo local e remoto via SSH (payload de configuração)

**Pré-requisito:** Fase 3 (gate verde).

**Entregas:**
- `application/launch.py` — monta o **payload de configuração** (TOML) a
  partir de `ObservationRequest`/`AcquisitionSpec`, nas seções já entendidas
  pelas apps Uirapuru (`acquire`, `record`, `orchestrator` — ver
  `uirapuru_acquire/config.py` e `uirapuru_record/config.py`) + metadados
  SDHDF (`observation_metadata.json`) + `db_url` do catálogo.
- `adapters/local_launcher.py` — spawn de subprocesso local (ex.:
  `uirapuru_orchestrator.py`), captura de saída/telemetria, `terminate`/
  `kill`, poll de status.
- `adapters/ssh_launcher.py` — executa o comando na máquina da LAN via
  `ssh` do sistema, transfere o payload (`scp` ou stdin), `stop` remoto via
  `ssh ... kill`, poll remoto; config `[launcher]` (host, usuário, chave,
  caminhos remotos, python do acquire py2.7).
- `--check-remote` e `--dry-run` no CLI (gera payload e valida conectividade/
  binários sem iniciar aquisição).

**Validação (gate da Fase 5):** — ✅ mecânica (payload + launcher local +
SSH check); E2E `uirapuru_orchestrator --simulate` e spawn remoto → Fase 6
- [x] Unit: payload gerado é compatível — round-trip com o parser de config
      das apps Uirapuru (campos das seções corretos).
- [x] Integration local: mecânica do launcher validada com subprocesso real
      (`spawn_command`: poll/stop/kill e código de saída). E2E
      `uirapuru_orchestrator --simulate` (derrubada ordenada) fica na Fase 6.
- [x] SSH: `check()` com gate (`skipif` sem `ssh localhost`) + host
      inalcançável falha limpo; `spawn` remoto é stub até a Fase 6.
- [x] Falhas: host inalcançável e crash do processo → estados consistentes
      (coberto também pelo scheduler da Fase 3).

---

### Fase 6 — Integração com as apps Uirapuru (controlador + aquisição)

**Pré-requisito:** Fases 4 e 5 (gates verdes).

**Entregas:**
- Mapa de execução: quais binários e flags o scheduler/launcher usam por modo:
  `--simulate`, `--mode bram|spead`, `--transport udp|unix`,
  `--unix-socket`, `--flush-interval`, `--compression`, `--nchannels`,
  `--beams/--bands`, `--metadata`, `--output`, `--db-url` (conforme
  `uirapuru_*` reais).
- (Se necessário) modo `--configure-only` no `uirapuru_acquire`
  (py2.7-safe): conectar, carregar fpg, aplicar `--init`, reportar
  status/propriedades e sair — para o scheduler separar **configurar** de
  **adquirir** como no diagrama; caso contrário, usar o fluxo completo do
  orchestrator como AS.
- Ligação do controlador SKARAB remoto (`casperfpga`/conda py2.7) ao fluxo de
  configuração do scheduler via launcher ssh.
- `tests/control/integration/test_e2e_simulate.py` — pipeline completo em
  loopback sem hardware: Skarab Control → `uirapuru_orchestrator --simulate`
  → SDHDF + history por chunk + catálogo + telemetria no Monitor.

**Validação (gate da Fase 6):** — ✅ gate verde em 2026-09-04 (loopback).
O spawn remoto SSH real (máquina da LAN com checkout do repo + hardware)
é exercitável mas exige infraestrutura de campo → Fase 8b.
- [x] E2E simulate verde (espelha `tests/orchestrator`): observação
      `COMPLETED`; arquivo SDHDF gerado **valida contra `bingo-1.0`**
      (`bingo_sdhdf.factory.validate_sdhdf`).
- [x] Registro no catálogo (SQLite) com produto fechado no `close`.
- [x] `metadata/history` com linha por chunk (flush interval) e telemetria
      chegando ao `GET /status` durante a execução.
- [x] Aborto por falha de configuração simulado → `ABORTED` e nenhum arquivo
      órfão de dados.
- [x] Fluxos `bram` e `spead` exercitados ao menos em smoke (simulate) com
      transportes `udp` e `unix`.

---

### Fase 7 — Operação e robustez (daemon, sinais, supervisão)

**Pré-requisito:** Fase 6 (gate verde).

**Entregas:**
- Daemon/background e logging (reaproveitando os padrões de
  `uirapuru_acquire/daemon.py` e `logger.py`): stdout + arquivo em diretório
  configurável; PID file.
- Tratamento de `SIGTERM`/`SIGINT` no scheduler: shutdown ordenado (para AS →
  fecha servidor HTTP → persiste estado).
- Supervisão opcional do AS: restart com backoff em queda não-grave
  (configurável) e escalada para `ERROR`; timeouts de conexão (ssh/unix).
- Persistência mínima de estado para `uirapuru_control status` com
  **recuperação segura** (safe recovery) de observações interrompidas
  (questão 3 da seção 4).

**Validação (gate da Fase 7):** — ✅ gate verde em 2026-09-05.
- [x] Teste de sinal: enviar `SIGTERM` ao processo sob teste → parada
      ordenada, código de saída 0, sem processos órfãos.
- [x] Crash do AS (matar subprocesso) → scheduler detecta e aplica a política
      (restart com backoff ou aborto), sem estado inconsistente.
- [x] Timeouts: conexão ssh/unix lenta ou ausente → erro em tempo
      configurável (não pendura).
- [x] `uirapuru_control status` reflete o último estado após restart e, em
      caso de interrupção, permite **recovery seguro** (retomar ou abortar de
      forma consistente).
- [x] Logs em arquivo com rotação básica e sem f-strings em chamada de log
      (regra `G` do ruff).

---

### Fase 8 — CI/CD, documentação e validação em hardware (campo)

**Pré-requisito:** Fase 7 (gate verde).

**Entregas:**
- CI: job/etapa para `tests/control` no `.github/workflows/ci.yml`
  (lint + mypy + pytest já cobrem `src/`; garantir cobertura explícita) e
  atualização do `addopts` de cobertura no `pyproject.toml`, se desejado.
- ADR-0007 (controle de observações/Skarab Control): papéis, topologia
  local/ssh, decisões D1–D6.
- Documentação de operação (em `docs/`): quickstart `uirapuru_control`,
  exemplos de TOML/payload, runbook de observação, checklist pré-hardware.
- Runbook de **validação em campo** (Fase 8b) usando SKARAB real:
  `casperfpga` no env conda py2.7 (pendência ADR-0005), SPEAD real (`spead2`),
  latências SSH/UDP, checklist de aceite de First Light.

**Validação (gate da Fase 8):** — itens locais ✅ em 2026-09-05; peer review
e validação em campo permanecem abertos (Fase 8b, hardware).
- [x] CI: job explícito `control` (`pytest tests/control`) + job `docs`
      (`mkdocs build`) no `.github/workflows/ci.yml`; `tests/control` já roda
      na matriz 3.11–3.13 do job `test`. `python -m build` + smoke do wheel
      com `uirapuru_control` instalado (--help + dry-run + import factory)
      validados localmente e adicionados ao `.github/workflows/release.yml`.
- [x] `mkdocs build` ok com o ADR-0007 e os guias novos (control-quickstart,
      field-validation, seção de API `uirapuru_control`).
- [ ] Runbook revisado por pelo menos um membro da colaboração (peer review).
- [ ] Campo: checklist de aceite executado numa sessão de observação real
      (só então fechar a fase; itens de hardware fora do ambiente de dev
      ficam marcados `⬜` como nas fases 11–13 do plano principal).

---

## 6. Rastreabilidade (brief → fase)

| Brief | Fase principal | Validação-chave |
|---|---|---|
| CLI typer + config TOML | 1 | `--help`, merge de config testado |
| Roda na LAN via SSH com payload | 5 | `--check-remote`, `SshLauncher` (gated) |
| Aplicação mantém scheduler | 3 | fakes + ciclos feliz/falha |
| Recebe telemetria | 4 | ingestão → `GET /status` |
| Cria processo da aquisição | 3 + 5 | launcher local/ssh + E2E |
| Scheduler cuida do ciclo de vida (aq. + controlador) | 2 + 3 | máquina de estados + transições de falha |
| Métricas iniciadas com o scheduler | 4 | composição root + shutdown |

Arestas do `skarab_control_flow.md` → testes: configurar ok (F3), config
falha → aborta (F2/F3), link ok (F4), perda de link → stop forçado (F3),
parada normal → `COMPLETED` (F3), polling `GET /status` (F4/F6).

## 7. Estratégia de testes e qualidade

| Nível | Foco | Fase |
|---|---|---|
| Unit | config, máquina de estados, métricas, payload | 1–5 |
| Integration | HTTP/monitor, launcher local, telemetria unix | 4–5 |
| E2E | `--simulate` completo → SDHDF válido + catálogo + monitor | 6 |
| Operação | sinais, crash/restart, timeouts | 7 |
| Campo | SKARAB real (casperfpga py2.7, SPEAD) | 8b |

Gates de qualidade sempre: `ruff check/format`, `mypy src` (strict),
`pytest tests/control`, `pre-commit run --all-files`, docstring de módulo no
padrão `AGENTS.md` §2, sem f-strings em logging (regra `G`).

## 8. Riscos e mitigações

- **Ambiguidade topológica (local vs. ssh).** Mitigação: port de launcher com
  dois adaptadores (D3); testes locais + ssh gated.
- **Dependência de hardware (casperfpga py2.7, SPEAD real).** Mitigação: toda
  a lógica testável sem hardware via `--simulate`/fakes (padrão das fases
  12–13); campo fica na Fase 8b com runbook.
- **Acoplamento às apps Uirapuru (CLIs de script).** Mitigação: invocação
  sempre atrás de ports; flags centralizadas no `application/launch.py` com
  testes de round-trip do payload.
- **Drift entre payload e flags das apps.** Mitigação: teste de compatibilidade
  que reusa os parsers reais (`load_config`) das apps.
- **Porta/estado preso em servidor HTTP.** Mitigação: shutdown ordenado no
  scheduler (F4/F7) com teste de porta liberada.

## 9. Próximos passos imediatos

1. ✅ Revisão feita: interpretação (seção 3) e decisões D1–D6 confirmadas com
   o autor (seção 4); questões 1–4 resolvidas.
2. ✅ Nome `uirapuru_control`; Python mínimo 3.11+ (distribuição inteira).
3. ✅ **Fases 1–4 entregues** (gates verdes). ✅ **Fase 5 entregue**
   (`application/launch.py` payload + `local_launcher.py` + `ssh_launcher.py`
   check + CLI `check-remote`). 🚧 **Fase 6 em andamento** — config
   unificada `observation.toml` entregue (`domain/plan.py` + exemplo +
   mapeamento; 345 testes). Sequência: dashboard/telemetria de sistema,
   E2E `uirapuru_orchestrator --simulate` e spawn remoto SSH.
4. Manter este documento atualizado conforme cada gate fecha (marcar ✔).
