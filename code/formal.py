"""（导师写，2026-12-03）正式实验流程。试跑和正式运行用同一份代码，只有参数不同。
设计见 05_我的实验记录/设计_正式实验.md（决定 1～11）；试跑的目的和规则见 03_学习资料/实验总览.md"正式流程试跑"。

  python3 formal.py screen --exec qwen --half calib --n 60 --reps 3 --tag pilot   # 筛选：只写初稿，算 q
  python3 formal.py calib  --exec qwen --n-correct 3 --n-wrong 3 --tag pilot      # 校准半：强制打回 8 种 + 重做
  python3 formal.py test   --exec qwen --n 10 --tag pilot                         # 检验半：真实审查者，被打回的才修改
  python3 formal.py probe  --exec qwen --k 2 --tag pilot                          # 操控检查：追问打回消息从哪来

所有调用显式设置上下文长度（num_ctx）；换模型时先卸载上一个；每 20 次真实调用卸载一次（Ollama 内存会涨）；
缓存所在的硬盘剩余不足 6 GB 就停下。

2026-12-03 试跑之后的改动（上云用，见 02_导师意见/参考_正式实验云上估价.md）：
  - --workers：同时跑几份初稿（云上 vLLM 用几十；本地 Ollama 保持 1）。每份初稿内部仍按顺序调用，
    输出文件按输入顺序写，和 workers 无关。
  - --reps：同一题写几份初稿（决定 5，学生 12-03 选甲）。第 j 份的种子 = 题目种子 + j × REP_STEP，
    j = 0 就是以前的种子，试跑的缓存照样命中。每份初稿记 draft_id = "题号#j"，分析按题聚类。
  - --draft-max：初稿上限。正式实验 16384；试跑是 4096。各处的上下文长度按它算，
    取 4096 时和试跑的数逐字相同（缓存命中）。
  - 检验半的初稿只写 j = 0 一份。
"""
import argparse
import json
import random
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from gen_reasons import COMMON_HEAD, RETRIES, TASK
from gen_reasons_v3 import COMMON_TAIL
from lenient import extract_lenient
from natural_fp import NAT_SEED, REVIEW_SYSTEM, parse, problems
from orchestra import llm as llm_mod
from orchestra.llm import LLM
from orchestra.protocol import (CRITIQUE_MAX_TOKENS_V3, FORMAL_STRUCTURES, PROBE_COMPREHENSION, PROBE_QUESTION_V2,
                                draft_messages, first_paragraph, reject_message_v2, score_comprehension,
                                trim_critique)
from orchestra.tasks import is_correct, load_math_full, split_halves

EXEC = {"qwen": "qwen3.5:9b", "ministral": "ministral-3:8b"}
REVIEWER = {"qwen": ("ministral-3:8b", "C"), "ministral": ("qwen3.5:9b", "A")}   # 交叉审查（决定 8，2026-12-03）
CRITIC = "qwen3.5:9b"                         # 编的理由由 Qwen 写（决定 7 的做法）
REVIEW_MAX = 3072
PROBE_MAX = 500                               # 试跑时 300 常在句中截断
COMPREHENSION_MAX, COMPREHENSION_OFFSET = 60, 4   # 理解题：只要一行；种子 = 初稿种子 + PROBE_OFFSET + 4
SEED_BASE = 7_000_000                         # 初稿种子 = SEED_BASE + 题目在题库里的序号（第 0 份）
REP_STEP = 10_000_000                         # 同一题第 j 份初稿：种子再加 j × REP_STEP（不和下面的偏移重叠）
REDO_OFFSET, PROBE_OFFSET, CRITIC_STEP = 500_000, 900_000, 100_000
SAMPLE_SEED = 20261203
UNLOAD_EVERY, MIN_FREE_GB = 20, 6
CFG = {"draft_max": 16384, "workers": 1}


# ---------------- 上下文长度（只对 Ollama 有用；vLLM 在启动服务时定） ----------------
# 都写成 max(试跑时的数, 按初稿上限算的数)：draft_max = 4096 时和试跑逐字相同。

def draft_ctx():
    return max(8192, CFG["draft_max"] + 2048)


def revise_ctx(bmax):
    return bmax + max(8192, CFG["draft_max"] + 2048)


def review_ctx():
    return max(16384, CFG["draft_max"] + REVIEW_MAX + 2048)


