# =============================================================================
#  mk/session.mk — sessão automatizada de aquisição UIRAPURU
#  ---------------------------------------------------------------------------
#  Um comando só: sincroniza os arquivos na máquina da 40GbE, sobe o monitor
#  UDP no destino que o design usa, executa a aquisição e junta os dois
#  resultados num relatório JSON (data/sessao_<UTC>.json).
#
#  Ver docs/howtos/acquisition-session.md para o procedimento completo,
#  evidências do ensaio de 2026-09-20 e diagnóstico de falhas.
#
#  Variáveis (podem ser sobrescritas na linha de comando):
#      SESSION_SKARAB   IP de controle da placa pela 40GbE (default 10.10.20.101)
#      SESSION_RX       máquina que recebe o stream (default lbarosi@192.168.10.1)
#      SESSION_PY2      python2.7 com casperfpga da Peralex na máquina RX
#      SESSION_FPG      .fpg já carregado (só para ler o memory map)
#      SESSION_MON      duração do monitor em segundos (default 130)
#      ARGS="..."       argumentos extras repassados ao runner
# =============================================================================

SESSION_SCRIPT ?= $(ROOT)/scripts/uirapuru_session.sh
SESSION_SKARAB ?= 10.10.20.101
SESSION_RX     ?= lbarosi@192.168.10.1
SESSION_PY2    ?= /home/valmir/workspace/venv_skarab_control_py27_peralex/bin/python
SESSION_FPG    ?= inpe_decimation8_1k_fix_2026-09-15_1631.fpg
SESSION_MON    ?= 130

.PHONY: session

session: ## Sessão completa: monitor UDP + aquisição + relatório (um comando)
	@SKARAB_IP="$(SESSION_SKARAB)" RX_HOST="$(SESSION_RX)" PY2="$(SESSION_PY2)" \
	 FPG="$(SESSION_FPG)" MON_SECONDS="$(SESSION_MON)" \
	 bash "$(SESSION_SCRIPT)" $(ARGS)
