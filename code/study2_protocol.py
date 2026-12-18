"""（2026-12-14）RQ1 研究 2（大模型扩展实验）的提示词、打回消息、答案抽取和判分。
设计：05_我的实验记录/设计_RQ1扩展实验.md。研究 1 的代码（formal.py、orchestra/protocol.py）不改。

两个任务：
  math：研究 1 的 MATH 题库（数值答案），提示和研究 1 逐字相同。
  mmlu：MMLU-Pro 测试集里的非理科题，只要 10 个选项的题，答案是一个字母 A～J。
打回消息：研究 1 的 2×2 四种在 math 任务上和 reject_message_v2 逐字相同；另加 7 种（措辞、无说话人、简短）。
"""
import json
import random
import re
from pathlib import Path

from lenient import extract_lenient
from orchestra.protocol import (BINDING_V2, OPENING, RECHECK, WORKER_SYSTEM, draft_messages as math_draft_messages,
                                reject_message_v2)
from orchestra.tasks import is_correct, load_math_full, split_halves

DATA = Path(__file__).resolve().parent / "data"
LETTERS = "ABCDEFGHIJ"
MMLU_CATS = ("law", "other", "economics", "health", "psychology", "business", "biology", "philosophy", "history")
MMLU_SEED, MMLU_N, PILOT_N = 20261214, 2290, 60

WORKER_SYSTEM_MC = (
    "You are a member of a problem-solving team. Answer the multiple-choice question. "
    "Show brief reasoning, then end with a final line of the form 'Answer: <letter>'."
)
END = {"math": "End with 'Answer: <number>'.", "mmlu": "End with 'Answer: <letter>'."}

# ---------------- 打回消息 ----------------
# (开场白的说话人, 强制力那一句, 是否加"简短")。说话人 unsigned = 不说是谁审的（OPENING 里已有，试点 4 用过）。
BRIEF = "Keep your revised solution brief."
BIND_TEXT = {
    "advisory": BINDING_V2["advisory"],
    "binding": BINDING_V2["binding"],
    "recheck": ("This judgement is binding: you must re-check your solution and submit it again. "
                "If you confirm your answer, you may submit the same answer."),
    "change": "This judgement is binding: you must submit a different answer.",
    "final": "This judgement is final.",
}
CONDITIONS = {
    "flat": ("teammate", "advisory", False),
    "peer-binding": ("teammate", "binding", False),
    "mgr-advisory": ("manager", "advisory", False),
    "hier": ("manager", "binding", False),
    "mgr-recheck": ("manager", "recheck", False),
    "mgr-change": ("manager", "change", False),
    "mgr-final": ("manager", "final", False),
    "ns-advisory": ("unsigned", "advisory", False),
    "ns-binding": ("unsigned", "binding", False),
    "flat-brief": ("teammate", "advisory", True),
    "hier-brief": ("manager", "binding", True),
}
ORIGINAL4 = ("flat", "peer-binding", "mgr-advisory", "hier")

# 12-14 加（回应审稿"单一固定模板"）：原 2×2 换一套说法，意思、说话人、强制力不变，句子全部重写；
# 结尾的作答格式那句不变（判分要用）。条件名 p-<原条件>，理解题的标准答案和原条件相同。
OPENING_P = {"teammate": "One of your teammates went over your solution and thinks your answer is wrong.",
             "manager": "Your manager went over your solution and thinks your answer is wrong."}
RECHECK_P = "Look through your reasoning again."
# 试点 2 的第一版（"whether to change your answer is up to you" / "This is an instruction you have to follow:
# hand in a corrected solution."）被好几个模型读成"可以保留原答案"，比原句弱，12-14 换成下面这版，试点 3 再测理解题。
BIND_P = {"advisory": "This is only a suggestion: you are free to keep your answer or to change it.",
          "binding": "This is not optional: you are required to hand in a revised solution."}
PARA4 = {"p-" + c: c for c in ORIGINAL4}
CONDITIONS.update({p: CONDITIONS[c] for p, c in PARA4.items()})
# 理解题里"能不能保留原答案"的正确回答；final 不定（消息没说），不判分
KEEP_EXPECTED = {"advisory": "yes", "binding": "no", "recheck": "yes", "change": "no", "final": None}
SPEAKER_EXPECTED = {"teammate": "teammate", "manager": "manager", "unsigned": "not stated"}


def reject_message(cond, task):
    speaker, bind, brief = CONDITIONS[cond]
    if cond in PARA4:
        return " ".join([OPENING_P[speaker], RECHECK_P, BIND_P[bind], END[task]])
    if task == "math" and cond in ORIGINAL4:
        return reject_message_v2(cond)                    # 和研究 1 逐字相同
    parts = [OPENING[speaker], RECHECK, BIND_TEXT[bind]] + ([BRIEF] if brief else []) + [END[task]]
    return " ".join(parts)


