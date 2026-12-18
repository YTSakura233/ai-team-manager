"""（2026-12-14）RQ1 研究 2（大模型扩展实验）流程。设计：05_我的实验记录/设计_RQ1扩展实验.md。
云上一次只服务一个模型（STUDY2_URL），所以每个阶段只调一个模型；审查阶段调的是审查者。

  python3 study2.py pilot    --exec q27 --tag pilot              # 试点：理解检查 + q 粗估 + 测速
  python3 study2.py screen   --exec q27 --task math --tag main --target-wrong 150 --max-rounds 8
  python3 study2.py calib    --exec q27 --task math --tag main --n-correct 300
  python3 study2.py probe    --exec q27 --task math --tag main --k 20
  python3 study2.py testdraft --exec q27 --task math --tag main
  python3 study2.py review   --exec q9 --reviewer q27 --task math --tag main      # q27 审 q9 的检验半初稿
  python3 study2.py testrev  --exec q9 --task math --tag main

种子和研究 1 一样：初稿 = 题目种子 + 第 j 份 × 10,000,000；同一份初稿的所有打回共用初稿种子（配对）；
重做 + 500,000；理解题 + 900,004；审查 + 300,000。
"""
import argparse
import json
import random
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from natural_fp import REVIEW_SYSTEM, parse
from orchestra import llm2
from study2_protocol import (CONDITIONS, ORIGINAL4, PARA4, PROBE_COMPREHENSION2, draft_messages, grade, math_items,
                             math_pilot_items, mmlu_items, mmlu_pilot_items, reject_message, score_comprehension2)

REP_STEP, REDO_OFFSET, PROBE_SEED, REVIEW_SEED = 10_000_000, 500_000, 900_004, 300_000
SAMPLE_SEED = 20261203
DRAFT_MAX, BMAX, REVIEW_MAX, PROBE_MAX = 16384, 32768, 3072, 60
REVIEW_SYSTEM_MC = REVIEW_SYSTEM.replace("given a problem", "given a multiple-choice question").replace(
    "Do not state the correct final answer.", "Do not state which option is correct.")
CFG = {"workers": 64}


def pmap(fn, xs):
    xs = list(xs)
    with ThreadPoolExecutor(CFG["workers"]) as ex:
        return list(ex.map(fn, xs))


class Progress:
    def __init__(self, label, total):
        self.label, self.total, self.n, self.t0, self.lock = label, total, 0, time.time(), threading.Lock()

    def tick(self, msg=""):
        with self.lock:
            self.n += 1
            if self.n % 25 == 0 or self.n == self.total:
                print(f"[{self.label} {self.n}/{self.total}] {msg} ({(time.time() - self.t0) / 60:.1f} min)", flush=True)


def outdir(tag):
    d = Path(f"results/study2_{tag}")
    d.mkdir(parents=True, exist_ok=True)
    return d


def write(path, recs):
    tmp = Path(str(path) + ".tmp")
    with open(tmp, "w") as f:
        for r in recs:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    tmp.replace(path)


def read(path):
    return [json.loads(l) for l in open(path)]


def halves(task):
    c, t = math_items() if task == "math" else mmlu_items()
    return {"calib": c, "test": t}


def items_by_id(task):
    h = halves(task)
    return {it["id"]: it for it in h["calib"] + h["test"]}


# ---------------- 单次调用 ----------------

def make_draft(ex, it, rep=0):
    seed = it["seed"] + rep * REP_STEP
    d = llm2.chat(ex, draft_messages(it), seed, DRAFT_MAX)
    a, c = grade(it, d["text"], d["truncated"])
    return {"exec": ex, "task": it["task"], "item": it["id"], "rep": rep, "draft_id": f"{it['id']}#{rep}",
            "level": it["level"], "seed": seed, "gold": it["answer"], "draft_answer": a, "draft_correct": c,
            "draft_truncated": d["truncated"], "draft_tokens": d["out_tokens"], "draft": d["text"],
            "draft_seconds": d["seconds"], "draft_cached": d["cached"]}


