#!/usr/bin/env python3
# =============================================================================
#  fpg_registers_doc.py
#  ---------------------------------------------------------------------------
#  Lê um arquivo `.fpg` (formato kcpfpg do CASPER Toolflow), interpreta os
#  valores declarados usando AST (ast.parse, sem eval e sem executar nada) e
#  gera a documentação dos registradores em YAML (e opcionalmente JSON).
#
#  O arquivo .fpg tem este layout:
#      #!/bin/kcpfpg
#      ?uploadbin
#      ?register  <nome>  0x<endereco>  0x<tamanho>      (memory map / coreinfo.tab)
#      ?meta      <bloco> <tag> <param> <valor>          (core info / design_info.tab)
#      ?meta      77777_git rcs {...}                    (git do modelo e do mlib_devel)
#      ?meta      77777 77777 md5_header|md5_bitstream|flash_write_checksum <valor>
#      ?quit
#      <bitstream binário>                               (não é lido por este script)
#
#  Classificação dos valores (AST) — é o que separa "constante do fpg" de
#  "precisa ser definido no script Python":
#      constant     literal puro            -> constante do firmware
#      resolved     expressão só com literais (ex.: 2**10) -> constante do firmware
#      identifier   nome simbólico (ex.: off, sys_clk)     -> definido no script Python
#      expression   expressão com nomes     -> definido no script Python
#      opaque       texto não literal (ex.: hash)          -> não é valor Python
#
#  Para cada software register (yellow block `xps:sw_reg`):
#      io_dir "To Processor"   -> FPGA entrega o valor -> access: read  (constante do fpg)
#      io_dir "From Processor" -> software escreve     -> access: write (definir no script)
#
#  Uso:
#      python3 scripts/fpg_registers_doc.py <arquivo.fpg> [opções]
#      make fpg_doc FPG=repositories/.../test_skarab_adc_x2_sysclk.fpg
#
#  Exemplos:
#      python3 scripts/fpg_registers_doc.py d.fpg --out docs/d_registers.yaml
#      python3 scripts/fpg_registers_doc.py d.fpg --json data/d_registers.json \
#              --annotations docs/registers_annotations.yaml --include-devices
#
#  Sem dependências externas (PyYAML é usado apenas se estiver disponível, e
#  somente para ler o arquivo de anotações).
# =============================================================================

import argparse
import ast
import collections
import datetime
import json
import operator
import os
import re
import shutil
import subprocess
import sys
import tempfile

FPG_HEADER = "#!/bin/kcpfpg"

# ?register <nome> 0x<endereco> 0x<tamanho>   (tabs ou espaços, conforme o gerador)
_RE_REGISTER = re.compile(
    r"^\?register\s+(\S+)\s+0x([0-9A-Fa-f]+)\s+0x([0-9A-Fa-f]+)\s*$"
)
# ?meta <bloco> <tag> <param> <valor...>
_RE_META = re.compile(r"^\?meta\s+(\S+)\s+(\S+)\s+(\S+)\s?(.*)$")

TAG_SW_REG = "xps:sw_reg"
TAG_XSG = "xps:xsg"
BLOCK_TAGS = "77777"
BLOCK_GIT = "77777_git"

IO_DIR_ACCESS = {
    "To Processor": "read",  # FPGA -> software (o firmware fornece o valor)
    "From Processor": "write",  # software -> FPGA (o script Python define o valor)
}

# xps_library/sw_reg: 0 = Unsigned, 1 = Signed (2's comp), 2 = Boolean
ARITH_TYPES = {0: "unsigned", 1: "signed", 2: "boolean"}

# Yellow blocks que identificam a variante do firmware do ADC
ADC_VARIANTS = {
    "xps:skarab_adc4x3g_14": "ddc",
    "xps:skarab_adc4x3g_14_byp": "bypass",
}


# --------------------------------------------------------------------------- #
#  Parsing do .fpg                                                             #
# --------------------------------------------------------------------------- #
class FpgParseError(Exception):
    """Erro de formato do arquivo .fpg."""


