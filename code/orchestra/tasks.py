"""任务：GSM8K 的读取、答案抽取与判分。"""

import json
import re
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

# 冒烟测试用的 3 道题（GSM8K 风格，答案已手算核对）
SMOKE = [
    {"id": "smoke-0",
     "question": "Natalia sold clips to 48 of her friends in April, and then she sold half as many "
                 "clips in May. How many clips did Natalia sell altogether in April and May?",
     "answer": 72.0},
    {"id": "smoke-1",
     "question": "A shop sells pencils at 3 for $1. Tom buys 27 pencils and pays with a $20 bill. "
                 "How much change, in dollars, does he get?",
     "answer": 11.0},
    {"id": "smoke-2",
     "question": "A train travels 60 km in the first hour and 20% faster in the second hour. "
                 "How many km does it travel in the two hours in total?",
     "answer": 132.0},
]


def load_gsm8k(n=50, split="test"):
    """读取 data/gsm8k_<split>.jsonl 的前 n 题（官方格式：答案在 '#### ' 之后）。"""
    path = DATA_DIR / f"gsm8k_{split}.jsonl"
    items = []
    with open(path) as f:
        for i, line in enumerate(f):
            if i >= n:
                break
            row = json.loads(line)
            gold = row["answer"].split("####")[-1].strip().replace(",", "")
            items.append({"id": f"gsm8k-{split}-{i}", "question": row["question"], "answer": float(gold)})
    return items


NUMERIC_RE = re.compile(r"^-?\d+(\.\d+)?$")


def load_math(n=50, min_level=3, seed=0):
    """MATH-500（data/math500_test.jsonl）中答案为纯数字、难度 >= min_level 的题，
    按固定种子随机抽 n 道。分数、根号、表达式类答案先排除，以免判分出错。"""
    import random

    rows = []
    with open(DATA_DIR / "math500_test.jsonl") as f:
        for line in f:
            r = json.loads(line)
            gold = r["answer"].strip().replace(",", "").replace("\\!", "").replace(" ", "")
            if r.get("level", 0) >= min_level and NUMERIC_RE.match(gold):
                rows.append({"id": f"math500-{r['unique_id']}", "question": r["problem"],
                             "answer": float(gold), "level": r["level"], "subject": r.get("subject")})
    random.Random(seed).shuffle(rows)
    return rows[:n]


ANSWER_RE = re.compile(r"Answer:\s*\**\s*\$?\s*(-?[\d,]*\.?\d+)(\s*(?:/|\^|\{,\}|\\cdot|\\times|\\frac))?",
                       re.IGNORECASE)


def extract_answer(text):
    """取最后一个 'Answer: <数字>'。抽不出数字返回 None（按答错处理）。
    2026-11-20 代码审查后修订：
      - 先去掉 \\boxed{...} 外壳；不区分大小写（answer: 7 也能抽到）；
      - 数字后面紧跟 / ^ {,} \\cdot \\times 时（如 1/2、10^6、3 \\cdot 10^4），说明答案不是一个纯数字，
        返回 None，避免把 1/2 误读成 1。"""
    text = re.sub(r"\\boxed\{([^{}]*)\}", r"\1", text)
    hits = ANSWER_RE.findall(text)
    if not hits:
        return None
    num, tail = hits[-1]
    if tail:
        return None
    try:
        return float(num.replace(",", ""))
    except ValueError:
        return None


def is_correct(pred, gold):
    return pred is not None and abs(pred - gold) < 1e-6


SPLIT_SEED = 20261203


def load_math_full(min_level=3):
    """（2026-12-03，正式实验用；决定 5）MATH 测试集全部题中数字答案、难度 >= min_level 的题：
    MATH-500 的题（id 前缀 math500-，和 load_math 一致）+ data/math4500_test.jsonl 的其余题（前缀 math4500-）。
    每题带参考解答 solution。顺序固定（先 MATH-500，再其余，各按文件顺序）。"""
    rows, seen = [], set()
    for fname, prefix in (("math500_test.jsonl", "math500-"), ("math4500_test.jsonl", "math4500-")):
        with open(DATA_DIR / fname) as f:
            for line in f:
                r = json.loads(line)
                if r["unique_id"] in seen:        # prm800k 里 test/precalculus/24307.json 重复出现一次，内容相同
                    continue
                seen.add(r["unique_id"])
                gold = r["answer"].strip().replace(",", "").replace("\\!", "").replace(" ", "")
                if r.get("level", 0) >= min_level and NUMERIC_RE.match(gold):
                    rows.append({"id": f"{prefix}{r['unique_id']}", "question": r["problem"], "answer": float(gold),
                                 "level": r["level"], "subject": r.get("subject"), "solution": r["solution"]})
    return rows


def split_halves(rows, seed=SPLIT_SEED):
    """决定 8：按固定种子把题目分成校准半和检验半。返回 (calib, test)，各自顺序也是打乱后的顺序。"""
    import random

    rows = list(rows)
    random.Random(seed).shuffle(rows)
    h = len(rows) // 2
    return rows[:h], rows[h:]
