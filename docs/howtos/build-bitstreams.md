# Build de Bitstreams FPGA

> Compilar designs Simulink em bitstreams (.fpg) usando JASPER/mlib_devel, Vivado e MATLAB.

## Visão geral

O UIRAPURU integra a compilação de designs FPGA para a SKARAB usando o toolflow **JASPER** (mlib_devel), que requer:

- **Xilinx Vivado 2019.1** (síntese, place & route)
- **MATLAB R2018a** (interpretação de modelos Simulink)
- **Plataforma** Linux 64-bit (ou WSL em Windows)

Este documento descreve:
1. Pré-requisitos e setup
2. Configuração (`build.conf.yaml`)
3. Compilação de designs
4. Pós-processamento (cópia do `.fpg`, geração de scripts)
5. Troubleshooting

---

## 1. Pré-requisitos

### Máquinas preparadas

- **bingo_01**: Possui Vivado 2019.1 + MATLAB R2018a instalados
- **bingo_02**: Compile remotamente ou transfira o `.fpg` de bingo_01

### Verificar disponibilidade

```bash
# Em bingo_01
make build_info

# Output esperado:
# Xilinx Vivado:
#   Path: /opt/Xilinx/Vivado/2019.1
# MATLAB/Simulink:
#   Path: /opt/MATLAB/R2018a
```

Se os caminhos estiverem vazios ou forem `(não definido)`, a compilação não funcionará nesta máquina.

### Variáveis de ambiente

O build requer estas variáveis no ambiente:

```bash
export XILINX_PATH=/opt/Xilinx/Vivado/2019.1
export MATLAB_PATH=/opt/MATLAB/R2018a
export PLATFORM=lin64
export JASPER_BACKEND=vivado
export LD_PRELOAD=/usr/lib/x86_64-linux-gnu/libexpat.so
```

Estas são definidas automaticamente por `make fpg_build`, mas você pode sobrescrevê-las:

```bash
make fpg_build DESIGN=... XILINX_PATH=/outro/caminho
```

---

## 2. Configuração (`build.conf.yaml`)

O arquivo `build.conf.yaml` na raiz do projeto declara:

- Caminhos de Xilinx, MATLAB, e plataforma
- Lista de designs disponíveis (nome, `.slx`, descrição, habilitado?)
- Parâmetros de compilação (threads, estratégias de síntese/implementação)
- Diretórios de saída

### Exemplo

```yaml
# Xilinx Vivado
xilinx:
  path: /opt/Xilinx/Vivado/2019.1

# MATLAB/Simulink
matlab:
  path: /opt/MATLAB/R2018a

# Designs
designs:
  - name: uirapuru_decimation8_1k
    slx: pipelines/slx/uirapuru_decimation8.slx
    description: "1024 canais, 1 band, build de referência validado"
    enabled: true

  - name: inpe_decimation8_4k_v4
    slx: pipelines/slx/inpe_decimation8_4k_v4.slx
    description: "4096 canais, 2 bands (ADC pair 0+1, ADC pair 2+3)"
    enabled: true

# Compilação
compilation:
  ncpu: 8                      # threads paralelas
  synth_strat: Flow_RuntimeOptimized
  impl_strat: Performance_Explore

# Saída
output:
  build_dir: pipelines/build
  fpg_dir: pipelines/fpg
  python_dir: pipelines/python
  yaml_dir: pipelines/yaml
```

### Adicionar um novo design

1. Adicione uma entrada em `designs:` em `build.conf.yaml`:

```yaml
  - name: meu_design
    slx: pipelines/slx/meu_design.slx
    description: "Descrição breve do design"
    enabled: true
```

2. Certifique-se de que o arquivo `.slx` existe:

```bash
ls -l pipelines/slx/meu_design.slx
```

3. Verifique que o design aparece na lista:

```bash
make build_list
```

---

## 3. Compilação de um Design

### Listar designs disponíveis

```bash
make build_list
```

Output:
```
  ✓ uirapuru_decimation8_1k        1024 canais, 1 band, build de referência validado
  ✓ inpe_decimation8_4k_v1         4096 canais, 1 band, v1 validada
  ✓ inpe_decimation8_4k_v4         4096 canais, 2 bands (ADC pair 0+1, ADC pair 2+3)
```

### Compilar um design específico

```bash
make fpg_build DESIGN=uirapuru_decimation8_1k
```

Exemplo de output:

