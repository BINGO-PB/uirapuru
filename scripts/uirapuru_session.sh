#!/usr/bin/env bash
# =============================================================================
#  uirapuru_session.sh -- sessao automatizada de aquisicao UIRAPURU
#  ---------------------------------------------------------------------------
#  Roda, num comando so, o que foi validado manualmente em 2026-09-20:
#     1. sincroniza script/YAML/.fpg/monitor com a maquina da 40GbE
#     2. sobe o monitor UDP no destino que o design vai usar
#     3. executa a aquisicao (pipelines/python/uirapuru_decimation8_1k.py)
#     4. derruba o monitor e junta os dois resultados num relatorio
#
#  Topologia (ver docs/Sessao_aquisicao_UIRAPURU.md):
#     bingo-01  controle/desenvolvimento (esta maquina, onde vive o workspace)
#     bingo-02  unica na rede 40GbE; roda o monitor (RX_HOST)
#     SKARAB    10.10.20.101 (controle pela 40GbE) -> stream para 10.10.20.1
#
#  IMPORTANTE: o destino do stream (dest_ip/dest_port do YAML) tem de estar na
#  rede da 40GbE (10.10.20.0/24). Com dest_ip = 192.168.10.1 o SKARAB nao
#  resolve ARP e nenhum pacote sai da placa.
#
#  Variaveis (todas com default; qualquer uma pode vir do make/ambiente):
#     SKARAB_IP   placa de controle (default 10.10.20.101)
#     RX_HOST     maquina que recebe o stream (default lbarosi@192.168.10.1)
#     RX_DIR      diretorio de trabalho na RX_HOST (default uirapuru)
#     PY2         interpretador python2.7 com casperfpga da Peralex
#     FPG         nome do .fpg na RX_HOST (so para ler o memory map)
#     MON_SECONDS duracao do monitor, em segundos (default 130)
#     REPORT_DIR  destino do relatorio JSON (default data)
#
#  Codigos de saida: 0 = aquisicao ok e stream chegou
#                    1 = aquisicao ok mas nenhum pacote chegou
#                    2 = a aquisicao falhou
#                    3 = falha de pre-checagem (ambiente/rede)
# =============================================================================
set -u

ROOT=$(cd "$(dirname "$0")/.." && pwd)
SKARAB_IP=${SKARAB_IP:-10.10.20.101}
RX_HOST=${RX_HOST:-lbarosi@192.168.10.1}
RX_DIR=${RX_DIR:-uirapuru}
PY2=${PY2:-/home/valmir/workspace/venv_skarab_control_py27_peralex/bin/python}
FPG=${FPG:-inpe_decimation8_1k_fix_2026-09-15_1631.fpg}
MON_SECONDS=${MON_SECONDS:-130}
REPORT_DIR=${REPORT_DIR:-$ROOT/data}
SCRIPT=$ROOT/pipelines/python/uirapuru_decimation8_1k.py
CONFIG=$ROOT/pipelines/yaml/uirapuru_decimation8_1k.config.yaml
LOCAL_FPG=$ROOT/pipelines/fpg/uirapuru_decimation8_1k_fix.fpg
MONITOR_LOCAL=$ROOT/scripts/udp_flow_monitor.py
PY27=$ROOT/venvs/casperfpga27/bin/python
SSH="ssh -o BatchMode=yes -o StrictHostKeyChecking=no $RX_HOST"

say() { printf '  %s\n' "$*"; }
fail() { printf '  [erro] %s\n' "$*" >&2; exit "${2:-3}"; }

