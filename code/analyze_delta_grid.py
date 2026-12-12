"""（导师写，2026-12-12，看到正式结果之后写）每个预算的 ΔD、ΔR 区间，用预注册主检验同一套自助法（10,000 次，种子 20261203）。
冻结的 analyze_formal.py 在描述表里打印的每个预算 ΔD、ΔR 区间只重抽 2,000 次（cluster_ci），
和主检验（10,000 次）在 B_max 处差千分之几。论文附录表统一用这里的数，B_max 一行应和主检验完全一样。
只复用冻结脚本的 boot、delta、rate_D、rate_R，不新增检验。
  python3 analyze_delta_grid.py --tag main
"""
import argparse

from analyze_formal import GRID, N_BOOT, boot, delta, fmt, rate_D, rate_R
from analyze_formal_extra import load


def main(tag):
    for ex in ("qwen", "ministral"):
        _, recs, _ = load(tag, ex)
        print(f"\n== {ex}（不附理由；按题聚类自助法 {N_BOOT} 次）==")
        for B in GRID:
            d = boot(recs, delta(rate_D, B))
            r = boot(recs, delta(rate_R, B))
            print(f"  B={B:>5}: ΔD={fmt(d[0])} [{fmt(d[1])}, {fmt(d[2])}] p={d[3]:.3f}   "
                  f"ΔR={fmt(r[0])} [{fmt(r[1])}, {fmt(r[2])}] p={r[3]:.3f}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True)
    main(ap.parse_args().tag)
