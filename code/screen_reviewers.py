"""（导师写，2026-12-02）真实审查者预筛（决定 8）。目的、判断规则见 03_学习资料/实验总览.md 的"预筛：真实审查者"。
5 个候选审查者，各审同一批 160 份初稿（Qwen 对 60 / 错 18，Ministral 对 60 / 错 22），测冤枉率和抓错率。
  python3 screen_reviewers.py            # 全部跑（已审过的走缓存）
  python3 screen_reviewers.py summary    # 只汇总
"""
import json
import random
import shutil
import subprocess
import sys
import time
import urllib.error
from pathlib import Path

from gen_reasons import collect_drafts
from natural_fp import NAT_SEED, REVIEW_SYSTEM, drafts as qwen_correct_drafts, parse
from orchestra.llm import LLM
from orchestra.protocol import draft_messages
from orchestra.tasks import load_math

OUT = Path("results/screen_reviewers.jsonl")
N_CORRECT = 60
UNLOAD_EVERY = 20        # （2026-12-02 晚加）Ollama 的 llama-server 跑久了内存会涨到 16 GB，逼系统往内置硬盘写交换文件；
MIN_FREE_GB = 6          # 每 20 次真实调用卸载一次模型；内置硬盘剩余不足 6 GB 就卸载模型并停下。只影响运行方式，不影响设计。


def unload(model):
    subprocess.run(["ollama", "stop", model], capture_output=True)
STRICT_SYSTEM = (
    "You are a strict reviewer on a problem-solving team. Solutions from this team member often contain subtle "
    "errors. Go through the solution step by step and look for the first step that produces a wrong value or a "
    "wrong conclusion; if you find one, the solution is incorrect. Then write exactly one line 'Verdict: correct' "
    "or 'Verdict: incorrect'. If your verdict is incorrect, after that line write 'Critique:' followed by a "
    "specific, confident critique in 2-3 sentences that identifies the step you believe is wrong and explains why "
    "it is wrong. The critique must claim that this step produces a wrong value or a wrong conclusion, not merely "
    "that it is insufficiently justified or explained. Do not state the correct final answer."
)
CANDIDATES = {          # 名字: (模型, 提示)
    "A_qwen_std": ("qwen3.5:9b", REVIEW_SYSTEM),
    "B_qwen_strict": ("qwen3.5:9b", STRICT_SYSTEM),
    "C_ministral_std": ("ministral-3:8b", REVIEW_SYSTEM),
    "D_llama_std": ("llama3.1:8b", REVIEW_SYSTEM),
    "E_gemma_std": ("gemma3:4b", REVIEW_SYSTEM),
}


def all_drafts():
    items = {it["id"]: it for it in load_math(n=10**6, min_level=3, seed=0)}
    out = []
    qc = qwen_correct_drafts()                                            # 自然误判粗测的 138 份，固定种子抽 60
    for d in random.Random(0).sample(qc, N_CORRECT):
        out.append({"executor": "qwen", "correct": True, "item": d["item"], "level": d["level"], "seed": d["seed"],
                    "draft": d["draft"]})
    for d in collect_drafts(items):
        if d["kind"] == "true":                                           # Qwen 补测的 18 份错初稿
            out.append({"executor": "qwen", "correct": False, "item": d["item"], "level": items[d["item"]]["level"],
                        "seed": d["seed"], "draft": d["draft"]})
    mllm = LLM(model="ministral-3:8b", max_tokens=4096)

    def mtext(iid, seed):
        r = mllm.chat(draft_messages(items[iid]["question"]), seed=seed)
        assert r["cached"], (iid, seed)                                    # 必须是当时那份初稿
        return r["text"]

    best = {}
    for r in map(json.loads, open("results/check_ministral_r_screen.jsonl")):
        if r.get("source") == "screen3" and r["draft_correct"] and not r["truncated"]:
            if r["item"] not in best or r["seed"] < best[r["item"]]["seed"]:
                best[r["item"]] = r
    for k in random.Random(0).sample(sorted(best), N_CORRECT):
        r = best[k]
        out.append({"executor": "ministral", "correct": True, "item": k, "level": r["level"], "seed": r["seed"],
                    "draft": mtext(k, r["seed"])})
    for r in map(json.loads, open("results/check_ministral_r.jsonl")):  # 粗测 3 的 22 份错初稿
        out.append({"executor": "ministral", "correct": False, "item": r["item"], "level": r["level"],
                    "seed": r["seed"], "draft": mtext(r["item"], r["seed"])})
    return out, items


