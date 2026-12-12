#!/usr/bin/env bash
# （导师写，2026-12-08）本机驱动 Colab G4 上的正式实验（学生 12-08 定：就用 Colab 跑）。
#   caffeinate -i bash colab_formal.sh <代码包.tar.gz> <本机同步目录>
# 同步目录里放：000_*.tar.gz（测速缓存，先解）和之后每 30 分钟取回的 sync_*.tar.gz（增量）。机器断了就重新申请，
# 把这些包按顺序传上去再跑一遍，已完成的调用全走缓存。
# 无论怎样结束（跑完、失败、超时、余额不够、本脚本被中断）都关机。
#   MAX_HOURS（默认 14）：从第一次分到机器算起，到点就停；MIN_UNITS（默认 12）：余额低于它就停；
#   EVERY（默认 1500 秒）：每轮在云上守多久再打包取回（命令连续执行，防闲置回收）；MAX_RESUMES（默认 3）：机器断了最多重开几次。
#   GPUS（默认 G4；12-08 试过 H100：这个账号没有 H100 权限，学生定只等 G4）：每轮按这个顺序试。先分到哪种就锁定哪种，
#   记在 同步目录/gpu.txt，之后断机重开、重跑本脚本都只申请这一种（正式实验只在一个平台上跑）。
#   12-11 学生定改用 A100（G4 从 12-10 16:11 到 12-11 09:20 申请 314 次全是 503）：GPUS 默认改 A100，gpu.txt 改成 A100。
#   A100 有 40/80 GB 两种、申请时选不了，分到后先看显存，不到 70 GB 就关掉重申请。G4 上的初稿（000_G4 和同步包）照常全部上传沿用；
#   开机准备后先跑一次换卡检查（colab_hw_check.py），结果记在 同步目录/hw_check.log。
#   ADOPT=1：不申请，直接接管网页上分到的那台（要先停掉另一个在申请的驱动）。
#   MAX_RATE（默认 22 单元/小时）：分到后每小时扣费高于它就停（按余额约 190、最多约 8 小时算），回来问学生。
set -u
export PATH="$HOME/.local/bin:$PATH"
TAR=$1; SYNC=$2; S=formal
MAX_HOURS=${MAX_HOURS:-14}; MIN_UNITS=${MIN_UNITS:-12}; EVERY=${EVERY:-1500}; MAX_RESUMES=${MAX_RESUMES:-3}
GPUS=${GPUS:-A100}; MAX_RATE=${MAX_RATE:-22}
cd "$(dirname "$0")"
mkdir -p "$SYNC"
say() { echo "[驱动 $(date '+%m-%d %H:%M')] $*"; }
units() { colab usage 2>/dev/null | sed -nE 's/.*balance: ([0-9.]+).*/\1/p' | head -1; }
rate() { colab usage 2>/dev/null | sed -nE 's/.*rate: ([0-9.]+).*/\1/p' | head -1; }
LOCK=$(cat "$SYNC/gpu.txt" 2>/dev/null)
cleanup() { colab stop -s $S >/dev/null 2>&1; say "已发出关机；当前会话："; colab sessions; colab usage | head -2; }

allocate() {
  local t_end=$(( $(date +%s) + ${ALLOC_HOURS:-36} * 3600 ))   # 最多申请多久（12-09 改成默认 36 小时：G4 多在日本时间晚上才有）
  for i in $(seq 1 100000); do
    [ "$(date +%s)" -ge $t_end ] && break
    for g in ${LOCK:-$GPUS}; do
      if colab new -s $S --gpu $g > "$SYNC/new.log" 2>&1; then
        if [ "$g" = A100 ]; then   # 12-11：只要 80 GB 的
          local m; m=$(colab exec -s $S --timeout 120 -f colab_gpu_mem.py 2>&1 | sed -n 's/.*GPU_MEM_MIB=\([0-9]*\).*/\1/p' | tail -1)
          if [ "${m:-0}" -lt 70000 ]; then
            say "第 $i 次分到 A100，但显存 ${m:-?} MiB 不到 80 GB，关掉重申请"; colab stop -s $S >/dev/null 2>&1; sleep 20; continue; fi
          say "A100 显存 $m MiB"
        fi
        LOCK=$g; echo $g > "$SYNC/gpu.txt"; say "第 $i 次申请分到 $g"; return 0; fi
      say "第 $i 次 $g 没分到：$(tail -n 1 "$SYNC/new.log" | cut -c1-90)"
    done
    colab sessions 2>&1 | grep -q "$S" && { say "会话残留，关掉"; colab stop -s $S >/dev/null 2>&1; }
    sleep "${RETRY_SLEEP:-1}"   # 12-09 学生定 1 秒（之前试过 2 分钟、30 秒）（Google 没公布申请频率限制；每次申请本身要 3～4 分钟才回 503）
  done
  return 1
}

setup() {
  colab upload -s $S "$TAR" /content/colab_formal_code.tar.gz || return 1
  local k=0
  for t in $(ls "$SYNC"/000_*.tar.gz "$SYNC"/sync_*.tar.gz 2>/dev/null | sort); do   # 12-11 改：G4 上的缓存全部沿用（筛选初稿有一部分就在测速缓存里）
    k=$((k + 1)); colab upload -s $S "$t" "/content/in_$(printf %04d $k).tar.gz" >/dev/null || return 1
  done
  say "已上传代码包和 $k 个缓存包"
  local envf; envf=$(mktemp); chmod 600 "$envf"
  grep '^DEEPSEEK_API_KEY=' .env > "$envf"            # 只传 DeepSeek 这一行，不显示
  colab upload -s $S "$envf" /content/dsk.env >/dev/null; local c=$?; rm -f "$envf"; [ $c = 0 ] || return 1
  local u="0.45 0.45"; case "$LOCK" in H100|A100) u="0.40 0.50";; esac   # 80 GB：Ministral 的 KV 缓存更占地方，多分一点
  colab exec -s $S --timeout 2400 --env "UTILS=$u" --env "TOTAL_PAID=${TOTAL_PAID:-1000}" -f colab_formal_setup.py 2>&1 | tee -a "$SYNC/setup.log" | grep -E "###|PASS|FAIL|就绪|失败|已在后台|已经|SETUP_|解包|vllm "
  grep -q "SETUP_OK" <(tail -n 3 "$SYNC/setup.log")
}

