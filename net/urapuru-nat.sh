#!/usr/bin/env bash
# =============================================================================
#  urapuru-nat.sh — NAT/roteamento da LAN de instrumentos UIRAPURU
#  ---------------------------------------------------------------------------
#  Deixa os clientes da LAN de instrumentos (192.168.10.0/24, anunciada pelo
#  DHCP em urapuru-dhcp.service) alcançarem a internet através da rede do
#  campus (enp5s0).
#
#  Regras aplicadas (idempotentes — remove antes de inserir):
#     nat/POSTROUTING : 192.168.10.0/24 -> enp5s0  MASQUERADE
#     filter/FORWARD  : enx00e04c103a38 -> enp5s0            ACCEPT  (inserida no topo)
#     filter/FORWARD  : enp5s0 -> enx00e04c103a38  RELATED,ESTABLISHED  ACCEPT
#     sysctl          : net.ipv4.ip_forward = 1
#
#  As regras de FORWARD são INSERIDAS (posição 1) de propósito: o Docker costuma
#  deixar a política da chain FORWARD como DROP, e um `-A` no fim nunca seria
#  alcançado.
#
#  Uso:
#     sudo /usr/local/sbin/urapuru-nat.sh up        # aplica
#     sudo /usr/local/sbin/urapuru-nat.sh down      # remove
#     sudo /usr/local/sbin/urapuru-nat.sh status    # mostra o estado
#     make net_nat_up | net_nat_down | net_nat_status
#
#  Variáveis: LAN_IF, WAN_IF, LAN_NET, LAN_IP
# =============================================================================
set -uo pipefail

LAN_IF="${LAN_IF:-enx00e04c103a38}"
WAN_IF="${WAN_IF:-enp5s0}"
LAN_NET="${LAN_NET:-192.168.10.0/24}"
LAN_IP="${LAN_IP:-192.168.10.100}"

MASC_RULE=(-t nat -s "$LAN_NET" -o "$WAN_IF" -j MASQUERADE)
FWD_OUT=(-i "$LAN_IF" -o "$WAN_IF" -j ACCEPT)
FWD_IN=(-i "$WAN_IF" -o "$LAN_IF" -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT)

info() { printf '    %s\n' "$*"; }
ok()   { printf '    [ok] %s\n' "$*"; }
warn() { printf '    [aviso] %s\n' "$*"; }
die()  { printf '    [erro] %s\n' "$*" >&2; exit 1; }

need_root() {
    if [ "$(id -u)" -ne 0 ]; then
        die "precisa de root: sudo $0 ${1:-up}"
    fi
    command -v iptables >/dev/null || die "iptables nao encontrado"
}

# Remove uma regra repetidas vezes (pode haver duplicatas de execucoes antigas).
del_repeated() {  # del_repeated <tabela> <chain> <regra...>
    local table="$1" chain="$2"; shift 2
    local n=0
    while iptables -t "$table" -D "$chain" "$@" 2>/dev/null; do
        n=$((n + 1))
        [ "$n" -lt 20 ] || break
    done
}

exists() {  # exists <tabela> <chain> <regra...>
    local table="$1" chain="$2"; shift 2
    iptables -t "$table" -C "$chain" "$@" 2>/dev/null
}

up() {
    need_root up
    info "habilitando ip_forward"
    sysctl -q -w net.ipv4.ip_forward=1 || die "nao foi possivel habilitar ip_forward"

    info "removendo regras anteriores (idempotencia)"
    del_repeated nat POSTROUTING "${MASC_RULE[@]}"
    del_repeated filter FORWARD "${FWD_OUT[@]}"
    del_repeated filter FORWARD "${FWD_IN[@]}"

    info "MASQUERADE $LAN_NET -> $WAN_IF"
    iptables -t nat -A POSTROUTING "${MASC_RULE[@]}" || die "falha ao aplicar MASQUERADE"

    info "FORWARD $LAN_IF -> $WAN_IF e resposta"
    iptables -I FORWARD 1 "${FWD_IN[@]}"  || die "falha ao liberar o retorno"
    iptables -I FORWARD 1 "${FWD_OUT[@]}" || die "falha ao liberar a saida"

    ok "NAT ativo ($LAN_NET sai como $(ip -4 -o addr show dev "$WAN_IF" 2>/dev/null | awk '{print $4}'))"
}

down() {
    need_root down
    info "removendo MASQUERADE e regras de FORWARD"
    del_repeated nat POSTROUTING "${MASC_RULE[@]}"
    del_repeated filter FORWARD "${FWD_OUT[@]}"
    del_repeated filter FORWARD "${FWD_IN[@]}"
    ok "regras removidas (ip_forward foi deixado como esta)"
}

status() {
    local rc=0
    printf '    LAN %s  WAN %s  rede %s\n' "$LAN_IF" "$WAN_IF" "$LAN_NET"

    if [ "$(cat /proc/sys/net/ipv4/ip_forward)" = "1" ]; then
        ok "ip_forward = 1"
    else
        warn "ip_forward = 0 (clientes ficarao sem internet)"; rc=1
    fi

    if exists nat POSTROUTING "${MASC_RULE[@]}"; then
        ok "MASQUERADE presente"
    else
        warn "MASQUERADE ausente (rode: sudo $0 up)"; rc=1
    fi

    if exists filter FORWARD "${FWD_OUT[@]}"; then
        ok "FORWARD $LAN_IF -> $WAN_IF presente"
    else
        warn "FORWARD de saida ausente"; rc=1
    fi

    local n
    n=$(iptables -t nat -S POSTROUTING 2>/dev/null | grep -c "MASQUERADE" || true)
    info "regras MASQUERADE na tabela nat: ${n:-0} (1 esperada)"
    return "$rc"
}

case "${1:-}" in
    up)     up ;;
    down)   down ;;
    status) status ;;
    *)      printf 'uso: %s {up|down|status}\n' "$0"; exit 2 ;;
esac
