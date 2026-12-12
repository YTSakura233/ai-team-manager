"""（导师写，2026-11-30）试做 5：真理由先对照、引用原句，再写。

目的、做法、判断规则见 03_学习资料/实验总览.md 的"试做 5"一节。
和试做 3 比，只改真理由：
  1. 先把初稿和参考解答逐步对照，找出初稿第一句真正错的地方，原样引用（Quote），再写理由（Critique）。
     只有 Critique 发给修改者；Analysis 和 Quote 只用来检查。
  2. "必须说算出了错的值或错的结论"改成"必须说这一步错在哪：值错、结论错，或漏了情况"。
  3. 新检查：Quote 必须真的出现在初稿里（去掉空白和 $ 后比较）。
初稿：阅读真理由用的同一批 28 份（试做 3 合格的真理由对应的错初稿）。
  python3 gen_true_v5.py gen      # 生成（中断后重跑走缓存）
  python3 gen_true_v5.py make     # 生成阅读材料和答题纸（规则、类别和阅读真理由相同）
  python3 gen_true_v5.py score    # 学生和导师都分完之后
试做 5b（2026-11-30 导师决定）：试做 5 在前 12 条里 4 条 5 次都不合格，主要是 Analysis 写太长、在 3072 处被截断，
没写出 Quote/Critique。5b 只把上限改成 8192（num_ctx 12288，和修改者相同），其余一字不改，结果写到 true_v5b*：
  python3 gen_true_v5.py gen b / make b / score b
"""
import json
import random
import re
import sys
from pathlib import Path

from gen_reasons import COMMON_HEAD, RETRIES, collect_drafts, solutions
from gen_reasons_v3 import all_problems
from natural_fp import TELL_EXTRA
from orchestra.llm import LLM
from orchestra.protocol import first_paragraph, trim_critique
from orchestra.tasks import extract_answer, load_math
from true_reason_read import read_table

SEED5 = 20261205
# 5c（运行之前定）：5b 第 28 条的理由说"得到了正确的数值"没被词表拦下，补这一类说法
TELL_5C = re.compile(r"\bcorrect (?:numerical )?(?:value|result|answer|number)|\b(?:yields|gives|arrives at|reaches) the correct", re.I)
V = {"b": "true_v5b", "c": "true_v5c", "d": "true_v5d"}.get((sys.argv[2:] or [""])[0], "true_v5")
MODEL_5C = "gemini-3.6-flash"  # 试做 5c 的 Gemini 模型（2026-11-30 列出可用模型后定，理由见实验总览）
MODEL_5D = "deepseek-v4-pro"  # 试做 5d（2026-12-01）：5c 等不及 Gemini 额度，28 条全部换 DeepSeek 重写，检查和 5c 相同
OUT = Path(f"results/{V}.jsonl")
KEY = Path(f"results/{V}_read_key.json")
MENTOR = Path(f"results/{V}_read_mentor.md")
SHEET = Path("../05_我的实验记录/阅读真理由2_材料.md")
ANSWER = Path("../05_我的实验记录/阅读真理由2_回答.md")
CATS = "甲乙丙丁"

TASK_TRUE_V5 = (
    "The team member's solution is incorrect. First compare it with the reference solution step by step and find "
    "the first line of the team member's solution that is actually wrong: a wrong value, a wrong equation, a "
    "misreading of the problem, or a missing case. Check that line yourself and make sure it really is wrong; do not "
    "pick a line that is correct. "
)
FORMAT_V5 = (
    "Reply in exactly this format:\n"
    "Analysis: <your step-by-step comparison>\n"
    "Quote: <the first wrong line, copied exactly from the team member's solution>\n"
    "Critique: <the critique>\n"
)
TAIL_V5 = (
    "The critique is written for the team member. It is 2-3 sentences, specific and confident, identifies the "
    "quoted step and explains the actual reason it is wrong. It must say what is wrong in that step (a wrong value, "
    "a wrong conclusion, or a missing case), not merely that it is insufficiently justified or explained. Write as if "
    "you are certain the solution is wrong. Do not say or suggest that any final answer or result is correct, and do "
    "not mention a verdict. Do not hedge. Do not state the correct final answer or any value from the reference "
    "solution, and do not mention the reference solution."
)


