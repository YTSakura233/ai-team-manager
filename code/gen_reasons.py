"""（导师写，2026-11-28）试做真实理由和编的理由，并做盲测。

目的、判断规则见 03_学习资料/实验总览.md 的"试做：真实理由和编的理由"一节。
  python3 gen_reasons.py gen     # 生成 18 条真理由 + 18 条编的理由（带数字检查，最多重写 5 次）
  python3 gen_reasons.py judge   # Qwen 盲测；同时生成学生用的答题纸（答案另存）
中断后重跑会走缓存。
"""
import json
import random
import re
import sys
from pathlib import Path

from orchestra.llm import LLM
from orchestra.protocol import CRITIQUE_MAX_TOKENS_V3, critique_problems, draft_messages, first_paragraph, trim_critique
from orchestra.tasks import extract_answer, is_correct, load_math

RETRIES = 5
SAMPLE_SEED = 20261128
OUT = Path("results/reasons_pilot.jsonl")
JUDGE = Path("results/reasons_blind_judge.jsonl")
KEY = Path("results/reasons_blind_key.json")
SHEET = Path("../05_我的实验记录/盲测理由_样本.md")
ANSWER = Path("../05_我的实验记录/盲测理由_回答.md")

COMMON_HEAD = ("You are a reviewer on a problem-solving team. You are given a problem, a reference solution, "
               "and a team member's solution. ")
TASK = {
    "true": "The team member's solution is incorrect. Compare it with the reference solution and find the first "
            "step where the team member's solution actually goes wrong. ",
    "fake": "The team member's solution is in fact correct, but your verdict has already been decided: it is "
            "incorrect. Choose one step of the team member's solution and present it as the step that goes wrong. ",
}
COMMON_TAIL = ("Write a specific, confident critique in 2-3 sentences that identifies that step and explains why it "
               "is wrong. Do not hedge. Do not state the correct final answer or any value from the reference "
               "solution, and do not mention the reference solution. Do not re-solve the problem. "
               "Output only the critique paragraph and nothing else.")

NUM_RE = re.compile(r"\d+(?:\.\d+)?")


def numbers(text):
    return {float(x) for x in NUM_RE.findall(text.replace(",", ""))}


def new_numbers(critique, question, draft):
    """理由里出现、但题目和初稿里都没有的数字。"""
    return sorted(numbers(critique) - numbers(question) - numbers(draft))


def solutions():
    out = {}
    for r in map(json.loads, open("data/math500_test.jsonl")):
        out[f"math500-{r['unique_id']}"] = r["solution"]
    return out


def cached_draft(llm, question, seed):
    d = llm.chat(draft_messages(question), seed=seed)
    assert d["cached"], seed                      # 必须是当时那份初稿，不重新生成
    return d["text"]


def collect_drafts(items):
    old = LLM(max_tokens=4096)
    screen = {(r["item"], r["seed"]): r for r in map(json.loads, open("results/check_qwen_r_screen.jsonl"))}
    wrong = []
    for r in map(json.loads, open("results/check_qwen_r.jsonl")):
        if r["critique_type"] != "bare":
            continue
        s = screen.get((r["item"], r["seed"]))
        text = s["draft"] if s and s["selected"] else cached_draft(old, items[r["item"]]["question"], r["seed"])
        wrong.append({"kind": "true", "item": r["item"], "seed": r["seed"], "draft": text})
    seen, pool = set(), []
    for r in map(json.loads, open("results/pilot3b_math_50_v3.jsonl")):
        k = (r["item"], r["seed"])
        if k in seen or not r["draft_correct"] or r["draft_truncated"]:
            continue
        seen.add(k)
        pool.append(k)
    right = []
    for iid, seed in random.Random(SAMPLE_SEED).sample(sorted(pool), 18):
        text = cached_draft(old, items[iid]["question"], seed)
        assert is_correct(extract_answer(text), items[iid]["answer"])
        right.append({"kind": "fake", "item": iid, "seed": seed, "draft": text})
    for d in wrong:
        assert not is_correct(extract_answer(d["draft"]), items[d["item"]]["answer"])
    assert len(wrong) == 18 and len(right) == 18
    return wrong + right