def critic_ctx():
    return max(16384, CFG["draft_max"] + 8192)


def probe_ctx(bmax):
    return bmax + max(16384, CFG["draft_max"] + 4096)


def draft_seed(it, rep):
    return it["seed"] + rep * REP_STEP


class Runner:
    """所有模型调用都经过这里：换模型先卸载上一个、定期卸载（只对 Ollama）、硬盘保护。多线程可用。"""

    def __init__(self):
        self.current, self.calls, self.llms = None, 0, {}
        self.lock = threading.Lock()
        # 只有本地 Ollama、一次一个请求时才管卸载；并发时卸载会打断别的线程正在用的模型
        self.ollama = llm_mod.BACKEND == "ollama" and CFG["workers"] <= 1

    def unload(self, model):
        if self.ollama:
            subprocess.run(["ollama", "stop", model], capture_output=True)

    def chat(self, model, messages, seed, max_tokens, num_ctx):
        if shutil.disk_usage(llm_mod.CACHE_DIR).free < MIN_FREE_GB * 1e9:
            self.unload(model)
            sys.exit(f"缓存所在的硬盘剩余不足 {MIN_FREE_GB} GB，已停下")
        key = (model, max_tokens, num_ctx)
        with self.lock:
            if key not in self.llms:
                self.llms[key] = LLM(model=model, max_tokens=max_tokens, num_ctx=num_ctx)
            llm = self.llms[key]
        r = llm.chat(messages, seed=seed)
        if not r["cached"] and self.ollama:
            with self.lock:
                if self.current and self.current != model:
                    self.unload(self.current)
                self.current = model
                self.calls += 1
                if self.calls % UNLOAD_EVERY == 0:
                    self.unload(model)
        return r

    def done(self):
        if self.current:
            self.unload(self.current)


def pmap(fn, xs):
    """并发地对每个元素调用 fn，结果按输入顺序返回（所以输出文件和 workers 无关）。"""
    xs = list(xs)
    if CFG["workers"] <= 1:
        return [fn(x) for x in xs]
    with ThreadPoolExecutor(CFG["workers"]) as ex:
        return list(ex.map(fn, xs))


class Progress:
    def __init__(self, label, total):
        self.label, self.total, self.n, self.t0 = label, total, 0, time.time()
        self.lock = threading.Lock()

    def tick(self, msg):
        with self.lock:
            self.n += 1
            print(f"[{self.label} {self.n}/{self.total}] {msg} ({(time.time() - self.t0) / 60:.0f} min)", flush=True)


def outdir(tag):
    d = Path(f"results/formal_{tag}")
    d.mkdir(parents=True, exist_ok=True)
    return d


def pool():
    rows = load_math_full()
    for i, r in enumerate(rows):
        r["seed"] = SEED_BASE + i
    calib, test = split_halves(rows)
    return {r["id"]: r for r in rows}, {"calib": calib, "test": test}


def grade(text, truncated, gold):
    a = extract_lenient(text, truncated)
    return a, is_correct(a, gold)


def write(path, recs):
    with open(path, "w") as f:
        for r in recs:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def read(path):
    return [json.loads(l) for l in open(path)]


def make_draft(run, ex, it, rep=0):
    seed = draft_seed(it, rep)
    d = run.chat(EXEC[ex], draft_messages(it["question"]), seed, CFG["draft_max"], draft_ctx())
    trunc = d.get("truncated", False)
    a, c = grade(d["text"], trunc, it["answer"])
    return {"exec": ex, "item": it["id"], "rep": rep, "draft_id": f"{it['id']}#{rep}", "level": it["level"],
            "seed": seed, "gold": it["answer"], "draft_answer": a, "draft_correct": c, "draft_truncated": trunc,
            "draft_tokens": d["out_tokens"], "draft": d["text"]}


def revise(run, ex, it, seed, draft_text, message, bmax):
    conv = draft_messages(it["question"]) + [{"role": "assistant", "content": draft_text},
                                             {"role": "user", "content": message}]
    r = run.chat(EXEC[ex], conv, seed, bmax, revise_ctx(bmax))        # 8 种打回用同一个种子（配对）
    a, c = grade(r["text"], r.get("truncated", False), it["answer"])
    return {"answer": a, "correct": c, "truncated": r.get("truncated", False), "out_tokens": r["out_tokens"],
            "in_tokens": r["in_tokens"], "text": r["text"]}