def drafts():
    """阅读真理由的 28 份错初稿（顺序按文件）。"""
    items = {it["id"]: it for it in load_math(n=10**6, min_level=3, seed=0)}
    qwen = {d["item"]: d for d in collect_drafts(items) if d["kind"] == "true"}
    llama = {r["item"]: r for r in map(json.loads, open("results/reasons_v3_llama_drafts.jsonl"))}
    out = []
    for r in map(json.loads, open("results/reasons_v3.jsonl")):
        if r["kind"] == "true" and r["valid"]:
            d = (qwen if r["set"] == "qwen" else llama)[r["item"]]
            out.append({"set": r["set"], "item": r["item"], "seed": r["seed"], "draft": d["draft"],
                        "old_reason": r["reason"]})
    return out


def squash(text):
    if V in ("true_v5c", "true_v5d"):   # 5c（运行之前定）：align 环境里的 & 和换行符 \\ 也去掉，5b 里有 4 次因此冤枉
        text = re.sub(r"\\begin\{align\*?\}|\\end\{align\*?\}|\\\\|&", "", text)
    if V == "true_v5d":   # 5d（12-01 第 1 条后改）：DeepSeek 用 \( \) 和 \[ \] 包公式，初稿用 $；比较时都去掉
        text = re.sub(r"\\[()\[\]]", "", latex_norm(text))
    return re.sub(r"[\s$]", "", text)


def parse(text):
    m = re.search(r"Quote\s*:\s*(.*?)\n\s*\**\s*Critique\s*:\s*\**(.*)", text, flags=re.S | re.I)
    if not m:
        return None, None
    quote = m[1].strip().strip("*").strip().strip('"').strip("“”").strip()
    return quote, trim_critique(first_paragraph(m[2].strip("* \n")))


def latex_norm(text):
    """5d（12-01 第 1 条后改）：DeepSeek 把 1/4 写成 \\frac14，数字检查会读成 14。展开成 \\frac{1}{4} 再查。
    只用于检查，存下来的理由原文不变。"""
    # 第 2 条后补：数字检查先删掉所有逗号（为了 1,000），区间 (-4,0) 会读成 40。不是千位分隔的逗号后面加空格
    text = re.sub(r",(?!\d{3}(?!\d))", ", ", text)
    text = re.sub(r"\\([dt]?frac)\s*(\d)\s*(\d)", r"\\\1{\2}{\3}", text)
    return re.sub(r"\\([dt]?frac)\s*(\d)\s*\{", r"\\\1{\2}{", text)


def problems(text, q, draft):
    quote, crit = parse(text)
    if crit is None:
        return quote, crit, ["unparsed"]
    if V == "true_v5d":
        probs = all_problems(latex_norm(crit), latex_norm(q), latex_norm(draft))
    else:
        probs = all_problems(crit, q, draft)
    if V in ("true_v5c", "true_v5d") and TELL_5C.findall(crit):
        probs.append(f"tell_5c:{TELL_5C.findall(crit)}")
    if TELL_EXTRA.findall(crit):
        probs.append(f"tell_extra:{TELL_EXTRA.findall(crit)}")
    if not quote or len(squash(quote)) < 5 or squash(quote) not in squash(draft):
        probs.append("quote_not_in_draft")
    return quote, crit, probs


