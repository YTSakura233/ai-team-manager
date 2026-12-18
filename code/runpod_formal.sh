#!/usr/bin/env bash
# （2026-12-11）本机驱动 RunPod H100 上的正式实验。12-11 定：Colab G4 / A100 80 GB 都申请不到，改用 RunPod H100。
# 和 colab_formal.sh 做同一件事，只是把 colab new/exec/upload/download 换成 RunPod API + SSH/scp：
#   开机 → 上传代码包、G4 上的全部缓存（000_* 和 sync_*）、DeepSeek key → colab_formal_setup.py（起服务、后台起正式运行）
#   → 换卡检查（colab_hw_check.py，只跑一次）→ 每 EVERY 秒取回一次同步包 → 跑完 / 失败 / 到上限就终止机器。
#
#   bash runpod_formal.sh <代码包.tar.gz> <本机同步目录>              正式跑
#   PLAN=1 bash runpod_formal.sh <代码包> <同步目录>                  只查 H100 的价格和空闲情况，不开机（不花钱）
#
# key：RUNPOD_API_KEY、DEEPSEEK_API_KEY 都从 code/.env 读，不打印。SSH 用本机专用 key ~/.ssh/runpod_formal_ed25519，
#   开机时放进这台机器的环境变量 PUBLIC_KEY，不改账号设置。机器上只放 DeepSeek 那一行，机器终止时一起删掉。
# 防止多扣费：
#   - 开机时设 stopAt = 现在 + MAX_HOURS + 1 小时：本机断电断网，RunPod 也会到点停机（停机后不收算力费，只收磁盘费）；
#   - MAX_HOURS（默认 12）、MAX_USD（默认 35，按每小时价格 × 已用时间算）任一到了就取回进度、终止机器；
#   - MAX_RATE（默认 4.5 美元/小时）：价格高于它不开；
#   - 无论怎样结束（包括本脚本被中断）都先尽量取回一次同步包，再终止机器（DELETE，磁盘一起删，不再计费）。
# 机器编号记在 同步目录/runpod_pod.txt。本脚本被中断后重跑：编号还在、机器还在跑，就接着用它（不重开）。
set -u
# 12-14：macOS 的 bash 3.2 在 UTF-8 本地化下会把 "$VAR，" 后面的中文标点当成变量名的一部分（set -u 时报错）。
# 用 Python 起本脚本时 Python 会把 LC_CTYPE 设成 UTF-8 传下来，所以这里固定成 C（中文照样原样输出）。
export LC_ALL=C LANG=C
TAR=$1; SYNC=$2
HERE="$(cd "$(dirname "$0")" && pwd)"; cd "$HERE"
mkdir -p "$SYNC"
API=${RP_API:-https://api.runpod.io/v2}
IMAGE=${RP_IMAGE:-runpod/pytorch:3.1.0-cu1320-torch2130-ubuntu2404}   # 12-11 第一次用 cu1281 镜像：系统 nvcc 12.8 编不了 flashinfer（G4 上是 torch cu132），换 CUDA 13.2 镜像
MAX_HOURS=${MAX_HOURS:-12}; MAX_USD=${MAX_USD:-35}; MAX_RATE=${MAX_RATE:-4.5}; EVERY=${EVERY:-1500}; DISK=${DISK:-150}
CLOUD=${RP_CLOUD:-SECURE}
# 12-12 加（RQ2 实验 A），默认值和 RQ1 一样：RUN_SCRIPT 后台跑哪个脚本；NEED_DSK=0 不传 DeepSeek key；SKIP_HW=1 不做换卡检查；
#   POD_NAME 机器名；GPU_ONLY 只开 id 里含这个字符串的卡（例如 "HBM3"，只要 H100 SXM，和 RQ1 后半段同型号）
RUN_SCRIPT=${RUN_SCRIPT:-colab_formal_run.sh}; REMOTE_ENV=${REMOTE_ENV:-};  # REMOTE_ENV：传给云上脚本的额外环境变量，如 "PILOT_MODELS='oss phi4'"
 NEED_DSK=${NEED_DSK:-1}; SKIP_HW=${SKIP_HW:-0}; POD_NAME=${POD_NAME:-formal-rq1}; GPU_ONLY=${GPU_ONLY:-}
KEY=${RP_SSH_KEY:-$HOME/.ssh/runpod_formal_ed25519}
POD_FILE="$SYNC/runpod_pod.txt"
say() { echo "[驱动 $(date '+%m-%d %H:%M')] $*"; }

# ---------- RunPod API（key 写进 600 权限的临时头文件，不出现在命令行里） ----------
HDR=$(mktemp); chmod 600 "$HDR"
k=$(grep '^RUNPOD_API_KEY=' "${ENV_FILE:-.env}" 2>/dev/null | head -1 | cut -d= -f2- | tr -d '"'"'"' \r')
[ -n "$k" ] || { say "code/.env 里没有 RUNPOD_API_KEY"; rm -f "$HDR"; exit 1; }
printf 'Authorization: Bearer %s\n' "$k" > "$HDR"; unset k
api() {   # api 方法 路径 [JSON 体]；打印响应体，最后一行是 HTTP 状态码
  local m=$1 p=$2 b=${3:-}
  if [ -n "$b" ]; then curl -sS -m 60 -X "$m" -H @"$HDR" -H 'Content-Type: application/json' -d "$b" -w '\n%{http_code}' "$API$p"
  else curl -sS -m 60 -X "$m" -H @"$HDR" -w '\n%{http_code}' "$API$p"; fi
}
code_of() { tail -n 1; }
body_of() { sed '$d'; }

# ---------- SSH ----------
HOST=""; PORT=""
SSHO=(-i "$KEY" -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR
      -o ServerAliveInterval=30 -o ServerAliveCountMax=6 -o ConnectTimeout=20)
rsh() { ssh "${SSHO[@]}" -p "$PORT" "root@$HOST" "$@"; }
up() { scp "${SSHO[@]}" -P "$PORT" -q "$1" "root@$HOST:$2"; }
down() { scp "${SSHO[@]}" -P "$PORT" -q "root@$HOST:$1" "$2"; }
if [ -n "${MOCK_ROOT:-}" ]; then   # 只用于本机测试：远端 /content 换成本机目录，MOCK_SCRIPTS 里的同名脚本替换真脚本
  rsh() { [ "$*" = true ] && return 0; (cd "$MOCK_ROOT" && bash -c "${*//\/content/$MOCK_ROOT/content}"); }
  up() { local s=$1; [ -f "${MOCK_SCRIPTS:-/nonexistent}/$(basename "$1")" ] && s="$MOCK_SCRIPTS/$(basename "$1")"; cp "$s" "$MOCK_ROOT${2}"; }
  down() { cp "$MOCK_ROOT$1" "$2"; }
fi

POD=$(cat "$POD_FILE" 2>/dev/null); RATE=""
pod_info() {   # 更新 STATUS HOST PORT RATE；失败返回 1
  local r; r=$(api GET "/pods/$POD") || return 1
  [ "$(echo "$r" | code_of)" = 200 ] || { STATUS=GONE; return 1; }
  eval "$(echo "$r" | body_of | python3 -c '
import json, sys, shlex
d = json.load(sys.stdin); s = (d.get("ssh") or {}).get("direct") or {}
for k, v in (("STATUS", d.get("status", "")), ("HOST", s.get("host") or ""), ("PORT", s.get("port") or ""),
             ("RATE", d.get("cost") or ""), ("GPUNAME", (d.get("gpu") or {}).get("id", ""))):
    print(f"{k}={shlex.quote(str(v))}")')"
}
terminate() {
  [ -n "$POD" ] || return 0
  local c; c=$(api DELETE "/pods/$POD" | code_of)
  if [ "$c" = 204 ] || [ "$c" = 404 ]; then say "已终止机器 $POD（HTTP $c）"; rm -f "$POD_FILE"; POD=""
  else say "终止机器 $POD 失败（HTTP $c）！请到 RunPod 网页上手动终止"; fi
}

# ---------- 选卡 ----------
candidates() {   # 打印 "id<TAB>名字<TAB>显存<TAB>价格<TAB>空闲程度"，只要 H100、价格不高于 MAX_RATE，按 SXM、PCIe、NVL 排
  api GET "/catalog/gpus?include=AVAILABILITY&product=POD&cloud=$CLOUD" | body_of | CLOUD=$CLOUD MAX_RATE=$MAX_RATE GPU_ONLY="$GPU_ONLY" python3 -c '
import json, os, sys
d = json.load(sys.stdin); cloud = os.environ["CLOUD"].lower(); cap = float(os.environ["MAX_RATE"])
if "gpus" not in d: print("查价失败（key 失效或没权限？）：" + str(d.get("detail") or d)[:200], file=sys.stderr)
order = lambda g: (0 if "HBM3" in g["id"] or "SXM" in g["id"] else 1 if "PCIe" in g["id"] else 2)
for g in sorted((g for g in d.get("gpus", []) if "H100" in g.get("id", "")), key=order):
    p = (g.get("price") or {}).get(cloud)
    ok = p is not None and float(p) <= cap and g.get("availability") not in (None, "NONE") and os.environ["GPU_ONLY"] in g["id"]
    print(("" if ok else "（不选：超价或没空闲）") + "\t".join(map(str, (g["id"], g.get("name") or "-", g.get("memory") or "-", p, g.get("availability") or "-"))),
          file=sys.stdout if ok else sys.stderr)'
}

if [ "${PLAN:-0}" = 1 ]; then
  say "只查价格（$CLOUD），不开机。可用的（价格 ≤ $MAX_RATE）："; candidates; rm -f "$HDR"; exit 0
fi

create() {
  local stop_at; stop_at=$(python3 -c "import datetime as d; print((d.datetime.now(d.timezone.utc)+d.timedelta(hours=$MAX_HOURS+1)).strftime('%Y-%m-%dT%H:%M:%SZ'))")
  local pub; pub=$(cat "$KEY.pub")
  while IFS=$'\t' read -r id name mem price avail; do
    [ -n "$id" ] || continue
    say "试开 $id（$mem GB，$price 美元/小时，空闲 $avail）"
    local body; body=$(ID="$id" IMAGE="$IMAGE" DISK="$DISK" CLOUD="$CLOUD" PUB="$pub" STOP="$stop_at" NAME="$POD_NAME" python3 -c '
import json, os
print(json.dumps({"name": os.environ["NAME"], "image": os.environ["IMAGE"], "cloud": os.environ["CLOUD"],
                  "gpu": {"id": os.environ["ID"], "count": 1, "minCudaVersion": "13.2"},
                  "disk": int(os.environ["DISK"]), "ports": ["22/tcp"],
                  "env": {"PUBLIC_KEY": os.environ["PUB"], "SSH_PUBLIC_KEY": os.environ["PUB"]},
                  "stopAt": os.environ["STOP"]}))')
    local r c; r=$(api POST /pods "$body"); c=$(echo "$r" | code_of)
    if [ "$c" = 201 ] || [ "$c" = 200 ]; then
      POD=$(echo "$r" | body_of | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
      echo "$POD" > "$POD_FILE"; say "开了机器 $POD（$id），stopAt $stop_at"; return 0
    fi
    say "没开成（HTTP $c）：$(echo "$r" | body_of | tr '\n' ' ' | cut -c1-200)"
    [ "$c" = 402 ] && { say "余额不够，停"; return 1; }
  done < <(candidates 2>/dev/null)
  return 1
}

wait_ssh() {   # 等到 RUNNING、有直连地址、sshd 能连上（最多 20 分钟）
  for _ in $(seq 1 120); do
    pod_info || true
    if [ "${STATUS:-}" = RUNNING ] && [ -n "$HOST" ] && [ -n "$PORT" ] && rsh true 2>/dev/null; then
      say "机器在跑：$GPUNAME，每小时 $RATE 美元，SSH $HOST:$PORT"; return 0; fi
    [ "${STATUS:-}" = GONE ] || [ "${STATUS:-}" = TERMINATED ] || [ "${STATUS:-}" = ERROR ] && { say "机器状态 $STATUS"; return 1; }
    sleep 10
  done
  say "20 分钟没连上（状态 ${STATUS:-?}）"; return 1
}

# ---------- 和 colab_formal.sh 相同的三步 ----------
setup() {
  rsh "mkdir -p /content" || return 1
  # 12-11：RunPod 镜像自带 nginx 占着 8001（第一次开机时 Qwen 的服务因此没起，冒烟测试收到 nginx 的 405）。停掉它，SSH 不受影响
  rsh "(nginx -s stop || pkill -x nginx) >/dev/null 2>&1; sleep 2; nvcc --version | tail -1; ss -ltnp 2>/dev/null | grep -E ':(8001|8002|8012) ' || echo 端口 8001/8002/8012 空闲" | sed 's/^/[机器] /'
  up "$TAR" /content/colab_formal_code.tar.gz || return 1
  local k=0
  for t in $(ls "$SYNC"/000_*.tar.gz "$SYNC"/sync_*.tar.gz 2>/dev/null | sort); do
    k=$((k + 1)); up "$t" "/content/in_$(printf %04d $k).tar.gz" || return 1
  done
  say "已上传代码包和 $k 个缓存包"
  if [ "$NEED_DSK" = 1 ]; then
  local envf; envf=$(mktemp); chmod 600 "$envf"
  grep '^DEEPSEEK_API_KEY=' "${ENV_FILE:-.env}" > "$envf"            # 只传 DeepSeek 这一行，不显示
  up "$envf" /content/dsk.env; local c=$?; rm -f "$envf"; [ $c = 0 ] || return 1
  rsh "chmod 600 /content/dsk.env"
  fi
  for f in ${SETUP_PY:-colab_formal_setup.py} colab_formal_sync.py colab_hw_check.py; do up "$f" "/content/$f" || return 1; done   # 12-14 加 SETUP_PY（研究 2 用 study2_setup.py）
  # UV_/PIP_BREAK_SYSTEM_PACKAGES：Ubuntu 24.04 镜像的系统 Python 可能有 PEP 668 标记，pip、uv --system 默认拒装
  # 12-11 第二次开机定下的三项（都是部署参数）：
  #   CUDA_HOME=/usr/local/cuda：装 vLLM 时 pip 带进来 nvcc 13.5（/usr/local/bin/nvcc），和 torch cu132 的头文件对不上，flashinfer 现场编译失败；
  #     改用镜像自带的完整 CUDA 13.2；
  #   UTILS 0.45/0.45（和 G4 一样）+ Qwen --max-num-seqs 512：0.40 时 Qwen 的 Mamba 状态块只够 531 条，默认 1024 条起不来；
  #     两条流水线同时发给 Qwen 的请求最多约 200 条，512 够用
  rsh "cd /content && ${REMOTE_ENV:-} RUN_SCRIPT=$RUN_SCRIPT NEED_DSK=$NEED_DSK CUDA_HOME=/usr/local/cuda PATH=/usr/local/cuda/bin:\$PATH UTILS='0.45 0.45' SERVE_EXTRA_8001='--max-num-seqs 512' TOTAL_PAID=${TOTAL_PAID:-1000} UV_BREAK_SYSTEM_PACKAGES=1 PIP_BREAK_SYSTEM_PACKAGES=1 python3 -u ${SETUP_PY:-colab_formal_setup.py}" 2>&1 \
    | tee -a "$SYNC/setup.log" | grep -E "###|PASS|FAIL|就绪|失败|已在后台|已经|SETUP_|解包|vllm "
  grep -q "SETUP_OK" <(tail -n 3 "$SYNC/setup.log")
}

STATE=""
sync_once() {
  local out; out=$(rsh "cd /content && WATCH=0 python3 -u colab_formal_sync.py" 2>&1) || { echo "$out" | tail -n 3; return 1; }
  echo "$out" | grep -v "^$"
  local f="$SYNC/sync_$(date '+%m%d_%H%M%S').tar.gz"
  down /content/sync.tar.gz "$f" && say "已取回 $(basename "$f")（$(du -h "$f" | cut -f1)）" || { say "取回同步包失败"; return 1; }
  STATE=$(echo "$out" | sed -n 's/.*SYNC_STATE=//p' | tail -1)
}

cleanup() {
  if [ -n "$POD" ] && [ "${KEEP_POD:-0}" != 1 ]; then
    [ -n "$HOST" ] && [ "${SYNCED_LAST:-0}" != 1 ] && { say "终止前再取回一次"; sync_once >/dev/null 2>&1 && say "已取回"; }
    terminate
  fi
  rm -f "$HDR"
}
trap cleanup EXIT

# ---------- 主流程 ----------
if [ -n "$POD" ] && pod_info && [ "$STATUS" = RUNNING ]; then
  say "接着用之前开的机器 $POD"
else
  [ -n "$POD" ] && { say "之前的机器 $POD 状态 ${STATUS:-?}，终止后重开"; terminate; }
  create || { say "没开成机器，什么都没花"; exit 1; }
fi
T0=$(date +%s)
wait_ssh || exit 1
[ -n "$RATE" ] || RATE=$MAX_RATE   # 查不到价格就按上限算花费
awk "BEGIN{exit !($RATE > $MAX_RATE)}" && { say "每小时 $RATE 高于 $MAX_RATE，停"; exit 1; }
rsh "nvidia-smi --query-gpu=name,memory.total --format=csv,noheader" | sed 's/^/[显卡] /'

if rsh "test -f /content/formal_DONE -o -n \"\$(pgrep -f '[${RUN_SCRIPT:0:1}]${RUN_SCRIPT:1}')\""; then
  say "正式运行已经在跑或已完成，不再准备"
else
  setup || { say "准备没通过，取回日志后停（看 $SYNC/setup.log）"
             for p in 8001 8002; do down /content/serve_$p.log "$SYNC/serve_${p}_$(date +%H%M).log" 2>/dev/null; done; exit 1; }
fi
if [ "$SKIP_HW" != 1 ] && ! grep -q CHECK_DONE "$SYNC/hw_check.log" 2>/dev/null; then
  say "换卡检查：在 H100 上重写两边各 200 份初稿，和 G4 比"
  rsh "cd /content && HW_TAG=h100 python3 -u colab_hw_check.py" 2>&1 | tee -a "$SYNC/hw_check.log" | grep -E "^CHECK|###"
  grep -q CHECK_DONE "$SYNC/hw_check.log" || { say "换卡检查没通过，取回进度后停，停下等人工确认"; sync_once; SYNCED_LAST=1; exit 1; }
fi

fails=0; first=1
while true; do
  if [ $first = 1 ]; then sleep 300; else sleep "$EVERY"; fi   # RunPod 不会因闲置收机器，本机等就行
  SYNCED_LAST=0
  if sync_once; then fails=0; first=0; SYNCED_LAST=1
  else
    fails=$((fails + 1)); say "同步失败第 $fails 次"
    pod_info || true
    if [ "${STATUS:-}" != RUNNING ]; then say "机器状态 ${STATUS:-?}，停"; break; fi
    [ $fails -ge 5 ] && { say "连续 5 次同步失败，停"; break; }
    continue
  fi
  case "$STATE" in
    done) say "正式运行全部完成"; break ;;
    failed) say "有步骤失败，停（缓存已取回，修好后重跑接着做）"; break ;;
    idle) say "后台没在跑，也没有完成标记，停"; break ;;
  esac
  h=$(( ($(date +%s) - T0) / 3600 ))
  usd=$(awk "BEGIN{printf \"%.1f\", $RATE * ($(date +%s) - $T0) / 3600}")
  awk "BEGIN{exit !(($(date +%s) - $T0) / 3600 >= $MAX_HOURS)}" && { say "到了 $MAX_HOURS 小时上限，停（缓存已取回，可以接着跑）"; break; }
  awk "BEGIN{exit !($usd >= $MAX_USD)}" && { say "已花约 $usd 美元，到了 $MAX_USD 上限，停"; break; }
  say "已用 $h 小时，约 $usd 美元"
done
say "驱动结束"