# ---------- 1. pre-checagem -------------------------------------------------
say 'pre-checagem...'
[ -x "$PY27" ] || fail "venv local ausente ($PY27); rode: make skarab_py27_venv"
# O interpretador remoto e validado NO RX_HOST: o caminho do venv do time nao
# existe nesta maquina, e cair para "python2" pega o casperfpga do sistema
# (0.4.4, sem sd.FIRST_NYQ_ZONE) - ver armadilha do §5 em docs/Sessao_aquisicao_UIRAPURU.md
[ -f "$SCRIPT" ] || fail "script ausente: $SCRIPT"
[ -f "$CONFIG" ] || fail "config ausente: $CONFIG"
REMOTE_PY2="$PY2"
case "$REMOTE_PY2" in
	/*) $SSH "test -x $REMOTE_PY2" \
		|| fail "$RX_HOST sem $REMOTE_PY2 (ajuste PY2=...)" ;;
	*)  $SSH "command -v $REMOTE_PY2 >/dev/null 2>&1" \
		|| fail "$RX_HOST sem $REMOTE_PY2 no PATH (ajuste PY2=...)" ;;
esac
$SSH "timeout 5 ping -c1 -W2 $SKARAB_IP >/dev/null 2>&1" \
	|| say "[aviso] $SKARAB_IP nao responde ping pela 40GbE; seguindo (o ping pode estar bloqueado)"

# config efetiva (JSON via --dry-run) -> destino do stream, fpg e acc_len
EFF=$("$PY27" "$SCRIPT" --dry-run --payload "$CONFIG" 2>/dev/null) \
	|| fail "nao foi possivel ler a config efetiva ($CONFIG)"
read -r DEST_IP DEST_PORT ACC_LEN <<EOF
$(printf '%s' "$EFF" | python3 -c '
import json, sys
c = json.load(sys.stdin)["config"]
s = (c["spead"]["registers"] or {})
print(s.get("dest_ip") or "", s.get("dest_port") or "", c["registers"].get("acc_len", ""))')
EOF
[ -n "$DEST_IP" ] && [ -n "$DEST_PORT" ] \
	|| fail "dest_ip/dest_port nao definidos em $CONFIG (o stream nao tem destino)"
# Payload em JSON: a maquina remota nao precisa de PyYAML (o venv do time pode
# nao ter) e o arquivo ja vai com o fpg/caminho/IP desta sessao.
PAYLOAD=/tmp/uirapuru_payload.json
printf '%s' "$EFF" | python3 -c '
import json, sys
c = json.load(sys.stdin)["config"]
c["skarab"]["ips"] = [sys.argv[1]]
c["fpg"]["file"] = sys.argv[2]
c["fpg"]["upload"] = False
# acc_len, settle_s e o resto vem do YAML (pipelines/yaml/*.config.yaml), que e a
# fonte unica de verdade: a sessao so completa ips/fpg/upload.
json.dump(c, open(sys.argv[3], "w"), indent=2)
print("  payload JSON: %s (fpg=%s, upload=false, acc_len=%s)"
      % (sys.argv[3], sys.argv[2], c["registers"].get("acc_len")))' \
	"$SKARAB_IP" "$FPG" "$PAYLOAD" \
	|| fail "falha gerando o payload JSON"

say "SKARAB=$SKARAB_IP  RX=$RX_HOST  destino=$DEST_IP:$DEST_PORT  acc_len=$ACC_LEN  fpg=$FPG"

# ---------- 2. sincronizar os arquivos na maquina do stream -----------------
say 'sincronizando script/config/monitor/.fpg...'
$SSH "mkdir -p $RX_DIR" || fail "sem acesso a $RX_HOST:$RX_DIR"
scp -q "$SCRIPT" "$MONITOR_LOCAL" "$PAYLOAD" "$RX_HOST:$RX_DIR/" || fail "falha no scp"
if [ -f "$LOCAL_FPG" ]; then
	$SSH "test -f $RX_DIR/$FPG" \
		|| scp -q "$LOCAL_FPG" "$RX_HOST:$RX_DIR/$FPG" \
		|| fail "falha enviando $FPG"
else
	$SSH "test -f $RX_DIR/$FPG" || fail "$FPG nem local ($LOCAL_FPG) nem em $RX_HOST"
fi

# ---------- 3. monitor UDP (primeiro, senao perde o inicio do stream) -------
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
MON_LOG=/tmp/uirapuru_monitor_$STAMP.log
# ---------- 3. monitor + aquisicao (numa unica sessao ssh) ------------------
# Monitor e aquisicao na MESMA sessao ssh: assim o monitor nao depende de
# setsid/nohup sobreviver ao fechamento da sessao (nas tentativas anteriores o
# processo morria antes de criar o log).
MON_LOG=/tmp/uirapuru_mon_$STAMP.log
ACQ_LOG=/tmp/uirapuru_acq_$STAMP.json
SSH_OUT=/tmp/uirapuru_ssh_$STAMP.out
say "monitor UDP em $DEST_IP:$DEST_PORT + aquisicao (uma sessao ssh)..."
$SSH "cd $RX_DIR; rm -f $MON_LOG $ACQ_LOG; \
	python3 -u udp_flow_monitor.py --bind $DEST_IP --port $DEST_PORT \
	--duration $MON_SECONDS --interval 10 > $MON_LOG 2>&1 & \
	MON=\$!; sleep 2; \
	timeout 240 $REMOTE_PY2 -u $(basename "$SCRIPT") --acquire \
	--payload $(basename "$PAYLOAD") --skarab $SKARAB_IP --no-upload -b $FPG \
	> $ACQ_LOG 2>/tmp/uirapuru_acq_$STAMP.err; RC=\$?; \
	sleep 3; kill \$MON 2>/dev/null; sleep 1; echo \"aquisicao_rc=\$RC\"" \
	> "$SSH_OUT" 2>&1 || true
sed 's/^/  [remoto] /' "$SSH_OUT"
ACQ_RC=$(sed -n 's/.*aquisicao_rc=\([0-9]*\).*/\1/p' "$SSH_OUT" | tail -1)
ACQ_RC=${ACQ_RC:-2}
$SSH "grep -q escutando $MON_LOG 2>/dev/null" \
	|| say "[aviso] o monitor nao registrou 'escutando' no log"
