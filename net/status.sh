#!/usr/bin/env bash
# =============================================================================
#  status.sh — estado do DHCP + NAT da LAN de instrumentos UIRAPURU
#  ---------------------------------------------------------------------------
#  Somente leitura: não precisa de root e não altera nada. Mostra:
#     - endereço da interface da LAN de instrumentos e rota default
#     - estado dos serviços (urapuru-dhcp / urapuru-nat)
#     - porta 67/udp (DHCP) e teste de sintaxe da configuração instalada
#     - reservas fixas (com checagem de conflito e de faixa)
#     - leases ativos
#     - regras de NAT/roteamento
#     - últimas linhas do journal do dnsmasq
#
#  Uso:  net/status.sh        ou        make net_status
#  Variáveis: LAN_IF, WAN_IF, DHCP_LEASES, DNSMASQ_CONF, DNSMASQ_CONF_DIR
# =============================================================================
set -uo pipefail

LAN_IF="${LAN_IF:-enx00e04c103a38}"
WAN_IF="${WAN_IF:-enp5s0}"
DHCP_LEASES="${DHCP_LEASES:-/var/lib/dnsmasq-urapuru-lan/dnsmasq.leases}"
DNSMASQ_CONF="${DNSMASQ_CONF:-/etc/dnsmasq-urapuru-lan.conf}"
DNSMASQ_CONF_DIR="${DNSMASQ_CONF_DIR:-/etc/dnsmasq-urapuru-lan.d}"
DHCP_UNIT="urapuru-dhcp.service"
NAT_UNIT="urapuru-nat.service"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
shopt -s nullglob

if [ -t 1 ]; then
    C_RESET=$'\033[0m'; C_INFO=$'\033[36m'; C_OK=$'\033[32m'
    C_WARN=$'\033[33m'; C_BOLD=$'\033[1m'; C_DIM=$'\033[2m'
else
    C_RESET=""; C_INFO=""; C_OK=""; C_WARN=""; C_BOLD=""; C_DIM=""
fi

head() { printf '\n%s%s%s\n' "$C_BOLD" "$*" "$C_RESET"; }
info() { printf '    %s\n' "$*"; }
ok()   { printf '    %s[ok]%s %s\n' "$C_OK" "$C_RESET" "$*"; }
warn() { printf '    %s[aviso]%s %s\n' "$C_WARN" "$C_RESET" "$*"; }
dim()  { printf '    %s%s%s\n' "$C_DIM" "$*" "$C_RESET"; }
pv()   { printf '    %-22s %s\n' "$1" "$2"; }

# Faixas dinamicas declaradas no dnsmasq, no formato "150-162 164-199" (octeto
# final). Le do config instalado; se ele ainda nao existir, do repositorio.
pool_spec() {
    local conf=""
    for c in "$DNSMASQ_CONF" "$SCRIPT_DIR/dnsmasq-urapuru-lan.conf"; do
        [ -f "$c" ] && { conf="$c"; break; }
    done
    [ -n "$conf" ] || return 0
    grep -hE '^[[:space:]]*dhcp-range=' "$conf" 2>/dev/null \
        | sed 's/^[[:space:]]*dhcp-range=//' \
        | awk -F, '{ if (NF >= 2) { split($1, a, "."); split($2, b, "."); printf "%s-%s ", a[4], b[4] } }'
}

# ------------------------------ Interface ------------------------------------
head "interface da LAN de instrumentos ($LAN_IF)"
if ip link show "$LAN_IF" >/dev/null 2>&1; then
    pv "endereco:" "$(ip -4 -o addr show dev "$LAN_IF" | awk '{print $4}' | tr '\n' ' ')"
    pv "estado do link:" "$(ip -o link show dev "$LAN_IF" | sed -n 's/.*state \([A-Z]*\).*/\1/p')"
    ip -4 route show dev "$LAN_IF" | sed 's/^/    rota:             /'
    info "rotas default:"
    while read -r line; do
        [ -n "$line" ] && printf '      %s\n' "$line"
    done < <(ip -4 route show default)
else
    warn "interface $LAN_IF nao existe"
fi
if ip link show "$WAN_IF" >/dev/null 2>&1; then
    ip -4 -o addr show dev "$WAN_IF" | awk '{printf "    saida (%s): %s\n", "'"$WAN_IF"'", $4}'
