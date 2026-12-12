"""（导师写，2026-12-11）换卡一致性检查：在 A100 上重写一小批初稿，和 G4 上缓存的同一批比。
学生 12-11 定改用 A100（G4 从 12-10 16:11 起一直 503）。筛选（初稿）已经在 G4 上做完、全在缓存里，
之后的修改稿都在 A100 上写。这个检查回答：同样的请求换到 A100，执行者的正确率有没有明显变化。

本机驱动在开机准备（服务起好、正式运行已在后台）之后用 colab exec -f 跑。做法：
  把 /content/code 复制到 /content/chk（不带 cache/ 和 results/，所以不会命中缓存，也不会写进正式缓存），
  对两个执行者各跑 formal.py screen --n N --reps 1（第 0 份初稿，和正式筛选第 1 轮同一批请求、同一个种子），
  再按 draft_id 和 /content/code/results/formal_main 里 G4 的记录配对比较。
温度 0.7 带种子：同一种卡上能复现，换卡后浮点误差会让采样走到别的词，所以逐字相同的比例本来就不高；
要看的是配对正确率差。只在差得离谱时（A100 比 G4 低 0.15 以上，多半是服务配错了）打 CHECK_FAIL 让驱动停。
结果写进 /content/code/results/hw_check_<HW_TAG>/（默认 a100；RunPod 驱动传 h100），随同步包取回。
"""
import json
import math
import os
import shutil
import subprocess
import time
from pathlib import Path

N = int(os.environ.get("HW_N", "200"))
SRC, DST = Path(os.environ.get("HW_SRC", "/content/code")), Path(os.environ.get("HW_DST", "/content/chk"))
TAG = os.environ.get("HW_TAG", "a100")   # 12-11 加：RunPod 上是 h100
OUT = SRC / "results" / f"hw_check_{TAG}"
OUT.mkdir(parents=True, exist_ok=True)

if DST.exists():
    shutil.rmtree(DST)
skip = ("results", "__pycache__") if os.environ.get("HW_TEST_KEEP_CACHE") else ("cache", "results", "__pycache__")
shutil.copytree(SRC, DST, ignore=shutil.ignore_patterns(*skip))   # HW_TEST_KEEP_CACHE 只用于本机测试：命中缓存，结果应完全相同
(DST / "cache").mkdir(exist_ok=True)

env = {**os.environ, "LLM_BACKEND": "openai",
       "OPENAI_URLS": json.dumps({"qwen3.5:9b": ["http://localhost:8001/v1", "Qwen/Qwen3.5-9B"],
                                  "ministral-3:8b": ["http://localhost:8012/v1",
                                                     "mistralai/Ministral-3-8B-Instruct-2512-BF16"]})}


def read(p):
    return [json.loads(x) for x in open(p, encoding="utf-8") if x.strip()]


summary, fail = {}, False
for ex in ("qwen", "ministral"):
    t = time.time()
    print(f"### 换卡检查 {ex}：在 {TAG.upper()} 上重写 {N} 份初稿", flush=True)
    p = subprocess.Popen(["python3", "formal.py", "screen", "--exec", ex, "--n", str(N), "--reps", "1",
                          "--workers", "64", "--tag", "hwcheck"], cwd=DST, env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    last = time.time()
    for line in p.stdout:                      # 隔一会儿打一行，免得 colab exec 当成没输出而超时
        if "q =" in line or "Error" in line or "Traceback" in line or time.time() - last > 60:
            print("  " + line.rstrip()[:200], flush=True)
            last = time.time()
    if p.wait() != 0:
        print(f"CHECK_FAIL {ex}：formal.py 退出码 {p.returncode}", flush=True)
        fail = True
        continue
    new = {r["draft_id"]: r for r in read(DST / "results/formal_hwcheck" / f"{ex}_calib_screen.jsonl")}
    old = {r["draft_id"]: r for r in read(SRC / "results/formal_main" / f"{ex}_calib_screen.jsonl")}
    ids = [i for i in new if i in old]
    a = [old[i]["draft_correct"] for i in ids]          # G4
    b = [new[i]["draft_correct"] for i in ids]          # A100
    n = len(ids)
    qa, qb = sum(a) / n, sum(b) / n
    n10 = sum(x and not y for x, y in zip(a, b))        # G4 对、A100 错
    n01 = sum(y and not x for x, y in zip(a, b))
    d = qb - qa
    se = math.sqrt(max((n10 + n01) / n - d * d, 0) / n)  # 配对差的标准误
    same_text = sum(old[i].get("draft") == new[i].get("draft") for i in ids)
    same_ans = sum(old[i].get("draft_answer") == new[i].get("draft_answer") for i in ids)
    s = {"n": n, "q_g4": round(qa, 3), f"q_{TAG}": round(qb, 3), "diff": round(d, 3),
         "ci95": [round(d - 1.96 * se, 3), round(d + 1.96 * se, 3)], f"g4_right_{TAG}_wrong": n10,
         f"g4_wrong_{TAG}_right": n01, "same_text": same_text, "same_answer": same_ans,
         "trunc_g4": sum(old[i]["draft_truncated"] for i in ids),
         f"trunc_{TAG}": sum(new[i]["draft_truncated"] for i in ids),
         "tokens_g4": sum(old[i]["draft_tokens"] for i in ids) // n,
         f"tokens_{TAG}": sum(new[i]["draft_tokens"] for i in ids) // n,
         "minutes": round((time.time() - t) / 60, 1)}
    summary[ex] = s
    print(f"CHECK {ex} {json.dumps(s, ensure_ascii=False)}", flush=True)
    if n < N * 0.9 or d < -0.15:
        print(f"CHECK_FAIL {ex}：配对 {n} 份，正确率差 {d:+.3f}", flush=True)
        fail = True
    shutil.copy(DST / "results/formal_hwcheck" / f"{ex}_calib_screen.jsonl", OUT / f"{ex}_{TAG}_rep0.jsonl")

(OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1))
print("CHECK_FAIL" if fail else "CHECK_DONE", flush=True)