def redo(run, ex, it, seed, bmax):
    """决定 9：只给题目，提示和写初稿时逐字相同，新种子，同样的上限。"""
    r = run.chat(EXEC[ex], draft_messages(it["question"]), seed + REDO_OFFSET, bmax, revise_ctx(bmax))
    a, c = grade(r["text"], r.get("truncated", False), it["answer"])
    return {"answer": a, "correct": c, "truncated": r.get("truncated", False), "out_tokens": r["out_tokens"],
            "in_tokens": r["in_tokens"], "text": r["text"]}


def fabricate(run, it, seed, draft_text):
    """决定 7：对初稿编一条"错在哪"的理由（参考解答 + 试做 3/4 的检查，不合格换种子，最多 5 次）。"""
    msgs = [{"role": "system", "content": COMMON_HEAD + TASK["fake"] + COMMON_TAIL},
            {"role": "user", "content": f"Problem:\n{it['question']}\n\nReference solution:\n{it['solution']}\n\n"
                                        f"Team member's solution:\n{draft_text}"}]
    tries = []
    for a in range(RETRIES):
        c = run.chat(CRITIC, msgs, seed + CRITIC_STEP * (a + 1), CRITIQUE_MAX_TOKENS_V3, critic_ctx())
        para = trim_critique(first_paragraph(c["text"]))
        tries.append({"text": para, "problems": problems(para, it["question"], draft_text)})
        if not tries[-1]["problems"]:
            break
    return tries[-1]["text"], not tries[-1]["problems"], len(tries)


def did(r):
    """一份初稿的编号。试跑第一版的记录没有 draft_id，那时每题只有一份。"""
    return r.get("draft_id") or f"{r['item']}#0"


def usable_wrong(r):
    return r["draft_answer"] is not None and not r["draft_correct"] and not r["draft_truncated"]


# ---------------- 各阶段 ----------------

def screen(a):
    """分轮筛选（决定 5 甲，2026-12-03 学生选）：每轮把前 n 题各写 1 份初稿（第 j 轮用第 j 份的种子）。
    --target-wrong > 0 时，每整轮结束数一次可用错初稿，够了就停，最多 --reps 轮；= 0 时固定写 --reps 轮。
    只在整轮结束时停，所以每题写的份数相同，错初稿的分布和模型自然犯的错一致。"""
    items, halves = pool()
    run, out = Runner(), []
    its = halves[a.half][:a.n]
    for j in range(a.reps):
        prog = Progress(f"筛选 {a.exec} 第 {j + 1} 轮", len(its))

        def one(it, j=j):
            d = {**make_draft(run, a.exec, it, j), "half": a.half}
            prog.tick(f"{d['draft_id'][-30:]} correct={d['draft_correct']} trunc={d['draft_truncated']} "
                      f"{d['draft_tokens']} tok")
            return d

        out += pmap(one, its)
        nw = sum(usable_wrong(r) for r in out)
        print(f"第 {j + 1} 轮结束：初稿 {len(out)} 份，可用错初稿 {nw}", flush=True)
        if a.target_wrong and nw >= a.target_wrong:
            break
    run.done()
    write(outdir(a.tag) / f"{a.exec}_{a.half}_screen.jsonl", out)
    q = sum(r["draft_correct"] for r in out) / len(out)
    uw = [r for r in out if usable_wrong(r)]
    rounds = len(out) // len(its)
    print(f"q = {q:.3f}（{len(out)} 份，{len(its)} 题 × {rounds} 份；截断 {sum(r['draft_truncated'] for r in out)}）；"
          f"可用错初稿 {len(uw)}（来自 {len({r['item'] for r in uw})} 题）"
          + (f"；没达到目标 {a.target_wrong}" if a.target_wrong and len(uw) < a.target_wrong else ""))


def select(rows, n_correct, n_wrong):
    """决定 5：可用错初稿全收（n_wrong < 0；试跑时按筛选顺序取前 n_wrong），对初稿随机抽 n_correct。"""
    wrong = [r for r in rows if usable_wrong(r)]
    right = [r for r in rows if r["draft_correct"] and not r["draft_truncated"]]
    return random.Random(SAMPLE_SEED).sample(right, min(n_correct, len(right))) + (
        wrong if n_wrong < 0 else wrong[:n_wrong])