sync_once() {   # sync_once 在云上守几秒
  local out; out=$(colab exec -s $S --timeout 900 --env "WATCH=$1" -f colab_formal_sync.py 2>&1) || { echo "$out" | tail -n 3; return 1; }
  echo "$out" | grep -v "^$"
  local f="$SYNC/sync_$(date '+%m%d_%H%M%S').tar.gz"
  colab download -s $S /content/sync.tar.gz "$f" >/dev/null 2>&1 && say "已取回 $(basename "$f")（$(du -h "$f" | cut -f1)）" || say "取回同步包失败"
  STATE=$(echo "$out" | sed -n 's/.*SYNC_STATE=//p' | tail -1)
}

resumes=0; STATE=""
if [ "${ADOPT:-0}" = 1 ]; then   # 12-10 加：接管学生在网页上分到的机器（见 colab_adopt.py）；之后断了重开仍走 allocate
  LOCK=${LOCK:-G4}
  "$HOME/.local/share/uv/tools/google-colab-cli/bin/python" colab_adopt.py $S "$LOCK" || { say "没接管成，什么都没动"; exit 1; }
  echo "$LOCK" > "$SYNC/gpu.txt"; say "接管了网页分到的 $LOCK"
  if [ "$LOCK" = A100 ]; then   # 12-11：网页上的 A100 也可能是 40 GB
    m=$(colab exec -s $S --timeout 120 -f colab_gpu_mem.py 2>&1 | sed -n 's/.*GPU_MEM_MIB=\([0-9]*\).*/\1/p' | tail -1)
    [ "${m:-0}" -lt 70000 ] && { say "接管的 A100 显存 ${m:-?} MiB 不到 80 GB，关掉它"; colab stop -s $S >/dev/null 2>&1; colab sessions; exit 1; }
    say "A100 显存 $m MiB"
  fi
else
  allocate || { say "${ALLOC_HOURS:-36} 小时没分到 $GPUS，放弃"; exit 1; }
fi
T0=$(date +%s)          # MAX_HOURS 从第一次分到机器算起（12-09 改：以前从驱动启动算，等机器的时间也被算进去）
trap cleanup EXIT
sleep 20; r=$(rate); say "$LOCK 每小时扣 ${r:-?} 单元，余额 $(units)"
[ -n "$r" ] && awk "BEGIN{exit !($r > $MAX_RATE)}" && { say "每小时 $r 高于 $MAX_RATE，停，回来问学生"; exit 1; }
getlogs() { for p in 8001 8002; do colab download -s $S /content/serve_$p.log "$SYNC/serve_${p}_$(date +%H%M).log" >/dev/null 2>&1; done; }
setup || { say "准备没通过，取回服务日志后停（看 $SYNC/setup.log 和 serve_*.log）"; getlogs; exit 1; }
if [ "$LOCK" != G4 ] && ! grep -q CHECK_DONE "$SYNC/hw_check.log" 2>/dev/null; then   # 12-11：换卡检查（正式运行已在后台同时跑）
  say "换卡检查：在 $LOCK 上重写两边各 200 份初稿，和 G4 比"
  colab exec -s $S --timeout 1800 -f colab_hw_check.py 2>&1 | tee -a "$SYNC/hw_check.log" | grep -E "^CHECK|###"
  if ! grep -q CHECK_DONE "$SYNC/hw_check.log"; then say "换卡检查没通过，取回进度后停，回来问学生"; sync_once 10; exit 1; fi
fi
fails=0; first=1
while true; do
  # 不再在本机 sleep：命令一直在云上执行（守 EVERY 秒），机器才不会被当成闲置收回。第一轮只守 5 分钟：确认后台真的在跑
  if [ $first = 1 ]; then w=300; else w=$EVERY; fi
  if sync_once $w; then
    fails=0; first=0
  else
    fails=$((fails + 1)); say "同步失败第 $fails 次"; sleep 30
    if [ $fails -ge 3 ]; then
      if colab sessions 2>&1 | grep -q "$S"; then say "会话还在但连不上，继续等"; else
        [ $resumes -ge $MAX_RESUMES ] && { say "机器断了 $resumes 次，不再重开"; exit 1; }
        resumes=$((resumes + 1)); say "机器没了，第 $resumes 次重开"
        allocate || exit 1
        setup || { say "重开后准备没通过，取回服务日志后停"; getlogs; exit 1; }
        fails=0; first=1
      fi
    fi
  fi
  case "$STATE" in
    done) say "正式运行全部完成"; break ;;
    failed) say "有步骤失败，停（缓存已取回，修好后重跑接着做）"; break ;;
    idle) say "后台没在跑，也没有完成标记，停"; break ;;
  esac
  h=$(( ($(date +%s) - T0) / 3600 ))
  [ $h -ge "$MAX_HOURS" ] && { say "到了 $MAX_HOURS 小时上限，停（缓存已取回，可以接着跑）"; break; }
  u=$(units); [ -n "$u" ] && awk "BEGIN{exit !($u < $MIN_UNITS)}" && { say "余额 $u 低于 $MIN_UNITS，停"; break; }
  say "余额 ${u:-?}，已用 $h 小时"
done
say "驱动结束"
