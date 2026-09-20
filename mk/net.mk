# =============================================================================
#  mk/net.mk — LAN de instrumentos: DHCP + NAT (192.168.10.0/24)
#  ---------------------------------------------------------------------------
#  bingo-01 é o servidor DHCP e o roteador da bancada:
#
#      enx00e04c103a38   192.168.10.100/24   DHCP (dnsmasq dedicado) + NAT
#      enp5s0            150.165.37.54/24    saída para a internet (campus)
#
#  Faixa dinâmica 192.168.10.150-162 + 192.168.10.164-199 (o .163 fica de fora:
#  é o lease atual do SKARAB, que passa a usar a reserva .254). IPs existentes
#  ficam fixos por reserva (net/reservations.d/).  Nada aqui altera a rede do
#  campus nem o DNS desta máquina (systemd-resolved continua dono da porta 53).
#
#  Documentação: docs/howtos/instrument-network.md
# =============================================================================

NET_DIR       := $(ROOT)/net
NET_INSTALL   := $(NET_DIR)/install.sh
NET_STATUS    := $(NET_DIR)/status.sh
NET_NAT       := $(NET_DIR)/urapuru-nat.sh
NET_LEASES    := $(NET_DIR)/list_leases.sh
NET_RESERV    := $(NET_DIR)/reservations_from_leases.py
NET_SKARAB    := $(NET_DIR)/skarab_dhcp_renew.py
NET_DHCP_CONF := $(NET_DIR)/dnsmasq-urapuru-lan.conf
NET_RESERV_DIR := $(NET_DIR)/reservations.d

# Devem casar com net/dnsmasq-urapuru-lan.conf e com os perfis do NetworkManager
LAN_IF    ?= enx00e04c103a38
WAN_IF    ?= enp5s0
LAN_IP    ?= 192.168.10.100
# O pool tem duas partes: o .163 fica de fora (lease atual do SKARAB). Devem
# casar com net/dnsmasq-urapuru-lan.conf.
DHCP_POOL_A    ?= 192.168.10.150,192.168.10.162
DHCP_POOL_B    ?= 192.168.10.164,192.168.10.199
DHCP_POOL_DESC ?= 192.168.10.150-162 + 192.168.10.164-199 (buraco .163: lease atual do SKARAB)
LINK_ID   ?= 0
SUDO      ?= sudo

# Caminhos onde o net_install instala
SYS_DHCP_CONF  := /etc/dnsmasq-urapuru-lan.conf
SYS_RESERV_DIR := /etc/dnsmasq-urapuru-lan.d
SYS_LEASES     := /var/lib/dnsmasq-urapuru-lan/dnsmasq.leases

.PHONY: net_check net_status net_leases net_reservations net_skarab_renew net_install net_uninstall net_nat_up net_nat_down net_nat_status

net_check: ## Valida a configuracao de DHCP/NAT (sintaxe, scripts) sem root
	@printf '\n\033[1mRede de instrumentos — checagem\033[0m\n'
	@printf '  LAN %s (%s)  ->  WAN %s  ·  faixa %s\n\n' '$(LAN_IF)' '$(LAN_IP)' '$(WAN_IF)' '$(DHCP_POOL_DESC)'
	@tmp=$$(mktemp -d); trap 'rm -rf "$$tmp"' EXIT; \
		sed -e "s#^conf-dir=.*#conf-dir=$$tmp/reservas,*.conf#" \
		    -e "s#^dhcp-leasefile=.*#dhcp-leasefile=$$tmp/leases#" \
		    -e "s#^pid-file=.*#pid-file=$$tmp/dnsmasq.pid#" \
		    "$(NET_DHCP_CONF)" > "$$tmp/dnsmasq.conf"; \
		mkdir -p "$$tmp/reservas"; \
		cp $(NET_RESERV_DIR)/*.conf "$$tmp/reservas/"; \
		if dnsmasq --test --conf-file="$$tmp/dnsmasq.conf" >/dev/null 2>&1; then \
			echo "  [ok] configuracao do dnsmasq (DHCP, somente $(LAN_IF))"; \
		else \
			echo "  [erro] configuracao do dnsmasq:"; \
			dnsmasq --test --conf-file="$$tmp/dnsmasq.conf"; exit 1; \
		fi
	@for s in '$(NET_INSTALL)' '$(NET_STATUS)' '$(NET_NAT)' '$(NET_LEASES)'; do \
		bash -n "$$s" || { echo "  [erro] sintaxe: $$s"; exit 1; }; \
	done; echo "  [ok] sintaxe dos scripts (install/status/nat/leases)"
	@$(PYTHON3) -m py_compile '$(NET_RESERV)' && rm -rf '$(NET_DIR)/__pycache__' \
		&& echo "  [ok] $(notdir $(NET_RESERV))"
	@$(PYTHON3) -m py_compile '$(NET_SKARAB)' && rm -rf '$(NET_DIR)/__pycache__' \
		&& echo "  [ok] $(notdir $(NET_SKARAB))"
	@printf '  [ok] %s reserva(s) em %s/\n' \
		"$$(grep -chE '^[[:space:]]*dhcp-host=' $(NET_RESERV_DIR)/*.conf 2>/dev/null | paste -sd+ | bc)" \
		"net/reservations.d"

net_status: ## Estado do DHCP/NAT da rede de instrumentos (nao precisa de root)
	@$(NET_STATUS)

net_leases: ## Lista os leases DHCP ativos (quem ja pegou endereco)
	@$(NET_LEASES) $(LEASES)

net_reservations: ## Gera dhcp-host= a partir dos leases atuais (congela os IPs)
	@$(PYTHON3) '$(NET_RESERV)' --pool '$(DHCP_POOL_A)' --pool '$(DHCP_POOL_B)' \
		--existing '$(SYS_RESERV_DIR)' --existing '$(NET_RESERV_DIR)' \
		$(if $(LEASES),--leases $(LEASES),) $(if $(OUT),--out $(OUT),)

net_skarab_renew: ## Forca um SKARAB a renovar o DHCP (adotar a reserva) — HOST=<ip> [LINK_ID=0|1]
	@$(call check_py2_encoding,$(NET_SKARAB)) \
	if [ ! -x "$(CASPERFPGA27_PY)" ]; then \
		echo "  [erro] venv python2.7 ausente; rode: make skarab_py27_venv"; exit 1; \
	fi
	@if [ -z "$(HOST)" ]; then \
		echo "  [erro] informe o SKARAB, ex.: make net_skarab_renew HOST=192.168.10.163"; \
		exit 1; \
	fi
	@"$(CASPERFPGA27_PY)" '$(NET_SKARAB)' "$(HOST)" '$(LINK_ID)'

net_install: ## Instala/ativa o DHCP e o NAT (pede a senha do sudo)
	@$(SUDO) '$(NET_INSTALL)'

net_uninstall: ## Desativa e remove o DHCP e o NAT instalados
	@$(SUDO) '$(NET_INSTALL)' --uninstall

net_nat_up: ## Aplica (ou reaplica) as regras de NAT/roteamento
	@$(SUDO) '$(NET_NAT)' up

net_nat_down: ## Remove as regras de NAT/roteamento
	@$(SUDO) '$(NET_NAT)' down

net_nat_status: ## Mostra as regras de NAT/roteamento ativas
	@$(SUDO) '$(NET_NAT)' status
