# =============================================================================
#  mk/venv.mk — ambiente Python 2.7 (venv casperfpga27), progska e tarefas
# =============================================================================

CASPERFPGA27_VENV := $(VENVS_DIR)/$(VENV_NAME)
CASPERFPGA27_PY   := $(CASPERFPGA27_VENV)/bin/python
CASPERFPGA27_PIP  := $(CASPERFPGA27_VENV)/bin/pip
PY27_SEED_DIR     := $(VENVS_DIR)/py27-seed

SETUP_SCRIPT := $(SCRIPTS_DIR)/setup_casperfpga27_venv.sh

# --------------------- progska portatil (sysroot do conda) -------------------
#  O `progska.so` e o binario `progska` ficam ligados a libc do host que os
#  compilou. Compilando na bingo-01 (glibc 2.39) o .so exige GLIBC_2.33 (o
#  `fstat` virou simbolo real na 2.33) e nao carrega na bingo-02 (glibc 2.31):
#  `ImportError: libc.so.6: version 'GLIBC_2.33' not found`.
#  Estes alvos compilam contra o sysroot 2.17 do conda-forge com o compilador
#  do proprio conda, e o resultado roda em qualquer host com glibc >= 2.17.
PROGSKA_SYSROOT_ENV ?= $(VENVS_DIR)/progska-sysroot
PROGSKA_GLIBC       ?= 2.17
PROGSKA_CONDA       ?= $(shell command -v mamba || command -v conda || echo conda)
PROGSKA_CC          := $(PROGSKA_SYSROOT_ENV)/bin/x86_64-conda-linux-gnu-cc
#  Headers do Python 2.7 vindos do proprio interpretador do venv: o venv pode
#  ter sido criado sobre um python2.7 do sistema (o Ubuntu tem python2.7-dev),
#  caso em que o ambiente semente do conda ($(PY27_SEED_DIR)) nao existe.
PROGSKA_PY2_INC     ?= $(shell $(CASPERFPGA27_PY) -c "import distutils.sysconfig; print(distutils.sysconfig.get_python_inc())" 2>/dev/null || printf '%s' "$(PY27_SEED_DIR)/include/python2.7")
#  Flags de include do Python 2.7 do venv (o `Python.h` do interpretador).
#  O pyconfig.h por arquitetura NAO entra por `-I`: o Debian/Ubuntu mantem a
#  glibc do host em /usr/include/<tripla>, e expor essa pasta no build do
#  sysroot troca as headers de glibc antigas pelas do host. A receita leva so'
#  o pyconfig.h para dentro do include do sysroot (veja progska_portable).
PROGSKA_PY2_INCS    ?= $(shell $(CASPERFPGA27_PY) -c "import distutils.sysconfig; print('-I' + distutils.sysconfig.get_python_inc())" 2>/dev/null || printf '%s' "-I$(PY27_SEED_DIR)/include/python2.7")
#  tripla multiarch do Python 2.7 (vazia quando o interpretador nao separa o
#  pyconfig.h, caso do ambiente semente do conda)
PROGSKA_PY2_MULTIARCH    ?= $(shell $(CASPERFPGA27_PY) -c "import distutils.sysconfig; print(distutils.sysconfig.get_config_var('MULTIARCH') or '')" 2>/dev/null)
PROGSKA_PY2_ARCH_PYCONFIG := $(dir $(PROGSKA_PY2_INC))$(PROGSKA_PY2_MULTIARCH)/python2.7/pyconfig.h
PROGSKA_PKG_DIR     := $(CASPERFPGA27_VENV)/lib/python2.7/site-packages/casperfpga
PROGSKA_INPLACE_SO  := $(CASPERFPGA_REPO)/src/progska.so

.PHONY: skarab_py27_venv py27_venv \
        progska_build progska_install progska_clean \
        progska_sysroot progska_portable \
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