def parse_fpg(path):
    """
    Lê as seções `?register` e `?meta` do .fpg (parando em `?quit`).

    :return: (registers, meta)
             registers: lista de dicts {'name', 'address', 'size_bytes'} na ordem do arquivo
             meta:      OrderedDict bloco -> {'tag': str, 'params': OrderedDict(param -> valor)}
    """
    registers = []
    meta = collections.OrderedDict()
    seen_registers = set()

    with open(path, "rb") as fh:
        header = fh.readline().decode("latin-1").strip()
        if header != FPG_HEADER:
            raise FpgParseError(
                "%s não parece um arquivo .fpg (%s): primeira linha = %r"
                % (path, 'esperado "%s"' % FPG_HEADER, header)
            )

        for raw_line in fh:
            line = raw_line.decode("latin-1").rstrip("\r\n")
            if not line.strip():
                continue
            if line.strip() == "?quit":
                break

            match = _RE_REGISTER.match(line)
            if match:
                name, address, size_bytes = match.groups()
                if name in seen_registers:
                    continue  # o gerador pode repetir a entrada
                seen_registers.add(name)
                registers.append(
                    {
                        "name": name,
                        "address": int(address, 16),
                        "size_bytes": int(size_bytes, 16),
                    }
                )
                continue

            match = _RE_META.match(line)
            if match:
                block, tag, param, value = match.groups()
                entry = meta.setdefault(
                    block, {"tag": tag, "params": collections.OrderedDict()}
                )
                entry["params"][param] = value.strip()

    if not registers and not meta:
        raise FpgParseError("%s não contém seções ?register/?meta" % path)

    return registers, meta


# --------------------------------------------------------------------------- #
#  Avaliação/classificação de valores via AST                                  #
# --------------------------------------------------------------------------- #
class _Unresolved(Exception):
    """Valor depende de nomes simbólicos (não é possível resolver sem o script)."""

    def __init__(self, names):
        super().__init__("símbolos não resolvidos: %s" % names)
        self.names = names


_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.LShift: operator.lshift,
    ast.RShift: operator.rshift,
    ast.BitOr: operator.or_,
    ast.BitAnd: operator.and_,
    ast.BitXor: operator.xor,
}
_UNARYOPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
    ast.Invert: operator.invert,
    ast.Not: operator.not_,
}


def _eval_node(node, symbols):
    """Avalia recursivamente um nó da AST (apenas literais e operadores seguros)."""
    # Python >= 3.8
    if isinstance(node, ast.Constant):
        return node.value
    # Python < 3.8 (compatibilidade)
    if node.__class__.__name__ == "Num":
        return node.n
    if node.__class__.__name__ == "Str":
        return node.s
    if node.__class__.__name__ == "NameConstant":
        return node.value

    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARYOPS:
        return _UNARYOPS[type(node.op)](_eval_node(node.operand, symbols))
    if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
        return _BINOPS[type(node.op)](
            _eval_node(node.left, symbols), _eval_node(node.right, symbols)
        )
    if isinstance(node, ast.List):
        return [_eval_node(item, symbols) for item in node.elts]
    if isinstance(node, ast.Tuple):
        return tuple(_eval_node(item, symbols) for item in node.elts)
    if isinstance(node, ast.Dict):
        return dict(
            zip(
                (_eval_node(k, symbols) for k in node.keys),
                (_eval_node(v, symbols) for v in node.values),
            )
        )
    if isinstance(node, ast.Name):
        if node.id in symbols:
            return symbols[node.id]
        raise _Unresolved([node.id])

    names = sorted({n.id for n in ast.walk(node) if isinstance(n, ast.Name)})
    raise _Unresolved(names)


def classify_value(raw, symbols=None):
    """
    Interpreta um valor textual do .fpg com AST + `ast.literal_eval`.

    :param raw: valor cru (com escapes '\\_' do gerador)
    :param symbols: nomes já conhecidos (opcional)
    :return: dict com raw, text, kind, value, symbols (+ value_type, must_define_in_python)
    """
    symbols = symbols or {}
    text = raw.replace("\\_", " ").strip()

    result = collections.OrderedDict()
    result["raw"] = text
    result["kind"] = "opaque"
    result["value"] = None
    result["symbols"] = []

    try:
        node = ast.parse(text, mode="eval").body
    except SyntaxError:
        # não é uma expressão Python válida (ex.: hash md5, caminho, nome com ':')
        result["value"] = text
        return result

    return classify_node(node, symbols, fallback=text)


def classify_node(node, symbols=None, fallback=None):
    """
    Classifica um nó da AST (mesma estrutura de `classify_value`).

    Usado tanto nos valores textuais do .fpg quanto nas atribuições do script
    Python do design.
    """
    symbols = symbols or {}
    result = collections.OrderedDict()
    result["raw"] = fallback
    result["kind"] = "opaque"
    result["value"] = None
    result["symbols"] = []

    names = sorted({n.id for n in ast.walk(node) if isinstance(n, ast.Name)})

    try:
        value = _eval_node(node, symbols)
        result["value"] = value
        result["kind"] = "constant" if not names else "resolved"
    except _Unresolved as exc:
        result["symbols"] = exc.names or names
        result["kind"] = "identifier" if isinstance(node, ast.Name) else "expression"
        result["value"] = fallback
    except Exception as exc:  # divisão por zero, tipo inválido etc.
        result["kind"] = "expression"
        result["symbols"] = names
        result["value"] = fallback
        result["error"] = "%s: %s" % (type(exc).__name__, exc)

    return result


def _is_fpg_constant(parsed):
    """True quando o valor é uma constante do firmware (não precisa do script Python)."""
    return parsed["kind"] in ("constant", "resolved")