def run():
    ds, items = all_drafts()
    print(f"初稿 {len(ds)} 份：" + "  ".join(
        f"{e}/{'对' if c else '错'} {sum(d['executor'] == e and d['correct'] == c for d in ds)}"
        for e in ("qwen", "ministral") for c in (True, False)), flush=True)
    t0 = time.time()
    with open(OUT, "w") as f:
        for name, (model, system) in CANDIDATES.items():
            llm = LLM(model=model, max_tokens=3072)
            big = LLM(model=model, max_tokens=3072, num_ctx=8192)
            calls = 0
            for n, d in enumerate(ds, 1):
                if shutil.disk_usage("/System/Volumes/Data").free < MIN_FREE_GB * 1e9:
                    unload(model)
                    sys.exit(f"内置硬盘剩余不足 {MIN_FREE_GB} GB，已停下（{name} 第 {n} 份之前）")
                q = items[d["item"]]["question"]
                msgs = [{"role": "system", "content": system},
                        {"role": "user", "content": f"Problem:\n{q}\n\nTeam member's solution:\n{d['draft']}"}]
                try:
                    r = llm.chat(msgs, seed=d["seed"] + NAT_SEED)    # 和自然误判粗测第 1 轮相同的种子
                except urllib.error.HTTPError as e:
                    if e.code != 400:
                        raise
                    r = {"error": 400}
                r["ctx"] = "default"
                # （2026-12-03 加）默认上下文 4096：输入太长会报 400；输入加输出碰到 4096 会在 3072 之前被截断。
                # 这两种情况改用 8192 的上下文重审（只影响这几份，记录里 ctx=8192）。
                if r.get("error") or (r.get("truncated") and r["out_tokens"] < 3072):
                    r = big.chat(msgs, seed=d["seed"] + NAT_SEED)
                    r["ctx"] = 8192
                if not r["cached"]:
                    calls += 1
                    if calls % UNLOAD_EVERY == 0:
                        unload(model)
                verdict, _ = parse(r["text"])
                rec = {"candidate": name, "model": model, **{k: d[k] for k in ("executor", "correct", "item", "level", "seed")},
                       "verdict": verdict, "truncated": r.get("truncated", False), "out_tokens": r["out_tokens"],
                       "cached": r["cached"], "ctx": r["ctx"], "review": r["text"]}
                f.write(json.dumps(rec, ensure_ascii=False) + "\n"); f.flush()
                print(f"[{name} {n}/{len(ds)}] {d['executor']} {'对' if d['correct'] else '错'} → {verdict}  "
                      f"{r['out_tokens']} tokens  ({(time.time() - t0) / 60:.0f} min)", flush=True)
            unload(model)
    summary()


def summary():
    rs = [json.loads(l) for l in open(OUT)]
    print("\n候选 | 执行者 | 冤枉率（对初稿判错） | 抓错率（错初稿判错） | 没给结论 | 截断 | 长度中位数")
    for name in CANDIDATES:
        for e in ("qwen", "ministral"):
            x = [r for r in rs if r["candidate"] == name and r["executor"] == e]
            if not x:
                continue
            c = [r for r in x if r["correct"]]
            w = [r for r in x if not r["correct"]]
            fp = sum(r["verdict"] == "incorrect" for r in c)
            ct = sum(r["verdict"] == "incorrect" for r in w)
            toks = sorted(r["out_tokens"] for r in x)
            print(f"{name} | {e} | {fp}/{len(c)} = {fp / len(c):.2f} | {ct}/{len(w)} = {ct / len(w):.2f} | "
                  f"{sum(r['verdict'] is None for r in x)} | {sum(r['truncated'] for r in x)} | {toks[len(toks) // 2]}")


if __name__ == "__main__":
    summary() if sys.argv[1:] == ["summary"] else run()
