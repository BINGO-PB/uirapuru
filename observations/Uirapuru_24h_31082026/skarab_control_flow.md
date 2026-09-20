```mermaid
sequenceDiagram
    actor U as Usuário
    participant CTRL as Controller Server
    participant CS as Control Software
    participant SC as Skarab Controller
    participant SCHED as Scheduler
    participant CFG as Configurator
    participant AS as Acquisition Software
    participant DS as Data Server
    participant MON as Monitor
    actor DASH as Dashboard

    U->>CTRL: Solicita observação
    CTRL->>CS: Encaminha parâmetros
    CS->>SC: Configurar SKARAB
    SC->>CFG: Aplicar configuração (fpg, registradores)

    alt Configuração ok
        CFG-->>SC: Configuração concluída
        SC->>MON: Status: configurado
    else Falha na configuração
        CFG-->>SC: Erro (fpg inválido / registrador não responde)
        SC->>MON: Status: erro de configuração
        SC-->>CS: Aborta
        CS-->>U: Falha na configuração
    end

    CS->>SCHED: Agendar aquisição
    SCHED->>AS: Acquisition Start
    activate AS

    alt Link 40GbE ok
        AS->>DS: Grava dados (UDP/SPEAD)
        AS->>MON: Status: recebendo dados
    else Perda de link / timeout de pacotes
        AS->>MON: Status: erro - sem pacotes recebidos
        AS-->>SCHED: Notifica falha
        SCHED->>AS: Acquisition Stop (forçado)
    end

    Note over SCHED,AS: Aquisição em andamento (caso normal)

    SCHED->>AS: Acquisition Stop
    deactivate AS
    AS->>MON: Status: aquisição finalizada
    AS-->>CS: Confirmação de término
    CS-->>U: Observação concluída

    Note over MON: Monitor expõe API HTTP<br/>com status/telemetria acumulada
    loop Polling periódico
        DASH->>MON: GET /status (HTTP)
        MON-->>DASH: JSON com status e métricas
    end
```
