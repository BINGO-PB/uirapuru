#!/usr/bin/env bash
# =============================================================================
#  install.sh — DHCP + NAT da LAN de instrumentos UIRAPURU (192.168.10.0/24)
#  ---------------------------------------------------------------------------
#  Instala e ativa, nesta máquina (bingo-01):
#
#   1. dnsmasq DEDICADO (somente DHCP, port=0)
#        /etc/dnsmasq-urapuru-lan.conf        (net/dnsmasq-urapuru-lan.conf)
#        /etc/dnsmasq-urapuru-lan.d/*.conf    (net/reservations.d/*)
#        urapuru-dhcp.service                 (net/systemd/urapuru-dhcp.service)
#      escuta APENAS enx00e04c103a38 · faixa 192.168.10.150-199 · reservas fixas
#
#   2. NAT/roteamento para o campus
#        /usr/local/sbin/urapuru-nat.sh       (net/urapuru-nat.sh)
#        /etc/sysctl.d/99-urapuru-router.conf (net/99-urapuru-router.conf)
#        urapuru-nat.service                  (net/systemd/urapuru-nat.service)
#
#   3. Ajustes no NetworkManager
#        - perfil da LAN de instrumentos: remove o gateway inválido (apontava
#          para a própria máquina) e marca ipv4.never-default=yes
#        - põe em quarentena o perfil MALFORMADO "NetworkManager-USRP", que
#          declarava o IP 192.168.10.1 (conflita com a reserva da bingo-02)
#
#  O que este script NÃO faz: instalar pacotes, mexer no resolv.conf ou no
#  systemd-resolved, e alterar a rede do campus (enp5s0 segue 150.165.37.54).
#
#  Uso:
#     sudo net/install.sh                # instala/atualiza e ativa
#     sudo net/install.sh --uninstall    # desativa e remove
#          net/install.sh --dry-run      # mostra o que seria feito (sem root)
#     make net_install                   # == sudo net/install.sh
#
#  Variáveis: LAN_IF, WAN_IF, LAN_IP, LAN_NET, STATE_DIR, DNSMASQ_CONF, ...
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"

# ------------------------------- Configuração --------------------------------
LAN_IF="${LAN_IF:-enx00e04c103a38}"
WAN_IF="${WAN_IF:-enp5s0}"
LAN_IP="${LAN_IP:-192.168.10.100}"
LAN_NET="${LAN_NET:-192.168.10.0/24}"

DNSMASQ_CONF="${DNSMASQ_CONF:-/etc/dnsmasq-urapuru-lan.conf}"
DNSMASQ_CONF_DIR="${DNSMASQ_CONF_DIR:-/etc/dnsmasq-urapuru-lan.d}"
STATE_DIR="${STATE_DIR:-/var/lib/dnsmasq-urapuru-lan}"
NAT_SCRIPT="${NAT_SCRIPT:-/usr/local/sbin/urapuru-nat.sh}"
SYSCTL_CONF="${SYSCTL_CONF:-/etc/sysctl.d/99-urapuru-router.conf}"
UNIT_DIR="${UNIT_DIR:-/etc/systemd/system}"
NM_CONF_DIR="${NM_CONF_DIR:-/etc/NetworkManager/system-connections}"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/urapuru-net}"

DHCP_UNIT="urapuru-dhcp.service"
NAT_UNIT="urapuru-nat.service"

DRY_RUN=0
DO_UNINSTALL=0

# ---------------------------------  Saída  -----------------------------------
if [ -t 1 ]; then
    C_RESET=$'\033[0m'; C_INFO=$'\033[36m'; C_OK=$'\033[32m'
    C_WARN=$'\033[33m'; C_ERR=$'\033[31m'; C_BOLD=$'\033[1m'
else
    C_RESET=""; C_INFO=""; C_OK=""; C_WARN=""; C_ERR=""; C_BOLD=""
fi