fi

# ------------------------------- Serviços ------------------------------------
head "servicos"
for u in "$DHCP_UNIT" "$NAT_UNIT"; do
    if ! systemctl list-unit-files "$u" >/dev/null 2>&1 || \
       [ -z "$(systemctl list-unit-files "$u" --no-legend 2>/dev/null)" ]; then
        warn "$u: NAO INSTALADO (rode: make net_install)"
        continue
    fi
    pv "$u" "$(systemctl is-active "$u" 2>/dev/null) / $(systemctl is-enabled "$u" 2>/dev/null)"
done

# ----------------------------- Porta 67 / DHCP -------------------------------
head "porta 67/udp (DHCP)"
if ss -ulpn 2>/dev/null | grep -qE ':67\b'; then
    ss -ulpn 2>/dev/null | grep -E ':67\b' | sed 's/^/    /'
else
    warn "nada escutando em 67/udp (servico parado ou interface ausente no boot?)"
fi

# ------------------- Instalado x repositorio (o que falta publicar) ----------
head "instalado x repositorio"
inst_paths=(
    "$DNSMASQ_CONF"
    /etc/systemd/system/urapuru-dhcp.service
    /etc/systemd/system/urapuru-nat.service
    /usr/local/sbin/urapuru-nat.sh
    /etc/sysctl.d/99-urapuru-router.conf
)
repo_paths=(
    "$SCRIPT_DIR/dnsmasq-urapuru-lan.conf"
    "$SCRIPT_DIR/systemd/urapuru-dhcp.service"
    "$SCRIPT_DIR/systemd/urapuru-nat.service"
    "$SCRIPT_DIR/urapuru-nat.sh"
    "$SCRIPT_DIR/99-urapuru-router.conf"
)
desatualizados=0
for i in "${!inst_paths[@]}"; do
    inst="${inst_paths[$i]}"; repo="${repo_paths[$i]}"
    if [ ! -e "$inst" ]; then
        warn "NAO INSTALADO: $inst"
        desatualizados=$((desatualizados + 1))
    elif [ -r "$inst" ] && [ -r "$repo" ] && ! cmp -s "$inst" "$repo"; then
        warn "DIFERENTE do repositorio: $inst"
        desatualizados=$((desatualizados + 1))
    else
        ok "$(basename "$inst") em dia"
    fi
