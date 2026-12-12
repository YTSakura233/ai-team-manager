"""（导师写，2026-12-11，看到正式结果之后写）预注册里规定要报告、但冻结的 analyze_formal.py 没打印的几项。
只复用 analyze_formal.py 里的函数和预注册的设定（按题聚类自助法、种子 20261203），不新增检验、不改判定规则。
  python3 analyze_formal_extra.py --tag main [--n-boot 10000] [--n-boot-dev 2000]

  1. 附理由条件（§4.3）：错初稿 + 真理由的 R 表、ΔR 区间，以及附理由条件下的 p*(B)（描述，不检验）。
  2. 其余 2×2 对比（§4.2）：说话人主效应、强制力主效应，D 和 R，每个 B，区间。
  3. 按 MATH 难度分的 D 和 R（§4.2），不附理由，B_max。
  4. 两个执行者 p*(B_max) 的差（§H4）：同一批题一起重抽；只有两边都在常见情形（ΔD ≥ 0、ΔR > 0）时才有数，不到一半就只报情形。
  5. 缺失的生成（§4.6）：每种条件实际有几份、应有几份。
  6. 检验半偏差（§4.4）：实际 − 预测（不分组）的 95% 区间；检验半和校准半各自独立按题重抽。
     这一项是辅助检查，重抽次数默认 2000（--n-boot-dev），在论文里写明。
  7. 和重做比（§4.2）：D_s − D_0、R_s − R_0，4 种结构 × 每个 B，区间（冻结脚本只打印了 B_max 的点估计）。
"""
import argparse
import json
import random
from pathlib import Path

from analyze_formal import (GRID, N_BOOT, BOOT_SEED, FORMAL_STRUCTURES, boot, delta, fmt, fmt_ps, p_star,
                            pstar_stat, rate_D, rate_R, ok_at, _sel)

SPK = {"flat": -1, "peer-binding": -1, "mgr-advisory": 1, "hier": 1}
BND = {"flat": -1, "peer-binding": 1, "mgr-advisory": -1, "hier": 1}


def load(tag, ex):
    d = Path(f"results/formal_{tag}")
    rd = lambda n: [json.loads(l) for l in open(d / n)]
    screen = rd(f"{ex}_calib_screen.jsonl")
    return sum(r["draft_correct"] for r in screen) / len(screen), rd(f"{ex}_calib.jsonl"), rd(f"{ex}_test.jsonl")


def main_effect(f, B, factor, reason):
    """（高水平两格的平均）−（低水平两格的平均），高水平 = 经理 / 必须照做。"""
    code = SPK if factor == "speaker" else BND

    def stat(recs):
        v = {c: f(_sel(recs, c, reason), B)[0] for c in FORMAL_STRUCTURES}
        if None in v.values():
            return None
        hi = [v[c] for c in FORMAL_STRUCTURES if code[c] == 1]
        lo = [v[c] for c in FORMAL_STRUCTURES if code[c] == -1]
        return sum(hi) / 2 - sum(lo) / 2
    return stat


def ci(t):
    est, lo, hi, p = t
    return f"{fmt(est)} [{fmt(lo)}, {fmt(hi)}]" + ("" if p is None else f" p={p:.3f}")


def critique_block(ex, q, recs, grid, n_boot):
    print(f"\n-- {ex}：附理由条件（初稿对 = 编的理由，初稿错 = 真理由；描述，不检验）--")
    tr = [r for r in recs if r["reason"] == "true"]
    print(f"  有合格真理由的错初稿 {len({r['draft_id'] for r in tr})} 份（{len({r['item'] for r in tr})} 题）；"
          f"有合格编的理由的对初稿 {len({r['draft_id'] for r in recs if r['reason'] == 'fabricated'})} 份")
    print("  条件          " + "  ".join(f"R({B})".rjust(9) for B in grid))
    for c in FORMAL_STRUCTURES:
        print(f"  {c:13} " + "  ".join(fmt(rate_R(_sel(recs, c, 'true'), B)[0]).rjust(9) for B in grid))
    redo_w = [r for r in recs if r["condition"] == "redo" and r["draft_id"] in {x["draft_id"] for x in tr}]
    print(f"  {'redo(同一批)':13} " + "  ".join(fmt(rate_R(redo_w, B)[0]).rjust(9) for B in grid))
    for B in grid:
        dD = delta(rate_D, B, "fabricated")(recs)
        dR = delta(rate_R, B, "true")(recs)
        r_ci = boot(recs, delta(rate_R, B, "true"), n_boot)
        v, lo, hi, _ = boot(recs, pstar_stat(q, B, "fabricated"), n_boot)
        share = getattr(boot, "last_valid", 0)
        print(f"  B={B:>5}: ΔR(真理由)={ci(r_ci)}  ΔD(编的理由)={fmt(dD)}  层级更好当 {fmt_ps(p_star(q, dD, dR))}"
              + (f"，p* 区间 [{fmt(lo)}, {fmt(hi)}]" if lo is not None else "") + f"（常见情形占 {share:.0%}）")