progska_sysroot: ## Cria o ambiente de compilacao portatil (sysroot 2.17 + gcc do conda-forge)
	@if [ -x "$(PROGSKA_CC)" ]; then \
		echo "  ambiente : $(PROGSKA_SYSROOT_ENV) (ja existe)"; \
	else \
		echo "  ambiente : $(PROGSKA_SYSROOT_ENV)"; \
		echo "             sysroot_linux-64=$(PROGSKA_GLIBC) + gcc_linux-64 + libxcrypt (conda-forge)"; \
		"$(PROGSKA_CONDA)" create -y -p "$(PROGSKA_SYSROOT_ENV)" -c conda-forge \
			sysroot_linux-64=$(PROGSKA_GLIBC) gcc_linux-64 >/dev/null || exit 1; \
		"$(PROGSKA_CONDA)" install -y -p "$(PROGSKA_SYSROOT_ENV)" -c conda-forge \
			libxcrypt >/dev/null || exit 1; \
	fi

progska_portable: progska_sysroot ## Compila progska.so e progska contra o sysroot (binarios portateis entre hosts)
	@if [ ! -x "$(CASPERFPGA27_PY)" ]; then \
		echo "  [erro] venv python2.7 ausente; rode: make skarab_py27_venv"; exit 1; \
	fi
	@if [ ! -f "$(PROGSKA_PY2_INC)/Python.h" ]; then \
		echo "  [erro] headers do Python 2.7 ausentes em $(PROGSKA_PY2_INC)"; exit 1; \
	fi
	@set -e; src="$(PROGSKA_DIR)"; \
	echo "  compilador: $(PROGSKA_CC)"; \
	if [ -n "$(PROGSKA_PY2_MULTIARCH)" ] && [ -f "$(PROGSKA_PY2_ARCH_PYCONFIG)" ]; then \
		echo "  pyconfig.h: $(PROGSKA_PY2_MULTIARCH) (copiado para o include do sysroot)"; \
		mkdir -p "$(PROGSKA_SYSROOT_ENV)/include/$(PROGSKA_PY2_MULTIARCH)/python2.7"; \
		cp -f "$(PROGSKA_PY2_ARCH_PYCONFIG)" \
			"$(PROGSKA_SYSROOT_ENV)/include/$(PROGSKA_PY2_MULTIARCH)/python2.7/pyconfig.h"; \
	fi; \
	"$(PROGSKA_CC)" -std=gnu89 -shared -fPIC -O2 -w \
		-I"$(PROGSKA_SYSROOT_ENV)/include" $(PROGSKA_PY2_INCS) -I"$$src" \
		"$$src/_progska.c" "$$src/progska.c" "$$src/th.c" "$$src/netc.c" \
		-o "$$src/progska.so" -lpthread; \
	make -C "$$src" clean >/dev/null; \
	make -C "$$src" CC="$(PROGSKA_CC)" >/dev/null; \
	install -m 0755 "$$src/progska.so" "$(PROGSKA_INPLACE_SO)"; \
	if [ -d "$(PROGSKA_PKG_DIR)" ]; then \
		install -m 0755 "$$src/progska.so" "$(PROGSKA_PKG_DIR)/progska.so"; \
	else \
		echo "  [aviso] $(PROGSKA_PKG_DIR) nao existe (rode: make casperfpga27_reinstall)"; \
	fi; \
	install -m 0755 "$$src/progska" "$(CASPERFPGA27_VENV)/bin/progska"; \
	echo "  instalado: site-packages/casperfpga/progska.so e bin/progska"; \
	echo "  GLIBC exigido (limite do sysroot: $(PROGSKA_GLIBC)):"; \
	for f in "$$src/progska.so" "$(CASPERFPGA27_VENV)/bin/progska"; do \
		printf '    %-12s %s\n' "$$(basename $$f)" \
			"$$(readelf -V "$$f" 2>/dev/null | grep -oE 'GLIBC_[0-9.]+' | sort -uV | tr '\n' ' ')"; \
	done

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