done
for f in "$SCRIPT_DIR"/reservations.d/*.conf; do
    b="$(basename "$f")"
    if [ ! -e "$DNSMASQ_CONF_DIR/$b" ]; then
        warn "RESERVA NAO INSTALADA: $b"
        desatualizados=$((desatualizados + 1))
    elif [ -r "$DNSMASQ_CONF_DIR/$b" ] && ! cmp -s "$DNSMASQ_CONF_DIR/$b" "$f"; then
        warn "RESERVA DIFERENTE do repositorio: $b"
        desatualizados=$((desatualizados + 1))
    fi
done
if [ "$desatualizados" -gt 0 ]; then
    info "==> $desatualizados item(ns) a publicar:  make net_install"
else
    ok "tudo o que esta no repositorio esta publicado"
fi

# ------------------------------- Configuração --------------------------------
head "configuracao instalada"
if [ -f "$DNSMASQ_CONF" ]; then
    ok "$DNSMASQ_CONF ($(stat -c '%U:%G %a' "$DNSMASQ_CONF" 2>/dev/null))"
    if dnsmasq --test --conf-file="$DNSMASQ_CONF" >/tmp/.urapuru-dnsmasq-test 2>&1; then
        ok "sintaxe: $(cat /tmp/.urapuru-dnsmasq-test)"
    else
        warn "sintaxe: $(cat /tmp/.urapuru-dnsmasq-test)"
    fi
    grep -E '^(dhcp-range|dhcp-option=option:router|port|interface)=' "$DNSMASQ_CONF" | sed 's/^/    /'
    rm -f /tmp/.urapuru-dnsmasq-test
else
    warn "$DNSMASQ_CONF nao existe (rode: make net_install)"
fi

# --------------------------------- Reservas ----------------------------------
head "reservas fixas (dhcp-host)"
res_files=()
if compgen -G "$DNSMASQ_CONF_DIR/*.conf" >/dev/null; then
    res_files=("$DNSMASQ_CONF_DIR"/*.conf)
    res_origem="instaladas ($DNSMASQ_CONF_DIR)"
else
    res_files=("$SCRIPT_DIR"/reservations.d/*.conf)
    res_origem="do repositorio (nada instalado em $DNSMASQ_CONF_DIR)"
fi

if [ "${#res_files[@]}" -eq 0 ]; then
    warn "nenhum arquivo de reserva encontrado"
else
    mapfile -t lines < <(grep -hE '^[[:space:]]*dhcp-host=' "${res_files[@]}" 2>/dev/null \
                         | sed 's/^[[:space:]]*dhcp-host=//')
    printf '    %-18s %-18s %s\n' "IP" "MAC" "NOME"
    for l in "${lines[@]:-}"; do
        [ -n "${l:-}" ] || continue
        IFS=',' read -r mac ip name _rest <<< "$l"
        printf '    %-18s %-18s %s\n' "$ip" "$mac" "${name:-—}"
    done
    info "$(printf '%d reserva(s) em %d arquivo(s), %s' "${#lines[@]}" "${#res_files[@]}" "$res_origem")"

    # conflitos: mesmo IP (ou mesmo MAC) em duas reservas
    dup_ip="$(printf '%s\n' "${lines[@]:-}" | awk -F, 'NF{print $2}' | sort | uniq -d)"
    [ -n "$dup_ip" ] && warn "IP reservado mais de uma vez: $(printf '%s ' $dup_ip)"
    dup_mac="$(printf '%s\n' "${lines[@]:-}" | awk -F, 'NF{ m = $1; gsub(/[^0-9a-fA-F]/, "", m); print tolower(m) }' | sort | uniq -d)"
    [ -n "$dup_mac" ] && warn "MAC com mais de uma reserva (o dnsmasq usa so uma): $(printf '%s ' $dup_mac)"

    # IPs reservados dentro de alguma faixa dinamica (seriam entregues a outro)
    pool="$(pool_spec)"
    if [ -n "$pool" ]; then
        inrange="$(printf '%s\n' "${lines[@]:-}" | awk -F, -v spec="$pool" '
            NF { split($2, o, "."); ip = o[4] + 0
                 n = split(spec, r, " ")
                 for (i = 1; i <= n; i++) {
                     if (r[i] == "") continue
                     split(r[i], lim, "-")
                     if (ip >= lim[1] + 0 && ip <= lim[2] + 0) { print $2; break }
                 } }')"
        [ -n "$inrange" ] && warn "IP reservado DENTRO da faixa dinamica ($pool): $(printf '%s ' $inrange)"
        dim "faixas dinamicas: $pool (octeto final)"
    fi
fi

# ---------------------------------- Leases -----------------------------------
head "leases ativos"
if [ -f "$SCRIPT_DIR/list_leases.sh" ]; then
    DHCP_LEASES="$DHCP_LEASES" DNSMASQ_CONF_DIR="$DNSMASQ_CONF_DIR" \
        bash "$SCRIPT_DIR/list_leases.sh"
    info "para congelar um destes IPs:  make net_reservations"
else
    dim "$SCRIPT_DIR/list_leases.sh nao encontrado"
fi

# ------------------------------------ NAT ------------------------------------
head "NAT / roteamento"
info "ip_forward = $(cat /proc/sys/net/ipv4/ip_forward 2>/dev/null)"
if iptables -t nat -S POSTROUTING >/tmp/.urapuru-nat 2>/dev/null; then
    grep -E 'MASQUERADE' /tmp/.urapuru-nat | sed 's/^/    /' || warn "nenhuma regra MASQUERADE"
    iptables -S FORWARD 2>/dev/null | grep -E "$LAN_IF|$WAN_IF" | sed 's/^/    /'
    rm -f /tmp/.urapuru-nat
else
    warn "sem permissao para ler iptables (rode: sudo make net_status)"
fi

# ---------------------------------- Journal ----------------------------------
head "journal ($DHCP_UNIT, ultimas linhas)"
if journalctl -u "$DHCP_UNIT" -n 12 --no-pager 2>/dev/null | tail -12 | sed 's/^/    /'; then
    :
else
    warn "sem acesso ao journal (rode: sudo journalctl -u $DHCP_UNIT -n 40)"
fi
printf '\n'
