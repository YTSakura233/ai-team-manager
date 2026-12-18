#!/usr/bin/env bash
# （2026-12-14）研究 2：在 8001 上起一个模型（按 orchestra/llm2.py 的 MODELS 取仓库、revision、服务参数），等健康检查通过。
#   source study2_serve.sh; serve q27; ...; unserve
# 一次只服务一个模型，占 90% 显存。下载失败、20 分钟没起来都返回 1。
serve() {
  local m=$1
  read -r REPO REV EXTRA < <(python3 -c "
from orchestra.llm2 import MODELS; r, v, _, x = MODELS['$m']; print(r, v, ' '.join(x))")
  st "下载 $m（$REPO@${REV:0:7}）；硬盘 $(df -h /root | awk 'NR==2{print $4" 可用 / 共 "$2}')，缓存 $(du -sh ~/.cache 2>/dev/null | cut -f1)"
  # gpt-oss 仓库另带 original/、metal/ 两套权重（vLLM 用不到，约 2 倍体积），不下载
  hf download "$REPO" --revision "$REV" --exclude "original/*" --exclude "metal/*" > /content/logs/dl_$m.log 2>&1 || { st "失败 下载 $m"; return 1; }
  st "起服务 $m"
  vllm serve "$REPO" --revision "$REV" --port 8001 --max-model-len 65536 --gpu-memory-utilization 0.90 \
    --max-num-seqs 256 $EXTRA > /content/serve_$m.log 2>&1 &
  SERVE_PID=$!
  for _ in $(seq 1 120); do
    curl -sf -m 5 http://localhost:8001/health >/dev/null && { st "服务就绪 $m"; return 0; }
    kill -0 $SERVE_PID 2>/dev/null || break
    sleep 10
  done
  st "失败 服务没起来 $m（看 serve_$m.log）"; unserve; return 1
}
unserve() {
  [ -n "${SERVE_PID:-}" ] && kill $SERVE_PID 2>/dev/null
  pkill -f "vllm serve" 2>/dev/null; sleep 15; pkill -9 -f "vllm serve" 2>/dev/null; SERVE_PID=""
}
# 12-14 试点：后 3 个模型下载时硬盘满了（os error 28）。删权重时一并删 xet 下载缓存，并杀掉可能残留的 vLLM 子进程
# （它们若还开着已删的权重文件，空间不会释放）。
drop_weights() {   # 12-14：新版 hf 把权重放在 hub/blobs（不在 models--*/ 下），所以整个 hub 一起删
  pkill -9 -f "EngineCore|vllm" 2>/dev/null; sleep 3
  rm -rf ~/.cache/huggingface/hub ~/.cache/huggingface/xet
}

