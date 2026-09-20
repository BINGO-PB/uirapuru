# =============================================================================
#  mk/pipeline.mk — pipeline de aquisição do design (pipelines/)
#  Convenção: pipelines/{slx,fpg,python,yaml}; o config default é
#  pipelines/yaml/<design>.config.yaml e a doc de registradores é
#  pipelines/yaml/<design>.yaml (gerada do .fpg).
# =============================================================================

PIPELINE_SCRIPT ?= $(PIPE_PY_DIR)/uirapuru_decimation8_1k.py
PIPELINE_CONFIG ?= $(PIPE_YAML_DIR)/uirapuru_decimation8_1k.config.yaml

.PHONY: pipeline_doc pipeline_config pipeline_check pipeline_run pipeline_stats pipeline_stop

pipeline_doc: ## Documenta o design em pipelines/ (fpg/ -> yaml/, cruzando com python/)
	@fpg="$(FPG)"; \
	[ -n "$$fpg" ] || fpg=$$(ls -1 "$(PIPE_FPG_DIR)"/*.fpg 2>/dev/null | head -1); \
	[ -n "$$fpg" ] || { fpg="$(FPG_TEST)"; echo "  [aviso] nenhum .fpg em $(PIPE_FPG_DIR); usando o .fpg de teste do mlib_devel"; }; \
	stem=$$(basename "$$fpg" .fpg); \
	py="$(PY)"; \
	if [ -z "$$py" ]; then \
		if [ -f "$(PIPE_PY_DIR)/$$stem.py" ]; then py="$(PIPE_PY_DIR)/$$stem.py"; \
		elif [ -f "$(PIPELINE_SCRIPT)" ]; then py="$(PIPELINE_SCRIPT)"; \
			echo "  [info] $(PIPE_PY_DIR)/$$stem.py nao existe; cruzando com $(notdir $(PIPELINE_SCRIPT))"; fi; \
	fi; \
	mkdir -p "$(PIPE_YAML_DIR)"; \
	echo "  fpg    : $$fpg"; \
	if [ -f "$$py" ]; then echo "  script : $$py"; opt="--python-script $$py"; \
	else echo "  script : (nao encontrado em $(PIPE_PY_DIR)) - apenas o .fpg sera documentado"; opt=""; fi; \
	echo "  yaml   : $(PIPE_YAML_DIR)/$$stem.yaml"; \
	$(PYTHON3) "$(FPG_DOC_SCRIPT)" "$$fpg" $$opt -o "$(PIPE_YAML_DIR)/$$stem.yaml" $(ARGS)

pipeline_config: ## Mostra a configuracao efetiva do pipeline (ARGS="--file x.yaml ...")
	@$(call check_py2_encoding,$(PIPELINE_SCRIPT)) \
	if [ ! -x "$(CASPERFPGA27_PY)" ]; then \
		echo "  [erro] venv python2.7 ausente; rode: make skarab_py27_venv"; exit 1; \
	fi
	@"$(CASPERFPGA27_PY)" "$(PIPELINE_SCRIPT)" --print-config $(ARGS)

pipeline_check: ## Valida a configuracao do pipeline sem acessar hardware (--dry-run)
	@$(call check_py2_encoding,$(PIPELINE_SCRIPT)) \
	if [ ! -x "$(CASPERFPGA27_PY)" ]; then \
		echo "  [erro] venv python2.7 ausente; rode: make skarab_py27_venv"; exit 1; \
	fi
	@rc=0; out=$$("$(CASPERFPGA27_PY)" "$(PIPELINE_SCRIPT)" --dry-run $(ARGS)) || rc=$$?; \
	printf '%s' "$$out" | $(PYTHON3) -c 'import json,sys; d=json.load(sys.stdin); \
print("  [%s] mode=%s status=%s exit=%s" % ("ok" if d["status"] == "ok" else "erro", d["mode"], d["status"], d["exit_code"])); \
[print("  aviso:", w) for w in d.get("warnings", [])]'; exit $$rc

pipeline_run: ## Configura a placa e enuncia o stream UDP (ARGS="--skarab IP [--fpg ...]")
	@$(call check_py2_encoding,$(PIPELINE_SCRIPT)) \
	if [ ! -x "$(CASPERFPGA27_PY)" ]; then \
		echo "  [erro] venv python2.7 ausente; rode: make skarab_py27_venv"; exit 1; \
	fi
	@"$(CASPERFPGA27_PY)" "$(PIPELINE_SCRIPT)" $(ARGS)

pipeline_stats: ## Ping de informacoes da SKARAB (somente leitura; nao reprograma)
	@$(call check_py2_encoding,$(PIPELINE_SCRIPT)) \
	if [ ! -x "$(CASPERFPGA27_PY)" ]; then \
		echo "  [erro] venv python2.7 ausente; rode: make skarab_py27_venv"; exit 1; \
	fi
	@"$(CASPERFPGA27_PY)" "$(PIPELINE_SCRIPT)" --stats $(ARGS)

pipeline_stop: ## Encerra a operacao (desabilita a saida dos ADCs; nao reprograma)
	@$(call check_py2_encoding,$(PIPELINE_SCRIPT)) \
	if [ ! -x "$(CASPERFPGA27_PY)" ]; then \
		echo "  [erro] venv python2.7 ausente; rode: make skarab_py27_venv"; exit 1; \
	fi
	@"$(CASPERFPGA27_PY)" "$(PIPELINE_SCRIPT)" --stop $(ARGS)
