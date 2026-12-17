#!/usr/bin/env python3
"""scripts/build_support.py

Utilitários de suporte para compilação de bitstreams com mlib_devel.
Lê configuração de build.conf.yaml, valida designs, executa pós-processamento.

# BINGO Collaboration
# @BINGO-PB
"""

import sys
import os
import json
import argparse
from pathlib import Path
from typing import Dict, List, Optional, Any

try:
    import yaml
except ImportError:
    print("Erro: PyYAML não disponível. Instale com: pip install pyyaml", file=sys.stderr)
    sys.exit(1)


def load_config(config_path: str) -> Dict[str, Any]:
    """Carrega configuração de build.conf.yaml"""
    path = Path(config_path)
    if not path.exists():
        raise FileNotFoundError(f"Arquivo de configuração não encontrado: {config_path}")
    
    with open(path, 'r', encoding='utf-8') as f:
        return yaml.safe_load(f) or {}


def find_design(config: Dict[str, Any], design_name: str) -> Optional[Dict[str, Any]]:
    """Encontra a definição de um design pela nome"""
    for design in config.get('designs', []):
        if design.get('name') == design_name:
            return design
    return None


def list_designs(config: Dict[str, Any], only_enabled: bool = False, verbose: bool = False) -> List[str]:
    """Lista nomes de designs disponíveis"""
    designs = []
    for design in config.get('designs', []):
        if only_enabled and not design.get('enabled', True):
            continue
        name = design.get('name', '???')
        if verbose:
            desc = design.get('description', '(sem descrição)')
            enabled = "✓" if design.get('enabled', True) else "✗"
            print(f"  {enabled} {name:30s} {desc}")
        else:
            designs.append(name)
    return designs


def validate_design(config: Dict[str, Any], design_name: str, root: Optional[str] = None) -> bool:
    """Valida se um design existe e tem os arquivos necessários"""
    design = find_design(config, design_name)
    if not design:
        print(f"Erro: Design '{design_name}' não encontrado em configuração", file=sys.stderr)
        return False
    
    if not design.get('enabled', True):
        print(f"Aviso: Design '{design_name}' está desabilitado", file=sys.stderr)
        return False
    
    slx_path = design.get('slx', '')
    if root:
        slx_full = os.path.join(root, slx_path)
    else:
        slx_full = slx_path
    
    if not os.path.exists(slx_full):
        print(f"Erro: Arquivo Simulink não encontrado: {slx_full}", file=sys.stderr)
        return False
    
    return True


def show_config(config: Dict[str, Any]) -> None:
    """Exibe configuração de build de forma legível"""
    print("Xilinx Vivado:")
    xilinx = config.get('xilinx', {})
    print(f"  Path: {xilinx.get('path', '(não definido)')}")
    
    print("\nMATLAB/Simulink:")
    matlab = config.get('matlab', {})
    print(f"  Path: {matlab.get('path', '(não definido)')}")
    
    print("\nPlataforma:")
    platform = config.get('platform', {})
    print(f"  Name: {platform.get('name', '(não definido)')}")
    
    print("\nCompilação:")
    comp = config.get('compilation', {})
    print(f"  NCPUs:          {comp.get('ncpu', 8)}")
    print(f"  Synth Strategy: {comp.get('synth_strat', '(padrão)')}")
    print(f"  Impl Strategy:  {comp.get('impl_strat', '(padrão)')}")
    
    print("\nSaída:")
    output = config.get('output', {})
    for key, val in output.items():
        print(f"  {key:12s}: {val}")


def postprocess_build(
    config: Dict[str, Any],
    design_name: str,
    build_dir: str,
    fpg_dir: str,
    python_dir: str,
    yaml_dir: str,
) -> bool:
    """
    Pós-processamento após build bem-sucedido.
    Copia .fpg e gera documentação.
    """
    build_path = Path(build_dir)
    if not build_path.exists():
        print(f"Erro: Diretório de build não encontrado: {build_dir}", file=sys.stderr)
        return False
    
    # Localiza o .fpg gerado
    fpg_files = list(build_path.glob("*.fpg"))
    if not fpg_files:
        print(f"Aviso: Nenhum arquivo .fpg encontrado em {build_dir}", file=sys.stderr)
        return False
    
    fpg_file = fpg_files[0]
    
    # Copia para o diretório de saída
    fpg_out = Path(fpg_dir) / fpg_file.name
    fpg_out.parent.mkdir(parents=True, exist_ok=True)
    
    try:
        import shutil
        shutil.copy2(fpg_file, fpg_out)
        print(f"  ✓ Bitstream copiado: {fpg_out.name}")
    except Exception as e:
        print(f"Erro ao copiar {fpg_file}: {e}", file=sys.stderr)
        return False
    
    # TODO: Gerar script Python a partir do design
    # TODO: Gerar documentação YAML a partir do .fpg
    
    return True


def main():
    parser = argparse.ArgumentParser(
        description="Utilitários de suporte para compilação de bitstreams"
    )
    
    subparsers = parser.add_subparsers(dest='command', help='Comando')
    
    # Comando: list-designs
    sub = subparsers.add_parser('list-designs', help='Lista designs disponíveis')
    sub.add_argument('--config', required=True, help='Arquivo de configuração')
    sub.add_argument('--only-enabled', action='store_true', help='Apenas designs habilitados')
    sub.add_argument('--verbose', action='store_true', help='Exibe descrições')
    
    # Comando: validate-design
    sub = subparsers.add_parser('validate-design', help='Valida um design')
    sub.add_argument('--config', required=True, help='Arquivo de configuração')
    sub.add_argument('--design', required=True, help='Nome do design')
    sub.add_argument('--root', help='Diretório raiz do projeto')
    
    # Comando: show-config
    sub = subparsers.add_parser('show-config', help='Exibe configuração')
    sub.add_argument('--config', required=True, help='Arquivo de configuração')
    
    # Comando: postprocess-build
    sub = subparsers.add_parser('postprocess-build', help='Pós-processamento após build')
    sub.add_argument('--config', required=True, help='Arquivo de configuração')
    sub.add_argument('--design', required=True, help='Nome do design')
    sub.add_argument('--build-dir', required=True, help='Diretório de build')
    sub.add_argument('--fpg-dir', required=True, help='Diretório de saída .fpg')
    sub.add_argument('--python-dir', required=True, help='Diretório de saída Python')
    sub.add_argument('--yaml-dir', required=True, help='Diretório de saída YAML')
    
    args = parser.parse_args()
    
    if not args.command:
        parser.print_help()
        return 1
    
    try:
        config = load_config(args.config)
        
        if args.command == 'list-designs':
            designs = list_designs(
                config,
                only_enabled=args.only_enabled,
                verbose=args.verbose
            )
            if args.verbose:
                pass  # verbose já imprime
            else:
                for d in designs:
                    print(d)
        
        elif args.command == 'validate-design':
            if not validate_design(config, args.design, args.root):
                return 1
        
        elif args.command == 'show-config':
            show_config(config)
        
        elif args.command == 'postprocess-build':
            if not postprocess_build(
                config,
                args.design,
                args.build_dir,
                args.fpg_dir,
                args.python_dir,
                args.yaml_dir,
            ):
                return 1
        
        else:
            print(f"Comando desconhecido: {args.command}", file=sys.stderr)
            return 1
    
    except Exception as e:
        print(f"Erro: {e}", file=sys.stderr)
        return 1
    
    return 0


if __name__ == '__main__':
    sys.exit(main())
