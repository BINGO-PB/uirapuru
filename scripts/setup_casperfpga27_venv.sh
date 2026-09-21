#!/usr/bin/env bash
# =============================================================================
#  setup_casperfpga27_venv.sh
#  ---------------------------------------------------------------------------
#  Cria o virtualenv Python 2.7 "casperfpga27" e instala a biblioteca
#  `casperfpga` a partir do clone local em  repositories/casperfpga:
#     1) `python setup.py build` + `setup.py build_ext --inplace`
#        (compila a extensão C `progska.so` dentro do pacote)
#     2) `python setup.py install`  (instala no venv, não no sistema)
#     3) `make` + `make install PREFIX=<venv>` em `progska/`
#        (compila o utilitário C `progska` e instala em <venv>/bin)
#
#  Obs.: `progska` não ser encontrado dentro da pasta do pacote é um
#  problema conhecido do casperfpga; o passo `build_ext --inplace` deixa
#  `progska.so` em `src/`, e o symlink versionado `casperfpga -> src`
#  passa a resolver tanto o pacote quanto a extensão.
#
#  Contexto: o fluxo CASPER/SKARAB (mlib_devel + casperfpga) ainda depende de
#  Python 2.7. O Ubuntu 24.04 não disponibiliza python2.7 nos repositórios,
#  portanto o script usa, nesta ordem:
#     1) $PY27_PYTHON                     (se informado)
#     2) python2.7 / python2 no PATH
#     3) ambiente semente criado via conda/mamba (venvs/py27-seed)
#        - usando conda-forge (python 2.7.15 + virtualenv)
#  O virtualenv final é criado com `virtualenv` (Python 2.7), ficando em
#  venvs/casperfpga27.
#
#  Uso direto:
#     ./scripts/setup_casperfpga27_venv.sh
#  Via Makefile:
#     make skarab_py27_venv
#
#  Variáveis de ambiente suportadas:
#     FORCE=1                 recria o venv do zero
#     WITH_REQUIREMENTS=0     não instala requirements.txt (apenas o mínimo
#                             necessário para `import casperfpga`)
#     VENV_NAME=...           nome/pasta do venv (padrão: casperfpga27)
#     VENV_DIR=...            caminho completo do venv
#     SEED_ENV_DIR=...        pasta do ambiente semente py2.7
#     CASPERFPGA_REPO=...     caminho do clone local do casperfpga
#     PY27_PYTHON=...         interpretador python2.7 a usar
#     CONDA_BIN=...           binário do conda/mamba a usar
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE_ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd)"

# ------------------------------- Configuração --------------------------------
VENV_NAME="${VENV_NAME:-casperfpga27}"
VENV_DIR="${VENV_DIR:-${WORKSPACE_ROOT}/venvs/${VENV_NAME}}"
SEED_ENV_DIR="${SEED_ENV_DIR:-${WORKSPACE_ROOT}/venvs/py27-seed}"
CASPERFPGA_REPO="${CASPERFPGA_REPO:-${WORKSPACE_ROOT}/repositories/casperfpga}"
WITH_REQUIREMENTS="${WITH_REQUIREMENTS:-1}"
FORCE="${FORCE:-0}"
PY27_PYTHON="${PY27_PYTHON:-}"
CONDA_BIN="${CONDA_BIN:-}"

PIP_OPTS="--disable-pip-version-check"

# ---------------------------------  Saída  -----------------------------------
if [ -t 1 ]; then
    C_RESET=$'\033[0m'; C_INFO=$'\033[36m'; C_OK=$'\033[32m'
    C_WARN=$'\033[33m'; C_ERR=$'\033[31m'; C_BOLD=$'\033[1m'
else
    C_RESET=""; C_INFO=""; C_OK=""; C_WARN=""; C_ERR=""; C_BOLD=""
fi

