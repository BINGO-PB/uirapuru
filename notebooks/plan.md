# Use Case

- Vamos utilizar o notebook 01_E2E
- Utilizando arquivos de configuração colocados em observation_example
- Vamos rodar uma observação com uirapuru_telescope
    - A aplicação deve iniciar um source fake_skarab que faz stream de dados via UDP com protocolo spead (biblioteca spead2 ska-sa) em background durante 2 minutos, no modo de observação e 1 minuto no modo calibration.
    - Os dados são recebidos também em background com informações de log na tela.
- Arquivo gerado é registrado
- Funcionalidades de estrutura, metadados são demonstradas.
- Termina com uma exibição do waterfall.
