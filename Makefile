# =============================================================================
#  UIRAPURU — Automação do ambiente CASPER / SKARAB
# -----------------------------------------------------------------------------
#  Repositórios (https://github.com/Peralex), em repositories/:
#      mlib_devel       (toolflow Vivado, branch master)
#      casperfpga       (biblioteca de comunicação, branch main)
#      skarab_yb_docs   (documentação, branch main)
#
#  Fluxo principal:
#      make repositories         # clona os 3 repositórios (se necessário)
#      make skarab_py27_venv     # venv py2.7 + casperfpga (setup.py) + progska
#      make pipeline_doc         # documenta o .fpg do design (pipelines/fpg -> yaml)
#      make pipeline_check       # valida o config do pipeline (--dry-run)
#      make pipeline_run         # executa a aquisição
#      make skarab_versions      # lê/documenta as versões da SKARAB (HOST=...)
#      make net_install          # DHCP + NAT da rede de instrumentos (192.168.10.0/24)
#
#  O Makefile é dividido em módulos (veja `make modules` ou a lista no `make help`):
#      mk/common.mk        caminhos, ferramentas, parâmetros, guard de encoding
#      mk/repositories.mk  clone/atualização dos repositórios Peralex
#      mk/venv.mk          venv python2.7, progska e tarefas do ambiente
#      mk/build.mk         compilação de bitstreams (.fpg) com mlib_devel/Vivado
#      mk/docs.mk          versões da SKARAB e documentação de registradores
#      mk/pipeline.mk      pipeline de aquisição (pipelines/)
#      mk/session.mk       sessão automatizada (monitor + aquisição + relatório)
#      mk/net.mk           DHCP e NAT da LAN de instrumentos (net/)
#      mk/clean.mk         limpeza de ambientes
#
#  Ajuda completa:  make help
# =============================================================================

# Raiz do workspace: primeiro makefile carregado (este), robusto com includes
ROOT := $(patsubst %/,%,$(dir $(abspath $(firstword $(MAKEFILE_LIST)))))

include $(ROOT)/mk/common.mk
include $(ROOT)/mk/repositories.mk
include $(ROOT)/mk/venv.mk
include $(ROOT)/mk/build.mk
include $(ROOT)/mk/docs.mk
include $(ROOT)/mk/pipeline.mk
include $(ROOT)/mk/session.mk
include $(ROOT)/mk/net.mk
include $(ROOT)/mk/clean.mk

.DEFAULT_GOAL := help

.PHONY: help modules all

# -------------------------------- Ajuda --------------------------------------
help: ## Mostra esta ajuda
	@printf '\n\033[1mUIRAPURU — ambiente CASPER/SKARAB (Python 2.7)\033[0m\n\n'
	@printf '  workspace : %s\n' "$(ROOT)"
	@printf '  venv py27 : %s\n' "$(CASPERFPGA27_VENV)"
	@printf '  modulos   : %s\n\n' "$(notdir $(filter-out $(firstword $(MAKEFILE_LIST)),$(MAKEFILE_LIST)))"
	@printf '\033[1mAlvos disponíveis:\033[0m\n'
	@awk 'BEGIN {FS = ":.*?## "} /^[a-zA-Z0-9_]+:.*?## / {printf "  \033[36m%-24s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)
	@printf '\n\033[1mVariáveis (ex.: make skarab_py27_venv FORCE=1):\033[0m\n'
	@printf '  %-18s %s\n' \
		'FORCE=1'            'recria o venv do zero' \
		'WITH_REQUIREMENTS=0' 'não instala requirements.txt (só o mínimo p/ import casperfpga)' \
		'PY27_PYTHON=<path>'  'usa um python2.7 já existente' \
		'CONDA_BIN=<path>'    'conda/mamba usado p/ criar o Python 2.7 semente' \
		'HOST=<ip>'           'SKARAB para make skarab_versions / net_skarab_renew' \
		'LINK_ID=0|1'         'interface do SKARAB no net_skarab_renew (0=1GbE, 1=40GbE)' \
		'FPG=<arquivo>'      'arquivo .fpg para make fpg_doc / pipeline_doc' \
		'PY=<arquivo>'        'script Python do design para make pipeline_doc' \
		'LAN_IF/WAN_IF'       'interfaces da LAN de instrumentos e da saida (net_*)' \
		'LEASES=<arquivo>'    'arquivo de leases para make net_leases / net_reservations' \
		'OUT=<arquivo>'       'destino das reservas geradas por make net_reservations' \
		'ARGS="..."'          'argumentos extras repassados aos scripts (ex.: --dry-run)'
	@printf '\n'

modules: ## Lista os módulos (mk/*.mk) que compõem este Makefile
	@printf '%s\n' $(filter-out $(firstword $(MAKEFILE_LIST)),$(MAKEFILE_LIST))

all: skarab_py27_venv ## Cria o ambiente completo (equivale a skarab_py27_venv)
