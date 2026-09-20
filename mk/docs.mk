# =============================================================================
#  mk/docs.mk — documentação: versões da SKARAB, registradores do .fpg e o
#  site (mkdocs) que reúne os runbooks de campo com as páginas de projeto.
# =============================================================================

SKARAB_READ_SCRIPT := $(SCRIPTS_DIR)/skarab_read_versions.py
FPG_DOC_SCRIPT     := $(SCRIPTS_DIR)/fpg_registers_doc.py

# -------------------------- site (mkdocs) ------------------------------------
#  A documentação cobre as duas metades do repositório (toolchain de campo e
#  aplicações), então tem ambiente próprio: nenhum dos dois projetos Python
#  depende do mkdocs, e `venvs/` continua sendo o lugar único dos ambientes.
DOCS_VENV ?= $(VENVS_DIR)/docs
DOCS_REQ  := $(ROOT)/docs/requirements.txt
DOCS_BIN  := $(DOCS_VENV)/bin
MKDOCS    := $(DOCS_BIN)/mkdocs
DOCS_SITE := $(ROOT)/site

.PHONY: skarab_versions skarab_versions_mock fpg_doc fpg_doc_full docs_venv docs_build docs_serve docs_clean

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

docs_venv: ## Cria o ambiente da documentacao (venvs/docs) a partir de docs/requirements.txt
	@if [ -x "$(MKDOCS)" ]; then \
		echo "  venv   : $(DOCS_VENV) (ja existe)"; \
	else \
		echo "  venv   : $(DOCS_VENV)"; \
		$(PYTHON3) -m venv "$(DOCS_VENV)"; \
		"$(DOCS_BIN)/pip" install --quiet --upgrade pip; \
		"$(DOCS_BIN)/pip" install --quiet -r "$(DOCS_REQ)"; \
	fi

docs_build: docs_venv ## Constroi o site da documentacao em site/ (mkdocs build)
	@cd "$(ROOT)" && "$(MKDOCS)" build --clean

docs_serve: docs_venv ## Serve a documentacao localmente, com recarregamento automatico
	@cd "$(ROOT)" && "$(MKDOCS)" serve

docs_clean: ## Remove o site gerado (site/) e o ambiente da documentacao (venvs/docs)
	@rm -rf -- "$(DOCS_SITE)" "$(DOCS_VENV)"
	@echo "  removidos: site/, $(DOCS_VENV)"