```
[BUILD] Compilando design: uirapuru_decimation8_1k
         Configuração: /share/uirapuru/build.conf.yaml
         Saída: /share/uirapuru/pipelines/build
         Jobs paralelos: 8

[BUILD] Validando design

[BUILD] Executando exec_flow.py...
  Frontend Pass...
  Middleware Pass...
  Backend Pass (Synthesis)...
  Backend Pass (Implementation)...
  Software Pass...

[BUILD] Pós-processamento
  ✓ Bitstream copiado: uirapuru_decimation8_1k_<date>_<time>.fpg

[ok] Build concluído: uirapuru_decimation8_1k
```

Resultados:
- Bitstream final: `pipelines/fpg/uirapuru_decimation8_1k_<date>_<time>.fpg`
- Artefatos temporários: `pipelines/build/uirapuru_decimation8_1k/`

### Compilar todos os designs habilitados

```bash
make fpg_build_all
```

---

## 4. Pós-processamento

Depois que o `.fpg` é gerado, o build executa automaticamente:

1. **Cópia do bitstream** → `pipelines/fpg/`
2. **Geração de script Python** (futuro) → `pipelines/python/`
3. **Geração de documentação YAML** (futuro) → `pipelines/yaml/`

Hoje (2026-12-01), apenas a cópia é implementada.

### Gerar documentação YAML manualmente

Se você já tiver um `.fpg`, pode documentar seus registradores:

```bash
make pipeline_doc FPG=pipelines/fpg/seu_design.fpg
```

---

## 5. Limpeza de Artefatos

### Remover temporários (mantém `.fpg`)

```bash
make fpg_clean
```

Remove os diretórios de build, mas mantém os bitstreams finais em `pipelines/fpg/`.

### Remover um design específico

```bash
make fpg_clean_design DESIGN=uirapuru_decimation8_1k
```

Remove apenas `pipelines/build/uirapuru_decimation8_1k/`.

### Limpeza completa (cuidado!)

```bash
make fpg_distclean
```

Remove **tudo**: artefatos, `.fpg`, scripts, e logs.

---

## 6. Troubleshooting

### Erro: `exec_flow.py não encontrado`

**Causa**: mlib_devel não está em `repositories/`.

**Solução**:
```bash
make repositories
```

---

### Erro: `DESIGN não especificado`

**Causa**: Você executou `make fpg_build` sem nomear um design.

**Solução**:
```bash
make fpg_build DESIGN=uirapuru_decimation8_1k
```

---

### Aviso: `Xilinx Vivado ... não encontrado`

**Causa**: Vivado 2019.1 não está instalado nesta máquina.

**Solução**: 
- Compile em **bingo_01** (que tem Vivado instalado)
- Ou transfira o `.fpg` de bingo_01 para a máquina de campo

---

### Aviso: `Design '<nome>' está desabilitado`

**Causa**: O design em `build.conf.yaml` tem `enabled: false`.

**Solução**: 
Edite `build.conf.yaml` e mude para `enabled: true`, ou adicione `--enabled-only` (futuro).

---

### Build trava ou é muito lento

**Causa**: Síntese/implementação levam **horas** (típicamente 2-4 h para um design 4k).

**Solução**:
- Aumente `compilation.ncpu` para usar mais threads (máximo do seu sistema)
- Use uma máquina mais rápida
- Se o build travou, mate o processo e execute `make fpg_clean_design DESIGN=...` antes de retomar

---

### Nenhum arquivo `.fpg` foi gerado

**Causa**: exec_flow.py finalizou mas não produziu bitstream.

**Solução**:
1. Verifique os logs: `pipelines/build/logs/*.log`
2. Valide o `.slx`: abra em MATLAB/Simulink e procure por erros
3. Consulte o time (alguns designs podem ter problemas específicos de síntese)

---

## 7. Referência de Alvos Makefile

```bash
make build_list              # Lista designs disponíveis
make build_info              # Exibe configuração de build
make fpg_build DESIGN=...    # Compila um design
make fpg_build_all           # Compila todos os designs habilitados
make fpg_clean               # Remove temporários (mantém .fpg)
make fpg_clean_design DESIGN=... # Remove um design específico
make fpg_distclean           # Remove TUDO (cuidado!)
make build_config_check      # Valida configuração
```

---

## 8. Próximos passos

- [ ] Implementar geração automática de script Python após build
- [ ] Implementar geração automática de YAML após build
- [ ] Adicionar suporte para diferentes estratégias de síntese/implementação via CLI
- [ ] Permitir herdagem de configuração (base + overrides)
- [ ] Integrar com CI/CD (GitHub Actions)

---

## Referências

- **JASPER** (mlib_devel): https://github.com/Peralex/mlib_devel
- **Xilinx Vivado**: https://www.xilinx.com/
- **MATLAB/Simulink**: https://www.mathworks.com/

---

**Data**: 2026-12-01  
**Versão**: 1.0  
**Responsável**: @BINGO-PB
