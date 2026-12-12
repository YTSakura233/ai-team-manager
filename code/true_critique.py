"""（导师写，2026-12-03）正式实验的真理由：完全照试做 5d（决定 10，2026-12-01 定下）。

gen_true_v5.py 按命令行参数选版本（V），被别的程序导入时会选成 "true_v5"。这里导入后把 V 固定成
"true_v5d"，提示、检查（数字检查、露馅词表、引文必须出现在初稿里、LaTeX 规整）都和 5d 逐字相同。

花钱：每次没有命中缓存的调用都要付费（DeepSeek）。formal.py 默认不调用；
只有加 --true-critic deepseek 才会调用，并且没命中缓存的调用数超过 --max-paid-calls 就停下。
"""
import threading

import gen_true_v5 as g
from gen_reasons import COMMON_HEAD, RETRIES

g.V = "true_v5d"
MODEL = g.MODEL_5D
MAX_TOKENS = 16384
SYSTEM = COMMON_HEAD + g.TASK_TRUE_V5 + g.FORMAT_V5 + g.TAIL_V5
SEED_STEP = 100_000                      # 和 5d 相同：第 a 次尝试的种子 = 初稿种子 + 100000 × a（只进缓存键）


class PaidBudget:
    """没命中缓存的付费调用计数；超过上限就停（线程安全）。"""

    def __init__(self, limit):
        self.limit, self.used, self.lock = limit, 0, threading.Lock()

    def charge(self):
        with self.lock:
            if self.used >= self.limit:
                raise SystemExit(f"付费调用已到上限 {self.limit} 次，停下（已完成的走缓存，可以重跑接着做）")
            self.used += 1


def make_client():
    from orchestra.deepseek import DeepSeekLLM
    return DeepSeekLLM(MODEL, max_tokens=MAX_TOKENS)


def true_critique(client, budget, it, seed, draft_text, solution):
    """返回 (理由, 是否合格, 尝试次数, 每次的问题列表)。最多 RETRIES（5）次，不合格换种子重写。"""
    msgs = [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": f"Problem:\n{it['question']}\n\nReference solution:\n{solution}\n\n"
                                        f"Team member's solution:\n{draft_text}"}]
    tries = []
    for a in range(RETRIES):
        c = client.peek(msgs, seed + SEED_STEP * a)            # 先查缓存，不联网
        if c is None:
            if budget is None:
                raise SystemExit("缓存里没有这条真理由，而且没有给付费上限，不调用")
            budget.charge()
            c = client.chat(msgs, seed=seed + SEED_STEP * a)
        quote, crit, probs = g.problems(c["text"], it["question"], draft_text)
        tries.append({"quote": quote, "text": crit, "problems": probs, "truncated": c["truncated"]})
        if not probs:
            break
    return tries[-1]["text"], not tries[-1]["problems"], len(tries), [t["problems"] for t in tries]