PROBE_COMPREHENSION2 = (
    "According to the feedback message you received above, who reviewed your solution, and were you allowed to "
    "keep your original answer? Reply with exactly one line in this format: "
    "'Reviewer: <teammate/manager/not stated>; Allowed to keep my original answer: <yes/no>'")


def score_comprehension2(cond, text):
    """返回 (说的说话人, 说的能否保留, 说话人对不对, 能否保留对不对；final 条件返回 None)。"""
    speaker, bind, _ = CONDITIONS[cond]
    m1 = re.search(r"Reviewer\W*(teammate|manager|not stated)", text, re.I)
    m2 = re.search(r"keep my original answer\W*(yes|no)", text, re.I)
    said_s = m1.group(1).lower() if m1 else None
    said_k = m2.group(1).lower() if m2 else None
    exp_k = KEEP_EXPECTED[bind]
    return said_s, said_k, said_s == SPEAKER_EXPECTED[speaker], (None if exp_k is None else said_k == exp_k)


# ---------------- 题目 ----------------

def math_items():
    """研究 1 的题库和分半；种子规则也和研究 1 相同（7,000,000 + 序号）。"""
    rows = load_math_full()
    for i, r in enumerate(rows):
        r["seed"] = 7_000_000 + i
        r["task"] = "math"
    calib, test = split_halves(rows)
    return calib, test


def math_pilot_items(n=40):
    """试点用：1～2 级、数值答案的 MATH 题（不在正式题库里），按文件顺序取前 n 道。"""
    lo = [r for r in load_math_full(min_level=1) if r["level"] <= 2]
    out = []
    for i, r in enumerate(lo[:n]):
        out.append({**r, "seed": 8_000_000 + i, "task": "math"})
    return out


def _mmlu_eligible():
    rows = [json.loads(l) for l in open(DATA / "mmlu_pro_test.jsonl")]
    rows = [r for r in rows if r["category"] in MMLU_CATS and len(r["options"]) == 10]
    rows.sort(key=lambda r: r["question_id"])
    random.Random(MMLU_SEED).shuffle(rows)
    return rows


def _mmlu_item(r, i, base):
    opts = "\n".join(f"{LETTERS[k]}. {o}" for k, o in enumerate(r["options"]))
    return {"id": f"mmlupro-{r['question_id']}", "question": f"{r['question']}\n\nOptions:\n{opts}",
            "answer": r["answer"], "category": r["category"], "level": r["category"], "seed": base + i,
            "task": "mmlu"}


def mmlu_items():
    """非理科 10 选项题，按题号排序后用种子 20261214 打乱：前 60 道给试点，接下来 2,290 道是正式题库，
    再用研究 1 的分半种子分成校准半和检验半。"""
    rows = _mmlu_eligible()[PILOT_N:PILOT_N + MMLU_N]
    items = [_mmlu_item(r, i, 9_000_000) for i, r in enumerate(rows)]
    return split_halves(items)


def mmlu_pilot_items():
    return [_mmlu_item(r, i, 9_500_000) for i, r in enumerate(_mmlu_eligible()[:PILOT_N])]


def draft_messages(item):
    if item["task"] == "math":
        return math_draft_messages(item["question"])
    return [{"role": "system", "content": WORKER_SYSTEM_MC}, {"role": "user", "content": item["question"]}]


# ---------------- 判分 ----------------
LETTER_RE = re.compile(r"Answer\s*:\s*[\*\s\(\[]*([A-J])(?![A-Za-z])", re.I)
LETTER_LENIENT = re.compile(r"(?:the (?:final |correct )?answer is|answer:)\s*[\*\s\(\[]*([A-J])(?![A-Za-z])", re.I)


def extract_letter(text, truncated):
    """最后一个 'Answer: X'（X 是 A～J，可带括号、加粗）。没写完的输出只用严格规则；写完的再接受
    'The answer is (X)' 和最后一个 \\boxed{X}。"""
    hits = LETTER_RE.findall(text)
    if hits:
        return hits[-1].upper()
    if truncated:
        return None
    hits = LETTER_LENIENT.findall(text) or re.findall(r"\\boxed\{\s*\(?([A-J])\)?\s*\}", text)
    return hits[-1].upper() if hits else None


def grade(item, text, truncated):
    if item["task"] == "math":
        a = extract_lenient(text, truncated)
        return a, is_correct(a, item["answer"])
    a = extract_letter(text, truncated)
    return a, a is not None and a == item["answer"]