# --------------------------------------------------------------------------- #
#  Análise do script Python do design (somente AST, sem executar)              #
# --------------------------------------------------------------------------- #
READ_CALLS = {"read", "read_uint", "read_int", "read_dram", "read_untyped"}
WRITE_CALLS = {"write", "write_int", "write_untyped", "blindwrite", "write_dram"}


def _string_value(node):
    """Valor de um nó string literal (compatível com Python < 3.8)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if node.__class__.__name__ == "Str":
        return node.s
    return None


# Os scripts de design do casperfpga são Python 2 (com tabs/espaços mistos),
# que o ast do Python 3 não consegue ler. Nesse caso a análise é refeita por um
# subprocesso com o Python 2.7 do venv (código abaixo, mantido em ASCII puro).
PY2_ANALYZER_SOURCE = '''# -*- coding: ascii -*-
"""Analisador de script Python 2 do design (gerado por fpg_registers_doc.py)."""
import ast
import json
import sys

READ_CALLS = {"read", "read_uint", "read_int", "read_dram", "read_untyped"}
WRITE_CALLS = {"write", "write_int", "write_untyped", "blindwrite", "write_dram"}


def string_value(node):
    if isinstance(node, ast.Str):
        return node.s
    return None


def classify(node):
    if isinstance(node, ast.Num):
        return "constant", node.n
    if isinstance(node, ast.Str):
        return "constant", node.s
    if isinstance(node, ast.Name):
        if node.id in ("True", "False", "None"):
            return "constant", node.id
        return "identifier", node.id
    return "expression", None


def analyze(path):
    out = {"variables": {}, "registers_used": {},
           "dynamic_register_access": 0, "errors": []}
    fh = open(path, "rb")
    try:
        source = fh.read()
    finally:
        fh.close()
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        out["errors"].append(
            "SyntaxError (python2): %s (linha %s)" % (exc.msg, exc.lineno))
        return out

    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if not isinstance(target, ast.Name):
                continue
            kind, value = classify(node.value)
            out["variables"][target.id] = {
                "value": value, "value_type": kind,
                "must_define_in_python": kind != "constant",
                "line": target.lineno}

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute):
            name = func.attr
        elif isinstance(func, ast.Name):
            name = func.id
        else:
            continue
        if name not in READ_CALLS and name not in WRITE_CALLS:
            continue
        if not node.args:
            continue
        register = string_value(node.args[0])
        if register is None:
            out["dynamic_register_access"] += 1
            continue
        entry = out["registers_used"].setdefault(
            register, {"read_calls": 0, "write_calls": 0})
        if name in READ_CALLS:
            entry["read_calls"] += 1
        else:
            entry["write_calls"] += 1
    return out


if __name__ == "__main__":
    sys.stdout.write(json.dumps(analyze(sys.argv[1])))
'''


def _as_ordered(value):
    """Converte dicts comuns em OrderedDict (mantendo a ordem do JSON)."""
    if isinstance(value, dict):
        result = collections.OrderedDict()
        for key, item in value.items():
            result[key] = _as_ordered(item)
        return result
    if isinstance(value, list):
        return [_as_ordered(item) for item in value]
    return value


def _find_python2():
    """Localiza um interpretador Python 2.7 (env PYTHON2 ou o venv do projeto)."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    candidates = [
        os.environ.get("PYTHON2"),
        os.path.join(root, "venvs", "casperfpga27", "bin", "python"),
        "python2.7",
        "python2",
    ]
    for candidate in candidates:
        if not candidate:
            continue
        if os.sep in candidate:
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
        else:
            found = shutil.which(candidate)
            if found:
                return found
    return None


