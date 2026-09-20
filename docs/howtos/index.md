# How-tos

Os runbooks operacionais do projeto. As páginas de campo são escritas em
português — elas são o procedimento que o operador segue no sítio —, enquanto
a documentação de projeto e o código são em inglês.

| Runbook | Quando usar |
|---|---|
| [Control plane](control-plane-quickstart.md) | planejar e lançar uma observação pelo `uirapuru_control` (source de verdade: `observation.toml`) |
| [Sessão de aquisição](acquisition-session.md) | rodar e verificar uma aquisição na placa, com as evidências do ensaio de referência |
| [Teste do stream UDP](udp-stream-test.md) | antes de culpar o firmware: conferir que o SPEAD chega ao destino, isolando rede, porta e taxa |
| [Console serial da SKARAB](serial-console.md) | a placa não responde: comandos do Microblaze e a escada de recuperação |
| [Rede de instrumentos (DHCP/NAT)](instrument-network.md) | endereços, reservas por MAC, NAT da LAN de instrumentos e diagnóstico |
| [Atualização do firmware do ADC](adc-firmware-update.md) | subir/atualizar o firmware das mezzanines ADC4x3G (procedimento de risco) |
| [Validação em campo](field-validation.md) | o que medir e registrar para aceitar uma mudança com hardware |
| [Alvos do Makefile](makefile-targets.md) | referência dos alvos e variáveis do toolchain de campo |

## Ordem típica de um diagnóstico

1. **A placa responde?** `make pipeline_stats` (somente leitura) e, se não
   responder, o [console serial](serial-console.md).
2. **A rede de controle está de pé?** `make net_status` /
   [Rede de instrumentos](instrument-network.md).
3. **O stream chega?** [Teste do stream UDP](udp-stream-test.md) — em outro
   terminal, sem tocar na placa.
4. **A aquisição completa funciona?** `make session` e leia
   `data/sessao_<UTC>.json`.
