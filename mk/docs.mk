# =============================================================================
#  mk/docs.mk — documentação: versões da SKARAB e registradores do .fpg
# =============================================================================

SKARAB_READ_SCRIPT := $(SCRIPTS_DIR)/skarab_read_versions.py
FPG_DOC_SCRIPT     := $(SCRIPTS_DIR)/fpg_registers_doc.py

.PHONY: skarab_versions skarab_versions_mock fpg_doc fpg_doc_full

skarab_versions: ## Le as versoes/parametros da SKARAB (HOST=<ip|nome> [ARGS="..."])
	@$(call check_py2_encoding,$(SKARAB_READ_SCRIPT)) \
	if [ ! -x "$(CASPERFPGA27_PY)" ]; then \
		echo "  [erro] venv python2.7 ausente; rode: make skarab_py27_venv"; exit 1; \
	fi
	@if [ -z "$(HOST)" ]; then \
		echo "  [erro] informe a SKARAB, ex.: make skarab_versions HOST=10.0.7.2"; \
		echo "         opcional: ARGS=\"--fpg $(FPG_TEST) --md docs/versoes.md\""; \
		exit 1; \
	fi
	@"$(CASPERFPGA27_PY)" "$(SKARAB_READ_SCRIPT)" "$(HOST)" $(ARGS)

skarab_versions_mock: ## Testa o relatorio de versoes sem hardware (--mock)
	@$(call check_py2_encoding,$(SKARAB_READ_SCRIPT)) \
	if [ ! -x "$(CASPERFPGA27_PY)" ]; then \
		echo "  [erro] venv python2.7 ausente; rode: make skarab_py27_venv"; exit 1; \
	fi
	@"$(CASPERFPGA27_PY)" "$(SKARAB_READ_SCRIPT)" "$(if $(HOST),$(HOST),10.0.7.2)" \
		--mock --fpg "$(FPG_TEST)" $(ARGS)

fpg_doc: ## Documenta os registradores de um .fpg em YAML (FPG=arquivo [ARGS="-o /tmp/design.yaml"])
	@$(PYTHON3) "$(FPG_DOC_SCRIPT)" "$(if $(FPG),$(FPG),$(FPG_TEST))" $(ARGS)

fpg_doc_full: ## Idem, incluindo constantes de projeto e valores simbólicos (--full)
	@$(PYTHON3) "$(FPG_DOC_SCRIPT)" "$(if $(FPG),$(FPG),$(FPG_TEST))" --full --include-devices $(ARGS)