step() { printf '%s==>%s %s%s%s\n' "$C_INFO" "$C_RESET" "$C_BOLD" "$*" "$C_RESET"; }
info() { printf '    %s\n' "$*"; }
ok()   { printf '%s  [ok]%s %s\n' "$C_OK" "$C_RESET" "$*"; }
warn() { printf '%s  [aviso]%s %s\n' "$C_WARN" "$C_RESET" "$*" >&2; }
die()  { printf '%s  [erro]%s %s\n' "$C_ERR" "$C_RESET" "$*" >&2; exit 1; }

# ------------------------------- Utilitários ---------------------------------
is_py27() {
    local exe="$1"
    [ -n "$exe" ] && [ -x "$exe" ] || return 1
    "$exe" -c 'import sys; raise SystemExit(0 if sys.version_info[:2] == (2, 7) else 1)' \
        >/dev/null 2>&1
}

find_conda() {
    local cand
    if [ -n "$CONDA_BIN" ] && [ -x "$CONDA_BIN" ]; then printf '%s\n' "$CONDA_BIN"; return 0; fi
    if [ -n "${CONDA_EXE:-}" ] && [ -x "${CONDA_EXE}" ]; then printf '%s\n' "$CONDA_EXE"; return 0; fi
    for cand in conda mamba micromamba; do
        if command -v "$cand" >/dev/null 2>&1; then command -v "$cand"; return 0; fi
    done
    for cand in /opt/miniforge3/condabin/conda /opt/conda/bin/conda \
                "$HOME/miniforge3/condabin/conda" "$HOME/miniconda3/bin/conda" \
                "$HOME/anaconda3/bin/conda"; do
        [ -x "$cand" ] && { printf '%s\n' "$cand"; return 0; }
    done
    return 1
}

# --------------------------- Interpretador 2.7 -------------------------------
SEED_PY=""
SEED_KIND=""

resolve_py27() {
    step "Localizando interpretador Python 2.7"

    if [ -n "$PY27_PYTHON" ]; then
        is_py27 "$PY27_PYTHON" || die "PY27_PYTHON='$PY27_PYTHON' não é um Python 2.7 válido."
        SEED_PY="$(readlink -f -- "$PY27_PYTHON")"; SEED_KIND="informado"
        ok "usando PY27_PYTHON: $SEED_PY"; return 0
    fi

    local cand
    for cand in python2.7 python2 python27; do
        if command -v "$cand" >/dev/null 2>&1 && is_py27 "$(command -v "$cand")"; then
            SEED_PY="$(readlink -f -- "$(command -v "$cand")")"; SEED_KIND="sistema"
            ok "encontrado no PATH: $SEED_PY"; return 0
        fi
    done

    if [ -x "${SEED_ENV_DIR}/bin/python2.7" ] && is_py27 "${SEED_ENV_DIR}/bin/python2.7"; then
        SEED_PY="${SEED_ENV_DIR}/bin/python2.7"; SEED_KIND="conda"
        ok "ambiente semente já existe: ${SEED_ENV_DIR}"; return 0
    fi

    local conda
    if ! conda="$(find_conda)"; then
        die "Python 2.7 não encontrado e nenhum conda/mamba disponível.
       Opções:
         - instale um Python 2.7 e rode: PY27_PYTHON=/caminho/python2.7 make skarab_py27_venv
         - instale miniforge/conda e rode novamente este script."
    fi

    info "nenhum Python 2.7 disponível; criando ambiente semente via conda-forge"
    info "conda: $conda"
    "$conda" create -y -p "$SEED_ENV_DIR" python=2.7 virtualenv \
        || die "falha ao criar o ambiente semente Python 2.7 em ${SEED_ENV_DIR}"
    SEED_PY="${SEED_ENV_DIR}/bin/python2.7"; SEED_KIND="conda"
    ok "ambiente semente criado: ${SEED_ENV_DIR} ($("$SEED_PY" --version 2>&1))"
}

# ------------------------ Criação do virtualenv final ------------------------
VIRTUALENV_CMD=()