def _analyze_with_python2(path):
    """Analisa o script usando o Python 2.7 do venv (subprocesso). None se não houver."""
    interpreter = _find_python2()
    if not interpreter:
        return None
    handle = tempfile.NamedTemporaryFile(
        "wb", suffix="_fpg_registers_doc_py2.py", delete=False
    )
    try:
        handle.write(PY2_ANALYZER_SOURCE.encode("ascii"))
        handle.close()
        process = subprocess.Popen(
            [interpreter, handle.name, path],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        out, _err = process.communicate()
    finally:
        try:
            os.unlink(handle.name)
        except OSError:
            pass
    if process.returncode != 0 or not out:
        return None
    try:
        return json.loads(out.decode("utf-8", "replace"))
    except ValueError:
        return None


def analyze_python_script(path, symbols=None):
    """
    Analisa o script Python do design SEM EXECUTÁ-LO (apenas AST).

    Extrai:
      - variáveis declaradas no escopo do módulo e seus valores;
      - registradores acessados via casperfpga (ex.: fpga.read_uint('acc_cnt'),
        fpga.write_int('acc_len', n));
      - o que não pôde ser resolvido estaticamente.
    """
    with open(path, "rb") as fh:
        source = fh.read().decode("utf-8", "replace")

    analysis = collections.OrderedDict()
    analysis["path"] = _repo_relative(path)
    analysis["variables"] = collections.OrderedDict()
    analysis["registers_used"] = collections.OrderedDict()
    analysis["dynamic_register_access"] = 0
    analysis["errors"] = []
    analysis["analyzed_with"] = "python%d" % sys.version_info[0]

    tree = None
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        analysis["errors"].append("SyntaxError: %s (linha %s)" % (exc.msg, exc.lineno))

    if tree is None:
        # provavelmente um script Python 2 (tabs/espaços mistos ou print-statement)
        fallback = _analyze_with_python2(path)
        if fallback is not None:
            analysis["analyzed_with"] = "python2 (subprocesso)"
            analysis["variables"] = _as_ordered(fallback.get("variables", {}))
            analysis["registers_used"] = _as_ordered(fallback.get("registers_used", {}))
            analysis["dynamic_register_access"] = fallback.get(
                "dynamic_register_access", 0
            )
            if fallback.get("errors"):
                analysis["errors"].extend(fallback["errors"])
            else:
                analysis["errors"] = []
        else:
            analysis["errors"].append(
                "não foi possível analisar o script (Python 2.7 indisponível: "
                "defina PYTHON2=...)"
            )
        return analysis

    # -- variáveis no escopo do módulo -----------------------------------
    for node in tree.body:
        value_node = None
        targets = []
        if isinstance(node, ast.Assign):
            targets, value_node = node.targets, node.value
        elif isinstance(node, ast.AnnAssign):
            targets, value_node = [node.target], node.value
        else:
            continue
        for target in targets:
            if not isinstance(target, ast.Name):
                continue
            parsed = (
                classify_node(value_node, symbols)
                if value_node is not None
                else collections.OrderedDict(
                    raw=None, kind="empty", value=None, symbols=[]
                )
            )
            item = collections.OrderedDict()
            item["value"] = parsed["value"]
            item["value_type"] = parsed["kind"]
            item["must_define_in_python"] = parsed["kind"] != "constant"
            if parsed.get("symbols"):
                item["symbols_needed"] = parsed["symbols"]
            item["line"] = target.lineno
            analysis["variables"][target.id] = item

    # -- registradores acessados pelo script -----------------------------
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute):
            call_name = func.attr
        elif isinstance(func, ast.Name):
            call_name = func.id
        else:
            continue
        if call_name not in READ_CALLS and call_name not in WRITE_CALLS:
            continue
        if not node.args:
            continue
        register = _string_value(node.args[0])
        if register is None:
            # ex.: fpga.read(name, ...) — depende do fluxo do script
            analysis["dynamic_register_access"] += 1
            continue
        entry = analysis["registers_used"].setdefault(
            register, collections.OrderedDict([("read_calls", 0), ("write_calls", 0)])
        )
        entry["read_calls" if call_name in READ_CALLS else "write_calls"] += 1

    return analysis


# --------------------------------------------------------------------------- #
#  Montagem do documento                                                       #
# --------------------------------------------------------------------------- #
def _ints_from(raw, symbols=None):
    """Converte um valor do .fpg em lista de ints (aceita '32', '32,32', '0x20')."""
    if raw is None:
        return None
    text = raw.replace("\\_", " ").strip()
    values = []
    for chunk in text.replace(";", ",").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        parsed = classify_value(chunk, symbols)
        if isinstance(parsed["value"], int) or isinstance(parsed["value"], float):
            values.append(parsed["value"])
        else:
            return None  # valor simbólico: não é um inteiro documentável
    return values or None


def _hex(value):
    return None if value is None else "0x%08x" % value


def _normalize(name):
    """Core info usa '/' nos caminhos de bloco; o memory map usa '_'."""
    return name.replace("/", "_")


def _repo_relative(path):
    """
    Caminho do arquivo relativo a raiz do repositorio, quando esta dentro dela.

    O YAML gerado acompanha o repositorio (``pipelines/yaml/``), mas o caminho do
    ``.fpg`` saia absoluto da maquina que o gerou -- e o catalogo registra esse
    caminho, entao o bitstream "desaparecia" em qualquer outro checkout (foi o
    ``missing`` que o ``catalog verify`` acusou na maquina de aquisicao, com o
    design registrado na estacao de trabalho). Relativo a raiz, o mesmo commit
    serve nas duas maquinas.
    """
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    absolute = os.path.abspath(path)
    if absolute == root or absolute.startswith(root + os.sep):
        return absolute[len(root) + 1 :].replace(os.sep, "/")
    return path


