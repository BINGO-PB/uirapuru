# Relatório — Ecossistema SDHDF + Uirapuru + uirapuru_control (2026-09-04)

> **Retrato de 2026-09-04** — este documento descreve o workspace **daquela
> data** e está vencido em vários pontos. Desde então: o engine SDHDF saiu deste
> repositório (vive no [`BINGO_SDHDF`](https://github.com/BINGO-PB/BINGO_SDHDF),
> standalone) e o catálogo virou `uirapuru_catalog`; `uirapuru_acquire` e
> `uirapuru_record` deixaram de ser "esqueleto testável; hardware pendente" e já
> gravaram SDHDF de **placa real** (ver
> [`bingo02-field-deployment.md`](bingo02-field-deployment.md) §3.2 e §3.3); e o
> receptor SPEAD real existe, em `uirapuru_acquire/receiver/spead_packets.py`, e
> **não** usa `spead2` (o docstring do módulo diz por quê). O estado vivo está em
> [`todo.md`](../../todo.md) e no plano de campo, não aqui.
>
> Documento de acompanhamento (português). Mostra a estrutura e as
> funcionalidades de cada subsistema do workspace e o estado de cada um
> (funcional × stub × pendente de hardware/CI). Fases do controle:
> `docs/plans/skarab_control.md` (entregues 1–7 em loopback); roadmap principal:
> `.promps/implementation_plan.md` (BINGO_SDHDF repository).

## 1. Visão geral do ecossistema

| Subsistema | Papel no fluxo | Onde | Python | Status |
|---|---|---|---|---|
| `bingo_sdhdf` (engine) | formato SDHDF v4.0/BINGO (leitura/escrita/validação) | `src/bingo_sdhdf/` | ≥ 3.11 | ✅ funcional (fases 0–9 entregues) |
| `bingo_operations` | catálogo/registro de observações e produtos | `src/bingo_operations/` | ≥ 3.11 | ✅ entrega inicial (fase 11) |
| `uirapuru_acquire` | Skarab Controller/Configurator + fonte de dados | `uirapuru_acquire/` | py2.7+py3 | ✅ esqueleto testável; hardware pendente |
| `uirapuru_record` | Acquisition Software/Data Server → SDHDF | `uirapuru_record/` | ≥ 3.12 | ✅ esqueleto testável; hardware pendente |
| `uirapuru_orchestrator` | coordena acquire + record | `uirapuru_orchestrator/` | ≥ 3.12 | ✅ E2E simulate |
| `uirapuru_control` | plano de controle (scheduler/monitor/launcher) | `src/uirapuru_control/` | ≥ 3.11 | ✅ fases 1–7 + F8 docs/CI; campo (F8b) ⬜ |

Mapa do fluxo (`Observations/.../skarab_control_flow.md`):
**Control Software/Scheduler/Monitor = `uirapuru_control`** ·
**Skarab Controller/Configurator = `uirapuru_acquire` (remoto/LAN)** ·
**Acquisition Software + Data Server = `uirapuru_record`/`uirapuru_orchestrator`** ·
**persistência SDHDF = `bingo_sdhdf`** · **registro de produtos = `bingo_operations`**.

## 2. `bingo_sdhdf` — funcionalidades do engine (✅ funcional)

Engine schema-driven e hexagonal (`domain/` não importa adaptadores;
`application/` depende só de `ports/`). Estrutura: `domain/` (schema_model,
data_model), `application/` (create, history, libraries, observations, rows,
sdhdf, validate, visualize), `ports/` (schema_repository, storage, history),
`adapters/` (hdf5_h5py, json_schema, netcdf4), `factory.py` (composition root).

- **Esquema como fonte de verdade:** `schemas/sdhdf_v4.0.json` (4.0) e
  `schemas/bingo_sdhdf_v1.0.json` (`bingo-1.0`), gerados pelos `tools/`;
  registro por versão via `SchemaRepositoryPort`/`JsonSchemaRepository`.
- **Leitura/escrita HDF5 (h5py):** árvore de domínio com datasets **lazy**;
  escrita fiel (atributos `(description, unit, default)`, dimension scales/
  labels); round-trip contra `refs/sdhdf_template_v4.0.hdf`.
- **Criação e inicialização:** `create_sdhdf` e `init_observation`
  (metadados de `refs/observation_metadata.json` + fatos do sistema
  `collect_system_info`).
- **Validação e inspeção:** `validate_sdhdf` (relatório de erros/avisos,
  enums) e `visualize_sdhdf` (árvore de metadados).
- **Proveniência/história:** `record_history`/`record_software_version` e
  consultas (`query_history`, ...) em `metadata/history`.
- **Compressão e paralelismo:** gzip/bitshuffle; escrita paralela best-effort
  (mpio via `make env-mpi`).
- **Exportação:** netCDF4 opcional (`export_netcdf`).
- **Linha legada:** `sdhdf_27/` (frozen, py2.7) interoperável no nível do
  arquivo (round-trip em CI dentro de container py2.7).
- **Qualidade:** pytest (unit/integration/performance/legacy), cobertura ~99%,
  ruff/mypy/pre-commit, wheel empacota os schemas.
- ⬜ Pendência: fase 10 — validação com dados BINGO reais e rollout.

## 3. `bingo_operations` — funcionalidades (✅ entrega inicial)

Aplicação desacoplada com CLI `bingooperations` (typer) e catálogo sqlmodel
(SQLite p/ dev/teste; PostgreSQL opcional via extra `db`).

- `bingooperations run --folder <obs> --output <arquivo>` — cria SDHDF vazio a
  partir da pasta de settings; preenche `ALT`/`AZ` por feixe, `UTC_END`
  automático; **hashes SHA-256** de `BITSTREAM`/`DIAGRAM_FILE`; registra a
  observação e seus produtos no catálogo **no fechamento do arquivo**.
- `bingooperations users add` / `whoami` — registro/autorização por identidade
  do usuário do SO (PBKDF2-SHA256), sem auto-registro.
- Estrutura: `application/` (run, hashing), `ports/` (registry, identity,
  sdhdf), `adapters/` (postgres, env, identity, sdhdf), `factory.py`,
  `settings.py`.
- ✅ Testes em `tests/operations/` (SQLite, run E2E, CLI).
- ⬜ Pendências (fase 11): serviço PostgreSQL descartável no CI, política de
  reabertura de produto, connection pooling, GUI e o consumidor do laço de
  aquisição (papel hoje exercido pelo `uirapuru_record`/controle).

## 4. Apps Uirapuru — funcionalidades (✅ esqueleto; hardware pendente)

### `uirapuru_acquire` (Skarab Controller/Configurator + fonte) — py2.7+py3
- CLI `uirapuru_acquire.py` + TOML; `--daemon`; logger stdout + `/var/log/uirapuru`;
  status/propriedades com ANSI.
- Conecta SKARAB (`casperfpga` real ou `--simulate`), **carrega FPG**, aplica
  valores iniciais (registradores via `--init KEY=VALUE`), reporta status.
- Fontes de dados: **BRAM** (`read_bram_frame`, espelho do tutorial PERALEX/
  `uirapuru_decimation8_1k.py`) ou **SPEAD** (CASPER; parser real pendente).
- Transportes: **UDP** (buffer grande) ou **Unix socket** (mesma máquina).
- Estrutura: `application/` (acquire, factory DI `build_pipeline`),
  `adapters/` (casperfpga_adapter, fake_skarab, bram_source, spead_receiver,
  udp_stream_server, unix_stream_server), `config.py`, `frame.py`, `daemon.py`.
- ⬜ Pendência: env conda py2.7 + `casperfpga`, SPEAD real (`spead2`), validação
  em hardware.

### `uirapuru_record` (Acquisition Software/Data Server) — ≥ 3.12
- CLI `uirapuru_record.py` + TOML; recebe stream **UDP** ou **Unix socket**
  (`UdpStreamReceiver`/`UnixStreamReceiver`).
- **Grava SDHDF** via `SdhdfRecordSink` (chunked, `--flush-interval`,
  `--compression gzip`, `--nchannels/--beams/--bands`); linha em
  `metadata/history` por chunk.
- No fechamento: **registra a observação e o produto** no catálogo
  `bingo_operations` (`--db-url`).
- Estrutura: `ports/` (receiver, sink), `adapters/` (udp_receiver,
  unix_receiver, sdhdf_writer), `application/record.py`.

### `uirapuru_orchestrator` (coordenação) — ≥ 3.12
- Inicia `uirapuru_record` + `uirapuru_acquire` como subprocessos na mesma
  máquina, repassando `--simulate/--mode/--transport/--unix-socket/
  --flush-interval/--compression/--db-url`; faz stop na ordem (recorder
  encerra após o controller parar).
- ✅ E2E `--simulate` produz SDHDF válido (`bingo-1.0`) + entrada de catálogo.

## 5. `uirapuru_control` — estrutura atual (fases 1–7)

```
src/uirapuru_control/
├── __init__.py / config.py       FUNCIONAL (versão; Pydantic+TOML; pid_file)
├── factory.py                   FUNCIONAL (composition root; logger+state+restart)
├── cli/main.py                  FUNCIONAL (run real c/ sinais/daemon/recovery; status real)
├── domain/  states|models|schedule|plan  FUNCIONAL
├── application/ scheduler|metrics|launch|system_telemetry FUNCIONAL
│               (scheduler: restart/backoff + persistência por transição)
├── ports/   controller|launcher|telemetry|clock|metrics|system_*|state FUNCIONAL
└── adapters/ system_clock|http_metrics|unix_telemetry|local_launcher|ssh_launcher|
              simulated_controller|json_state|logger|daemon|system_probe|... FUNCIONAL
              (ssh spawn real via ssh; hardware casperfpga -> F8b)
tests/control/  unit/ + integration/  136 testes (E2E simulate + serviço SIGTERM)
examples/       uirapuru_control.toml, observation_request.json, observation.toml
```

## 6. `uirapuru_control` — status funcional × stub

| Módulo | Status | Funcionalidade | Pendência |
|---|---|---|---|
| `domain/*` (states/models/schedule) | ✅ | máquina de estados do fluxo; `ObservationRequest`/`AcquisitionSpec`/telemetria; agenda | — |
| `application/scheduler.py` | ✅ | ciclo de vida (config→adquirir→parar; link loss→ABORTED; crash→ERROR); supervisão (restart/backoff → ERROR); persistência por transição | — |
| `application/metrics.py` | ✅ | agregação (totais + janela) | — |
| `application/launch.py` | ✅ | spec→seções acquire/record, TOML, `build_record_args`, `build_orchestrator_args`, `build_observation_metadata` | — |
| `ports/*` (8, incl. state) | ✅ | contratos | — |
| `factory.py` (composition root) | ✅ | local→`OrchestratorLocalLauncher`; ssh→`SshLauncher`; scheduler+métricas+state+log+restart juntos | — |
| `adapters/http_metrics.py` | ✅ | `GET /status` + `/health`, shutdown limpo | — |
| `adapters/unix_telemetry.py` | ✅ | AF_UNIX + cod/dec `TelemetrySample`; poll imune a `InterruptedError` (sinais) | produtor real (F8b) |
| `adapters/local_launcher.py` | ✅ | spawn local (`uirapuru_record`) + `OrchestratorLocalLauncher` (orchestrator simulate) | — |
| `adapters/ssh_launcher.py` | ✅ | `check()`; `build_remote_command` + `spawn` (push metadata + nohup remoto) + `RemoteSshProcess`; timeouts configuráveis | testar contra máquina da LAN (F8b) |
| `adapters/simulated_controller.py` | ✅ | `SimulatedSkarabController` (fpg presente→True) p/ E2E loopback | hardware (F8b) |
| `adapters/json_state.py` / `logger.py` / `daemon.py` | ✅ | persistência atômica JSON; logging stdout+arquivo rotativo; daemonize + PID file | — |
| `cli run --dry-run` / `check-remote` | ✅ | config resolvida; valida alvo ssh/local | — |
| `cli run` (real) | ✅ | `--plan` → composition root; `--daemon`/`--pid-file`; SIGTERM/SIGINT shutdown ordenado; guard instância única; recovery de sessão interrompida | — |
| `cli status` | ✅ | lê `state_path`; estado terminal imprimido (exit 0); interrompido → exit 1 + `--abort` consistente | — |
| controlador casperfpga real | ⛔ ausente | — (testes usam fake/simulado) | F8b (hardware) |
| E2E `uirapuru_orchestrator --simulate` | ✅ | `tests/control/integration/test_e2e_simulate.py` (COMPLETED + SDHDF válido + catálogo + history/chunk + /status + aborto + matrix bram/spead×udp/unix) | — |
| Serviço/sinais | ✅ | `tests/control/integration/test_control_service.py` (SIGTERM → exit 0, sem órfãos, status pós-restart) | — |

## 7. Integração (como o controle consome SDHDF/Uirapuru)

| Necessidade do `uirapuru_control` | Fornecido por |
|---|---|
| FPG + registradores do SKARAB (`SkarabConfig`) | contrato `SkarabControllerPort`; executado pelo `uirapuru_acquire` (LAN) — espelho dos registradores de `uirapuru_decimation8_1k.py` |
| Spawn da aquisição (`AcquisitionSpec`) | `local_launcher`→`uirapuru_record`/`orquestrador`; payload em seções `acquire`/`record` (compatível com os parsers TOML das apps) |
| Telemetria | `TelemetrySourcePort`; `UnixTelemetrySource` (mesma máquina) alinhado ao transporte unix das apps |
| Métricas/Dashboard | `MetricsStorePort` + `HttpMetricsServer` (`/status`, polling) |
| Produto SDHDF final | `bingo_sdhdf` (via `uirapuru_record`); catálogo via `bingo_operations` no fechamento |

## 8. Resumo consolidado do ecossistema

- ✅ **Funcional e testado:** engine SDHDF (fases 0–9), `bingo_operations`
  (entrega inicial), apps Uirapuru (esqueleto/E2E simulate), `uirapuru_control`
  (fases 1–7; scheduler com supervisão/persistência, factory, CLI `run` real
  com sinais/daemon/recovery, `status` real, E2E simulate + serviço SIGTERM).
- 📘 **Documentação/CI (Fase 8):** ADR-0007 (Skarab Control); guias de
  operação ([control-plane-quickstart](../howtos/control-plane-quickstart.md)) e
  runbook de campo ([field-validation](../howtos/field-validation.md));
  seção de API `uirapuru_control` no mkdocstrings; jobs `control` e `docs` no
  CI; smoke do wheel com `uirapuru_control` no release. `mkdocs build` e
  `python -m build` + wheel-smoke validados localmente.
- ⚠️ **Pendente (Fase 8b — campo):** peer review do runbook e a validação em
  hardware (máquina da LAN com checkout + `casperfpga` py2.7 + SPEAD real),
  além das pendências do engine (fase 10) e de `bingo_operations`.
- **Qualidade geral:** suíte completa com **385 testes**; ruff, mypy strict
  (80 files), pre-commit verdes; cobertura do engine ~99%.

## 9. Definições para integração

- `observation.toml` é fonte unificada de configurações.
    - seção `[hosts]`define:
        - `[hosts.skarab_controller]`: IP da máquina que roda o controlador.
```toml
[hosts.skarab_controller]
ip = "192.168.10.1"
user = "bingo"
protocol = "ssh | local"
telemetry_port = "1234"

    [devices]
        [devices.skarab_01]
        MAC = "00:0a:35:00:00"
        control_port = "serial | 1Gbs | 40 Gbs"
        data_port = "1 Gbs | 40 GBs"
        bitstream = "/path/to/bitstream.fpg"
        controller_software = "/path/to/software"
            [controller_parameters]
            ...
        docker = "True | False"

[hosts.monitor]
ip = "127.0.0.1"
tcp_bind = "8123"
tcp_listen = "8321"

[hosts.scheduler]

[observation]

[observation.01]
    start_date =
    duration =
    end_date =
    name =
    description =


        [observation.mezannine.01]
        decimation =
        integration =
        n_fft =

        [observation.channels]
            [observation.channels.01]
            [observation.channels.02]
            [observation.channels.03]
            [observation.channels.04]

        [observation.mezannine.01]
        decimation =
        integration =
        n_fft =

        [observation.channels]
            [observation.channels.01]
            [observation.channels.02]
            [observation.channels.03]
            [observation.channels.04]



```

1. user set the parameter for a series of observations in uirapuru_controller
2. Application parses configuration and handle connection with scheduler, monitor and skarab_controller, delivering necessary payload and running application which configures the skarab and starts the acquisition.
3. Uirapuru_controller serves dashboard, collects telemetry for disk usage, mem, cpu, traffic.
4. Skarab controller sends telemetry to uirapuru_controller.
5. Skarab send data stream with UDP/spead2 to data server.
6. Data server sends data to disk and sends telemetry, by using sdhdf.


Scenarios:
- A
    1. Skarab + Uirapuru_controll==Data server + skarab_controller in 1G LAN
    2. Skarab + Data server in 40 G Lan
    3. Uirapuru_control Ubuntu 24.04 + skarab_controller 16.04

- B
    1. Skarab + Uirapuru_controll==Data server + skarab_controller in 1G LAN
    2. Skarab + Data server in 40 G Lan
    3. Uirapuru_control Ubuntu 24.04 + skarab_controller 16.04 as docker running on Ubuntu 24.04

### 9.1 Forma canônica adotada (implementada, Fase 6-config)

- **Arquivo:** `examples/observation.toml` — fonte unificada da sessão.
  Estrutura: `[hosts.skarab_controller]` (ip/user/protocol ssh|local/
  telemetry_port), `[hosts.monitor]` (ip/tcp_bind/tcp_listen),
  `[hosts.scheduler]`, `[devices.<nome>]` (mac, control_port, data_port,
  bitstream, controller_software, docker, `[controller_parameters]` com os
  registradores) e uma série de `[[observations]]`, cada uma com `id`,
  `name`, `start_date`, `duration_s`, `end_date`, `description`,
  `[observations.mezzanine]` (decimation/integration/n_fft) e
  `[[observations.channels]]`.
- **Parser/domínio:** `src/uirapuru_control/domain/plan.py` —
  `ObservationPlan`/`Hosts`/`SkarabDevice`/`Observation`/`Mezzanine`/`Channel`
  (Pydantic frozen, `extra=forbid`), `load_observation_plan(path)` /
  `parse_observation_plan(dict)` (rejeita chaves desconhecidas no topo) e
  `build_observation_requests(plan) -> list[ObservationRequest]` (FPG +
  registradores do device vão p/ `request.skarab`; contexto host/device/
  mezzanine/channels em `metadata`).
- **Decisões travadas:** a aplicação CLI é **`uirapuru_control`**;
  **`uirapuru_controller` = a máquina** que roda o controlador e o data
  server. O monitor passa a servir **dashboard + telemetria de sistema**
  (disco/mem/cpu/trafego) usando `tcp_bind`/`tcp_listen` — escopo da Fase 6.
- **Status:** ✅ parser + exemplo canônico + mapeamento (testes em
  `tests/control/unit/test_control_plan.py`); ✅ monitor com **dashboard +
  telemetria de sistema** (item 1 da Fase 6): `GET /system`, `GET /` (HTML) e
  canal TCP `tcp_listen` p/ hosts (probe Linux local + receiver). **Fase 6
  em andamento** (faltam E2E `orchestrator --simulate` e spawn remoto SSH).
