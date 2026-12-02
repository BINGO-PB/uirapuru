# Integração de Build de Bitstreams (2026-12-01)

> Integração da compilação de bitstreams FPGA no UIRAPURU, usando mlib_devel, Xilinx Vivado e MATLAB.

## O que foi feito

### 1. Arquivo de configuração (`build.conf.yaml`)

- Define caminhos de Xilinx Vivado 2019.1 e MATLAB R2018a
- Lista todos os designs disponíveis (1k, 4k v1/v2/v4, e experimentais)
- Especifica parâmetros de compilação (threads, estratégias de síntese/implementação)
- Declara diretórios de saída para `.fpg`, scripts Python e documentação YAML

### 2. Novo módulo Makefile (`mk/build.mk`)

Adiciona os seguintes alvos:

| Alvo | Descrição |
|------|-----------|
| `make build_list` | Lista designs disponíveis |
| `make build_info` | Exibe configuração de build |
| `make fpg_build DESIGN=<design>` | Compila um design específico |
| `make fpg_build_all` | Compila todos os designs habilitados |
| `make fpg_clean` | Remove artefatos temporários (mantém `.fpg`) |
| `make fpg_clean_design DESIGN=<design>` | Remove artefatos de um design |
| `make fpg_distclean` | Remove tudo (cuidado!) |
| `make build_config_check` | Valida configuração e ambiente |

### 3. Script de suporte Python (`scripts/build_support.py`)

Utilitário multicomando para gerenciar a compilação:

```bash
# Listar designs
python3 scripts/build_support.py list-designs --config build.conf.yaml

# Validar um design
python3 scripts/build_support.py validate-design --config build.conf.yaml --design <name>

# Exibir configuração
python3 scripts/build_support.py show-config --config build.conf.yaml

# Pós-processamento após build
python3 scripts/build_support.py postprocess-build \
  --config build.conf.yaml --design <name> \
  --build-dir pipelines/build/<name> \
  --fpg-dir pipelines/fpg \
  --python-dir pipelines/python \
  --yaml-dir pipelines/yaml
```

### 4. Integração no Makefile

- Adicionado `mk/build.mk` ao include do Makefile principal
- Novo módulo listado na documentação do Makefile (cabeçalho)
- Todos os alvos aparecem em `make help`

### 5. Documentação (`docs/howtos/build-bitstreams.md`)

Guia completo sobre:
- Pré-requisitos (Vivado 2019.1, MATLAB R2018a)
- Configuração de `build.conf.yaml`
- Compilação de designs (um a um, ou todos)
- Pós-processamento automático
- Limpeza de artefatos
- Troubleshooting
- Referência de alvos

### 6. Integração no MkDocs

Adicionada a página de build ao navegador de documentação (`mkdocs.yml`).

---

## Como usar

### Verificar ambiente

```bash
# Listar designs disponíveis
make build_list

# Exibir configuração de build
make build_info
```

Output esperado (em bingo_01):

```
[BUILD] Verificando configuração
  [ok] Configuração encontrada
  [ok] exec_flow.py encontrado

[BUILD] Designs disponíveis
  ✓ uirapuru_decimation8_1k        1024 canais, 1 band, build de referência validado
  ✓ inpe_decimation8_4k_v1         4096 canais, 1 band, v1 validada
  ✓ inpe_decimation8_4k_v4         4096 canais, 2 bands (ADC pair 0+1, ADC pair 2+3)
```

### Compilar um design

Em bingo_01 (máquina com Vivado + MATLAB):

```bash
# Compilar design 1k
make fpg_build DESIGN=uirapuru_decimation8_1k

# Compilar design 4k v1
make fpg_build DESIGN=inpe_decimation8_4k_v1
```

A compilação leva **2–4 horas** por design. Resultado:

- Bitstream: `pipelines/fpg/<design>_<date>_<time>.fpg`
- Artefatos: `pipelines/build/<design>/` (podem ser removidos com `make fpg_clean`)

### Compilar todos de uma vez

```bash
make fpg_build_all
```

Compila sequencialmente todos os designs com `enabled: true` em `build.conf.yaml`.

---

## Estrutura de arquivos

```
uirapuru/
├── build.conf.yaml                   # ← Configuração de build (novo)
├── Makefile                          # (atualizado com mk/build.mk)
├── mk/
│   └── build.mk                      # ← Novo módulo (compilação)
├── scripts/
│   └── build_support.py              # ← Script de suporte (novo)
├── docs/howtos/
│   └── build-bitstreams.md           # ← Documentação (novo)
├── pipelines/
│   ├── slx/                          # Modelos Simulink (existentes)
│   ├── fpg/                          # Bitstreams (output do build)
│   ├── python/                       # Scripts Python (future)
│   ├── yaml/                         # Documentação YAML (future)
│   └── build/                        # Artefatos temporários (created by build)
└── repositories/
    └── mlib_devel/
        └── jasper_library/
            └── exec_flow.py          # ← Compilador JASPER
```

---

## Próximos passos

- [ ] Implementar geração automática de script Python após build
- [ ] Implementar geração automática de YAML (documentação de registradores)
- [ ] Adicionar CI/CD (GitHub Actions) para compilação automática
- [ ] Permitir diferentes estratégias de síntese/implementação via CLI
- [ ] Suporte para configuração por design (overrides)
- [ ] Integração com versionamento de bitstreams

---

## Notas técnicas

### exec_flow.py

O script `mlib_devel/jasper_library/exec_flow.py` é o entry point do toolflow JASPER:

```bash
python exec_flow.py -m <design.slx> \
  --perfile --frontend --middleware --backend --software \
  -c <build_dir> --synth_start Flow_RuntimeOptimized --impl_strat Performance_Explore
```

Requer:
- Xilinx Vivado 2019.1 (`$XILINX_PATH`)
- MATLAB R2018a (`$MATLAB_PATH`)
- Plataforma lin64 (`$PLATFORM=lin64`)
- JASPER_BACKEND (`vivado` para SKARAB)

### Pós-processamento

Após o build, o script `build_support.py postprocess-build` copia o `.fpg` para `pipelines/fpg/`. Hoje é a única etapa implementada; futuras etapas incluem:

- Gerar `<design>.py` (script de control)
- Gerar `<design>.yaml` (documentação de registradores)
- Validar contra constraints conhecidos

### Troubleshooting

Se o build trava, consulte:

1. `pipelines/build/logs/*.log` (logs do Vivado)
2. `pipelines/build/<design>/` (artefatos intermediários)
3. Documentação: `docs/howtos/build-bitstreams.md` §6

---

## Referências

- **Task**: integrar a geração dos bitstreams neste repositório (2026-12-01, todo.md)
- **Documentação**: `docs/howtos/build-bitstreams.md`
- **Configuração**: `build.conf.yaml`
- **AGENTS.md**: §10.1 (designs) e §10.4 (operacional)

---

**Data**: 2026-12-01  
**Status**: ✅ Integração completa  
**Responsável**: @BINGO-PB