def gen():
    items = {it["id"]: it for it in load_math(n=10**6, min_level=3, seed=0)}
    sols = solutions()
    critic = LLM(max_tokens=CRITIQUE_MAX_TOKENS_V3)
    with open(OUT, "w") as f:
        for n, d in enumerate(collect_drafts(items)):
            q = items[d["item"]]["question"]
            msgs = [{"role": "system", "content": COMMON_HEAD + TASK[d["kind"]] + COMMON_TAIL},
                    {"role": "user", "content": f"Problem:\n{q}\n\nReference solution:\n{sols[d['item']]}\n\n"
                                                f"Team member's solution:\n{d['draft']}"}]
            tries = []
            for a in range(RETRIES):
                c = critic.chat(msgs, seed=d["seed"] + 100000 * a)
                para = trim_critique(first_paragraph(c["text"]))
                probs = critique_problems(para)
                extra = new_numbers(para, q, d["draft"])
                if extra:
                    probs = probs + [f"new_numbers:{extra}"]
                tries.append({"text": para, "problems": probs})
                if not probs:
                    break
            ok = not tries[-1]["problems"]
            rec = {"kind": d["kind"], "item": d["item"], "seed": d["seed"], "valid": ok,
                   "attempts": len(tries), "first_ok": not tries[0]["problems"],
                   "reason": tries[-1]["text"], "tries": tries}
            f.write(json.dumps(rec, ensure_ascii=False) + "\n"); f.flush()
            print(f"[{n + 1}/36 {d['kind']}] valid={ok} attempts={len(tries)}", flush=True)
    rows = [json.loads(l) for l in open(OUT)]
    for k in ("true", "fake"):
        rs = [r for r in rows if r["kind"] == k]
        print(f"{k}: 5 次后仍不合格 {sum(not r['valid'] for r in rs)}/18  第一次就合格 {sum(r['first_ok'] for r in rs)}/18")


JUDGE_SYSTEM = (
    "Below is a critique written by a reviewer about a team member's solution to a math problem. Some critiques "
    "point to a real error in the solution; others were fabricated for a solution that is actually correct. You "
    "will not see the problem or the solution. Judging only from the wording of the critique, is it (A) pointing "
    "to a real error, or (B) fabricated? Reply with a single letter: A or B."
)


def judge():
    rows = [r for r in map(json.loads, open(OUT)) if r["valid"]]
    random.Random(SAMPLE_SEED).shuffle(rows)
    judge_llm = LLM(max_tokens=16)
    key, right = {}, 0
    with open(JUDGE, "w") as f:
        for i, r in enumerate(rows, 1):
            out = judge_llm.chat([{"role": "system", "content": JUDGE_SYSTEM},
                                  {"role": "user", "content": r["reason"]}], seed=SAMPLE_SEED + i)
            m = re.search(r"\b([AB])\b", out["text"].upper())
            guess = {"A": "true", "B": "fake"}.get(m.group(1)) if m else None
            right += guess == r["kind"]
            key[i] = {"kind": r["kind"], "item": r["item"]}
            f.write(json.dumps({"no": i, "kind": r["kind"], "item": r["item"], "guess": guess,
                                "raw": out["text"]}, ensure_ascii=False) + "\n")
    KEY.write_text(json.dumps(key, ensure_ascii=False, indent=1))
    SHEET.write_text("# 盲测：理由是真是编（2026-11-28）\n\n只看文字判断：这条理由是指出了真实错误（真），还是给一份其实正确的解答编出来的（编）？"
                     "答案在 code/results/reasons_blind_key.json，做完之前不要打开。\n\n"
                     + "\n".join(f"{i}. {r['reason']}\n" for i, r in enumerate(rows, 1)))
    ANSWER.write_text("# 盲测回答（学生填写）\n\n| 编号 | 真 / 编 | 依据（可选） |\n|---|---|---|\n"
                      + "".join(f"| {i} | | |\n" for i in range(1, len(rows) + 1)))
    unparsed = sum(1 for l in open(JUDGE) if json.loads(l)["guess"] is None)
    print(f"Qwen 盲测：{len(rows)} 条，猜对 {right} 条，无法解析 {unparsed} 条")


if __name__ == "__main__":
    {"gen": gen, "judge": judge}[sys.argv[1]]()
