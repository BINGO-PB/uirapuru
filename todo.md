

-   https://github.com/Peralex/mlib_devel

    https://github.com/Peralex/casperfpga

    https://github.com/Peralex/skarab_yb_docs
    clonar os projetos na pasta repositories, criar script acionada por makefile com target make akarab_py27_venv criando venv python2.7 e instalando a biblioteca casperfpga do repositorio local com nome casperfpga27

- Criar script para leitura dos parâmetros da SKARAB para documentação
Virtex-7 FPGA firmware
Virtex-7 FPGA embedded software
Virtex-7 FPGA SoC
Spartan-3AN FPGA firmware
QSFP+ mezzanine embedded software
QSFP+ mezzanine bootloader
ADC4x3G mezzanine 0 embedded software
ADC4x3G mezzanine 1 embedded software

- Script de parsing de fpg file: carrega fpg e utiliza AST para verificar variáveis declaradas e seus valores, deixando claras quais são contantes do fpg e quais devem ser definidas em script python. Gera um arquivo yaml com a documentação dos registradores

firmware:
  name: inpe_decimation8_1k_fix
  interface_version: 1

registers:
  acc_len:
    access: write
    width: 32
    default: 1024
    minimum: 1
    description: Comprimento da acumulação

  cnt_rst:
    access: pulse
    sequence: [0, 1, 0]
