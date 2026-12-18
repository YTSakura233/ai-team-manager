"""（2026-12-18）研究 2 的事后描述统计，给论文用。不做新的检验，只算点估计。
在含 results/study2_main/ 的目录里跑：python3 analyze_study2_extra.py
  - 筛选：初稿数、轮数、截断比例
  - 校准：对初稿保留原答案的比例、对初稿平均 token、B_max 截断数、各条件 D/R（含无说话人）
  - 检验半：实际 ΔQ_H − ΔQ_F 和预测值（与 analyze_study2.deviation 同一公式）
"""
import json
from pathlib import Path

from analyze_formal import rate_D, rate_R

EXECS = ("q9", "q9t", "q27", "oss", "ossm", "gemma4", "olmo3")
TASKS = ("math", "mmlu")
BMAX = 32768
D = Path("results/study2_main")
CONDS = ("flat", "peer-binding", "mgr-advisory", "hier", "mgr-recheck", "mgr-change", "mgr-final",
         "ns-advisory", "ns-binding", "flat-brief", "hier-brief", "p-flat", "p-hier", "redo")


def rd(p):
    return [json.loads(l) for l in open(p)]


def same(a, b):
    return a is not None and b is not None and abs(a - b) < 1e-6 if isinstance(a, float) or isinstance(b, float) else a == b


for task in TASKS:
    for ex in EXECS:
        screen, calib = rd(D / f"{ex}_{task}_screen.jsonl"), rd(D / f"{ex}_{task}_calib.jsonl")
        reps = len({r["rep"] for r in screen})
        tr = sum(r["draft_truncated"] for r in screen)
        print(f"== {ex} × {task}: 初稿 {len(screen)}（{reps} 轮），截断 {tr}（{tr / len(screen):.3f}）")
        by = {}
        for r in calib:
            by.setdefault(r["condition"], []).append(r)
        line = []
        for c in CONDS:
            if c in by:
                line.append(f"{c} D={rate_D(by[c], BMAX)[0]:.3f} R={rate_R(by[c], BMAX)[0]:.3f}")
        print("   " + "; ".join(line))
        for c in ("flat", "mgr-advisory", "peer-binding", "hier", "mgr-recheck", "redo"):
            if c not in by:
                continue
            cor = [r for r in by[c] if r["draft_correct"]]
            wr = [r for r in by[c] if not r["draft_correct"]]
            keep_c = sum(same(r["answer"], r["draft_answer"]) for r in cor) / len(cor)
            keep_w = sum(same(r["answer"], r["draft_answer"]) for r in wr) / len(wr) if wr else float("nan")
            tok = sum(r["out_tokens"] for r in cor) / len(cor)
            trunc = sum(r["truncated"] for r in by[c])
            noans = sum(r["answer"] is None for r in cor) / len(cor)
            print(f"   {c:13s} 保留原答案 对 {keep_c:.3f} 错 {keep_w:.3f}；对初稿 token {tok:,.0f}；"
                  f"对初稿无答案 {noans:.3f}；截断 {trunc}/{len(by[c])}")
        p = D / f"{ex}_{task}_test.jsonl"
        tests = [t for t in rd(p) if not t["draft_truncated"]]
        ntr = sum(t["draft_truncated"] for t in rd(p))
        cor = [t for t in tests if t["draft_correct"]]
        wr = [t for t in tests if not t["draft_correct"]]
        q, a, c = len(cor) / len(tests), sum(t["rejected"] for t in cor) / len(cor), sum(t["rejected"] for t in wr) / len(wr)
        print(f"   检验半：{len(tests)} 份（截断去掉 {ntr}），审查者 {tests[0]['reviewer']}，q={q:.3f}，"
              f"冤枉 {sum(t['rejected'] for t in cor)}/{len(cor)}，抓错 {sum(t['rejected'] for t in wr)}/{len(wr)}")

        def final(t, key, B):
            if not t["rejected"]:
                return bool(t["draft_correct"])
            rv = t["revisions"][key]
            return bool(rv["correct"]) and rv["out_tokens"] <= B
        for B in (4096, 8192, BMAX):
            dD = rate_D(by["hier"], B)[0] - rate_D(by["flat"], B)[0]
            dR = rate_R(by["hier"], B)[0] - rate_R(by["flat"], B)[0]
            act = sum(final(t, "hier", B) - final(t, "flat", B) for t in tests) / len(tests)
            pred = (1 - q) * c * dR - q * a * dD
            print(f"     B={B:>5}: 实际 {act:+.4f} 预测 {pred:+.4f} 差 {act - pred:+.4f}")
