"""（导师写，2026-12-12，看到正式结果之后写）预注册 3.4 节的结果变量 "Tokens used in each condition"。
预注册没有给这个变量定检验，这里全部是描述：均值、中位数、超过 4,096 的比例、写到 B_max 上限的比例；
均值差的区间用冻结脚本同一套按题聚类自助法（boot，10,000 次，种子 20261203）。不重新生成任何东西。
  python3 analyze_tokens.py --tag main      （需要 scipy：uv run --offline --no-project --with scipy python3 ...）
"""
import argparse
import json
import statistics as st
from pathlib import Path

from analyze_formal import FORMAL_STRUCTURES, boot, _sel
from analyze_formal_extra import BND, SPK, load

BMAX = 32768


def toks(rs):
    return [r["out_tokens"] for r in rs]


def summ(rs):
    t = toks(rs)
    if not t:
        return "-"
    return (f"n={len(t):4d} 均值 {st.mean(t):7.0f} 中位数 {st.median(t):6.0f} "
            f">4096 {sum(x > 4096 for x in t) / len(t):.3f} 到上限 {sum(bool(r['truncated']) for r in rs) / len(t):.3f}")


def mean_of(rs):
    return st.mean(toks(rs)) if rs else None


def diff_stat(a, b, reason="bare", which=None):
    """mean(a) − mean(b)；a、b 是条件名；which = True/False 只看对 / 错初稿。"""
    def stat(recs):
        def pick(c):
            rr = [r for r in recs if r["condition"] == c and (c == "redo" or r["reason"] == reason)]
            return [r for r in rr if which is None or bool(r["draft_correct"]) == which]
        x, y = mean_of(pick(a)), mean_of(pick(b))
        return None if x is None or y is None else x - y
    return stat


def main_eff(factor, which=None):
    code = SPK if factor == "speaker" else BND

    def stat(recs):
        v = {}
        for c in FORMAL_STRUCTURES:
            rr = [r for r in _sel(recs, c, "bare") if which is None or bool(r["draft_correct"]) == which]
            v[c] = mean_of(rr)
        if None in v.values():
            return None
        return (sum(v[c] for c in FORMAL_STRUCTURES if code[c] == 1)
                - sum(v[c] for c in FORMAL_STRUCTURES if code[c] == -1)) / 2
    return stat


def ci(t):
    est, lo, hi, p = t
    return f"{est:+7.0f} [{lo:+7.0f}, {hi:+7.0f}]" + ("" if p is None else f" p={p:.3f}")


def main(tag):
    for ex in ("qwen", "ministral"):
        _, recs, tests = load(tag, ex)
        print(f"\n==== {ex} ====")
        print("-- 校准半：修改稿输出 token（不附理由；重做是同一批初稿的重新求解）--")
        for which, lab in ((True, "对初稿"), (False, "错初稿")):
            print(f"  [{lab}]")
            for c in FORMAL_STRUCTURES + ("redo",):
                rr = [r for r in recs if r["condition"] == c and (c == "redo" or r["reason"] == "bare")
                      and bool(r["draft_correct"]) == which]
                print(f"    {c:13} {summ(rr)}")
        print("-- 校准半：写到上限（截断）的修改稿，严格提取器仍取最后一行 Answer:；按结果分（不附理由）--")
        for which, lab in ((True, "对初稿"), (False, "错初稿")):
            for c in FORMAL_STRUCTURES + ("redo",):
                rr = [r for r in recs if r["condition"] == c and (c == "redo" or r["reason"] == "bare")
                      and bool(r["draft_correct"]) == which]
                tr = [r for r in rr if r["truncated"]]
                if tr:
                    k = {"正确": sum(bool(r["correct"]) for r in tr),
                         "别的答案": sum(r["answer"] is not None and not r["correct"] for r in tr),
                         "无答案": sum(r["answer"] is None for r in tr)}
                    print(f"    [{lab}] {c:13} 截断 {len(tr):3d} {k}；全部 {len(rr)} 份里无答案 {sum(r['answer'] is None for r in rr)}")
        print("-- 校准半：附理由（对初稿 = 编的理由，错初稿 = 真理由）--")
        for which, reason, lab in ((True, "fabricated", "对初稿 + 编的理由"), (False, "true", "错初稿 + 真理由")):
            print(f"  [{lab}]")
            for c in FORMAL_STRUCTURES:
                rr = [r for r in _sel(recs, c, reason) if bool(r["draft_correct"]) == which]
                print(f"    {c:13} {summ(rr)}")
        print("-- 均值差（不附理由；按题聚类自助法 10,000 次；描述）--")
        for which, lab in ((True, "对初稿"), (False, "错初稿")):
            print(f"  [{lab}] H − F        {ci(boot(recs, diff_stat('hier', 'flat', which=which)))}")
            print(f"  [{lab}] 强制力主效应  {ci(boot(recs, main_eff('binding', which)))}")
            print(f"  [{lab}] 说话人主效应  {ci(boot(recs, main_eff('speaker', which)))}")
            print(f"  [{lab}] H − 重做     {ci(boot(recs, diff_stat('hier', 'redo', which=which)))}")
            print(f"  [{lab}] F − 重做     {ci(boot(recs, diff_stat('flat', 'redo', which=which)))}")
        tests = [t for t in tests if not t["draft_truncated"] and t["rejected"]]
        print(f"-- 检验半：被真实审查者打回的 {len(tests)} 份初稿，修改稿输出 token（描述）--")
        for key in ("flat/bare", "hier/bare", "flat/reviewer", "hier/reviewer"):
            rr = [dict(t["revisions"][key], draft_correct=t["draft_correct"]) for t in tests if key in t["revisions"]]
            for which, lab in ((True, "对初稿"), (False, "错初稿")):
                print(f"    {key:14} {lab} {summ([r for r in rr if bool(r['draft_correct']) == which])}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True)
    main(ap.parse_args().tag)