def _file_hashes(path):
    """md5/sha256/tamanho do .fpg (o manual de intervenção exige o hash do arquivo)."""
    import hashlib

    md5 = hashlib.md5()
    sha256 = hashlib.sha256()
    size = 0
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            md5.update(chunk)
            sha256.update(chunk)
    return collections.OrderedDict(
        [
            ("path", _repo_relative(path)),
            ("size_bytes", size),
            ("md5", md5.hexdigest()),
            ("sha256", sha256.hexdigest()),
        ]
    )


def _parse_git_info(raw):
    """
    Resume o campo `?meta 77777_git rcs <...>`.

    Formato: [usuario]\t[remoto]\t[commit - email - data]\t[branch/status]\t[arquivos]
    (mantém apenas o essencial: o texto completo é enorme e polui a documentação)
    """
    text = raw.replace("\\_", " ").strip()
    fields = re.split(r"\]\t\[", text)
    if fields:
        fields[0] = fields[0].lstrip("[")
        fields[-1] = fields[-1].rstrip("]")
    fields = [f.strip() for f in fields]

    def _field(index):
        return fields[index] if index < len(fields) else None

    commit_field = _field(2) or ""
    parts = [p.strip() for p in commit_field.split(" - ")]
    changes_field = _field(4) or ""
    changed_files = re.findall(r"'(?:[^'\\]|\\.)*'", changes_field)

    return collections.OrderedDict(
        [
            ("user", _field(0)),
            ("remote", _field(1)),
            ("commit", parts[0] if parts and parts[0] else None),
            ("commit_date", parts[-1] if len(parts) > 1 else None),
            ("branch", (_field(3) or "").split(" - ")[0] or None),
            ("dirty", bool(changed_files or "modified" in changes_field.lower())),
            ("changed_files", len(changed_files)),
        ]
    )


def _load_annotations(path):
    """Carrega anotações humanas (description/minimum/access/sequence...)."""
    if not path:
        return {}
    with open(path, "r") as fh:
        text = fh.read()
    if path.endswith((".yaml", ".yml")):
        try:
            import yaml  # opcional
        except ImportError:
            raise SystemExit(
                "  [erro] %s é YAML, mas o PyYAML não está instalado.\n"
                "         use um arquivo .json ou instale python3-yaml." % path
            )
        data = yaml.safe_load(text)
    else:
        data = json.loads(text)
    if not isinstance(data, dict):
        raise SystemExit("  [erro] anotações devem ser um mapa nome->campos")
    return data.get("registers", data)