step() { printf '%s==>%s %s%s%s\n' "$C_INFO" "$C_RESET" "$C_BOLD" "$*" "$C_RESET"; }
info() { printf '    %s\n' "$*"; }
ok()   { printf '    %s[ok]%s %s\n' "$C_OK" "$C_RESET" "$*"; }
warn() { printf '    %s[aviso]%s %s\n' "$C_WARN" "$C_RESET" "$*"; }
die()  { printf '    %s[erro]%s %s\n' "$C_ERR" "$C_RESET" "$*" >&2; exit 1; }

# Executa (ou apenas mostra, em --dry-run) o comando pedido.
run() {
    if [ "$DRY_RUN" -eq 1 ]; then
        printf '    [dry-run] %s\n' "$*"
        return 0
    fi
    "$@"
}

# ------------------------------- Pré-requisitos ------------------------------
preflight() {
    step "verificando pre-requisitos"

    if [ "$DRY_RUN" -eq 0 ] && [ "$(id -u)" -ne 0 ]; then
        die "precisa de root: sudo $0 ${DO_UNINSTALL:+--uninstall}"
    fi

    for f in \
        "$SCRIPT_DIR/dnsmasq-urapuru-lan.conf" \
        "$SCRIPT_DIR/urapuru-nat.sh" \
        "$SCRIPT_DIR/99-urapuru-router.conf" \
        "$SCRIPT_DIR/systemd/$DHCP_UNIT" \
        "$SCRIPT_DIR/systemd/$NAT_UNIT"
    do
        [ -f "$f" ] || die "arquivo do projeto ausente: $f"
    done
    [ -d "$SCRIPT_DIR/reservations.d" ] || die "diretorio ausente: $SCRIPT_DIR/reservations.d"

    command -v dnsmasq >/dev/null || die "dnsmasq nao encontrado (instale dnsmasq-base)"
    dnsmasq --version | grep -q DHCP || die "dnsmasq sem suporte a DHCP"

    if ip link show "$LAN_IF" >/dev/null 2>&1; then
        local addrs
        addrs="$(ip -4 -o addr show dev "$LAN_IF" | awk '{print $4}' | tr '\n' ' ')"
        if [ -z "$addrs" ]; then
            warn "$LAN_IF existe mas nao tem IPv4 configurado"
        else
            info "$LAN_IF: $addrs"
        fi
        case " $addrs " in
            *" $LAN_IP/"*) : ;;
            *) warn "$LAN_IF nao tem $LAN_IP — o DHCP nao sobe sem esse endereco" ;;
        esac
    else
        die "interface $LAN_IF nao existe nesta maquina"
    fi

    if ip link show "$WAN_IF" >/dev/null 2>&1; then
        info "$WAN_IF: $(ip -4 -o addr show dev "$WAN_IF" | awk '{print $4}' | tr '\n' ' ')"
    else
        warn "interface de saida $WAN_IF nao existe — o NAT nao tera efeito"
    fi
    ok "pre-requisitos verificados"
}

