# Procedimento operacional — ambiente CASPER e atualização do firmware dos ADCs SKARAB

**Documento:** POP-SKARAB-ADC-001
**Versão:** 0.2 — minuta técnica
**Escopo:** SKARABs do INPE equipadas com duas placas ADC4x3G, instaladas nas mezzanines 0 e 1
**Objetivo:** padronizar a preparação do ambiente, a verificação de versões e a atualização do firmware embarcado das placas ADC.

> **Atenção:** a atualização altera o firmware dos processadores ARM das placas ADC. Deve ser realizada com alimentação estável, acesso de rede confiável e sem interrupção do processo. Se houver dúvida sobre o arquivo de firmware, a mezzanine selecionada ou o estado da placa, interromper o procedimento antes da gravação.

## 1. Configuração homologada para este procedimento

Usar a linha **Stable** da documentação CASPER, e não a linha **Latest**.

| Componente | Versão ou origem adotada |
|---|---|
| Sistema operacional | Ubuntu 16.04 |
| MATLAB | R2018a |
| Vivado | 2019.1.1 |
| Python | 3 |
| `mlib_devel` | repositório Peralex, branch `master` |
| `casperfpga` | repositório Peralex |
| Documentação do Toolflow | CASPER Toolflow, versão `stable` |
| Documentação do ADC | `Peralex/skarab_yb_docs` |
| Firmware requerido nos ADCs | versão 2.3, variante **DDC** |

Repositórios e documentação:

- <https://github.com/Peralex/mlib_devel>
- <https://github.com/Peralex/casperfpga>
- <https://github.com/Peralex/skarab_yb_docs>
- <https://casper-toolflow.readthedocs.io/en/stable/>

### 1.1 Observação sobre compatibilidade

As extensões recentes do Yellow Block do SKARAB ADC — novas taxas de amostragem, taxas de saída, DDCs internos e DDCs/reamostradores no FPGA — foram disponibilizadas nos repositórios da Peralex. Segundo a comunicação do fabricante, essas alterações não haviam sido incorporadas aos repositórios oficiais SARAO/CASPER no momento das orientações. Por isso, este procedimento não deve misturar, sem validação, bibliotecas Peralex com versões mais novas do MATLAB, Vivado ou do Toolflow.

## 2. Arquivos necessários

Antes de iniciar, disponibilizar no computador de controle:

- firmware ADC **DDC**, versão 2.3;
- arquivo de teste `test_skarab_adc_x2_sysclk.fpg`;
- `casperfpga` da Peralex instalado e funcional;
- documentação local ou acessível do repositório `skarab_yb_docs`.

Não usar o firmware **Bypass**. O hardware disponível no INPE não possui a configuração exigida para esse modo.

## 3. Registro inicial obrigatório

Abrir uma ficha de intervenção por SKARAB e registrar:

| Campo | Valor |
|---|---|
| Identificação da SKARAB | |
| Endereço IP | |
| Número de patrimônio/série | |
| Data e hora de início | |
| Operador | |
| Estação de controle | |
| Hash ou identificação do firmware DDC 2.3 | |
| Origem do arquivo de firmware | |
| Hash do `test_skarab_adc_x2_sysclk.fpg` | |

Registrar também todas as versões reportadas pela placa antes da intervenção. A configuração original informada nas mensagens foi:

| Componente | Versão de referência anterior à atualização |
|---|---:|
| Virtex-7 FPGA firmware | 6.2 |
| Virtex-7 FPGA embedded software | 6.1 |
| Virtex-7 FPGA SoC | 6.2 |
| Spartan-3AN FPGA firmware | 1.6 |
| QSFP+ mezzanine embedded software | 1.3 |
| QSFP+ mezzanine bootloader | 1.1 |
| ADC4x3G mezzanine 0 embedded software | 2.1 |
| ADC4x3G mezzanine 1 embedded software | 2.1 |

Esses números são um registro histórico, não uma instrução para rebaixar versões. Qualquer divergência deve ser anotada e avaliada antes da gravação.

