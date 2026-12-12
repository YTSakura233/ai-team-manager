#!/usr/bin/env bash
# （导师写，2026-12-10）正式运行中途补跑：DeepSeek 付费上限用完导致校准停下时，加额度把这条流水线接着跑完。
#   bash colab_formal_fix.sh <Ministral 新增上限> <Qwen 新增上限>     （在 /content/code 里，后台运行）
# 12-10 04:01 calib_ministral 用完 250 次停下（预注册的流程和参数不变，只是付费上限不够；已完成的调用都在缓存里）。
# 做法：
#   1. 立刻接着跑 Ministral：calib（加额度）→ test → probe（命中缓存的步骤不花钱、很快）。
#   2. 等原来的 colab_formal_run.sh 结束；若 Qwen 没跑完（多半也是 calib 额度用完），同样接着跑 calib → test → probe。
#   3. 两条都到 probe 完成才写 /content/formal_DONE，否则写 formal_FAILED。
#   运行期间存在 /content/formal_HOLD，colab_formal_sync.py 见到它就报 running，驱动不会因原脚本写的 FAILED 提前关机。
set -u
cd /content/code
export LLM_BACKEND=openai
export OPENAI_URLS='{"qwen3.5:9b": ["http://localhost:8001/v1", "Qwen/Qwen3.5-9B"], "ministral-3:8b": ["http://localhost:8012/v1", "mistralai/Ministral-3-8B-Instruct-2512-BF16"]}'
W=${FORMAL_WORKERS:-96}
ST=/content/formal_status.txt
L=/content/logs
CAP_M=$1; CAP_Q=$2
touch /content/formal_HOLD
st() { echo "$(date '+%m-%d %H:%M:%S') $*" >> $ST; }
run() {
  local name=$1; shift
  st "开始 $name（补跑）"
  python3 formal.py "$@" > $L/$name.log 2>&1
  local c=$?
  if [ $c = 0 ]; then st "完成 $name（补跑）"; else st "失败 $name 退出码 $c（补跑，看 $L/$name.log）"; fi
  return $c
}
rest() {  # rest 执行者 校准对初稿份数 付费上限
  local ex=$1 nc=$2 paid=$3
  run calib_$ex calib --exec $ex --n-correct $nc --n-wrong -1 --true-critic deepseek --max-paid-calls $paid --workers $W --tag main &&
  run test_$ex test --exec $ex --n 1145 --workers $W --tag main &&
  run probe_$ex probe --exec $ex --k 20 --workers $W --tag main
}

st "补跑开始（Ministral 新增上限 $CAP_M，Qwen 新增上限 $CAP_Q）"
rest ministral 400 "$CAP_M"; okm=$?
while pgrep -f '[c]olab_formal_run.sh' > /dev/null; do sleep 60; done
okq=0
if ! grep -q "完成 probe_qwen" $ST; then
  if grep -q "完成 screen_qwen" $ST; then rest qwen 300 "$CAP_Q"; okq=$?; else st "Qwen 筛选没完成，补跑不处理"; okq=1; fi
fi
rm -f /content/formal_FAILED /content/formal_DONE
if [ $okm = 0 ] && [ $okq = 0 ]; then st "全部完成（含补跑）"; touch /content/formal_DONE
else st "补跑后仍有步骤失败"; touch /content/formal_FAILED; fi
rm -f /content/formal_HOLD