# ------------------------------- 1. Arquivos ---------------------------------
install_files() {
    step "instalando arquivos de configuracao"

    run install -m 0644 "$SCRIPT_DIR/dnsmasq-urapuru-lan.conf" "$DNSMASQ_CONF"
    info "$DNSMASQ_CONF"

    run install -d -m 0755 "$DNSMASQ_CONF_DIR"
    for f in "$SCRIPT_DIR"/reservations.d/*.conf; do
        run install -m 0644 "$f" "$DNSMASQ_CONF_DIR/$(basename "$f")"
        info "$DNSMASQ_CONF_DIR/$(basename "$f")"
    done

    # O diretório de estado é criado pelo StateDirectory da unit; aqui só
    # garantimos a existência (e o dono) antes de subir o serviço. Modo 0755
    # para que `make net_leases` funcione sem root.
    run install -d -o dnsmasq -g nogroup -m 0755 "$STATE_DIR"
    info "$STATE_DIR (dono: dnsmasq)"

    run install -m 0755 "$SCRIPT_DIR/urapuru-nat.sh" "$NAT_SCRIPT"
    info "$NAT_SCRIPT"

    run install -m 0644 "$SCRIPT_DIR/99-urapuru-router.conf" "$SYSCTL_CONF"
    info "$SYSCTL_CONF"

    run install -m 0644 "$SCRIPT_DIR/systemd/$DHCP_UNIT" "$UNIT_DIR/$DHCP_UNIT"
    run install -m 0644 "$SCRIPT_DIR/systemd/$NAT_UNIT"  "$UNIT_DIR/$NAT_UNIT"
    info "$UNIT_DIR/{$DHCP_UNIT,$NAT_UNIT}"

    ok "arquivos instalados"
}

# --------------------------- 2. Ajustes no NM --------------------------------
fix_networkmanager() {
    step "ajustando o NetworkManager"

    if [ "$DRY_RUN" -eq 0 ] && ! command -v nmcli >/dev/null; then
        warn "nmcli nao encontrado — pulando ajustes do NetworkManager"
        return 0
    fi

    # (a) Perfil da LAN de instrumentos: o gateway atual aponta para a própria
    #     máquina (192.168.10.100), o que cria uma rota default inútil.
    local uuid=""
    uuid="$(nmcli -t -f UUID,DEVICE connection show 2>/dev/null \
            | awk -F: -v d="$LAN_IF" '$2 == d {print $1; exit}')"
    if [ -n "$uuid" ]; then
        info "perfil da LAN de instrumentos: $uuid ($LAN_IF)"
        run nmcli connection modify "$uuid" ipv4.gateway "" ipv4.never-default yes
        run nmcli device reapply "$LAN_IF"
        ok "gateway invalido removido e never-default=yes"
    else
        warn "nenhum perfil NetworkManager ativo em $LAN_IF"
    fi

    # (b) Perfil órfão/malformado que declara 192.168.10.1 (conflita com a
    #     reserva da bingo-02). Não é carregado pelo NM, mas fica no caminho.
    local orphan="$NM_CONF_DIR/NetworkManager-USRP"
    if [ -f "$orphan" ]; then
        local stamp
        stamp="$(date +%Y%m%d-%H%M%S)"
        info "pondo em quarentena o perfil malformado NetworkManager-USRP"
        run install -d -m 0755 "$BACKUP_DIR"
        run mv "$orphan" "$BACKUP_DIR/NetworkManager-USRP.$stamp.bak"
        ok "backup: $BACKUP_DIR/NetworkManager-USRP.$stamp.bak"
    fi

    run nmcli connection reload || true
}

# -------------------------- 3. Serviços systemd ------------------------------
enable_services() {
    step "testando a configuracao do dnsmasq"
    if [ "$DRY_RUN" -eq 1 ]; then
        printf '    [dry-run] dnsmasq --test --conf-file=%s\n' "$DNSMASQ_CONF"
    else
        dnsmasq --test --conf-file="$DNSMASQ_CONF" || die "configuracao invalida — nada foi ativado"
        ok "sintaxe OK"
    fi

    step "ativando os servicos"
    run sysctl -q --system
    run systemctl daemon-reload
    run systemctl enable "$NAT_UNIT"
    run systemctl enable "$DHCP_UNIT"
    # RESTART (e não `enable --now`): o dnsmasq lê faixa e reservas apenas na
    # inicialização — com o serviço já ativo, a config nova não valeria até o
    # próximo boot. A interrupção é de frações de segundo.
    run systemctl restart "$NAT_UNIT"
    run systemctl restart "$DHCP_UNIT"
    ok "urapuru-nat.service e urapuru-dhcp.service habilitados e reiniciados com a config atual"
}

# --------------------------------- 4. Verificação ----------------------------
verify() {
    step "verificando"
    if [ "$DRY_RUN" -eq 1 ]; then
        printf '    [dry-run] systemctl is-active %s %s; ss -ulpn | grep :67\n' "$DHCP_UNIT" "$NAT_UNIT"
        return 0
    fi

    local state
    for u in "$DHCP_UNIT" "$NAT_UNIT"; do
        state="$(systemctl is-active "$u" 2>/dev/null || true)"
        if [ "$state" = "active" ]; then ok "$u: active"; else warn "$u: $state"; fi
    done

    if ss -ulpn 2>/dev/null | grep -qE ':67\b'; then
        ok "porta 67/udp (DHCP) escutando:"
        ss -ulpn 2>/dev/null | grep -E ':67\b' | sed 's/^/        /'
    else
        warn "nada escutando em 67/udp — veja: journalctl -u $DHCP_UNIT -n 40"
    fi

    "$NAT_SCRIPT" status || true

    if [ -f "$STATE_DIR/dnsmasq.leases" ]; then
        info "leases: $STATE_DIR/dnsmasq.leases ($(wc -l < "$STATE_DIR/dnsmasq.leases") ativos)"
    else
        info "nenhum lease ainda (arquivo criado na primeira requisicao)"
    fi
}

uninstall() {
    step "desativando e removendo os servicos"
    run systemctl disable --now "$DHCP_UNIT" "$NAT_UNIT" || true
    run "$NAT_SCRIPT" down || true
    run rm -f "$UNIT_DIR/$DHCP_UNIT" "$UNIT_DIR/$NAT_UNIT"
    run systemctl daemon-reload
    run systemctl reset-failed "$DHCP_UNIT" "$NAT_UNIT" || true

    step "removendo arquivos de configuracao"
    run rm -f "$DNSMASQ_CONF" "$SYSCTL_CONF" "$NAT_SCRIPT"
    run rm -rf "$DNSMASQ_CONF_DIR"
    run rm -rf "$STATE_DIR"
    ok "removidos (os ajustes do NetworkManager NAO sao revertidos)"

    warn "o perfil NetworkManager-USRP continua em quarentena em $BACKUP_DIR"
    warn "ip_forward segue = $(cat /proc/sys/net/ipv4/ip_forward) (o Docker tambem o habilita)"
}

summary() {
    printf '\n%s=== resumo ===%s\n' "$C_BOLD" "$C_RESET"
    printf '    LAN de instrumentos : %s  %s/24  (esta maquina)\n' "$LAN_IF" "$LAN_IP"
    printf '    faixa DHCP          : 192.168.10.150-162 + 192.168.10.164-199  (12 h)\n'
    printf '                          .163 fica de fora: e o lease atual do SKARAB\n'
    printf '    reservas fixas      : %s/*.conf\n' "$DNSMASQ_CONF_DIR"
    printf '                          skarab-01  06:50:02:0f:04:00 -> 192.168.10.254\n'
    printf '    saida / NAT         : %s (MASQUERADE)\n' "$WAN_IF"
    printf '    roteador anunciado  : %s\n' "$LAN_IP"
    printf '    DNS anunciado       : 8.8.8.8, 8.8.4.4 (via NAT)\n'
    printf '\n    %sproximos passos%s\n' "$C_BOLD" "$C_RESET"
    printf '      make net_status                 # estado do DHCP/NAT\n'
    printf '      make net_leases                 # quem ja pegou endereco\n'
    printf '      make net_reservations           # gerar reservas fixas dos leases\n'
    printf '      make net_skarab_renew HOST=<ip do skarab>   # adotar a reserva .254\n'
    printf '      sudo journalctl -u urapuru-dhcp -f   # ver DISCOVER/REQUEST\n'
    printf '    (para congelar o IP de um equipamento: cole a linha dhcp-host= em\n'
    printf '     net/reservations.d/ e rode `make net_install` de novo)\n\n'
}

main() {
    while [ $# -gt 0 ]; do
        case "$1" in
            --dry-run)   DRY_RUN=1 ;;
            --uninstall) DO_UNINSTALL=1 ;;
            -h|--help)   sed -n '2,40p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
            *)           die "argumento desconhecido: $1 (use --dry-run|--uninstall|--help)" ;;
        esac
        shift
    done

    [ "$DRY_RUN" -eq 1 ] && printf '\n%s### MODO DRY-RUN: nada sera alterado ###%s\n' "$C_WARN" "$C_RESET"

    preflight

    if [ "$DO_UNINSTALL" -eq 1 ]; then
        uninstall
        printf '\n'
        return 0
    fi

    install_files
    fix_networkmanager
    enable_services
    verify
    summary
}

main "$@"