resolve_virtualenv() {
    step "Verificando o utilitário virtualenv (Python 2.7)"

    if "$SEED_PY" -m virtualenv --version >/dev/null 2>&1; then
        VIRTUALENV_CMD=("$SEED_PY" -m virtualenv)
        ok "virtualenv via módulo: $("$SEED_PY" -m virtualenv --version)"
        return 0
    fi

    if command -v virtualenv >/dev/null 2>&1; then
        VIRTUALENV_CMD=(virtualenv)
        ok "virtualenv via PATH: $(virtualenv --version)"
        return 0
    fi

    if [ "$SEED_KIND" = "conda" ] && [ -n "$(find_conda || true)" ]; then
        info "instalando virtualenv no ambiente semente"
        "$(find_conda)" install -y -p "$SEED_ENV_DIR" virtualenv >/dev/null 2>&1 || true
        if "$SEED_PY" -m virtualenv --version >/dev/null 2>&1; then
            VIRTUALENV_CMD=("$SEED_PY" -m virtualenv)
            ok "virtualenv instalado no ambiente semente"
            return 0
        fi
    fi

    info "tentando bootstrap de pip (ensurepip) para instalar virtualenv"
    if "$SEED_PY" -m ensurepip >/dev/null 2>&1; then
        "$SEED_PY" -m pip install $PIP_OPTS virtualenv >/dev/null 2>&1 || true
        if "$SEED_PY" -m virtualenv --version >/dev/null 2>&1; then
            VIRTUALENV_CMD=("$SEED_PY" -m virtualenv)
            ok "virtualenv instalado via ensurepip"
            return 0
        fi
    fi

    die "não foi possível obter o virtualenv para Python 2.7.
       instale manualmente (ex.: pip2.7 install virtualenv) e rode novamente."
}

create_venv() {
    step "Criando o virtualenv Python 2.7: ${VENV_DIR}"

    if [ -x "${VENV_DIR}/bin/python" ] && is_py27 "${VENV_DIR}/bin/python"; then
        if [ "$FORCE" = "1" ]; then
            info "FORCE=1: removendo virtualenv existente"
            rm -rf -- "$VENV_DIR"
        else
            ok "virtualenv já existe e é Python 2.7 (use FORCE=1 para recriar)"
            return 0
        fi
    elif [ -e "$VENV_DIR" ]; then
        warn "$VENV_DIR existe mas não é um venv Python 2.7 válido"
        if [ "$FORCE" = "1" ]; then
            rm -rf -- "$VENV_DIR"
        else
            die "remova a pasta manualmente ou rode com FORCE=1"
        fi
    fi

    mkdir -p "$(dirname -- "$VENV_DIR")"
    # Sem --no-download o virtualenv semeia pip 20.3.4 + setuptools 44.1.1,
    # que são as últimas versões compatíveis com Python 2.7.
    "${VIRTUALENV_CMD[@]}" -p "$SEED_PY" "$VENV_DIR" >/dev/null \
        || die "falha ao criar o virtualenv em ${VENV_DIR}"

    ok "criado (python $("${VENV_DIR}/bin/python" --version 2>&1), pip $("${VENV_DIR}/bin/pip" --version 2>&1 | awk '{print $2}'), setuptools $("${VENV_DIR}/bin/python" -c 'import setuptools; print(setuptools.__version__)' 2>/dev/null || echo '?'))"
}

# --------------------- Ferramentas de build (setup_requires) ------------------
install_build_tools() {
    local pip="${VENV_DIR}/bin/pip"
    step "Instalando ferramentas de build (setuptools/wheel/katversion)"
    # `katversion` é declarado em setup_requires no setup.py do casperfpga/katcp.
    # Instalá-lo antes evita que o setuptools tente baixá-lo via easy_install
    # (que falha ao resolver dependências py2-only, ex.: packaging novo).
    "$pip" install $PIP_OPTS "setuptools<45" "wheel<0.38" katversion \
        || die "falha ao instalar ferramentas de build (katversion)"
    ok "ferramentas de build prontas"
}

# --------------------- Instalação do casperfpga local ------------------------
# mínimos para `import casperfpga` + PyYAML (config dos scripts de pipeline)
MINIMAL_REQS=(future==0.16.0 ipython==5.3.0 pyyaml==5.4.1)

