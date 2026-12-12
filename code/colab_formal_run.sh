#!/usr/bin/env bash
# （导师写，2026-12-08）Colab G4 上的正式实验本体，由 colab_formal_setup.py 在后台起，在 /content/code 里运行。
# 命令和参数照 CLOUD.md 第 2 节（设计文档决定 12），只有 --workers 按 12-06 测速调成 96（部署参数，不改输出）。
# 两个执行者各一条流水线同时跑：筛选 → 校准（真理由用 DeepSeek，付费上限两边合计 600 次）→ 检验半 → 操控检查。
# 每步的退出码写进 /content/formal_status.txt；全成功写 /content/formal_DONE，有失败写 /content/formal_FAILED。
# 机器断了重跑：已完成的调用都在 cache/ 里，重跑直接命中缓存，DeepSeek 只对没命中的计费。
set -u
cd /content/code
export LLM_BACKEND=openai
export OPENAI_URLS='{"qwen3.5:9b": ["http://localhost:8001/v1", "Qwen/Qwen3.5-9B"], "ministral-3:8b": ["http://localhost:8012/v1", "mistralai/Ministral-3-8B-Instruct-2512-BF16"]}'
W=${FORMAL_WORKERS:-96}
ST=/content/formal_status.txt
L=/content/logs
mkdir -p $L
st() { echo "$(date '+%m-%d %H:%M:%S') $*" >> $ST; }

run() {   # run 名字 formal.py 的参数…
  local name=$1; shift
  st "开始 $name"
  python3 formal.py "$@" > $L/$name.log 2>&1
  local c=$?
  if [ $c = 0 ]; then st "完成 $name"; else st "失败 $name 退出码 $c（看 $L/$name.log）"; fi
  return $c
}

pipe() {  # pipe 执行者 校准对初稿份数 筛选轮数 目标错初稿 付费上限
  local ex=$1 nc=$2 reps=$3 tw=$4 paid=$5
  run screen_$ex screen --exec $ex --n 1145 --reps $reps --target-wrong $tw --workers $W --tag main &&
  run calib_$ex calib --exec $ex --n-correct $nc --n-wrong -1 --true-critic deepseek --max-paid-calls $paid --workers $W --tag main &&
  run test_$ex test --exec $ex --n 1145 --workers $W --tag main &&
  run probe_$ex probe --exec $ex --k 20 --workers $W --tag main
}

st "正式运行开始（workers $W）"
st "开始 reviewer（审查者冤枉率重测，只记录）"
if python3 cloud_check.py reviewer --workers $W > $L/reviewer.log 2>&1; then st "完成 reviewer"; else st "reviewer 退出码非 0（只记录，继续）"; fi

# DeepSeek 付费上限：formal.py 的 --max-paid-calls 只数这一次运行里没命中缓存的调用，换机器重跑会重新计数。
# 所以按缓存里已有的 DeepSeek 调用数算剩余总额，再按 Qwen 250 : Ministral 150 分给两边，总数不会超过学生批的上限。
# 12-09/10 第一次运行用掉 600（Qwen 350、Ministral 250，各自到上限停下）；12-10 学生同意总上限加到 1000。
TOTAL_PAID=${TOTAL_PAID:-1000}
USED=$(grep -rl --include='*.json' '"model_version": "deepseek' cache/ 2>/dev/null | wc -l)
LEFT=$(( TOTAL_PAID - USED )); [ $LEFT -lt 0 ] && LEFT=0
PAID_Q=$(( LEFT * 250 / 400 )); PAID_M=$(( LEFT - PAID_Q ))
st "DeepSeek 已用 $USED 次，总上限 $TOTAL_PAID，这次 Qwen 最多 $PAID_Q、Ministral 最多 $PAID_M"
pipe qwen 300 12 200 $PAID_Q &
pipe ministral 400 4 150 $PAID_M &
wait

if grep -q "^.* 失败 " $ST; then st "有步骤失败"; touch /content/formal_FAILED
else st "全部完成"; touch /content/formal_DONE; fi