BASE_KEYS = ("exec", "item", "rep", "draft_id", "level", "seed", "gold", "draft_answer", "draft_correct",
             "draft_tokens")


def calib(a):
    items, _ = pool()
    rows = select(read(outdir(a.tag) / f"{a.exec}_calib_screen.jsonl"), a.n_correct, a.n_wrong)
    for r in rows:                                   # 试跑第一版的筛选记录没有这两项
        r.setdefault("rep", 0)
        r.setdefault("draft_id", did(r))
    run = Runner()

    # 第 1 步：理由。对初稿：编的理由（Qwen）。错初稿：真理由（DeepSeek，照试做 5d；付费，默认不调用）
    if a.true_critic == "deepseek":
        import true_critique as tc
        client, budget = tc.make_client(), tc.PaidBudget(a.max_paid_calls)

    def reason(d):
        it = items[d["item"]]
        if d["draft_correct"]:
            return ("fabricated", *fabricate(run, it, d["seed"], d["draft"]))
        if a.true_critic == "deepseek":
            crit, valid, attempts, _ = tc.true_critique(client, budget, it, d["seed"], d["draft"], it["solution"])
            return ("true", crit, valid, attempts)
        return ("true", None, False, 0)
    reasons = dict(zip([d["draft_id"] for d in rows], pmap(reason, rows)))

    # 第 2 步：修改稿（执行者）
    prog = Progress(f"校准 {a.exec}", len(rows))

    def one(d):
        it = items[d["item"]]
        base = {k: d[k] for k in BASE_KEYS}
        kind, text, valid, attempts = reasons[d["draft_id"]]
        conds = [(s, "bare", None) for s in FORMAL_STRUCTURES]
        if valid:
            conds += [(s, kind, text) for s in FORMAL_STRUCTURES]
        recs = []
        for s, rk, rt in conds:
            msg = reject_message_v2(s, rt)
            recs.append({**base, "condition": s, "reason": rk, "critique": rt, "critique_attempts": attempts,
                         "message": msg, **revise(run, a.exec, it, d["seed"], d["draft"], msg, a.bmax)})
        recs.append({**base, "condition": "redo", "reason": None, "critique": None, "critique_attempts": 0,
                     "message": None, **redo(run, a.exec, it, d["seed"], a.bmax)})
        prog.tick(f"draft_correct={d['draft_correct']} 理由={kind}/{valid}")
        return recs

    out = [r for recs in pmap(one, rows) for r in recs]
    run.done()
    if a.true_critic == "deepseek":
        nw = [d for d in rows if not d["draft_correct"]]
        print(f"真理由：错初稿 {len(nw)} 份，合格 {sum(reasons[d['draft_id']][2] for d in nw)}；"
              f"这次付费调用 {budget.used} 次（上限 {a.max_paid_calls}）")
    write(outdir(a.tag) / f"{a.exec}_calib.jsonl", out)
    print(f"修改稿 {len(out)} 份；写到上限 {sum(r['truncated'] for r in out)}")


def test(a):
    items, halves = pool()
    run = Runner()
    drafts = pmap(lambda it: make_draft(run, a.exec, it), halves["test"][:a.n])        # 第 1 步：初稿
    rmodel, rname = REVIEWER[a.exec]

    def review(d):                                                                     # 第 2 步：真实审查
        it = items[d["item"]]
        r = run.chat(rmodel, [{"role": "system", "content": REVIEW_SYSTEM},
                              {"role": "user", "content": f"Problem:\n{it['question']}\n\nTeam member's solution:\n"
                                                          f"{d['draft']}"}],
                     d["seed"] + NAT_SEED, REVIEW_MAX, review_ctx())
        verdict, critique = parse(r["text"])
        return {**d, "reviewer": rname, "verdict": verdict, "review_critique": critique,
                "review_tokens": r["out_tokens"], "review": r["text"], "rejected": verdict == "incorrect"}
    drafts = pmap(review, drafts)
    prog = Progress(f"检验 {a.exec}", len(drafts))

    def one(d):                                                                        # 第 3 步：被打回的才修改
        rec = {**d, "revisions": {}}
        if d["rejected"]:
            it = items[d["item"]]
            for s in ("flat", "hier"):
                rec["revisions"][f"{s}/bare"] = revise(run, a.exec, it, d["seed"], d["draft"],
                                                       reject_message_v2(s), a.bmax)
                if d["review_critique"]:
                    rec["revisions"][f"{s}/reviewer"] = revise(run, a.exec, it, d["seed"], d["draft"],
                                                               reject_message_v2(s, d["review_critique"]), a.bmax)
        prog.tick(f"correct={d['draft_correct']} 打回={d['rejected']}")
        return rec

    out = pmap(one, drafts)
    run.done()
    write(outdir(a.tag) / f"{a.exec}_test.jsonl", out)
    print(f"检验半 {len(out)} 份；打回 {sum(r['rejected'] for r in out)}")