## 4. Pré-verificações

1. Confirmar fisicamente que a SKARAB possui ADC4x3G nas posições **Mezzanine 0** e **Mezzanine 1**.
2. Confirmar que a estação usa as versões de software da Seção 1.
3. Na página do ReadTheDocs, verificar no canto inferior esquerdo que a documentação selecionada é **Stable**, não **Latest**.
4. Confirmar acesso de rede contínuo à SKARAB.
5. Confirmar alimentação elétrica estável; não iniciar se houver risco de desligamento ou reinicialização.
6. Ler e arquivar a saída completa de versões da SKARAB.
7. Confirmar que ambos os ADCs ainda precisam da versão 2.3.
8. Conferir que o arquivo escolhido é a variante **DDC**.
9. Confirmar que `test_skarab_adc_x2_sysclk.fpg` corresponde à configuração com dois ADCs.

**Critério para prosseguir:** identificação inequívoca da SKARAB, das duas mezzanines, do firmware DDC 2.3 e do arquivo FPG de teste.

## 5. Atualização do firmware dos ADCs

Executar a sequência de gravação definida na seção **SKARAB ADC firmware version requirements** do repositório `Peralex/skarab_yb_docs`. Os nomes exatos dos scripts, argumentos e arquivos devem ser copiados da versão da documentação que acompanha o firmware utilizado; não devem ser reconstruídos de memória.

### 5.1 Mezzanine 0

1. Selecionar explicitamente a **Mezzanine 0**.
2. Ler novamente a versão atual e guardar a saída.
3. Selecionar o firmware **DDC 2.3**.
4. Executar a gravação sem interromper alimentação, rede ou processo de controle.
5. Aguardar a conclusão completa e a indicação de sucesso.
6. Reinicializar somente quando a documentação da Peralex assim determinar.
7. Ler a versão após a atualização.
8. Confirmar: `ADC4x3G Mezzanine 0 Embedded software version: 2.3`.
9. Anexar o log completo à ficha de intervenção.

### 5.2 Mezzanine 1

1. Selecionar explicitamente a **Mezzanine 1**.
2. Repetir integralmente a sequência aplicada à Mezzanine 0.
3. Confirmar: `ADC4x3G Mezzanine 1 Embedded software version: 2.3`.
4. Anexar o log completo à ficha de intervenção.

> A atualização de uma mezzanine não atualiza automaticamente a outra. As duas placas ADC devem ser tratadas e verificadas separadamente.

## 6. Validação funcional

1. Programar a SKARAB com `test_skarab_adc_x2_sysclk.fpg`.
2. Confirmar que o bitstream carrega sem erro.
3. Confirmar a detecção dos dois ADCs, nas mezzanines 0 e 1.
4. Repetir a leitura de todas as versões e arquivar a saída.
5. Confirmar que ambas as placas reportam firmware embarcado 2.3.
6. Executar o teste dos dois ADCs previsto na documentação Peralex.
7. Registrar, para cada ADC:
   - inicialização;
   - travamento de clock/PLL;
   - estado de sincronismo;
   - presença de dados;
   - mensagens de erro;
   - resultado final: aprovado ou reprovado.

**Critério de aceite:** dois ADCs reconhecidos e operacionais, ambos em firmware DDC 2.3, sem erros de inicialização, clock ou comunicação.

## 7. Conduta em caso de falha

- Não repetir a gravação de forma automática.
- Não experimentar o firmware Bypass.
- Não alternar para versões `Latest` do Toolflow como tentativa de correção.
- Preservar os logs, a saída de versões e a identificação exata do arquivo utilizado.
- Registrar em que etapa ocorreu a falha e se a placa ainda responde pela rede.
- Encaminhar o conjunto de evidências ao suporte técnico antes de nova tentativa.
- Se uma mezzanine foi atualizada e a outra falhou, registrar claramente o estado assimétrico.

## 8. Encerramento e rastreabilidade

Ao final, preencher:

