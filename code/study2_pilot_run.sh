#!/usr/bin/env bash
# （2026-12-14）研究 2 试点在 RunPod H100 上的本体（study2_setup.py 在后台起，在 /content/code 里跑）。
# 计划：05_我的实验记录/RQ1研究2_试点计划.md。6 个候选模型依次：下载 → 起服务 → study2.py pilot → 关服务 → 删权重。
# 一个模型失败只记下来，接着下一个；状态和完成标记沿用 RQ1 的文件名，同步脚本和驱动不用改判断。
set -u
cd /content/code
mkdir -p /content/logs
ST=/content/formal_status.txt
st() { echo "$(date '+%m-%d %H:%M:%S') $*" >> $ST; }
source ./study2_serve.sh
st "研究 2 试点开始"
for m in ${PILOT_MODELS:-q9 q27 ms24 oss phi4 olmo32}; do
  if serve $m; then
    st "开始 pilot_$m"
    if python3 study2.py pilot --exec $m --tag ${TAG:-pilot} --workers 64 > /content/logs/pilot_$m.log 2>&1; then
      st "完成 pilot_$m $(grep '^PILOT' /content/logs/pilot_$m.log | tr '\n' ' ' | cut -c1-400)"
    else st "失败 pilot_$m（看 logs/pilot_$m.log）"; fi
  fi
  unserve; drop_weights $m
done
st "全部完成"; touch /content/formal_DONE
