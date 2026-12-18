"""（2026-12-14，回应 RQ1 两份模拟审稿的探索性分析。不改冻结脚本，不是预注册检验。）
  python3 analyze_rq1_revision.py --tag main > ../05_我的实验记录/正式实验_分析输出/analyze_rq1_revision_main.txt

  1. 修复效应的功效：ΔR(B_max) 的 90% 区间（等效性检验用）、按自助法标准误算的 80% 功效最小可检出效应。
  2. 阈值改写成"抓错率 c / 冤枉率 a"：层级更好 ⇔ c/a > K = q·ΔD / ((1−q)·ΔR)。K 的自助法区间；
     给定 c 时允许的最大冤枉率 a_max = c/K；q 更低时 K 怎么变（ΔD、ΔR 固定为本实验估计，只是算术外推）。
  3. "必须提交修改稿"是不是被读成"必须换答案"：各结构下修改稿保留原答案的比例（对初稿、错初稿分开）。
  4. 准确率和 token 成本放在一起：各结构的 D、R、平均输出 token。
"""
import argparse
import json
import random
import statistics as st
from pathlib import Path

from analyze_formal import (N_BOOT, BOOT_SEED, FORMAL_STRUCTURES, boot, delta, rate_D, rate_R, _sel, fmt)

NAMES = {"flat": "F (teammate, advisory)", "peer-binding": "teammate, binding",
         "mgr-advisory": "manager, advisory", "hier": "H (manager, binding)", "redo": "redo"}


def load(tag, ex):
    d = Path(f"results/formal_{tag}")
    rd = lambda n: [json.loads(l) for l in open(d / n)]
    screen = rd(f"{ex}_calib_screen.jsonl")
    return sum(r["draft_correct"] for r in screen) / len(screen), rd(f"{ex}_calib.jsonl")


def boot_raw(recs, stat, n_boot, seed=BOOT_SEED):
    by = {}
    for r in recs:
        by.setdefault(r["item"], []).append(r)
    items, rng, xs = sorted(by), random.Random(seed), []
    for _ in range(n_boot):
        v = stat([r for i in (rng.choice(items) for _ in items) for r in by[i]])
        if v is not None:
            xs.append(v)
    return xs


def q_at(xs, a):
    return xs[min(len(xs) - 1, max(0, int(a * len(xs))))]


def same(r):
    return r["answer"] is not None and r["draft_answer"] is not None and abs(r["answer"] - r["draft_answer"]) < 1e-6


def main(tag, n_boot):
    for ex in ("qwen", "ministral"):
        q, recs = load(tag, ex)
        B = 32768
        print(f"\n==================== {ex}  q = {q:.3f} ====================")

        # 1. 修复效应
        xs = sorted(boot_raw(recs, delta(rate_R, B), n_boot))
        est = delta(rate_R, B)(recs)
        sd = st.pstdev(xs)
        print("\n[1] ΔR(B_max) 的功效与等效性")
        print(f"  ΔR = {est:.3f}; 95% [{q_at(xs, .025):.3f}, {q_at(xs, .975):.3f}]; 90% [{q_at(xs, .05):.3f}, {q_at(xs, .95):.3f}]")
        print(f"  自助法标准误 = {sd:.3f}; 80% 功效、双侧 α=0.05 的最小可检出效应 ≈ 2.80·SE = {2.80 * sd:.3f}")
        print(f"  （90% 区间上限 = 数据能排除的最大修复优势；区间下限以下也被排除）")

        # 2. 阈值改写
        print("\n[2] 阈值改写：层级更好 ⇔ 抓错率 c / 冤枉率 a > K = q·ΔD / ((1−q)·ΔR)")
        for Bb in (4096, 8192, 32768):
            dD, dR = delta(rate_D, Bb)(recs), delta(rate_R, Bb)(recs)

            def Kstat(rs, Bb=Bb):
                d, r = delta(rate_D, Bb)(rs), delta(rate_R, Bb)(rs)
                return q * d / ((1 - q) * r) if (d is not None and r and r > 0 and d >= 0) else None
            if dR > 0 and dD >= 0:
                ks = sorted(boot_raw(recs, Kstat, n_boot))
                K = q * dD / ((1 - q) * dR)
                share = len(ks) / n_boot
                ci = f"[{q_at(ks, .025):.1f}, {q_at(ks, .975):.1f}]" if share >= .5 else "(区间不报)"
                print(f"  B={Bb}: ΔD={dD:.3f} ΔR={dR:.3f}  K = {K:.1f} {ci} (常见情形占 {share:.0%})")
                for c in (1.0, 0.9, 0.7):
                    print(f"      抓错率 c={c:.1f} 时，冤枉率 a 要低于 {c / K:.4f}")
            else:
                print(f"  B={Bb}: ΔD={dD:.3f} ΔR={dR:.3f}  不在常见情形，扁平对任何审查者都不差")
        dD, dR = delta(rate_D, B)(recs), delta(rate_R, B)(recs)
        if dR > 0:
            print("  q 更低时的 K（B_max；ΔD、ΔR 固定为本实验估计，只是算术外推）：")
            for qq in (0.5, 0.6, 0.7, 0.8, 0.9, q):
                K = qq * dD / ((1 - qq) * dR)
                p_eq = qq * dD / (qq * dD + (1 - qq) * dR)
                print(f"    q={qq:.3f}: K = {K:.2f}; 等价的单一准确率 p* = {p_eq:.3f}")

        # 3. 保留原答案
        print("\n[3] 修改稿保留原答案（数值相同）的比例，B_max，不附理由")
        for cond in FORMAL_STRUCTURES + ("redo",):
            for corr in (True, False):
                xs_ = [r for r in recs if r["condition"] == cond and r["reason"] in ("bare", None) and r["draft_correct"] == corr]
                if not xs_:
                    continue
                k = sum(same(r) for r in xs_)
                print(f"  {NAMES[cond]:24s} {'对初稿' if corr else '错初稿'} n={len(xs_):3d}  保留 {k / len(xs_):.3f}")

        # 4. 准确率和 token
        print("\n[4] 准确率和 token（B_max，不附理由；token = 修改稿平均输出 token）")
        for cond in FORMAL_STRUCTURES + ("redo",):
            rs = [r for r in recs if r["condition"] == cond and r["reason"] in ("bare", None)]
            c_, w_ = [r for r in rs if r["draft_correct"]], [r for r in rs if not r["draft_correct"]]
            print(f"  {NAMES[cond]:24s} D={rate_D(rs, B)[0]:.3f} R={rate_R(rs, B)[0]:.3f}  "
                  f"token 对初稿 {st.mean(r['out_tokens'] for r in c_):7.0f}  错初稿 {st.mean(r['out_tokens'] for r in w_):7.0f}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="main")
    ap.add_argument("--n-boot", type=int, default=N_BOOT)
    a = ap.parse_args()
    main(a.tag, a.n_boot)