# O requirements.txt do casperfpga não traz PyYAML, mas os scripts de pipeline
# leem o device profile em YAML: sem ele o script de campo responde
# "PyYAML indisponivel e o payload nao e JSON valido" (exit 2). Instalar sempre.
PIPELINE_REQS=(pyyaml==5.4.1)

install_deps() {
    local pip="${VENV_DIR}/bin/pip"

    if [ ! -f "${CASPERFPGA_REPO}/setup.py" ]; then
        die "clone local do casperfpga não encontrado em ${CASPERFPGA_REPO}
       rode:  make repositories"
    fi

    if [ "$WITH_REQUIREMENTS" = "1" ] && [ -f "${CASPERFPGA_REPO}/requirements.txt" ]; then
        step "Instalando dependências de ${CASPERFPGA_REPO}/requirements.txt"
        if ! "$pip" install $PIP_OPTS -r "${CASPERFPGA_REPO}/requirements.txt"; then
            warn "falha ao instalar requirements.txt completo (ex.: tftpy via git)"
            warn "instalando apenas o mínimo necessário para 'import casperfpga'"
            "$pip" install $PIP_OPTS "${MINIMAL_REQS[@]}" \
                || die "falha ao instalar dependências mínimas"
        fi
    else
        step "Instalando dependências mínimas (WITH_REQUIREMENTS=${WITH_REQUIREMENTS})"
        "$pip" install $PIP_OPTS "${MINIMAL_REQS[@]}" \
            || die "falha ao instalar dependências mínimas"
    fi

    step "Instalando as dependências dos scripts de pipeline (PyYAML)"
    "$pip" install $PIP_OPTS "${PIPELINE_REQS[@]}" \
        || die "falha ao instalar as dependências dos scripts de pipeline"
    ok "PyYAML $("$pip" show pyyaml 2>/dev/null | awk '/^Version:/ {print $2}')"
}

install_casperfpga() {
    local python="${VENV_DIR}/bin/python"
    local pip="${VENV_DIR}/bin/pip"
    local site_packages="${VENV_DIR}/lib/python2.7/site-packages"
    local record="${VENV_DIR}/casperfpga-installed-files.txt"

    step "Instalando casperfpga via setup.py (compilando a extensão C)"
    info "origem : ${CASPERFPGA_REPO}"
    info "destino: ${VENV_DIR} (não instala no sistema)"

    # Remove instalações anteriores (pip/egg) para não haver cópias duplicadas,
    # que fariam o import resolver para a versão errada.
    "$pip" uninstall -y casperfpga >/dev/null 2>&1 || true
    rm -f "${site_packages}"/casperfpga-*.egg \
          "${site_packages}"/casperfpga.egg-link 2>/dev/null || true
    if [ -f "${site_packages}/easy-install.pth" ] && \
       grep -q 'casperfpga-.*\.egg' "${site_packages}/easy-install.pth"; then
        sed -i '/casperfpga-.*\.egg/d' "${site_packages}/easy-install.pth"
    fi

    (
        cd "$CASPERFPGA_REPO" || exit 1
        # 1) compila a extensão C em build/lib.../casperfpga/
        "$python" setup.py build || exit 1
        # 2) copia progska.so para o pacote (src/) - resolve o problema
        #    conhecido do progska não ser achado dentro da pasta casperfpga
        "$python" setup.py build_ext --inplace || exit 1
        # 3) instala de forma plana no venv (mesmo comportamento do pip),
        #    evitando egg zipado e instalação duplicada
        "$python" setup.py install \
            --single-version-externally-managed \
            --record "$record" || exit 1
    ) || die "falha ao instalar casperfpga via setup.py"

    ok "casperfpga instalado via setup.py (com extensão compilada)"
}