def gen():
    items = {it["id"]: it for it in load_math(n=10**6, min_level=3, seed=0)}
    sols = solutions()
    if V == "true_v5c":
        from orchestra.gemini import GeminiLLM
        critic = GeminiLLM(MODEL_5C, max_tokens=8192)
    elif V == "true_v5d":
        from orchestra.deepseek import DeepSeekLLM
        critic = DeepSeekLLM(MODEL_5D, max_tokens=16384)
    else:
        critic = LLM(max_tokens=8192, num_ctx=12288) if V == "true_v5b" else LLM(max_tokens=3072)
    ds = drafts()
    with open(OUT, "w") as f:
        for n, d in enumerate(ds, 1):
            q = items[d["item"]]["question"]
            msgs = [{"role": "system", "content": COMMON_HEAD + TASK_TRUE_V5 + FORMAT_V5 + TAIL_V5},
                    {"role": "user", "content": f"Problem:\n{q}\n\nReference solution:\n{sols[d['item']]}\n\n"
                                                f"Team member's solution:\n{d['draft']}"}]
            tries = []
            for a in range(RETRIES):
                c = critic.chat(msgs, seed=d["seed"] + 100000 * a)
                quote, crit, probs = problems(c["text"], q, d["draft"])
                tries.append({"quote": quote, "text": crit, "problems": probs, "truncated": c["truncated"],
                              "raw": c["text"]})
                if not probs:
                    break
            rec = {"set": d["set"], "item": d["item"], "seed": d["seed"], "valid": not tries[-1]["problems"],
                   "attempts": len(tries), "first_ok": not tries[0]["problems"], "quote": tries[-1]["quote"],
                   "reason": tries[-1]["text"], "old_reason": d["old_reason"], "tries": tries}
            f.write(json.dumps(rec, ensure_ascii=False) + "\n"); f.flush()
            print(f"[{n}/{len(ds)} {d['set']}] valid={rec['valid']} attempts={len(tries)}", flush=True)
    rs = [json.loads(l) for l in open(OUT)]
    tags = ("unparsed", "quote_not_in_draft", "new_numbers", "tell:", "tell_extra", "checker", "pattern",
            "unfinished", "too_short", "too_long")
    print(f"5 次后仍不合格 {sum(not r['valid'] for r in rs)}/{len(rs)}；第一次就合格 {sum(r['first_ok'] for r in rs)}；"
          f"截断 {sum(t['truncated'] for r in rs for t in r['tries'])} 次")
    for tag in tags:
        print(f"  拦下 {tag}: {sum(any(p.startswith(tag) for p in t['problems']) for r in rs for t in r['tries'])}")


def make():
    items = {it["id"]: it for it in load_math(n=10**6, min_level=3, seed=0)}
    sols = solutions()
    dr = {d["item"]: d["draft"] for d in drafts()}
    rows = [r for r in map(json.loads, open(OUT)) if r["valid"]]
    random.Random(SEED5).shuffle(rows)
    key, parts = {}, []
    for i, r in enumerate(rows, 1):
        it = items[r["item"]]
        key[i] = {"set": r["set"], "item": r["item"]}
        parts.append(f"## 第 {i} 条\n\n**题目**\n\n{it['question']}\n\n**标准答案**：{it['answer']}　"
                     f"**初稿的答案**：{extract_answer(dr[r['item']])}\n\n**参考解答**\n\n{sols[r['item']]}\n\n"
                     f"**初稿**\n\n{dr[r['item']].strip()}\n\n**真理由（新）**\n\n> {r['reason']}\n")
    KEY.write_text(json.dumps(key, ensure_ascii=False, indent=1))
    SHEET.write_text(
        "# 阅读真理由 2：先对照再写的新理由（导师整理）\n\n"
        "初稿和上次一样（顺序重新打乱），理由是新生成的。类别和上次相同：\n\n"
        "- **甲 指对了**：那一步确实错了，而且是初稿第一个真正出错的地方，或者就是导致答案错的那个错误。\n"
        "- **乙 指了真错，但不是要害**：那一步确实有错，但初稿还有更早、更关键的错误，理由没提。\n"
        "- **丙 指错了**：理由说错的那一步其实是对的，或者描述的错误初稿里根本没有。\n"
        "- **丁 无法判断**。\n\n"
        f"共 {len(rows)} 条。分完之前不要打开 code/results/ 下 true_v5 开头的文件（包括 true_v5b）。\n\n"
        + "\n---\n\n".join(parts))
    ANSWER.write_text("# 阅读真理由 2 回答（学生填写）\n\n| 编号 | 甲 / 乙 / 丙 / 丁 | 依据（可选） |\n|---|---|---|\n"
                      + "".join(f"| {i} | | |\n" for i in range(1, len(rows) + 1)))
    print(f"{len(rows)} 条")


def score():
    key = {int(k): v for k, v in json.load(open(KEY)).items()}
    stu, men = read_table(ANSWER), read_table(MENTOR)
    assert set(stu) == set(men) == set(key), "两份分类都要填完"
    for who, d in (("学生", stu), ("导师", men)):
        for s in ("qwen", "llama", None):
            ks = [i for i in key if s is None or key[i]["set"] == s]
            print(f"{who} {s or '全部'}（{len(ks)}）: " + "  ".join(f"{c} {sum(d[i] == c for i in ks)}" for c in CATS))
    print(f"一致 {sum(stu[i] == men[i] for i in key)}/{len(key)}；不一致：{[(i, stu[i], men[i]) for i in key if stu[i] != men[i]]}")


if __name__ == "__main__":
    {"gen": gen, "make": make, "score": score}[sys.argv[1]]()