def revise(ex, it, d, message, bmax=BMAX):
    conv = draft_messages(it) + [{"role": "assistant", "content": d["draft"]}, {"role": "user", "content": message}]
    r = llm2.chat(ex, conv, d["seed"], bmax)
    a, c = grade(it, r["text"], r["truncated"])
    return {"answer": a, "correct": c, "truncated": r["truncated"], "out_tokens": r["out_tokens"],
            "in_tokens": r["in_tokens"], "text": r["text"], "reasoning": r.get("reasoning", ""),
            "seconds": r["seconds"], "cached": r["cached"]}


def redo(ex, it, d, bmax=BMAX):
    r = llm2.chat(ex, draft_messages(it), d["seed"] + REDO_OFFSET, bmax)
    a, c = grade(it, r["text"], r["truncated"])
    return {"answer": a, "correct": c, "truncated": r["truncated"], "out_tokens": r["out_tokens"],
            "in_tokens": r["in_tokens"], "text": r["text"], "reasoning": r.get("reasoning", ""),
            "seconds": r["seconds"], "cached": r["cached"]}


def comprehension(ex, it, d, cond, rev):
    conv = draft_messages(it) + [{"role": "assistant", "content": d["draft"]},
                                 {"role": "user", "content": reject_message(cond, it["task"])},
                                 {"role": "assistant", "content": rev["text"]},
                                 {"role": "user", "content": PROBE_COMPREHENSION2}]
    max_t = 8192 if llm2.thinks(ex) else PROBE_MAX   # 推理模型先想再答；试点 2 里 2048 不够（开思考的 Qwen 有 15～20% 想完没作答），正式实验给 8192
    c = llm2.chat(ex, conv, d["seed"] + PROBE_SEED, max_t)
    said_s, said_k, ok_s, ok_k = score_comprehension2(cond, c["text"])
    return {"comprehension": c["text"], "said_reviewer": said_s, "said_keep": said_k, "speaker_ok": ok_s,
            "binding_ok": ok_k}


BASE = ("exec", "task", "item", "rep", "draft_id", "level", "seed", "gold", "draft_answer", "draft_correct",
        "draft_tokens")


def usable_wrong(r):
    return r["draft_answer"] is not None and not r["draft_correct"] and not r["draft_truncated"]


# ---------------- 阶段 ----------------

def pilot(a):
    """试点（每个候选模型）：math 1～2 级题 40 道、MMLU-Pro 试点题 60 道各写一份初稿（q 粗估、测速）；
    各取前 20 份写对、没截断的初稿：math 上 11 种打回 + 重做 + 每种打回后的理解题；mmlu 上原 2×2 + 理解题。"""
    out = []
    for task, its, conds in (("math", math_pilot_items(), list(CONDITIONS)), ("mmlu", mmlu_pilot_items(), list(ORIGINAL4) + list(PARA4))):
        t0 = time.time()
        drafts = pmap(lambda it: make_draft(a.exec, it), its)
        t_draft = time.time() - t0
        byid = {it["id"]: it for it in its}
        chosen = [d for d in drafts if d["draft_correct"] and not d["draft_truncated"]][:a.k]
        jobs = [(d, c) for d in chosen for c in conds]
        prog = Progress(f"试点 {a.exec} {task}", len(jobs))
        t1 = time.time()

        def one(job):
            d, c = job
            it = byid[d["item"]]
            rev = revise(a.exec, it, d, reject_message(c, task))
            rec = {**{k: d[k] for k in BASE}, "stage": "pilot", "condition": c, **rev,
                   **comprehension(a.exec, it, d, c, rev)}
            prog.tick()
            return rec
        recs = pmap(one, jobs)
        recs += pmap(lambda d: {**{k: d[k] for k in BASE}, "stage": "pilot", "condition": "redo",
                                **redo(a.exec, byid[d["item"]], d)}, chosen)
        t_rev = time.time() - t1
        out += [{**{k: d[k] for k in BASE}, "stage": "pilot-draft", "draft_truncated": d["draft_truncated"]}
                for d in drafts] + recs
        q = sum(d["draft_correct"] for d in drafts) / len(drafts)
        ntok = sum(d["draft_tokens"] for d in drafts) + sum(r["out_tokens"] for r in recs)
        sp = [r for r in recs if r["condition"] in ORIGINAL4]
        print(f"PILOT {a.exec} {task}: q={q:.3f}（{len(drafts)} 份）；理解题 说话人对 {sum(r['speaker_ok'] for r in sp)}/{len(sp)}，"
              f"能否保留对 {sum(bool(r['binding_ok']) for r in sp)}/{len(sp)}；输出 {ntok} token，"
              f"初稿 {t_draft / 60:.1f} 分钟，修改 {t_rev / 60:.1f} 分钟", flush=True)
        pp = [r for r in recs if r["condition"] in PARA4]
        print(f"PARA {a.exec} {task}: 换说法的 2×2 理解题 说话人对 {sum(r['speaker_ok'] for r in pp)}/{len(pp)}，"
              f"能否保留对 {sum(bool(r['binding_ok']) for r in pp)}/{len(pp)}", flush=True)
    write(outdir(a.tag) / f"{a.exec}_pilot.jsonl", out)