def build_document(
    fpg_path,
    name=None,
    include_devices=False,
    include_constants=False,
    annotations=None,
    python_script=None,
):
    """Monta o dicionário de documentação a partir do .fpg."""
    registers, meta = parse_fpg(fpg_path)

    fpg_constants = {}  # nome -> valor (para resolver expressões simbólicas)
    for block, info in meta.items():
        for param, raw in info["params"].items():
            parsed = classify_value(raw)
            if parsed["kind"] in ("constant", "resolved"):
                fpg_constants["%s.%s" % (_normalize(block), param)] = parsed["value"]
                fpg_constants.setdefault(param, parsed["value"])

    doc = collections.OrderedDict()
    firmware = collections.OrderedDict()
    firmware["name"] = name or os.path.splitext(os.path.basename(fpg_path))[0]
    firmware["fpg_file"] = os.path.basename(fpg_path)
    firmware["interface_version"] = None  # não é gravado pelo Toolflow neste formato
    firmware["file"] = _file_hashes(fpg_path)
    doc["firmware"] = firmware

    # ---- metadados do design (xps:xsg) e pseudo-blocos ----------------------
    design = collections.OrderedDict()
    xsg = meta.get("SKARAB") or meta.get(TAG_XSG)
    if xsg and xsg["tag"] == TAG_XSG:
        for param in (
            "hw_sys",
            "clk_src",
            "clk_rate",
            "sample_period",
            "synthesis_tool",
        ):
            if param in xsg["params"]:
                parsed = classify_value(xsg["params"][param], fpg_constants)
                design[param] = parsed["value"]
                fpg_constants.setdefault(param, parsed["value"])

    # ---- tags de yellow blocks presentes ------------------------------------
    yellow_blocks = collections.OrderedDict()
    tags_block = meta.get(BLOCK_TAGS)
    if tags_block:
        raw_tags = tags_block["params"].get("tags", "")
        for tag in [t.strip() for t in raw_tags.split(",") if t.strip()]:
            count = sum(1 for info in meta.values() if info["tag"] == tag)
            yellow_blocks[tag] = count
    if "adc_variant" not in firmware:
        for tag, variant in ADC_VARIANTS.items():
            if tag in yellow_blocks:
                firmware["adc_variant"] = variant

    # ---- checksums e git ----------------------------------------------------
    checksums = collections.OrderedDict()
    info_block = meta.get(BLOCK_TAGS)
    if info_block:
        for param in ("md5_header", "md5_bitstream", "flash_write_checksum"):
            if param in info_block["params"]:
                checksums[param] = info_block["params"][param]

    git_info = collections.OrderedDict()
    git_block = meta.get(BLOCK_GIT)
    if git_block:
        for param, raw in git_block["params"].items():
            git_info[os.path.basename(param.strip()) or param.strip()] = (
                _parse_git_info(raw)
            )

    # ---- constantes de compilação (tudo que não é sw_reg) -------------------
    constants = collections.OrderedDict()
    symbolic = []
    for block, info in meta.items():
        if info["tag"] == TAG_SW_REG or block in (BLOCK_TAGS, BLOCK_GIT):
            continue
        block_params = collections.OrderedDict()
        for param, raw in info["params"].items():
            parsed = classify_value(raw)
            item = collections.OrderedDict()
            item["value"] = parsed["value"]
            item["value_type"] = parsed["kind"]
            item["is_literal"] = _is_fpg_constant(parsed)
            if parsed["symbols"]:
                item["symbols_needed"] = parsed["symbols"]
            block_params[param] = item
            if not item["is_literal"]:
                symbolic.append(
                    collections.OrderedDict(
                        [
                            ("block", block),
                            ("param", param),
                            ("value", parsed["raw"]),
                            ("value_type", parsed["kind"]),
                            ("symbols_needed", parsed["symbols"]),
                        ]
                    )
                )
        if block_params:
            constants["%s (%s)" % (block, info["tag"])] = block_params

    # ---- registradores de software -----------------------------------------
    memmap = collections.OrderedDict((r["name"], r) for r in registers)
    meta_by_memname = {}
    for block, info in meta.items():
        meta_by_memname.setdefault(_normalize(block), (block, info))

    doc_registers = collections.OrderedDict()
    used_mem = set()
    for name, mem in memmap.items():
        block, info = meta_by_memname.get(name, (None, None))
        if not info or info["tag"] != TAG_SW_REG:
            continue  # não é software register; vai em memory_devices
        params = info["params"]
        io_dir = params.get("io_dir", "").replace("\\_", " ").strip() or None
        access = IO_DIR_ACCESS.get(io_dir)

        widths = _ints_from(params.get("bitwidths"), fpg_constants)
        bin_pts = _ints_from(params.get("bin_pts"), fpg_constants)
        arith = _ints_from(params.get("arith_types"), fpg_constants)
        init = classify_value(params.get("init_val", "0"), fpg_constants)
        channels = [c.strip() for c in params.get("names", "").split(",") if c.strip()]

        entry = collections.OrderedDict()
        entry["access"] = access
        entry["width"] = widths[0] if widths else None
        if widths and len(widths) > 1:
            entry["widths"] = widths
        entry["default"] = init["value"]
        entry["minimum"] = None  # não existe no .fpg (anotação manual)
        entry["description"] = None  # não existe no .fpg (anotação manual)
        entry["address"] = _hex(mem["address"])
        entry["size_bytes"] = mem["size_bytes"]
        entry["bin_pt"] = bin_pts[0] if bin_pts else None
        entry["arith_type"] = ARITH_TYPES.get(arith[0], arith[0]) if arith else None
        entry["block"] = block
        entry["io_dir"] = io_dir
        entry["channels"] = channels or None
        entry["value_source"] = (
            "fpg"
            if access == "read"
            else "python_script"
            if access == "write"
            else None
        )
        entry["must_define_in_python"] = access == "write"
        doc_registers[name] = entry
        used_mem.add(name)

    # ---- dispositivos de memória (brams, snapshots, gbe...) ----------------
    memory_devices = collections.OrderedDict()
    if include_devices:
        for name, mem in memmap.items():
            if name in used_mem:
                continue
            block, info = meta_by_memname.get(name, (None, None))
            memory_devices[name] = collections.OrderedDict(
                [
                    ("address", _hex(mem["address"])),
                    ("size_bytes", mem["size_bytes"]),
                    ("block", block),
                    ("tag", info["tag"] if info else None),
                ]
            )

    # ---- anotações humanas (description/minimum/access/sequence) -----------
    annotations = annotations or {}
    unknown_annotations = []
    for reg_name, fields in annotations.items():
        if reg_name not in doc_registers:
            unknown_annotations.append(reg_name)
            continue
        for key, value in fields.items():
            doc_registers[reg_name][key] = value

    # ---- estatísticas e montagem final -------------------------------------
    total_regs = len(doc_registers)
    read_regs = sum(1 for r in doc_registers.values() if r["access"] == "read")
    write_regs = sum(1 for r in doc_registers.values() if r["access"] == "write")

    firmware["register_count"] = total_regs
    firmware["registers_read_only"] = read_regs  # constantes entregues pelo firmware
    firmware["registers_writable"] = write_regs  # devem ser definidos no script Python
    firmware["yellow_blocks"] = yellow_blocks
    firmware["design"] = design
    if checksums:
        firmware["checksums"] = checksums
    if git_info:
        firmware["git"] = git_info
    firmware["generated_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    firmware["generator"] = "scripts/fpg_registers_doc.py"

    doc["registers"] = doc_registers

    # ---- cruzamento com o script Python do design ---------------------------
    script_analysis = None
    if python_script:
        script_analysis = analyze_python_script(python_script, fpg_constants)
        used_in_fpg = collections.OrderedDict()
        missing = collections.OrderedDict()
        inconsistencies = []
        for reg_name, calls in script_analysis["registers_used"].items():
            register = doc_registers.get(reg_name)
            if register is None:
                missing[reg_name] = calls
                continue
            item = collections.OrderedDict()
            item["access_in_fpg"] = register["access"]
            item["read_calls"] = calls["read_calls"]
            item["write_calls"] = calls["write_calls"]
            used_in_fpg[reg_name] = item
            if register["access"] == "read" and calls["write_calls"]:
                inconsistencies.append(
                    "script escreve em '%s', mas o .fpg o marca como somente "
                    "leitura (io_dir = To Processor)" % reg_name
                )
        script_analysis["registers_in_fpg"] = used_in_fpg
        script_analysis["registers_missing_in_fpg"] = missing
        script_analysis["registers_not_used_by_script"] = [
            reg for reg in doc_registers if reg not in script_analysis["registers_used"]
        ]
        script_analysis["inconsistencies"] = inconsistencies
        script_analysis["variables_defined_in_script"] = [
            name
            for name, item in script_analysis["variables"].items()
            if item["must_define_in_python"]
        ]
        script_analysis.pop("registers_used", None)
        doc["python_script"] = script_analysis

    if memory_devices:
        doc["memory_devices"] = memory_devices
    if include_constants:
        doc["constants"] = constants
        doc["symbolic_values"] = symbolic
    if unknown_annotations:
        doc["unknown_annotations"] = unknown_annotations

    return doc, {
        "registers": total_regs,
        "read": read_regs,
        "write": write_regs,
        "devices": len(memory_devices),
        "constants": sum(len(v) for v in constants.values()),
        "symbolic": len(symbolic),
    }


# --------------------------------------------------------------------------- #
#  Emissão de YAML (sem dependências)                                          #
# --------------------------------------------------------------------------- #
_YAML_PLAIN = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_\-./ ]*$")


