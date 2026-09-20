# =============================================================================
#  mk/venv.mk — ambiente Python 2.7 (venv casperfpga27), progska e tarefas
# =============================================================================

CASPERFPGA27_VENV := $(VENVS_DIR)/$(VENV_NAME)
CASPERFPGA27_PY   := $(CASPERFPGA27_VENV)/bin/python
CASPERFPGA27_PIP  := $(CASPERFPGA27_VENV)/bin/pip
PY27_SEED_DIR     := $(VENVS_DIR)/py27-seed

SETUP_SCRIPT := $(SCRIPTS_DIR)/setup_casperfpga27_venv.sh

.PHONY: skarab_py27_venv py27_venv \
        progska_build progska_install progska_clean \
        casperfpga27_verify casperfpga27_reinstall casperfpga27_python \
        casperfpga27_info

# ------------------------------- venv 2.7 ------------------------------------
skarab_py27_venv: ## Cria venv py2.7 (casperfpga27), instala casperfpga via setup.py (compilando) e progska no bin do venv
	@"$(SETUP_SCRIPT)"

py27_venv: skarab_py27_venv ## Alias de skarab_py27_venv

# ------------------------- progska (utilitário C) ----------------------------
progska_build: ## Compila o progska com make em repositories/casperfpga/progska
	@make -C "$(PROGSKA_DIR)"

progska_install: ## Compila e instala o progska no bin do venv (PREFIX=<venv>, não no sistema)
	@if [ ! -x "$(CASPERFPGA27_PY)" ]; then \
		echo "  [erro] venv não encontrado; rode: make skarab_py27_venv"; exit 1; \
	fi
	@make -C "$(PROGSKA_DIR)" clean >/dev/null
	@make -C "$(PROGSKA_DIR)" install PREFIX="$(CASPERFPGA27_VENV)"
	@ls -l "$(CASPERFPGA27_VENV)/bin/progska"

progska_clean: ## Remove os artefatos de build do progska (binário e *.o)
	@make -C "$(PROGSKA_DIR)" clean

# --------------------------- Tarefas do ambiente -----------------------------
casperfpga27_verify: ## Testa o import do casperfpga/progska e o binário progska do venv
	@if [ ! -x "$(CASPERFPGA27_PY)" ]; then \
		echo "  [erro] venv não encontrado em $(CASPERFPGA27_VENV)"; \
		echo "         rode: make skarab_py27_venv"; \
		exit 1; \
	fi
	@cd / && "$(CASPERFPGA27_PY)" -c "import sys, casperfpga, casperfpga.progska as p; print('  python        : %s' % sys.version.split()[0]); print('  casperfpga    : %s' % casperfpga.__version__); print('  progska (.so) : %s' % p.__file__)"
	@if [ -x "$(CASPERFPGA27_VENV)/bin/progska" ]; then \
		echo "  progska (bin)  $(CASPERFPGA27_VENV)/bin/progska"; \
	else \
		echo "  [aviso] binário progska ausente; rode: make progska_install"; \
	fi

casperfpga27_reinstall: ## Reinstala casperfpga (setup.py + progska) a partir do clone local
	@if [ ! -x "$(CASPERFPGA27_PY)" ]; then \
		echo "  [erro] venv não encontrado; rode: make skarab_py27_venv"; exit 1; \
	fi
	@cd "$(CASPERFPGA_REPO)" && \
		"$(CASPERFPGA27_PY)" setup.py build && \
		"$(CASPERFPGA27_PY)" setup.py build_ext --inplace && \
		"$(CASPERFPGA27_PY)" setup.py install --single-version-externally-managed \
			--record "$(CASPERFPGA27_VENV)/casperfpga-installed-files.txt"
	@cd / && "$(CASPERFPGA27_PY)" -c "import casperfpga; print('  [ok] casperfpga', casperfpga.__version__)"
	@$(MAKE) --no-print-directory progska_install

casperfpga27_python: ## Abre um shell Python 2.7 interativo do venv casperfpga27
	@if [ ! -x "$(CASPERFPGA27_PY)" ]; then \
		echo "  [erro] venv não encontrado; rode: make skarab_py27_venv"; exit 1; \
	fi
	@cd / && "$(CASPERFPGA27_PY)"

casperfpga27_info: ## Mostra como ativar o venv e informações do ambiente
	@printf '\n  Ativar o venv :  source %s/bin/activate\n' "$(CASPERFPGA27_VENV)"
	@printf '  Python        :  %s\n' "$(CASPERFPGA27_PY)"
	@printf '  pip           :  %s\n' "$(CASPERFPGA27_PIP)"
	@printf '  progska (bin) :  %s\n' "$(CASPERFPGA27_VENV)/bin/progska"
	@printf '  casperfpga    :  %s\n' "$(CASPERFPGA_REPO)"
	@if [ -x "$(CASPERFPGA27_PY)" ]; then \
		printf '  versão        :  '; \
		(cd / && "$(CASPERFPGA27_PY)" -c "import casperfpga, casperfpga.progska; print(casperfpga.__version__)" 2>/dev/null) || echo '(não instalado)'; \
	else \
		echo '  status        :  venv inexistente (rode: make skarab_py27_venv)'; \
	fi
	@printf '\n'
