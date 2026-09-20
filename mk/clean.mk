# =============================================================================
#  mk/clean.mk — limpeza de ambientes e artefatos gerados
# =============================================================================

.PHONY: casperfpga27_clean py27_clean

casperfpga27_clean: ## Remove o venv casperfpga27
	@rm -rf -- "$(CASPERFPGA27_VENV)"
	@echo "  removido: $(CASPERFPGA27_VENV)"

py27_clean: casperfpga27_clean ## Remove o venv e o ambiente semente Python 2.7
	@rm -rf -- "$(PY27_SEED_DIR)"
	@echo "  removido: $(PY27_SEED_DIR)"