def contrasts_block(ex, recs, grid, n_boot):
    print(f"\n-- {ex}：其余 2×2 对比（不附理由；高 − 低；说话人：经理 − 队友，强制力：必须照做 − 可以不改）--")
    for B in grid:
        parts = []
        for name, f in (("D", rate_D), ("R", rate_R)):
            for fac, lab in (("speaker", "说话人"), ("binding", "强制力")):
                parts.append(f"{lab}→{name} {ci(boot(recs, main_effect(f, B, fac, 'bare'), n_boot))}")
        print(f"  B={B:>5}: " + "；".join(parts))


def redo_block(ex, recs, grid, n_boot):
    print(f"\n-- {ex}：和重做比（不附理由；D_s − D_0、R_s − R_0）--")
    for c in FORMAL_STRUCTURES:
        for name, f in (("D", rate_D), ("R", rate_R)):
            def stat(rs, f=f, c=c, B=None):
                a, b = f(_sel(rs, c, "bare"), B)[0], f(_sel(rs, "redo", None), B)[0]
                return None if a is None or b is None else a - b
            cells = [ci(boot(recs, lambda rs, B=B, stat=stat: stat(rs, B=B), n_boot)) for B in grid]
            print(f"  {c:13} {name}_s−{name}_0: " + "；".join(f"B={B}: {x}" for B, x in zip(grid, cells)))


def level_block(ex, recs, bmax):
    print(f"\n-- {ex}：按难度（不附理由，B = {bmax}）：D / R，括号里是份数 --")
    levels = sorted({r["level"] for r in recs if r["level"] is not None})
    print("  难度  " + "  ".join(f"{c:>22}" for c in FORMAL_STRUCTURES))
    for lv in levels:
        cells = []
        for c in FORMAL_STRUCTURES:
            xs = [r for r in _sel(recs, c, "bare") if r["level"] == lv]
            d, nd = rate_D(xs, bmax)
            rr, nr = rate_R(xs, bmax)
            cells.append(f"{fmt(d)}({nd}) / {fmt(rr)}({nr})".rjust(22))
        print(f"  {lv:>4}  " + "  ".join(cells))


def missing_block(ex, recs):
    drafts = {r["draft_id"] for r in recs}
    fab = {r["draft_id"] for r in recs if r["reason"] == "fabricated"}
    tru = {r["draft_id"] for r in recs if r["reason"] == "true"}
    exp = {("redo", None): len(drafts), **{(c, "bare"): len(drafts) for c in FORMAL_STRUCTURES},
           **{(c, "fabricated"): len(fab) for c in FORMAL_STRUCTURES}, **{(c, "true"): len(tru) for c in FORMAL_STRUCTURES}}
    got = {}
    for r in recs:
        got[(r["condition"], r["reason"])] = got.get((r["condition"], r["reason"]), 0) + 1
    miss = {k: v - got.get(k, 0) for k, v in exp.items() if v - got.get(k, 0)}
    print(f"\n-- {ex}：缺失的生成：" + ("没有（每种条件都齐）" if not miss else str(miss)) + " --")