| Verificação | Resultado |
|---|---|
| Mezzanine 0 reporta versão 2.3 | ☐ Sim ☐ Não |
| Mezzanine 1 reporta versão 2.3 | ☐ Sim ☐ Não |
| Firmware utilizado é DDC | ☐ Sim ☐ Não |
| `test_skarab_adc_x2_sysclk.fpg` carregado | ☐ Sim ☐ Não |
| Dois ADCs detectados | ☐ Sim ☐ Não |
| Clock/sincronismo validados | ☐ Sim ☐ Não |
| Logs arquivados | ☐ Sim ☐ Não |
| Resultado global | ☐ Aprovado ☐ Reprovado |

Registrar data e hora de término, nome do operador e localização dos logs.

## 9. Transformação física da SKARAB de slave para master

### 9.1 Finalidade da modificação

O registro fotográfico recebido documenta a transformação **slave→master**. A modificação altera fisicamente o caminho de sincronismo:

- na configuração **slave**, o cabo de sincronismo do ADC termina no conector `Sync IN` do painel traseiro e recebe uma referência externa;
- na configuração **master**, a extremidade desse mesmo cabo é retirada do painel traseiro e conectada ao ponto interno de sincronismo da placa-mãe.

A outra extremidade do cabo permanece ligada ao ADC durante a transformação.

> **Importante:** este procedimento não é uma simples configuração de software e não se relaciona com a branch `master` do `mlib_devel`. Ele exige abertura do equipamento e intervenção no cabeamento coaxial interno.

### 9.2 Recursos e condições de trabalho

Providenciar:

- bancada com manta antiestática;
- pulseira antiestática para cada operador que manipular o equipamento;
- ferramentas adequadas à tampa e aos conectores, sem improvisação;
- adaptador coaxial reto, identificado no registro como adaptador em “I”;
- adaptador coaxial em cotovelo de 90°;
- etiquetas ou fotografias para registrar a posição original dos cabos.

O cotovelo de 90° é obrigatório para que o conjunto caiba sob a tampa. O adaptador reto isoladamente deixa a conexão alta demais e impede o fechamento correto do gabinete.

### 9.3 Estado seguro antes da abertura

1. Encerrar os processos de aquisição e controle da SKARAB.
2. Desligar o equipamento pelo procedimento normal.
3. Desconectar a alimentação elétrica.
4. Desconectar sinais externos que possam energizar ou referenciar o `Sync IN`.
5. Levar a SKARAB à bancada antiestática.
6. Colocar e verificar as pulseiras antiestáticas.
7. Fotografar o painel traseiro e a montagem antes da abertura.
8. Identificar a unidade, o operador, a data e o estado inicial como **slave**.

Não executar a intervenção com o equipamento energizado.

### 9.4 Abertura e identificação

1. Remover os parafusos da tampa superior, guardando-os de forma organizada.
2. Retirar a tampa sem forçar os cabos ou componentes internos.
3. Identificar visualmente:
   - o conector `Sync IN` no painel traseiro;
   - o cabo coaxial ligado internamente a esse conector;
   - a outra extremidade do cabo, que deve permanecer ligada ao ADC;
   - o ponto interno de sincronismo na placa-mãe, registrado nas fotografias como destino do cabo.
4. Fotografar a vista superior e os dois pontos de conexão antes de alterar o cabeamento.

**Critério para prosseguir:** os dois extremos do caminho de sincronismo e o ponto de destino na placa-mãe foram identificados sem ambiguidade.

### 9.5 Redirecionamento do cabo de sincronismo

1. Soltar do painel traseiro a extremidade interna do cabo ligada ao conector `Sync IN`.
2. Manter a outra extremidade do cabo conectada ao ADC.
3. Inspecionar o cabo e os conectores; não prosseguir se houver dano, folga ou contaminação.
4. Instalar o adaptador em cotovelo de 90° no conjunto de conexão interno.
5. Instalar o adaptador reto em “I”, necessário para compatibilizar a extremidade retirada do painel com o ponto da placa-mãe.
6. Conectar o cabo, por meio dos adaptadores, ao ponto interno de sincronismo da placa-mãe.
7. Apertar os conectores de modo firme, sem aplicar torque excessivo.
8. Confirmar que o cabo não está tensionado, dobrado além do raio admissível, comprimido contra o gabinete ou em contato com a ventoinha.
9. Comparar a montagem final com o registro fotográfico.

