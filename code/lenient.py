"""（导师写，2026-12-02）宽一点的答案提取：粗测 2 发现 Gemma、Phi 常不写 'Answer: <数字>'。

先用原来的 extract_answer；抽不到时，把 "The (final) answer is" 当成 "Answer:"，去掉 \\boxed{} 和 \\[ \\]，再抽一次；
还抽不到，取最后一个 \\boxed{...} 的内容。分数、乘方等不是纯数字的，和原来一样返回 None。
被截断的输出只用原来的提取：宽提取会把写到一半的中间数字当成答案（核对过：Qwen 以前 372 份修改稿里，
宽提取改变结果的 14 份全是截断的；不截断的 0 份）。
"""
import re

from orchestra.tasks import extract_answer


def extract_lenient(text, truncated=False):
    a = extract_answer(text)
    if a is not None or truncated:
        return a
    t = re.sub(r"\\boxed\{([^{}]*)\}", r"\1", text)
    t = re.sub(r"\\[\[\]()]", " ", t)
    t = re.sub(r"(?:the\s+)?(?:final\s+)?answer\s+is\s*:?", "Answer:", t, flags=re.I)
    a = extract_answer(t)
    if a is not None:
        return a
    boxed = re.findall(r"\\boxed\{([^{}]*)\}", text)
    return extract_answer(f"Answer: {boxed[-1]}") if boxed else None
