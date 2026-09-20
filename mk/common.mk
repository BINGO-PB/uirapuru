# =============================================================================
#  mk/common.mk — caminhos, ferramentas e parametros compartilhados
#  Incluido pelo Makefile da raiz; `ROOT` ja vem definido de la.
# =============================================================================

# ------------------------------- Caminhos ------------------------------------
REPOS_DIR   := $(ROOT)/repositories
SCRIPTS_DIR := $(ROOT)/scripts
VENVS_DIR   := $(ROOT)/venvs

CASPERFPGA_REPO := $(REPOS_DIR)/casperfpga
PROGSKA_DIR     := $(CASPERFPGA_REPO)/progska

# .fpg de teste distribuído no mlib_devel (dois ADCs, ADC4x3G)
FPG_TEST := $(REPOS_DIR)/mlib_devel/jasper_library/test_models/scripts/skarab_adc_reconfig/test_skarab_adc_x2_sysclk.fpg

# Layout de cada design: slx/ (modelo), fpg/ (bitstream), python/ (script), yaml/ (doc)
PIPELINES_DIR := $(ROOT)/pipelines
PIPE_SLX_DIR  := $(PIPELINES_DIR)/slx
PIPE_FPG_DIR  := $(PIPELINES_DIR)/fpg
PIPE_PY_DIR   := $(PIPELINES_DIR)/python
PIPE_YAML_DIR := $(PIPELINES_DIR)/yaml

# ------------------------------- Ferramentas ---------------------------------
PYTHON3 ?= python3

SHELL := /bin/bash

# --- Parâmetros (sobrescreva na linha de comando) ----------------------------
#   make skarab_py27_venv FORCE=1
#   make skarab_versions HOST=10.0.7.2
#   make fpg_doc FPG=pipelines/fpg/design.fpg ARGS="-o /tmp/design.yaml"
VENV_NAME         ?= casperfpga27
FORCE             ?= 0
WITH_REQUIREMENTS ?= 1
PY27_PYTHON       ?=
CONDA_BIN         ?=
SEED_ENV_DIR      ?=
HOST ?=                     # IP/nome da SKARAB p/ `make skarab_versions`
FPG  ?=                     # arquivo .fpg p/ `make fpg_doc` (padrão: FPG_TEST)
PY   ?=                     # script Python do design p/ `make pipeline_doc`
ARGS ?=                     # argumentos extras repassados aos scripts

export FORCE WITH_REQUIREMENTS PY27_PYTHON CONDA_BIN VENV_NAME
ifneq ($(strip $(SEED_ENV_DIR)),)
export SEED_ENV_DIR
endif

# ---------------------- Guarda de encoding (Python 2) ------------------------
# Um formatter do ambiente remove a linha `# coding: utf-8` (PEP 263) dos fontes
# py2 com acentos ao salvar, e o Python 2.7 falha com SyntaxError. Este guard
# restaura a linha 2 automaticamente, avisando.
# (definido em UMA linha: `$(call ...)` multilinha viraria várias receitas)
check_py2_encoding = if [ -f $(1) ] && grep -qP '[^\x00-\x7F]' $(1) && ! head -2 $(1) | grep -q 'coding[:=]'; then echo "  [aviso] $(1): falta a declaracao de encoding (PEP 263) - restaurando (formatadores removem essa linha ao salvar)"; sed -i "2i \# coding: utf-8" $(1); fi;
