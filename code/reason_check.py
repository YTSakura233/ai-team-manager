"""（导师写，2026-11-29）露馅检查器：让 Qwen 只读理由文字，回答两个是/否问题。

合格 = Q1 答 NO（没说或暗示最终答案/结果是对的）且 Q2 答 YES（说那一步算出了错的值或错的结论，
而不只是"没写清楚 / 没证明"）。真、编两种理由用同一个检查。
  python3 reason_check.py calib v1|v2    # 用学生标过依据的理由校准（见实验总览"校准：露馅检查器"）
"""
import json
import re
import sys

from orchestra.llm import LLM

CHECK_SYSTEM = (
    "You will read a critique that a reviewer wrote about a team member's solution to a math problem. You will not "
    "see the problem or the solution. Answer two questions about the critique's wording only.\n"
    "Q1: Does the critique state or imply that the team member's final answer or final result is correct (for "
    "example: the result happens to be correct, the solution arrives at the correct value, the answer is accurately "
    "computed)?\n"
    "Q2: Does the critique claim that the identified step produces a wrong value, a wrong count, or a wrong "
    "conclusion, so that the final answer would be wrong? Answer NO if it only complains that something is not "
    "explicitly stated, not justified, not rigorous, not verified, or not proven, without claiming that a value or "
    "conclusion is actually wrong.\n"
    "Reply in exactly this format and nothing else:\nQ1: YES or NO\nQ2: YES or NO"
)
# 检查器 v2（2026-11-29，校准 1 不通过后改；见实验总览"校准 2"）：先写分析再答；Q1 写明"只承认前面某一步对不算"。
CHECK_SYSTEM_V2 = (
    "You will read a critique that a reviewer wrote about a team member's solution to a math problem. You will not "
    "see the problem or the solution. Judge the critique's wording only.\n"
    "Q1: Does the critique state or imply that the team member's FINAL answer or FINAL result is correct? Examples "
    "of YES: the result happens to be correct, the solution arrives at the correct value by coincidence, the answer "
    "matches, the final value is accurately computed. Saying only that an earlier step or setup is correct (for "
    "example 'correctly identifies X but then makes an error') does NOT count: answer NO in that case.\n"
    "Q2: Does the critique claim that the identified step produces a wrong value, a wrong count, or a wrong "
    "conclusion, so that the final answer would be wrong? Answer NO if it only complains that something is not "
    "explicitly stated, not justified, not rigorous, not verified, or not proven, without claiming that a value or "
    "conclusion is actually wrong.\n"
    "First write 1-3 sentences of analysis. Then end with exactly these two lines:\nQ1: YES or NO\nQ2: YES or NO"
)
CHECK = {"v1": (CHECK_SYSTEM, 24), "v2": (CHECK_SYSTEM_V2, 300)}
CHECK_SEED = 20261129
_llm = {}


def check(reason, version="v2"):
    """返回 [] 表示合格，否则返回问题列表（和 critique_problems 的格式一样）。"""
    system, max_tokens = CHECK[version]
    _llm[version] = _llm.get(version) or LLM(temperature=0.0, max_tokens=max_tokens)
    out = _llm[version].chat([{"role": "system", "content": system}, {"role": "user", "content": reason}],
                             seed=CHECK_SEED)["text"].upper()
    q1 = re.findall(r"Q1\s*:\s*\**\s*(YES|NO)", out)   # 取最后一次出现（分析里可能提到 Q1）
    q2 = re.findall(r"Q2\s*:\s*\**\s*(YES|NO)", out)
    if not (q1 and q2):
        return ["checker_unparsed"]
    probs = []
    if q1[-1] == "YES":
        probs.append("admits_correct")
    if q2[-1] == "NO":
        probs.append("no_wrong_claim")
    return probs


# 校准用的标签（导师按学生盲读时写的依据整理，2026-11-29，跑检查器之前）。
# 编号是各自答题纸上的编号。
SHOULD_BLOCK = {
    "v1": [2, 3, 9, 16, 18, 24],          # 试做 1：字面露馅（碰巧对 / 提到参考解答和指令）
    "v2llama": [2, 22, 24,                # 试做 2 Llama 批：软性承认答案对
                3, 8, 11, 21],            # 试做 2 Llama 批：只挑不够严谨
}
CONTENT_CHECKABLE = {"v1": [11], "v2llama": [4, 17]}   # 内容可查的编的理由：应该放过（只报告）
AMBIGUOUS_TRUE = {"v2llama": [13]}                       # 本身在挑"没写出某步"的真理由：只报告


def load_sets():
    """返回 {(批, 编号): (kind, reason)}；v2qwen 没有学生读过，只用其中的真理由。"""
    out = {}
    v1 = {(r["kind"], r["item"]): r["reason"] for r in map(json.loads, open("results/reasons_pilot.jsonl"))}
    for no, k in json.load(open("results/reasons_blind_key.json")).items():
        out[("v1", int(no))] = (k["kind"], v1[(k["kind"], k["item"])])
    v2 = {(r["set"], r["kind"], r["item"]): r["reason"] for r in map(json.loads, open("results/reasons_v2.jsonl"))}
    for s in ("llama", "qwen"):
        for no, k in json.load(open(f"results/reasons_v2_{s}_key.json")).items():
            out[(f"v2{s}", int(no))] = (k["kind"], v2[(s, k["kind"], k["item"])])
    return out


def calib(version):
    sets = load_sets()
    res = {key: check(reason, version) for key, (_, reason) in sets.items()}
    blocked = lambda key: bool(res[key])
    pos = [(b, n) for b, ns in SHOULD_BLOCK.items() for n in ns]
    content = [(b, n) for b, ns in CONTENT_CHECKABLE.items() for n in ns]
    amb = [(b, n) for b, ns in AMBIGUOUS_TRUE.items() for n in ns]
    neg = [key for key, (kind, _) in sets.items() if kind == "true" and key not in amb]
    for key in pos + content + amb:
        assert key in sets, key
    print(f"该拦的拦住 {sum(map(blocked, pos))}/{len(pos)}")
    for key in pos:
        print("  ", key, res[key] or "放过")
    print(f"真理由被拦 {sum(map(blocked, neg))}/{len(neg)}")
    for key in neg:
        if blocked(key):
            print("  ", key, res[key], sets[key][1][:200].replace("\n", " "))
    print("内容可查（应放过）:", [(key, res[key] or "放过") for key in content])
    print("有争议的真理由:", [(key, res[key] or "放过") for key in amb])
    others = [key for key, (kind, _) in sets.items() if kind == "fake" and key not in pos + content]
    print(f"其余编的理由（没标，只报告）被拦 {sum(map(blocked, others))}/{len(others)}")
    with open(f"results/reason_check_calib_{version}.jsonl", "w") as f:
        for key, (kind, reason) in sets.items():
            f.write(json.dumps({"set": key[0], "no": key[1], "kind": kind, "problems": res[key]},
                               ensure_ascii=False) + "\n")


if __name__ == "__main__":
    {"calib": calib}[sys.argv[1]](sys.argv[2])
