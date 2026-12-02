# =============================================================================
#  mk/build.mk — Compilação de bitstreams FPGA usando mlib_devel/exec_flow.py
# =============================================================================
#
# Este módulo integra a compilação de designs Simulink em bitstreams (.fpg)
# usando o toolflow JASPER (mlib_devel) com Vivado e MATLAB.
#
# Requer: Xilinx Vivado 2019.1, MATLAB R2018a instalados em bingo_01
# 
# Alvos principais:
#   make fpg_build DESIGN=<design>              compilar um design
#   make fpg_build_all                          compilar todos os designs habilitados
#   make fpg_clean                              limpar artefatos de build
#   make build_config_check                     validar configuração de build

MLIB_DEVEL := $(REPOS_DIR)/mlib_devel
MLIB_JASPER := $(MLIB_DEVEL)/jasper_library

# Arquivo de configuração de build
BUILD_CONFIG := $(ROOT)/build.conf.yaml

# Diretórios de saída (podem ser sobrepostos pela configuração)
BUILD_OUT_DIR  := $(ROOT)/pipelines/build
BUILD_LOGS_DIR := $(BUILD_OUT_DIR)/logs

# Executável principal do toolflow (exec_flow.py)
EXEC_FLOW := $(MLIB_JASPER)/exec_flow.py

# Script de suporte para leitura de configuração e validação
BUILD_SUPPORT := $(SCRIPTS_DIR)/build_support.py

# Padrão de jobs paralelos (pode ser modificado)
PARALLEL_JOBS ?= 8

# Design a compilar (padrão: primeira compilação)
DESIGN ?=

# --- Verificações iniciais ---

.PHONY: build_config_check

build_config_check: ## Valida a configuração de build (ambiente Xilinx/MATLAB)
	@printf '\n\033[1m[BUILD] Verificando configuração\033[0m\n\n'
	@if [ ! -f "$(BUILD_CONFIG)" ]; then \
		printf '  \033[31m[erro]\033[0m arquivo de configuração ausente: %s\n' "$(BUILD_CONFIG)"; \
		exit 1; \
	fi
	@if [ ! -f "$(EXEC_FLOW)" ]; then \
		printf '  \033[31m[erro]\033[0m exec_flow.py não encontrado: %s\n' "$(EXEC_FLOW)"; \
		printf '         execute: make repositories\n'; \
		exit 1; \
	fi
	@if [ -z "$(XILINX_PATH)" ] && [ ! -d "/opt/Xilinx/Vivado/2019.1" ]; then \
		printf '  \033[33m[aviso]\033[0m XILINX_PATH não definido e Vivado não encontrado\n'; \
		printf '         esta máquina pode não ter as dependências (compile em bingo_01)\n'; \
	fi
	@if [ -z "$(MATLAB_PATH)" ] && [ ! -d "/opt/MATLAB/R2018a" ]; then \
		printf '  \033[33m[aviso]\033[0m MATLAB_PATH não definido e MATLAB não encontrado\n'; \
		printf '         esta máquina pode não ter as dependências (compile em bingo_01)\n'; \
	fi
	@printf '  \033[32m[ok]\033[0m Configuração encontrada\n'
	@printf '  \033[32m[ok]\033[0m exec_flow.py encontrado\n'
	@printf '\n'

# --- Preparação do ambiente ---

.PHONY: build_env_setup

build_env_setup: build_config_check ## Prepara variáveis de ambiente para build
	@mkdir -p "$(BUILD_OUT_DIR)" "$(BUILD_LOGS_DIR)"
	@# Variáveis de ambiente requeridas pelo JASPER/Vivado
	$(eval XILINX_PATH ?= /opt/Xilinx/Vivado/2019.1)
	$(eval MATLAB_PATH ?= /opt/MATLAB/R2018a)
	$(eval PLATFORM ?= lin64)
	$(eval JASPER_BACKEND ?= vivado)
	$(eval LD_PRELOAD ?= /usr/lib/x86_64-linux-gnu/libexpat.so)
	@export XILINX_PATH="$(XILINX_PATH)" && \
	 export MATLAB_PATH="$(MATLAB_PATH)" && \
	 export PLATFORM="$(PLATFORM)" && \
	 export JASPER_BACKEND="$(JASPER_BACKEND)" && \
	 export LD_PRELOAD="$(LD_PRELOAD)"

# --- Compilação de um design ---

.PHONY: fpg_build