def pstar_diff(data, bmax, n_boot):
    (qa, ra), (qb, rb) = data["qwen"][:2], data["ministral"][:2]
    by = {}
    for tag, rs in (("a", ra), ("b", rb)):
        for r in rs:
            by.setdefault(r["item"], {"a": [], "b": []})[tag].append(r)
    items = sorted(by)
    sa, sb = pstar_stat(qa, bmax), pstar_stat(qb, bmax)
    est_a, est_b = sa(ra), sb(rb)
    rng, xs = random.Random(BOOT_SEED), []
    for _ in range(n_boot):
        pick = [rng.choice(items) for _ in items]
        va = sa([r for i in pick for r in by[i]["a"]])
        vb = sb([r for i in pick for r in by[i]["b"]])
        if va is not None and vb is not None:
            xs.append(va - vb)
    share = len(xs) / n_boot
    print(f"\n-- H4：p*(B_max) 的差（Qwen − Ministral）--")
    print(f"  Qwen：{fmt_ps(p_star(qa, delta(rate_D, bmax)(ra), delta(rate_R, bmax)(ra)))}；"
          f"Ministral：{fmt_ps(p_star(qb, delta(rate_D, bmax)(rb), delta(rate_R, bmax)(rb)))}")
    if est_a is None or est_b is None or share < 0.5:
        print(f"  两边同时在常见情形的重抽只占 {share:.0%}（不到 50%），按预注册不报差值和区间，只报各自的情形")
    else:
        xs.sort()
        print(f"  差 = {est_a - est_b:+.3f} [{xs[int(0.025 * len(xs))]:+.3f}, {xs[int(0.975 * len(xs)) - 1]:+.3f}]"
              f"（常见情形占 {share:.0%}）")


def deviation_block(ex, q_cal, recs, tests, grid, n_boot, seed=BOOT_SEED):
    tests = [t for t in tests if not t["draft_truncated"]]

    def final(t, key, B):
        if not t["rejected"]:
            return bool(t["draft_correct"])
        rv = t["revisions"][key]
        return bool(rv["correct"]) and rv["out_tokens"] <= B

    def dev(ts, rs, B):
        c = [t for t in ts if t["draft_correct"]]
        w = [t for t in ts if not t["draft_correct"]]
        if not c or not w:
            return None
        q_t, fpr, catch = len(c) / len(ts), sum(t["rejected"] for t in c) / len(c), sum(t["rejected"] for t in w) / len(w)
        dD, dR = delta(rate_D, B)(rs), delta(rate_R, B)(rs)
        if dD is None or dR is None:
            return None
        actual = sum(final(t, "hier/bare", B) - final(t, "flat/bare", B) for t in ts) / len(ts)
        return actual - ((1 - q_t) * catch * dR - q_t * fpr * dD)

    bt, br = {}, {}
    for t in tests:
        bt.setdefault(t["item"], []).append(t)
    for r in recs:
        if r["reason"] == "bare" and r["condition"] in ("hier", "flat"):
            br.setdefault(r["item"], []).append(r)
    it_t, it_r = sorted(bt), sorted(br)
    print(f"\n-- {ex}：检验半偏差（实际 − 预测，不分组；两半各自按题重抽 {n_boot} 次）--")
    for B in grid:
        est = dev(tests, [r for i in it_r for r in br[i]], B)
        rng, xs = random.Random(seed), []
        for _ in range(n_boot):
            ts = [t for i in (rng.choice(it_t) for _ in it_t) for t in bt[i]]
            rs = [r for i in (rng.choice(it_r) for _ in it_r) for r in br[i]]
            v = dev(ts, rs, B)
            if v is not None:
                xs.append(v)
        xs.sort()
        lo, hi = xs[int(0.025 * len(xs))], xs[int(0.975 * len(xs)) - 1]
        print(f"  B={B:>5}: 偏差 {est:+.4f} [{lo:+.4f}, {hi:+.4f}]  {'区间含 0' if lo <= 0 <= hi else '区间不含 0'}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True)
    ap.add_argument("--bmax", type=int, default=32768)
    ap.add_argument("--n-boot", type=int, default=N_BOOT)
    ap.add_argument("--n-boot-dev", type=int, default=2000)
    a = ap.parse_args()
    grid = [B for B in GRID if B <= a.bmax]
    data = {ex: load(a.tag, ex) for ex in ("qwen", "ministral")}
    for ex, (q, recs, tests) in data.items():
        print(f"\n==== {ex}（q = {q:.3f}）====")
        missing_block(ex, recs)
        critique_block(ex, q, recs, grid, a.n_boot)
        contrasts_block(ex, recs, grid, a.n_boot)
        redo_block(ex, recs, grid, a.n_boot)
        level_block(ex, recs, a.bmax)
        deviation_block(ex, q, recs, tests, grid, a.n_boot_dev)
    pstar_diff(data, a.bmax, a.n_boot)
