#!/usr/bin/env bash
# =============================================================================
#  list_leases.sh — leases DHCP ativos da LAN de instrumentos
#  ---------------------------------------------------------------------------
#  Le o arquivo de leases do dnsmasq e mostra, ordenado por IP:
#      IP · MAC · NOME · EXPIRACAO · se o IP ja tem reserva fixa
#
#  Não precisa de root quando o arquivo de leases é legível (o
#  urapuru-dhcp.service cria o arquivo com modo 0640, dono `dnsmasq`).
#
#  Uso:
#      net/list_leases.sh [ARQUIVO_DE_LEASES]
#      make net_leases
#  Variáveis: DHCP_LEASES, DNSMASQ_CONF_DIR
# =============================================================================
set -uo pipefail

DHCP_LEASES="${DHCP_LEASES:-/var/lib/dnsmasq-urapuru-lan/dnsmasq.leases}"
[ $# -ge 1 ] && DHCP_LEASES="$1"
DNSMASQ_CONF_DIR="${DNSMASQ_CONF_DIR:-/etc/dnsmasq-urapuru-lan.d}"
REPO_RESERV_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)/reservations.d"

if [ ! -e "$DHCP_LEASES" ]; then
    printf '  nenhum lease ainda: %s nao existe (nenhum cliente pediu endereco)\n' "$DHCP_LEASES"
    exit 0
fi
if [ ! -r "$DHCP_LEASES" ]; then
    printf '  [aviso] sem permissao de leitura em %s (rode com sudo)\n' "$DHCP_LEASES"
    exit 1
fi

# IPs que já estão fixados por dhcp-host (reservas instaladas + do repositório)
reserved=""
for dir in "$DNSMASQ_CONF_DIR" "$REPO_RESERV_DIR"; do
    [ -d "$dir" ] || continue
    reserved="$reserved$(grep -hE '^[[:space:]]*dhcp-host=' "$dir"/*.conf 2>/dev/null \
        | sed 's/^[[:space:]]*dhcp-host=[^,]*,//; s/,.*//' | sort -u | tr '\n' ' ')"
done

printf '  %-16s %-18s %-16s %-18s %s\n' "IP" "MAC" "NOME" "EXPIRA" "FIXO"
rows=""
count=0
while read -r expire mac ip name _client; do
    [ "${expire:-}" = "duid" ] && continue
    [ -n "${ip:-}" ] || continue
    if [ "$expire" = "0" ]; then
        when="infinite"
    else
        when="$(date -d "@$expire" '+%Y-%m-%d %H:%M' 2>/dev/null || printf '%s' "$expire")"
    fi
    fixed="-"
    case " $reserved " in *" $ip "*) fixed="sim" ;; esac
    rows="$rows$(printf '%-16s %-18s %-16s %-18s %s\n' "$ip" "$mac" "${name:-*}" "$when" "$fixed")"$'\n'
    count=$((count + 1))
done < "$DHCP_LEASES"

if [ "$count" -eq 0 ]; then
    printf '  arquivo existe mas esta vazio (nenhum cliente pediu endereco ainda)\n'
else
    printf '%s' "$rows" | sort -t. -k4,4n | sed 's/^/  /'
fi
printf '  total: %d lease(s) em %s\n' "$count" "$DHCP_LEASES"