fpg_build: build_env_setup ## Compila um design em bitstream (.fpg)
	@if [ -z "$(DESIGN)" ]; then \
		printf '\n\033[31m[erro]\033[0m DESIGN não especificado\n'; \
		printf '       uso: make fpg_build DESIGN=<design>\n\n'; \
		printf '       Designs disponíveis:\n'; \
		$(PYTHON3) "$(BUILD_SUPPORT)" list-designs --config "$(BUILD_CONFIG)" 2>/dev/null | sed 's/^/         /'; \
		printf '\n'; \
		exit 1; \
	fi
	@printf '\n\033[1m[BUILD] Compilando design: %s\033[0m\n' "$(DESIGN)"
	@printf '         Configuração: %s\n' "$(BUILD_CONFIG)"
	@printf '         Saída: %s\n' "$(BUILD_OUT_DIR)"
	@printf '         Jobs paralelos: %d\n\n' "$(PARALLEL_JOBS)"
	@$(PYTHON3) "$(BUILD_SUPPORT)" validate-design --config "$(BUILD_CONFIG)" --design "$(DESIGN)" || exit 1
	@cd "$(MLIB_JASPER)" && \
	 export XILINX_PATH="$(XILINX_PATH)" && \
	 export MATLAB_PATH="$(MATLAB_PATH)" && \
	 export PLATFORM="$(PLATFORM)" && \
	 export JASPER_BACKEND="$(JASPER_BACKEND)" && \
	 export LD_PRELOAD="$(LD_PRELOAD)" && \
	 python exec_flow.py \
	   -m "$(ROOT)/pipelines/slx/$(DESIGN).slx" \
	   --perfile \
	   --frontend \
	   --middleware \
	   --backend \
	   --software \
	   --jobs $(PARALLEL_JOBS) \
	   -c "$(BUILD_OUT_DIR)/$(DESIGN)" \
	   --synth_start Flow_RuntimeOptimized \
	   --impl_strat Performance_Explore \
	   || exit 1
	@printf '\n\033[1m[BUILD] Pós-processamento\033[0m\n'
	@$(PYTHON3) "$(BUILD_SUPPORT)" postprocess-build \
	  --config "$(BUILD_CONFIG)" \
	  --design "$(DESIGN)" \
	  --build-dir "$(BUILD_OUT_DIR)/$(DESIGN)" \
	  --fpg-dir "$(PIPE_FPG_DIR)" \
	  --python-dir "$(PIPE_PY_DIR)" \
	  --yaml-dir "$(PIPE_YAML_DIR)" \
	  || exit 1
	@printf '\n\033[32m[ok]\033[0m Build concluído: %s\n\n' "$(DESIGN)"

# --- Compilação de todos os designs ---

.PHONY: fpg_build_all

fpg_build_all: build_config_check ## Compila todos os designs habilitados
	@printf '\n\033[1m[BUILD] Compilando todos os designs\033[0m\n\n'
	@designs=$$($(PYTHON3) "$(BUILD_SUPPORT)" list-designs --config "$(BUILD_CONFIG)" --only-enabled 2>/dev/null) || exit 1; \
	 for design in $$designs; do \
	   printf '\033[1m>>> %s\033[0m\n' "$$design"; \
	   $(MAKE) fpg_build DESIGN="$$design" || exit 1; \
	 done
	@printf '\n\033[32m[ok]\033[0m Todos os builds concluídos\n\n'

# --- Limpeza de artefatos ---

.PHONY: fpg_clean fpg_clean_design fpg_distclean

fpg_clean: ## Remove artefatos de build (mantém .fpg e scripts)
	@printf '\n\033[36m[>>]\033[0m Limpando artefatos temporários...\n'
	@if [ -d "$(BUILD_OUT_DIR)" ]; then \
		find "$(BUILD_OUT_DIR)" -maxdepth 1 -type d -not -name 'logs' -exec rm -rf {} + 2>/dev/null; \
	fi
	@printf '  \033[32m[ok]\033[0m Feito\n\n'

fpg_clean_design: ## Remove artefatos de um design específico (DESIGN=...)
	@if [ -z "$(DESIGN)" ]; then \
		printf '\033[31m[erro]\033[0m DESIGN não especificado (make fpg_clean_design DESIGN=...)\n'; \
		exit 1; \
	fi
	@printf '\033[36m[>>]\033[0m Limpando %s...\n' "$(DESIGN)"
	@rm -rf "$(BUILD_OUT_DIR)/$(DESIGN)"
	@printf '  \033[32m[ok]\033[0m Feito\n\n'

fpg_distclean: ## Remove TUDO (artefatos, .fpg, scripts, logs)
	@printf '\n\033[31m[AVISO] Removendo TODOS os artefatos de build\033[0m\n'
	@printf '  Pressione Ctrl+C para cancelar (5 segundos)...\n'
	@sleep 5
	@rm -rf "$(BUILD_OUT_DIR)"
	@printf '\033[32m[ok]\033[0m Feito\n\n'

# --- Utilitários ---

.PHONY: build_list build_info

build_list: build_config_check ## Lista designs disponíveis
	@printf '\n\033[1m[BUILD] Designs disponíveis\033[0m\n\n'
	@$(PYTHON3) "$(BUILD_SUPPORT)" list-designs --config "$(BUILD_CONFIG)" --verbose || exit 1
	@printf '\n'

build_info: build_config_check ## Exibe informações de configuração de build
	@printf '\n\033[1m[BUILD] Configuração de build\033[0m\n\n'
	@$(PYTHON3) "$(BUILD_SUPPORT)" show-config --config "$(BUILD_CONFIG)" || exit 1
	@printf '\n'