# ssh cat em vez de scp: sobrevive a caminhos/permissao e nao silencia o erro.
# O destino tem de passar por um arquivo temporario: quando a maquina que recebe
# o stream *e* esta mesma (make session rodando na bingo-02, RX_HOST=192.168.10.1),
# origem e destino sao o mesmo caminho e o `>` truncaria o arquivo antes do cat
# ler -- a evidencia da aquisicao sumia entre o ssh e a leitura.
fetch_remote() {  # fetch_remote <caminho remoto> <caminho local>
	local source=$1 target=$2 tmp="$2.tmp.$$"
	if $SSH "cat $source" > "$tmp" 2>/dev/null && [ -s "$tmp" ]; then
		mv "$tmp" "$target"
	else
		rm -f "$tmp"
	fi
}
fetch_remote "$MON_LOG" "$MON_LOG"
fetch_remote "$ACQ_LOG" "$ACQ_LOG"
[ -s "$ACQ_LOG" ] || say "[aviso] nao consegui trazer o JSON da aquisicao ($ACQ_LOG em $RX_HOST)"
[ "$ACQ_RC" -eq 0 ] || say "[aviso] a aquisicao terminou com codigo $ACQ_RC (ver /tmp/uirapuru_acq_$STAMP.err em $RX_HOST)"

# ---------- 6. relatorio ----------------------------------------------------
mkdir -p "$REPORT_DIR"
python3 - "$ACQ_LOG" "/tmp/uirapuru_mon_$STAMP.log" "$REPORT_DIR/sessao_$STAMP.json" <<'PY'
import json, re, sys

acq_path, mon_path, out_path = sys.argv[1:4]
raw = open(acq_path).read() if acq_path else ""
# a biblioteca do ADC imprime o progresso dela no stdout (PLL sync, LMFC align,
# ...) antes do JSON do script: recorta a partir do objeto JSON
start = raw.find('{\n  "script"')
if start < 0:
	start = raw.find("{")
try:
	acq = json.loads(raw[start:]) if start >= 0 else {}
except Exception as exc:
	acq = {"status": "parse_error", "error": str(exc), "raw": raw[-400:]}
mon_text = open(mon_path).read() if mon_path else ""
mon = {}
m = re.search(r'"packets":\s*(\d+).*?"bytes":\s*(\d+).*?"packet_rate_pps":\s*([\d.]+)', mon_text, re.S)
if m:
	mon = {"packets": int(m.group(1)), "bytes": int(m.group(2)), "pps": float(m.group(3))}
else:
	last = re.findall(r"\[\s*[\d.]+s\]\s+(\d+) pacotes\s+([\d.]+) (\w+)\s+([\d.]+) (\w+)/s", mon_text)
	if last:
		pk, size, unit, rate, runit = last[-1]
		mon = {"packets": int(pk), "rate": "%s %s/s" % (rate, runit), "unidade": unit}

stream = (acq.get("stream") or {})
adc = (acq.get("adc") or {})
spead = (acq.get("spead") or {})
report = {
	"script": "uirapuru_session",
	"status": "ok" if (acq.get("status") == "ok" and mon.get("packets")) else "atencao",
	"acquisition": {
		"status": acq.get("status"), "exit_code": acq.get("exit_code"),
		"error": acq.get("error"),
		"adc_configured": adc.get("configured"),
		"adc_clock_source": adc.get("clock_source"),
		"adc_ddc_centre_freq_hz": adc.get("actual_ddc_centre_freq"),
		"spead_destinations": spead.get("destinations"),
		"stream": {"register": stream.get("register"), "running": stream.get("running"),
		           "first": stream.get("first"), "second": stream.get("second")},
		"warnings": acq.get("warnings", []),
	},
	"monitor": mon,
	"raw": {"acquisition_json": acq_path, "monitor_log": mon_path},
}
json.dump(report, open(out_path, "w"), indent=2)

print("  =====================================================================")
print("  SESSAO UIRAPURU -- %s" % out_path.split("/")[-1].replace("sessao_", "").replace(".json", ""))
print("  =====================================================================")
print("  ADC configurado....... %s (clock %s, DDC %s Hz)" % (
	adc.get("configured"), adc.get("clock_source"), adc.get("actual_ddc_centre_freq")))
print("  destino SPEAD......... %s" % spead.get("destinations"))
print("  contador de acumulacao %s -> %s (%s)" % (
	stream.get("first"), stream.get("second"),
	"AVANCOU" if stream.get("running") else "PARADO"))
print("  stream UDP............ %s" % (mon or "sem dados do monitor"))
for w in acq.get("warnings", []):
	print("  aviso................. %s" % w)
print("  ---------------------------------------------------------------------")
print("  VEREDITO.............. %s" % (
	"OK: aquisicao ativa e stream chegando" if report["status"] == "ok"
	else "ATENCAO: " + ("aquisicao falhou" if acq.get("status") != "ok"
	                    else "nenhum pacote recebido (confira dest_ip na rede da 40GbE)")))
print("  relatorio............ %s" % out_path)
PY

if [ "$ACQ_RC" -ne 0 ]; then exit 2; fi
grep -q '"packets": [1-9]' "$REPORT_DIR/sessao_$STAMP.json" 2>/dev/null || exit 1
exit 0