def _yaml_scalar(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    text = str(value)
    if text == "":
        return "''"
    if _YAML_PLAIN.match(text) and text.lower() not in (
        "null",
        "true",
        "false",
        "yes",
        "no",
    ):
        return text
    return json.dumps(text, ensure_ascii=False)  # -> "..." com escapes válidos em YAML


def _yaml_lines(value, indent=0):
    pad = " " * indent
    lines = []
    if isinstance(value, dict):
        if not value:
            return ["{}"]
        for key, item in value.items():
            if isinstance(item, (dict, list)) and item:
                lines.append("%s%s:" % (pad, _yaml_scalar(key)))
                lines.extend(
                    [
                        "%s%s" % (" " * (indent + 2), line)
                        for line in _yaml_lines(item, 0)
                    ]
                )
            else:
                lines.append(
                    "%s%s: %s" % (pad, _yaml_scalar(key), _yaml_lines(item, 0)[0])
                )
    elif isinstance(value, list):
        if not value:
            return ["[]"]
        for item in value:
            if isinstance(item, (dict, list)) and item:
                sub = _yaml_lines(item, indent + 2)
                lines.append("%s- %s" % (pad, sub[0].strip()))
                lines.extend(sub[1:])
            else:
                lines.append("%s- %s" % (pad, _yaml_lines(item, 0)[0]))
    else:
        lines.append("%s%s" % (pad, _yaml_scalar(value)))
    return lines


def dump_yaml(document, header_comment=None):
    out = []
    if header_comment:
        out.extend(["# %s" % line for line in header_comment.splitlines()])
    out.extend(_yaml_lines(document, 0))
    return "\n".join(out) + "\n"


# --------------------------------------------------------------------------- #
#  CLI                                                                         #
# --------------------------------------------------------------------------- #
def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Gera a documentação dos registradores de um .fpg (CASPER) "
        "em YAML/JSON, interpretando os valores com AST."
    )
    parser.add_argument("fpg", help="arquivo .fpg")
    parser.add_argument(
        "-o", "--out", metavar="ARQ", help="grava o YAML em ARQ (padrão: stdout)"
    )
    parser.add_argument(
        "--json", metavar="ARQ", help="grava também um JSON estruturado em ARQ"
    )
    parser.add_argument("--name", help="nome do firmware (padrão: nome do arquivo)")
    parser.add_argument(
        "--annotations",
        metavar="ARQ",
        help="JSON/YAML com description/minimum/access/sequence por registrador",
    )
    parser.add_argument(
        "--include-devices",
        action="store_true",
        help="inclui no YAML os demais dispositivos do memory map",
    )
    parser.add_argument(
        "--full",
        action="store_true",
        help="inclui também as constantes de projeto e os valores "
        "simbólicos do .fpg (constants/symbolic_values)",
    )
    parser.add_argument(
        "--python-script",
        metavar="ARQ",
        help="script Python do design (ex.: pipelines/python/design.py); o script "
        "é analisado com AST (sem ser executado) e cruzado com os registradores "
        "do .fpg",
    )
    parser.add_argument("--quiet", action="store_true", help="não imprime o resumo")
    args = parser.parse_args(argv)

    if not os.path.isfile(args.fpg):
        raise SystemExit("  [erro] arquivo não encontrado: %s" % args.fpg)
    if args.python_script and not os.path.isfile(args.python_script):
        raise SystemExit(
            "  [erro] script Python não encontrado: %s" % args.python_script
        )

    try:
        annotations = _load_annotations(args.annotations)
    except ValueError as exc:
        raise SystemExit("  [erro] anotações inválidas: %s" % exc)

    try:
        document, stats = build_document(
            args.fpg,
            name=args.name,
            include_devices=args.include_devices,
            include_constants=args.full,
            annotations=annotations,
            python_script=args.python_script,
        )
    except FpgParseError as exc:
        raise SystemExit("  [erro] %s" % exc)

    header = [
        "Documentação de registradores gerada a partir de %s"
        % os.path.basename(args.fpg),
        "",
        "registers — interface de runtime:",
        "  value_source: fpg           -> constante do firmware (io_dir = To Processor)",
        "  value_source: python_script -> deve ser definido no script Python (io_dir = From Processor)",
        "constants — parâmetros de projeto embutidos no bitstream (não são acessíveis em runtime; use --full):",
        "  value_type: constant|resolved            -> valor literal do .fpg (constante)",
        "  value_type: identifier|expression|opaque -> valor simbólico/texto do projeto",
        "symbolic_values — todos os valores não literais encontrados no .fpg (use --full)",
        "python_script — variáveis declaradas e registradores usados pelo script do design:",
        "  registers_missing_in_fpg -> nomes usados no script que não existem no bitstream (erro de design)",
        "  inconsistencies         -> escrita em registrador marcado como somente leitura no .fpg",
    ]
    yaml_text = dump_yaml(document, header_comment="\n".join(header))

    if args.out:
        with open(args.out, "wb") as fh:
            fh.write(yaml_text.encode("utf-8"))
    else:
        sys.stdout.write(yaml_text)

    if args.json:
        with open(args.json, "wb") as fh:
            fh.write(json.dumps(document, indent=2, ensure_ascii=False).encode("utf-8"))
            fh.write(b"\n")

    if not args.quiet:
        sys.stderr.write(
            "\n  firmware   : %s%s\n"
            "  registros  : %d (%d leitura / %d escrita)\n"
            "  dispositiv.: %d%s\n"
            "  constantes : %d (literais%s)\n"
            "  simbólicos : %d (valores não literais do projeto%s)\n"
            % (
                document["firmware"]["name"],
                "  [variante %s]" % document["firmware"]["adc_variant"]
                if document["firmware"].get("adc_variant")
                else "",
                stats["registers"],
                stats["read"],
                stats["write"],
                stats["devices"],
                ""
                if args.include_devices
                else " (memory map não incluído; use --include-devices)",
                stats["constants"],
                "" if args.full else ", use --full",
                stats["symbolic"],
                "" if args.full else ", use --full",
            )
        )
        if args.out:
            sys.stderr.write("  YAML       : %s\n" % args.out)
        if args.json:
            sys.stderr.write("  JSON       : %s\n" % args.json)
        if "python_script" in document:
            script = document["python_script"]
            sys.stderr.write(
                "  script py  : %s\n"
                "    variáveis: %d (definidas no script: %d)\n"
                "    registradores usados: %d no fpg, %d ausentes no fpg\n"
                % (
                    script["path"],
                    len(script["variables"]),
                    len(script["variables_defined_in_script"]),
                    len(script["registers_in_fpg"]),
                    len(script["registers_missing_in_fpg"]),
                )
            )
            for message in script["inconsistencies"]:
                sys.stderr.write("    [aviso] %s\n" % message)
            if script["errors"]:
                for message in script["errors"]:
                    sys.stderr.write("    [erro] %s\n" % message)
        if document.get("unknown_annotations"):
            sys.stderr.write(
                "  [aviso] anotações para registradores inexistentes: %s\n"
                % ", ".join(document["unknown_annotations"])
            )
        sys.stderr.write("\n")

    return 0


if __name__ == "__main__":
    sys.exit(main())
