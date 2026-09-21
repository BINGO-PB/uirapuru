# Rede de instrumentos UIRAPURU — DHCP e NAT

Configuração do servidor **DHCP** e do **roteamento/NAT** da LAN de instrumentos
(`192.168.10.0/24`), servida pela máquina `bingo-01`.

Tudo vive em `net/` e é acionado pela raiz do Makefile (`mk/net.mk`):

```bash
make net_check          # valida a configuração (não precisa de root)
make net_status         # painel do estado atual (não precisa de root)
make net_install        # instala e ativa (pede a senha do sudo)
make net_uninstall      # desativa e remove
```

---

## 1. Topologia

| Papel | Interface | Endereço | Observação |
|---|---|---|---|
| LAN de instrumentos | `enx00e04c103a38` (USB-Ethernet) | `192.168.10.100/24` | estático, perfil NetworkManager `LAN` |
| Saída para a internet | `enp5s0` | `150.165.37.54/24` | rede do campus, via `150.165.37.254` |

Na LAN de instrumentos, `bingo-01` acumula duas funções:

1. **Servidor DHCP** — `urapuru-dhcp.service` (dnsmasq dedicado, somente DHCP).
2. **Roteador com NAT** — `urapuru-nat.service` (MASQUERADE para `enp5s0`), para
   que os equipamentos da bancada tenham internet/saída.

| Máquina | Endereço | Como obtém o IP |
|---|---|---|
| `bingo-01` | `192.168.10.100` | estático (perfil NM `LAN`) — é o servidor DHCP/roteador |
| `bingo-02` | `192.168.10.1` | reserva fixa por MAC `70:85:c2:de:0d:8a` (hoje tem IP estático próprio) |
| `skarab-01` | `192.168.10.254` | reserva fixa por MAC `06:50:02:0f:04:00` — o MicroBlaze do SKARAB é cliente DHCP |

```mermaid
flowchart LR
    subgraph bancada["bancada · 192.168.10.0/24"]
        B02["bingo-02<br/>192.168.10.1<br/>fixo por reserva"]
        SK["skarab-01<br/>192.168.10.254<br/>fixo por reserva"]
        DYN["notebook · novo equip<br/>192.168.10.150–162 · .164–199<br/>DHCP"]
    end
    B01["bingo-01<br/>enx00e04c103a38 · 192.168.10.100<br/>dnsmasq + NAT"]
    NET(["internet<br/>8.8.8.8"])

    DYN -- "DHCP (porta 67)" --> B01
    B01 -- "enp5s0 · 150.165.37.54 · MASQUERADE" --> NET
```

---

## 2. Decisões de projeto

| Decisão | Por quê |
|---|---|
| **Faixa dinâmica `.150–.162` + `.164–.199`** (12 h) | deixa `.1–.49` livres para os equipamentos existentes, o `.100` para o servidor e mantém o **`.163` fora do pool** — é o lease antigo do SKARAB, que passa a usar a reserva `.254`. Sem esse buraco, outro cliente poderia receber o `.163` enquanto a placa ainda o usa |
| **SKARAB fixado por MAC, não por IP na placa** | o MicroBlaze do SKARAB é **cliente DHCP** (`set_dhcp_init_time`, `reset_dhcp_state_machine`); a doc do Peralex manda haver um servidor DHCP/BOOTP na rede. A reserva é o jeito suportado de fixar o endereço |
| **IPs existentes fixados por MAC** (`dhcp-host=...,infinite`) | "máquinas já conectadas" nunca trocam de endereço, mesmo reiniciando |
| **dnsmasq dedicado, com `port=0`** | `dnsmasq-base` já estava instalado; uma instância própria deixa faixa e reservas explícitas e **não** disputa a porta 53 com o `systemd-resolved` |
| **`interface=enx00e04c103a38` + `bind-interfaces`** | só a LAN de instrumentos é atendida; a rede do campus e as bridges do Docker ficam intocadas |
| **`option:router = 192.168.10.100`** | a própria máquina é o roteador (há NAT); anunciar um gateway que não roteia quebraria os equipamentos |
| **DNS anunciado: `8.8.8.8`, `8.8.4.4`** | atendidos através do NAT. Se preferir que a `bingo-01` faça cache DNS dos clientes, veja o bloco "OPCIONAL" no fim de `net/dnsmasq-urapuru-lan.conf` |
| **Perfil órfão `NetworkManager-USRP` em quarentena** | arquivo malformado (`addresses1=`) que declarava `192.168.10.1` — conflitaria com a reserva da bingo-02. É movido para `/var/backups/urapuru-net/` |

O que a instalação **não** faz: instalar pacotes, alterar `resolv.conf`,
`systemd-resolved`, a rede do campus ou o firewall (o `ufw` está *inativo*
apesar de *habilitado* — se for ativado, libere o DHCP, veja §7).

---

## 3. Arquivos

### No repositório (`net/`)