# ------------------- Utilitário C progska (make/make install) ----------------
build_progska() {
    local progska_dir="${CASPERFPGA_REPO}/progska"

    if [ ! -f "${progska_dir}/Makefile" ]; then
        warn "Makefile do progska não encontrado em ${progska_dir}; pulando"
        return 0
    fi

    step "Compilando o utilitário progska (C) e instalando no bin do venv"
    info "PREFIX=${VENV_DIR}  (make install -> ${VENV_DIR}/bin/progska)"

    make -C "$progska_dir" clean >/dev/null 2>&1 || true
    make -C "$progska_dir" \
        || die "falha ao compilar progska (${progska_dir})"
    make -C "$progska_dir" install PREFIX="$VENV_DIR" \
        || die "falha ao instalar progska em ${VENV_DIR}/bin"

    [ -x "${VENV_DIR}/bin/progska" ] \
        || die "progska não foi instalado em ${VENV_DIR}/bin"

    ok "progska compilado e instalado em ${VENV_DIR}/bin/progska"
}

verify() {
    step "Validando a instalação"

    # cwd neutro: evita que o symlink versionado 'casperfpga -> src' do clone
    # "sombree" o pacote instalado no venv durante o teste.
    ( cd / && "${VENV_DIR}/bin/python" - <<'PY'
import sys
import casperfpga
import casperfpga.progska as progska
import katcp
import numpy
import tornado
import odict
import yaml
print('    python        : %s' % sys.version.split()[0])
print('    casperfpga    : %s' % casperfpga.__version__)
print('    local         : %s' % casperfpga.__file__)
print('    progska (.so) : %s' % progska.__file__)
print('    progska.upload: %s' % ('ok' if hasattr(progska, 'upload') else 'AUSENTE'))
print('    katcp         : %s' % getattr(katcp, '__version__', 'ok'))
print('    numpy         : %s' % numpy.__version__)
print('    tornado       : %s' % tornado.version)
print('    odict         : ok')
print('    pyyaml        : %s' % yaml.__version__)
PY
    ) || die "o import de casperfpga falhou"
    ok "biblioteca importada com sucesso (extensão C progska ok)"

    if [ -x "${VENV_DIR}/bin/progska" ]; then
        ok "binário progska em ${VENV_DIR}/bin/progska"
    else
        warn "binário progska não encontrado em ${VENV_DIR}/bin"
    fi
}

summary() {
    printf '\n%s%s  Ambiente Python 2.7 pronto  %s\n\n' "$C_OK" "$C_BOLD" "$C_RESET"
    printf '  virtualenv : %s\n' "$VENV_DIR"
    printf '  python     : %s\n' "${VENV_DIR}/bin/python"
    printf '  pip        : %s\n' "${VENV_DIR}/bin/pip"
    printf '  progska    : %s\n' "${VENV_DIR}/bin/progska"
    printf '  fonte 2.7  : %s%s\n' "$SEED_PY" \
        "$([ "$SEED_KIND" = conda ] && printf '  (mantenha a pasta: %s)' "$SEED_ENV_DIR")"
    printf '  casperfpga : clone local %s\n' "$CASPERFPGA_REPO"
    printf '               (instalado via setup.py, extensão progska.so compilada)\n\n'
    printf '  Ativar no shell:\n'
    printf '      source %s/bin/activate\n\n' "$VENV_DIR"
    printf '  Testar rapidamente (fora da pasta do clone):\n'
    printf '      cd / && %s/bin/python -c "import casperfpga, casperfpga.progska"\n' \
        "$VENV_DIR"
    printf '      %s/bin/progska --help\n\n' "$VENV_DIR"
    printf '  Reinstalar após "git pull" no clone local (setup.py + progska):\n'
    printf '      make casperfpga27_reinstall\n\n'
}

main() {
    printf '%s%sUIRAPURU :: venv Python 2.7 + casperfpga (local)%s\n' "$C_BOLD" "$C_INFO" "$C_RESET"
    printf 'workspace: %s\n\n' "$WORKSPACE_ROOT"

    resolve_py27
    resolve_virtualenv
    create_venv
    install_build_tools
    install_deps
    install_casperfpga
    build_progska
    verify
    summary
}

main "$@"