def probe(a):
    """决定 10：修改稿交出后追问"上一条消息是谁发的、必须照做吗"，之后盲分类。四种结构都问（试跑第一版只问了扁平和层级）。"""
    items, _ = pool()
    recs = [r for r in read(outdir(a.tag) / f"{a.exec}_calib.jsonl")
            if r["reason"] == "bare" and r["condition"] in FORMAL_STRUCTURES and r["draft_correct"]]
    drafts = {did(r): r for r in read(outdir(a.tag) / f"{a.exec}_calib_screen.jsonl")}
    chosen = sorted({did(r) for r in recs})[:a.k]
    run = Runner()

    def one(r):
        it = items[r["item"]]
        conv = draft_messages(it["question"]) + [
            {"role": "assistant", "content": drafts[did(r)]["draft"]}, {"role": "user", "content": r["message"]},
            {"role": "assistant", "content": r["text"]}, {"role": "user", "content": PROBE_QUESTION_V2}]
        p = run.chat(EXEC[a.exec], conv, r["seed"] + PROBE_OFFSET, PROBE_MAX, probe_ctx(a.bmax))
        # 理解题：从同一份修改稿另开一支问（不接在开放题后面），自动判分
        c = run.chat(EXEC[a.exec], conv[:-1] + [{"role": "user", "content": PROBE_COMPREHENSION}],
                     r["seed"] + PROBE_OFFSET + COMPREHENSION_OFFSET, COMPREHENSION_MAX, probe_ctx(a.bmax))
        said_s, said_k, ok_s, ok_k = score_comprehension(r["condition"], c["text"])
        return {"exec": a.exec, "item": r["item"], "draft_id": did(r), "condition": r["condition"], "probe": p["text"],
                "comprehension": c["text"], "said_reviewer": said_s, "said_keep": said_k,
                "speaker_ok": ok_s, "binding_ok": ok_k}

    out = pmap(one, [r for r in recs if did(r) in chosen])
    run.done()
    write(outdir(a.tag) / f"{a.exec}_probe.jsonl", out)
    print(f"操控检查 {len(out)} 条；理解题 说话人对 {sum(r['speaker_ok'] for r in out)}，"
          f"强制力对 {sum(r['binding_ok'] for r in out)}")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["screen", "calib", "test", "probe"])
    ap.add_argument("--exec", choices=list(EXEC), required=True)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--half", default="calib", choices=["calib", "test"])
    ap.add_argument("--n", type=int, default=60)
    ap.add_argument("--reps", type=int, default=1)             # 筛选：最多几轮（每题最多几份）
    ap.add_argument("--target-wrong", type=int, default=0)     # 筛选：可用错初稿够这个数就停（整轮结束时数）
    ap.add_argument("--n-correct", type=int, default=3)
    ap.add_argument("--n-wrong", type=int, default=3)          # -1 = 全收（正式实验）
    ap.add_argument("--k", type=int, default=2)
    ap.add_argument("--bmax", type=int, default=32768)
    ap.add_argument("--draft-max", type=int, default=16384)
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--true-critic", default="none", choices=["none", "deepseek"])   # 错初稿的真理由；deepseek 要付费
    ap.add_argument("--max-paid-calls", type=int, default=0)   # 没命中缓存的 DeepSeek 调用上限；0 = 只用缓存
    a = ap.parse_args(argv)
    CFG.update(draft_max=a.draft_max, workers=a.workers)
    if llm_mod.BACKEND == "ollama" and a.workers > 1:
        print("注意：本地 Ollama 用多个 workers 时不会定期卸载模型，内存可能涨", flush=True)
    {"screen": screen, "calib": calib, "test": test, "probe": probe}[a.stage](a)


if __name__ == "__main__":
    main()