| Arquivo | Instalado em |
|---|---|
| `dnsmasq-urapuru-lan.conf` | `/etc/dnsmasq-urapuru-lan.conf` |
| `reservations.d/10-maquinas-existentes.conf` | `/etc/dnsmasq-urapuru-lan.d/10-maquinas-existentes.conf` |
| `reservations.d/20-skarab.conf` | `/etc/dnsmasq-urapuru-lan.d/20-skarab.conf` |
| `systemd/urapuru-dhcp.service` | `/etc/systemd/system/urapuru-dhcp.service` |
| `systemd/urapuru-nat.service` | `/etc/systemd/system/urapuru-nat.service` |
| `urapuru-nat.sh` | `/usr/local/sbin/urapuru-nat.sh` |
| `99-urapuru-router.conf` | `/etc/sysctl.d/99-urapuru-router.conf` |
| `99-urapuru-40gbe.conf` | `/etc/sysctl.d/99-urapuru-40gbe.conf` (na máquina que **recebe** o stream, não no roteador) |
| `install.sh`, `status.sh`, `list_leases.sh`, `reservations_from_leases.py`, `skarab_dhcp_renew.py` | (executados no lugar, não são copiados) |

Os dois `99-*` são independentes: o `router` habilita o roteamento do papel de
roteador desta página; o `40gbe` aumenta os buffers de socket da máquina que
recebe o stream SPEAD (ver [Teste do stream UDP](udp-stream-test.md)).

### Estado em tempo de execução

| Caminho | Conteúdo |
|---|---|
| `/var/lib/dnsmasq-urapuru-lan/dnsmasq.leases` | leases concedidos |
| `/run/dnsmasq-urapuru-lan/dnsmasq.pid` | pid do dnsmasq |

### Serviços

```bash
systemctl status urapuru-dhcp urapuru-nat
journalctl -u urapuru-dhcp -f          # DISCOVER/REQUEST/OFFER/ACK em tempo real
journalctl -u urapuru-dhcp -n 50       # histórico
systemctl reload urapuru-nat           # reaplica as regras de NAT
systemctl restart urapuru-dhcp         # recarrega as reservas
```

---

## 4. Instalação

```bash
make net_check        # 1. valida sintaxe/localmente (sem root)
net/install.sh --dry-run   # 2. mostra exatamente o que será alterado
make net_install      # 3. instala e ativa (sudo)
make net_status       # 4. confere
```

O `install.sh` é **idempotente**: rodar de novo atualiza os arquivos e reinicia
os serviços. Ele também:

* remove o gateway inválido do perfil da LAN de instrumentos
  (`ipv4.gateway=192.168.10.100`, que apontava para a própria máquina) e marca
  `ipv4.never-default=yes`;
* põe o perfil malformado `NetworkManager-USRP` em quarentena;
* testa a configuração do dnsmasq **antes** de ativar qualquer serviço
  (se a sintaxe falhar, nada é ativado).

### Só pode existir UM servidor DHCP no segmento

O SKARAB estava em `192.168.10.163` e ele pega IP por **DHCP/BOOTP** — ou seja,
**algum servidor DHCP já operou nesta rede** (provavelmente a `bingo-02`, em
`.1`, que aparece como entrada 0 na cache ARP da própria placa). Dois servidores
DHCP no mesmo segmento fazem os clientes alternarem entre ofertas, com endereços
imprevisíveis.

Antes (ou logo depois) de ativar o serviço aqui, confirme que o DHCP da
`bingo-02` está parado:

```bash
ssh <usuario>@192.168.10.1 'ps aux | grep -E "[d]nsmasq|[d]hcpd|[k]ea"'
```

### Testando a partir de um cliente

Em outra máquina ligada na LAN de instrumentos:

```bash
sudo dhclient -v -r <interface>      # descarta e pede um lease novo
ip -4 addr show <interface>          # deve vir 192.168.10.150-199
ip route                             # default via 192.168.10.100
ping 8.8.8.8                         # internet através do NAT
```

Ou, do lado do servidor, acompanhando em tempo real:

```bash
make net_leases
sudo journalctl -u urapuru-dhcp -f
```

---

## 5. Manter fixo o IP de um equipamento

Há três casos.

**(a) O equipamento já usa um IP fora da faixa dinâmica** (caso da `bingo-02`
em `.1`): basta a reserva por MAC em `net/reservations.d/`.

```conf
dhcp-host=70:85:c2:de:0d:8a,192.168.10.1,bingo-02,infinite
```

**(b) O equipamento está com lease dinâmico** e você quer congelar o IP atual:

```bash
make net_leases                        # veja quem pegou o quê
make net_reservations                  # gera as linhas dhcp-host= (ignora o que já está reservado)
make net_reservations OUT=net/reservations.d/20-descongelados.conf
make net_install                       # aplica
```

O Gerador descarta automaticamente: MACs/IPs já reservados, o IP do servidor
(`.100`) e IPs dentro da faixa dinâmica — estes últimos continuam sendo
entregues pelo pool, o que é normal (a reserva é justamente para *sair* do
pool e virar fixo, então revise antes de aplicar).

