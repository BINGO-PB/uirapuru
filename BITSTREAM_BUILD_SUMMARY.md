# Integração de Build de Bitstreams — Sumário Executivo

**Data**: 2026-12-01  
**Status**: ✅ Completo  
**Versão**: 1.0

---

## 📋 O que foi integrado

A compilação de bitstreams FPGA agora está totalmente integrada no UIRAPURU usando:

- **Xilinx Vivado 2019.1** (síntese e place & route)
- **MATLAB R2018a** (interpretação de modelos Simulink)
- **mlib_devel/JASPER** (toolflow de compilação)

---

## 🎯 Principais mudanças

### 1. Arquivo de Configuração
- `build.conf.yaml` — define caminhos, designs e parâmetros de build

### 2. Novo Módulo Makefile
- `mk/build.mk` — alvos para compilação de bitstreams

### 3. Script de Suporte
- `scripts/build_support.py` — utilitário para gerenciar build

### 4. Documentação
- `docs/howtos/build-bitstreams.md` — guia completo
- `BUILD_INTEGRATION.md` — este sumário técnico

### 5. Integração no Makefile
- Incluído `mk/build.mk` no fluxo principal
- 10 novos alvos disponíveis em `make help`

---

## 🚀 Como usar

### Listar designs disponíveis
```bash
make build_list
```

### Compilar um design (em bingo_01)
```bash
make fpg_build DESIGN=uirapuru_decimation8_1k
```

Tempo esperado: **2–4 horas**  
Resultado: `pipelines/fpg/<design>_<date>_<time>.fpg`

### Compilar todos os designs
```bash
make fpg_build_all
```

### Limpeza
```bash
make fpg_clean        # Remove temporários, mantém .fpg
make fpg_distclean    # Remove tudo (cuidado!)
```

---

## 📁 Arquivos criados/modificados

| Arquivo | Tipo | Status |
|---------|------|--------|
| `build.conf.yaml` | Config | ✅ Novo |
| `mk/build.mk` | Makefile | ✅ Novo |
| `scripts/build_support.py` | Python | ✅ Novo |
| `docs/howtos/build-bitstreams.md` | Doc | ✅ Novo |
| `BUILD_INTEGRATION.md` | Doc | ✅ Novo (este) |
| `Makefile` | Makefile | ✅ Atualizado (include mk/build.mk) |
| `mkdocs.yml` | Config | ✅ Atualizado (nav) |

---

## 📊 Designs suportados

| Design | Canais | Bands | Status |
|--------|--------|-------|--------|
| `uirapuru_decimation8_1k` | 1024 | 1 | ✅ Habilitado |
| `inpe_decimation8_4k_v1` | 4096 | 1 | ✅ Habilitado |
| `inpe_decimation8_4k_v2` | 4096 | 1 | ✅ Habilitado |
| `inpe_decimation8_4k_v4` | 4096 | 2 | ✅ Habilitado |
| `bingo_dec16_32k` | 32768 | 2 | ⚠️ Experimental |

---

## 🔧 Pré-requisitos

### Compilar
Requer: **bingo_01** (único host com Vivado + MATLAB instalados)

```bash
# Em bingo_01
cd /share/uirapuru
make fpg_build DESIGN=...
```

### Campo (bingo_02)
Apenas precisa do `.fpg` gerado; transfira de bingo_01 ou use `--no-upload`.

---

## ⚠️ Notas técnicas

1. **exec_flow.py** localizado em: `repositories/mlib_devel/jasper_library/exec_flow.py`

2. **Variáveis de ambiente** configuradas automaticamente por `make fpg_build`:
   - `XILINX_PATH=/opt/Xilinx/Vivado/2019.1`
   - `MATLAB_PATH=/opt/MATLAB/R2018a`
   - `PLATFORM=lin64`
   - `JASPER_BACKEND=vivado`
   - `LD_PRELOAD=/usr/lib/x86_64-linux-gnu/libexpat.so`

3. **Parallelismo** configurado para 8 CPUs (ajustável em `build.conf.yaml`)

4. **Pós-processamento** automático: copia `.fpg` para `pipelines/fpg/`

---

## 🔮 Futuras extensões

- [ ] Geração automática de script Python após build
- [ ] Geração automática de YAML (documentação de registradores)
- [ ] CI/CD (GitHub Actions) para compilação automática
- [ ] Suporte para configuração por design
- [ ] Versionamento de bitstreams

---

## 📖 Referências

- **Guia Completo**: [docs/howtos/build-bitstreams.md](docs/howtos/build-bitstreams.md)
- **Configuração**: [build.conf.yaml](build.conf.yaml)
- **Task Original**: [todo.md](todo.md) — Seção "01.12.2026"
- **AGENTS.md**: §10.1 (designs) e §10.4 (operacional)

---

## 🎓 Exemplo de fluxo completo

```bash
# 1. Verificar disponibilidade
make build_info

# 2. Listar designs
make build_list

# 3. Compilar um design (leva horas)
make fpg_build DESIGN=uirapuru_decimation8_1k

# 4. Validar bitstream gerado
ls -lh pipelines/fpg/*.fpg

# 5. Documentar registradores (se necessário)
make fpg_doc FPG=pipelines/fpg/uirapuru_decimation8_1k_*.fpg

# 6. Usar o bitstream em campo
# (transferir para bingo_02, usar em observação)
```

---

**Implementado por**: @BINGO-PB  
**Revisão**: 1.0 (2026-12-01)