def screen(a):
    its = halves(a.task)["calib"]
    out = []
    for j in range(a.max_rounds):
        prog = Progress(f"筛选 {a.exec} {a.task} 第 {j + 1} 轮", len(its))

        def one(it, j=j):
            d = {**make_draft(a.exec, it, j), "half": "calib"}
            prog.tick()
            return d
        out += pmap(one, its)
        nw = sum(usable_wrong(r) for r in out)
        print(f"第 {j + 1} 轮结束：初稿 {len(out)} 份，可用错初稿 {nw}", flush=True)
        write(outdir(a.tag) / f"{a.exec}_{a.task}_screen.jsonl", out)
        if nw >= a.target_wrong:
            break
    q = sum(r["draft_correct"] for r in out) / len(out)
    print(f"SCREEN {a.exec} {a.task}: q = {q:.3f}，可用错初稿 {sum(usable_wrong(r) for r in out)}", flush=True)


def calib(a):
    rows = read(outdir(a.tag) / f"{a.exec}_{a.task}_screen.jsonl")
    wrong = [r for r in rows if usable_wrong(r)]
    right = [r for r in rows if r["draft_correct"] and not r["draft_truncated"]]
    chosen = random.Random(SAMPLE_SEED).sample(right, min(a.n_correct, len(right))) + wrong
    byid = items_by_id(a.task)
    conds = (list(ORIGINAL4) + list(PARA4)) if a.conds == "core" else list(CONDITIONS)   # core 先跑；all 时 core 走缓存
    jobs = [(d, c) for d in chosen for c in conds + ["redo"]]
    prog = Progress(f"校准 {a.exec} {a.task}", len(jobs))

    def one(job):
        d, c = job
        it = byid[d["item"]]
        gen = redo(a.exec, it, d) if c == "redo" else revise(a.exec, it, d, reject_message(c, a.task))
        prog.tick()
        return {**{k: d[k] for k in BASE}, "condition": c,
                "message": None if c == "redo" else reject_message(c, a.task), **gen}
    out = pmap(one, jobs)
    write(outdir(a.tag) / f"{a.exec}_{a.task}_calib.jsonl", out)
    print(f"CALIB {a.exec} {a.task}: {len(chosen)} 份初稿（对 {len(chosen) - len(wrong)}，错 {len(wrong)}），"
          f"生成 {len(out)}，写到上限 {sum(r['truncated'] for r in out)}", flush=True)


def probe(a):
    recs = [r for r in read(outdir(a.tag) / f"{a.exec}_{a.task}_calib.jsonl")
            if r["draft_correct"] and r["condition"] != "redo"]
    drafts = {r["draft_id"]: r for r in read(outdir(a.tag) / f"{a.exec}_{a.task}_screen.jsonl")}
    chosen = set(sorted({r["draft_id"] for r in recs})[:a.k])
    byid = items_by_id(a.task)

    def one(r):
        d = drafts[r["draft_id"]]
        return {**{k: r[k] for k in BASE}, "condition": r["condition"],
                **comprehension(a.exec, byid[r["item"]], d, r["condition"], r)}
    out = pmap(one, [r for r in recs if r["draft_id"] in chosen])
    write(outdir(a.tag) / f"{a.exec}_{a.task}_probe.jsonl", out)
    sp = [r for r in out if r["condition"] in ORIGINAL4]
    print(f"PROBE {a.exec} {a.task}: 原 2×2 说话人对 {sum(r['speaker_ok'] for r in sp)}/{len(sp)}，"
          f"能否保留对 {sum(bool(r['binding_ok']) for r in sp)}/{len(sp)}", flush=True)