**(c) SKARAB (placa CASPER)** — não tem IP configurável na placa: o MicroBlaze é
cliente DHCP na 1GbE. A reserva por MAC é o mecanismo, mas o lease antigo
continua valendo até a placa pedir de novo; para valer **agora**, sem desligar:

```bash
make net_install                                   # publica/instala a reserva
make net_skarab_renew HOST=192.168.10.163           # zera a máquina de estado DHCP
make net_leases                                     # confere o .254
```

O `net_skarab_renew` aceita `LINK_ID=0` (1GbE, padrão) ou `LINK_ID=1` (40GbE) e
usa o `casperfpga` do venv Python 2.7.

Depois de editar qualquer reserva, `make net_check` aponta IPs repetidos,
**MAC repetido** ou IPs reservados **dentro** da faixa dinâmica (que nunca
seriam entregues).

---

## 6. Remover

```bash
make net_uninstall
```

Desativa e remove serviços, configuração e regras de NAT. **Não** desfaz os
ajustes do NetworkManager nem reabilita o perfil `USRP` (o backup continua em
`/var/backups/urapuru-net/`). O `net.ipv4.ip_forward` fica como está — o Docker
também o habilita.

---

## 7. Problemas conhecidos

| Sintoma | Causa provável / o que fazer |
|---|---|
| `urapuru-dhcp` em `failed`; journal com *"unknown interface"* | o adaptador USB ainda não apareceu (ou foi replugado). `Restart=on-failure` recupera sozinho; se persistir, `ip link show enx00e04c103a38` e ajuste `LAN_IF` |
| Cliente recebe IP mas não navega | NAT parado: `make net_nat_status`, `sudo systemctl restart urapuru-nat`. Confira também a rota do campus (`ip -4 route get 8.8.8.8`) |
| Cliente não pega IP nenhum | `ufw` foi ativado? então libere: `sudo ufw allow in on enx00e04c103a38` e `sudo ufw route allow in on enx00e04c103a38 out on enp5s0` |
| Equipamento pega um IP da faixa dinâmica mesmo tendo reserva | MAC da reserva não bate (maiúsculas, `:` vs `-`) ou o equipamento tem IP **estático** configurado nele mesmo — nesse caso ele nem fala DHCP |
| Dois equipamentos com o mesmo IP | reserva duplicada: `make net_check` aponta |
| Rota default estranha apontando para `enx00e04c103a38` | o gateway inválido voltou no perfil `LAN`; rode `make net_install` (ou `sudo nmcli con mod <uuid> ipv4.gateway "" ipv4.never-default yes`) |
| Alterei `net/*.conf` e nada mudou | os arquivos só valem **instalados**: rode `make net_install` |
| SKARAB continua no IP antigo (`.163`) depois de instalar a reserva | o lease antigo ainda é válido: `make net_skarab_renew HOST=<ip da placa>` |
| Placas/clientes pegando endereços imprevisíveis | há outro servidor DHCP no segmento — pare o da `bingo-02` (§4) |
| Dois registros `dhcp-host=` com o mesmo MAC | o dnsmasq usa **um** deles; `make net_status` aponta o MAC repetido |

> Observação de levantamento (2026-09-19): o **skarab-01** foi encontrado em
> `192.168.10.163` com MAC `06:50:02:0f:04:00` (família CASPER `06:50:02:xx:xx:00`,
> bit *locally administered* ligado) — dump do 1GbE com
> `C_RD_ETH_IF_LINK_UP_ADDR = 0x000F0063`. A cache ARP da placa mostra a
> `bingo-02` na entrada 0. Além disso há um vizinho IPv6-only visível na
> interface (link-local `fe80::6ad3:5385:5ece:a5cb`, MAC `f4:8e:38:e6:f6:16`,
> Dell) que não respondeu em IPv4 — quando ele pedir um lease, aparecerá em
> `make net_leases`.

---

## 8. Validação já executada (sem hardware cliente)

```bash
make net_check                     # sintaxe do dnsmasq + scripts + ferramentas
net/install.sh --dry-run           # plano completo, sem alterar nada
make net_status                    # interface, serviços, reservas, leases, NAT
make net_leases LEASES=<arquivo>   # tabela de leases (testada com arquivo sintético)
```

Já conferido neste levantamento:

* `dnsmasq --test` aceita a configuração (faixa com o buraco `.163` incluído);
* `systemd-analyze verify` sem reclamações das duas units;
* `net_status` mostra as duas reservas (`bingo-02` `.1`, `skarab-01` `.254`),
  detecta MAC/IP repetido e aponta reservas dentro da faixa dinâmica;
* o gerador de reservas normaliza MAC em qualquer notação
  (`7085.C2DE.0D8A` → `70:85:c2:de:0d:8a`) e ignora IPs do pool;
* o **skarab-01** foi visto em `192.168.10.163` com MAC `06:50:02:0f:04:00`
  (tabela ARP da interface) — a placa está viva e falando na rede.

O teste de concessão real depende de `make net_install` (sudo) e de um
equipamento pedindo endereço — é o primeiro passo depois de instalar.
