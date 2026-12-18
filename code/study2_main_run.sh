#!/usr/bin/env bash
# （2026-12-14；预注册定稿后冻结）研究 2 正式运行在 RunPod 上的本体（study2_setup.py 用 RUN_SCRIPT=study2_main_run.sh 在后台起）。
# 预注册：05_我的实验记录/RQ1研究2_预注册.md。按预注册的优先顺序逐格跑，钱用到上限就停（驱动管上限），
# 已完成的格子写在状态文件里，换机器重开时跳过；所有模型调用走缓存，中途停了不白花。
#
#   PLAN="math:q9:core math:oss:core ..."   每格 = 任务:执行者:条件集（core = 原 2×2 + 换说法 2×2 + 重做；all = 全部 15 种 + 重做）
#   REVIEWS="q9>gemma4 gemma4>olmo3 ..."    检验半：执行者>审查者（审查者在 PLAN 里跑过的不必再下载）
# 一格 = 筛选 → 校准 → 理解题 → 检验半初稿。全部格子跑完后才做检验半的审查和修改。
set -u
cd /content/code
mkdir -p /content/logs
ST=/content/formal_status.txt
st() { echo "$(date '+%m-%d %H:%M:%S') $*" >> $ST; }
# 12-16 加（部署修正）：换新机器时，从取回的同步包里恢复状态文件，已完成的步骤直接跳过（不用重新下载模型）
[ -f $ST ] || { [ -f /content/code/run_logs/formal_status.txt ] && cp /content/code/run_logs/formal_status.txt $ST && st "新机器：从同步包恢复状态文件"; }
source ./study2_serve.sh
W=${WORKERS:-128}; TAG=${TAG:-main}; CUR=""
use() {    # 换到要用的模型（同一个模型连着用就不重起服务；权重留在硬盘上）
  [ "$CUR" = "$1" ] && return 0
  [ -n "$CUR" ] && unserve
  # 12-16 加（部署修正）：12-15 换到第 5 个不同的模型（q27）时 300G 硬盘满了（各模型权重一直留着）。
  # 剩余不到 150G 就先删掉全部已下载的权重（换回旧模型时重新下载，几分钟）
  local free; free=$(df -BG /root | awk 'NR==2{gsub("G","",$4); print $4}')
  [ "${free:-0}" -lt 150 ] && { st "硬盘只剩 ${free}G，先删已下载的权重"; drop_weights; }
  serve "$1" || return 1
  CUR=$1
}
step() {   # step 名字 study2.py 参数...
  local name=$1; shift
  grep -q "完成 $name\$" $ST 2>/dev/null && return 0
  st "开始 $name"
  if python3 study2.py "$@" --tag $TAG --workers $W > /content/logs/$name.log 2>&1; then
    st "完成 $name"; grep -hE "^(SCREEN|CALIB|PROBE|TESTDRAFT|REVIEW|TESTREV)" /content/logs/$name.log >> $ST
  else st "失败 $name（看 logs/$name.log）"; return 1; fi
}
fail() { st "有步骤失败，停"; touch /content/formal_FAILED; unserve; exit 1; }
st "研究 2 正式运行开始：PLAN=${PLAN:?}；REVIEWS=${REVIEWS:-}；workers $W"
for cell in $PLAN; do
  IFS=: read -r task ex conds <<< "$cell"
  rounds=$([ "$task" = math ] && echo 8 || echo 4)
  if ! grep -q "完成 testdraft_${ex}_$task\$" $ST 2>/dev/null || ! grep -q "完成 calib_${ex}_${task}_$conds\$" $ST 2>/dev/null; then
    use "$ex" || fail
  fi
  step screen_${ex}_$task screen --exec $ex --task $task --target-wrong 150 --max-rounds $rounds || fail
  step calib_${ex}_${task}_$conds calib --exec $ex --task $task --n-correct 300 --conds $conds || fail
  step probe_${ex}_${task}_$conds probe --exec $ex --task $task --k 20 || fail
  step testdraft_${ex}_$task testdraft --exec $ex --task $task || fail
  st "格子完成 $cell"
done
for pair in ${REVIEWS:-}; do               # 检验半：审查者审执行者的初稿（两个任务里跑过 testdraft 的都审）
  ex=${pair%%>*}; rv=${pair##*>}
  for task in math mmlu; do
    grep -q "完成 testdraft_${ex}_$task\$" $ST || continue
    grep -q "完成 review_${ex}_$task\$" $ST && continue
    use "$rv" || fail
    step review_${ex}_$task review --exec $ex --reviewer $rv --task $task || fail
  done
done
for pair in ${REVIEWS:-}; do               # 被打回的稿由执行者自己在 F、H 下修改
  ex=${pair%%>*}
  for task in math mmlu; do
    grep -q "完成 review_${ex}_$task\$" $ST || continue
    grep -q "完成 testrev_${ex}_$task\$" $ST && continue
    use "$ex" || fail
    step testrev_${ex}_$task testrev --exec $ex --task $task || fail
  done
done
unserve
st "全部完成"; touch /content/formal_DONE