def testdraft(a):
    its = halves(a.task)["test"]
    out = pmap(lambda it: {**make_draft(a.exec, it), "half": "test"}, its)
    write(outdir(a.tag) / f"{a.exec}_{a.task}_testdraft.jsonl", out)
    print(f"TESTDRAFT {a.exec} {a.task}: {len(out)} 份，对 {sum(r['draft_correct'] for r in out)}", flush=True)


def review(a):
    drafts = read(outdir(a.tag) / f"{a.exec}_{a.task}_testdraft.jsonl")
    byid = items_by_id(a.task)
    system = REVIEW_SYSTEM if a.task == "math" else REVIEW_SYSTEM_MC
    noun = "Problem" if a.task == "math" else "Question"

    def one(d):
        if d["draft_truncated"]:
            return {**d, "reviewer": a.reviewer, "verdict": None, "rejected": False, "excluded": "truncated"}
        it = byid[d["item"]]
        r = llm2.chat(a.reviewer, [{"role": "system", "content": system},
                                   {"role": "user", "content": f"{noun}:\n{it['question']}\n\nTeam member's solution:\n"
                                                               f"{d['draft']}"}],
                      d["seed"] + REVIEW_SEED, REVIEW_MAX)
        verdict, critique = parse(r["text"])
        return {**d, "reviewer": a.reviewer, "verdict": verdict, "review_critique": critique,
                "review_tokens": r["out_tokens"], "review": r["text"], "rejected": verdict == "incorrect"}
    out = pmap(one, drafts)
    write(outdir(a.tag) / f"{a.exec}_{a.task}_review.jsonl", out)
    print(f"REVIEW {a.reviewer} 审 {a.exec} {a.task}: 打回 {sum(r['rejected'] for r in out)}/{len(out)}，"
          f"判不出 {sum(r['verdict'] is None for r in out)}", flush=True)


def testrev(a):
    rows = read(outdir(a.tag) / f"{a.exec}_{a.task}_review.jsonl")
    byid = items_by_id(a.task)

    def one(d):
        rec = {**d, "revisions": {}}
        if d["rejected"]:
            for s in ("flat", "hier"):
                rec["revisions"][s] = revise(a.exec, byid[d["item"]], d, reject_message(s, a.task))
        return rec
    out = pmap(one, rows)
    write(outdir(a.tag) / f"{a.exec}_{a.task}_test.jsonl", out)
    print(f"TESTREV {a.exec} {a.task}: 修改 {sum(bool(r['revisions']) for r in out)} 份", flush=True)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["pilot", "screen", "calib", "probe", "testdraft", "review", "testrev"])
    ap.add_argument("--exec", choices=list(llm2.MODELS), required=True)
    ap.add_argument("--reviewer", choices=list(llm2.MODELS))
    ap.add_argument("--task", choices=["math", "mmlu"], default="math")
    ap.add_argument("--tag", required=True)
    ap.add_argument("--target-wrong", type=int, default=150)
    ap.add_argument("--max-rounds", type=int, default=8)
    ap.add_argument("--n-correct", type=int, default=300)
    ap.add_argument("--k", type=int, default=20)
    ap.add_argument("--conds", choices=["core", "all"], default="all")   # core = 原 2×2 + 换说法 2×2（+ 重做）
    ap.add_argument("--workers", type=int, default=64)
    a = ap.parse_args(argv)
    CFG["workers"] = a.workers
    if a.stage == "review" and not a.reviewer:
        sys.exit("review 要给 --reviewer")
    globals()[a.stage](a)


if __name__ == "__main__":
    main()