Ao final dessa etapa, o antigo conector externo `Sync IN` do painel deixa de integrar o caminho de sincronismo do ADC.

### 9.6 Inspeção e fechamento

1. Fotografar a conexão final na placa-mãe e a situação do painel traseiro.
2. Verificar se nenhuma ferramenta, parafuso ou peça ficou dentro do gabinete.
3. Fazer um assentamento preliminar da tampa, sem parafusar, e confirmar que ela não toca nem pressiona adaptadores e cabos.
4. Se houver interferência mecânica, não forçar a tampa; revisar a orientação do cotovelo de 90° e o roteamento do cabo.
5. Recolocar a tampa.
6. Reinstalar e apertar os parafusos de maneira uniforme.
7. Registrar o estado físico final como **master**.

### 9.7 Validação após a transformação

1. Reinstalar a SKARAB em condição controlada de teste.
2. Manter o `Sync IN` externo sem sinal até que a nova topologia tenha sido verificada.
3. Energizar o equipamento e confirmar inicialização normal.
4. Carregar o arquivo de teste apropriado à configuração dos dois ADCs.
5. Confirmar a detecção das mezzanines 0 e 1.
6. Verificar os indicadores disponíveis de clock, PLL e sincronismo.
7. Confirmar aquisição estável nos ADCs e ausência de erros de sincronismo.
8. Registrar logs, versões, fotografias e resultado do teste.
9. Identificar externamente a unidade como configurada em modo **master**, para evitar conexão indevida de uma referência externa ao antigo `Sync IN`.

**Critério de aceite:** inicialização normal, clock interno reconhecido, dois ADCs operacionais e aquisição estável, sem erro de PLL ou sincronismo.

### 9.8 Retorno de master para slave

O registro recebido documenta diretamente apenas a transformação **slave→master**. O retorno **master→slave** é mecanicamente compatível com a restauração do cabeamento original, mas deve ser tratado como procedimento de reversão ainda não validado pelas fontes:

1. desenergizar e abrir a SKARAB com os mesmos cuidados antiestáticos;
2. desconectar o cabo do ponto interno da placa-mãe;
3. remover os adaptadores internos usados na configuração master;
4. reconectar a extremidade do cabo ao conector `Sync IN` do painel traseiro;
5. inspecionar, fechar e testar a recepção da referência externa.

Antes de aplicar essa reversão em equipamento operacional, confirmar o arranjo original por fotografia ou em uma SKARAB slave de referência e estabelecer o sinal externo, a frequência, o nível e os critérios de lock esperados.

## 10. Fontes desta versão

- Mensagem “Correct documentation version for SKARAB”, encaminhada por Cesar Strauss em 16 set. 2026.
- Mensagem “Peralex info concerning software versions”, encaminhada por Cesar Strauss em 16 set. 2026.
- Mensagem “Updating the ADC firmware on SKARABs”, encaminhada por Cesar Strauss em 16 set. 2026.
- Mensagem “Registro da transformação Slave→Master”, encaminhada por Cesar Strauss em 16 set. 2026, incluindo oito fotografias da intervenção.
- CASPER Toolflow, documentação `stable`: <https://casper-toolflow.readthedocs.io/en/stable/>.
- Peralex SKARAB Yellow Block documentation: <https://github.com/Peralex/skarab_yb_docs>.

## 11. Controle de revisão

| Versão | Data | Alteração |
|---|---|---|
| 0.1 | 2026-09-17 | Consolidação inicial das três mensagens; procedimento de firmware estruturado; lacuna master→slave identificada. |
| 0.2 | 2026-09-17 | Inclusão do procedimento físico documentado slave→master, inspeção, validação e roteiro preliminar de reversão master→slave. |
