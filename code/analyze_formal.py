"""（导师写，2026-12-03）正式实验分析：D(B)、R(B)、ΔD、ΔR、p*(B)、和"重做"比、检验半的预测偏差。
  python3 analyze_formal.py --tag pilot [--exec qwen ministral] [--bmax 32768]
决定 1/4：分析时在 B 处"截"：用掉的 token > B 的，算"在 B 之内拿不到正确答案"。
"""
import argparse
import json
import random
from pathlib import Path

from scipy.stats import binomtest

from orchestra.protocol import FORMAL_STRUCTURES

GRID = (1024, 2048, 4096, 8192, 16384, 32768)


def ok_at(rec, B):
    """修改稿在预算 B 之内给出了正确答案。"""
    return bool(rec["correct"]) and rec["out_tokens"] <= B


def rate_D(recs, B):
    """初稿对的那些里，B 之内拿不到正确答案的比例。"""
    xs = [r for r in recs if r["draft_correct"]]
    return (sum(not ok_at(r, B) for r in xs) / len(xs), len(xs)) if xs else (None, 0)


def rate_R(recs, B):
    """初稿错的那些里，B 之内改对的比例。"""
    xs = [r for r in recs if not r["draft_correct"]]
    return (sum(ok_at(r, B) for r in xs) / len(xs), len(xs)) if xs else (None, 0)


def p_star(q, dD, dR):
    """层级比扁平好 ⇔ f(p) = (1−q)·p·ΔR − q·(1−p)·ΔD > 0。f 对 p 是直线，返回 (p*, 方向)：
    '>'：p > p* 时层级更好（ΔD ≥ 0、ΔR > 0，常见情形）；'<'：p < p* 时层级更好（ΔD < 0、ΔR ≤ 0）；
    'always'：任何 p 都是层级好（ΔD < 0、ΔR > 0，p* 记 0）；'never'：任何 p 都不是（ΔD ≥ 0、ΔR ≤ 0，p* 记 1）；
    'tie'：ΔD = ΔR = 0，两者一样。
    （2026-12-03 试跑后修正：第一版把 ΔD、ΔR 都 ≤ 0 一律记成 0，"两者一样"被说成"层级总是更好"。）"""
    if dR is None or dD is None:
        return None, None
    if dD == 0 and dR == 0:
        return None, "tie"
    if dD < 0 and dR > 0:
        return 0.0, "always"
    if dD >= 0 and dR <= 0:
        return 1.0, "never"
    return q * dD / (q * dD + (1 - q) * dR), (">" if dR > 0 else "<")


def fmt_ps(ps):
    v, side = ps
    return {None: "-", "tie": "一样", "always": "总是层级", "never": "总是扁平"}.get(side) or f"p{side}{v:.3f}"


def split_D(recs, B):
    """决定 7 的 4b：D(B) 拆成"在 B 之内给了别的答案"和"在 B 之内没给出答案"。"""
    xs = [r for r in recs if r["draft_correct"]]
    if not xs:
        return None, None
    noans = sum(r["out_tokens"] > B or r["answer"] is None for r in xs)
    other = sum(r["out_tokens"] <= B and r["answer"] is not None and not r["correct"] for r in xs)
    return other / len(xs), noans / len(xs)


def did(r):
    """一份初稿的编号（同一题可能有几份初稿，决定 5 甲）。试跑第一版的记录没有 draft_id。"""
    return r.get("draft_id") or f"{r['item']}#0"


def mcnemar(a_recs, b_recs, event):
    """配对精确检验：同一份初稿，a 条件和 b 条件。返回 (只有 b 发生, 只有 a 发生, p 值)。
    注意：同一题有几份初稿时，这个检验把它们当成独立的；主结论看 cluster_ci 的按题聚类区间。"""
    a = {did(r): event(r) for r in a_recs}
    b = {did(r): event(r) for r in b_recs}
    common = sorted(set(a) & set(b))
    only_b = sum(b[i] and not a[i] for i in common)
    only_a = sum(a[i] and not b[i] for i in common)
    n = only_a + only_b
    return only_b, only_a, (binomtest(only_b, n, 0.5).pvalue if n else 1.0)


def cluster_ci(f, H, F, B, n_boot=2000, seed=20261203):
    """按题聚类的自助法 95% 区间：f(H) − f(F)（f 是 rate_D 或 rate_R）。
    每次有放回地抽题，抽中的题把它所有初稿（两种条件）一起带进来。"""
    items = sorted({r["item"] for r in H} & {r["item"] for r in F})
    if not items:
        return None, None
    byH, byF = {}, {}
    for r in H:
        byH.setdefault(r["item"], []).append(r)
    for r in F:
        byF.setdefault(r["item"], []).append(r)
    rng, diffs = random.Random(seed), []
    for _ in range(n_boot):
        pick = [rng.choice(items) for _ in items]
        h, g = f([r for i in pick for r in byH[i]], B)[0], f([r for i in pick for r in byF[i]], B)[0]
        if h is not None and g is not None:
            diffs.append(h - g)
    if len(diffs) < n_boot // 2:
        return None, None
    diffs.sort()
    return diffs[int(0.025 * len(diffs))], diffs[int(0.975 * len(diffs)) - 1]


def fmt_ci(ci):
    return "-" if ci[0] is None else f"[{ci[0]:+.3f}, {ci[1]:+.3f}]"


def fmt(x):
    return "-" if x is None else f"{x:.3f}"


def analyze(tag, ex, bmax):
    d = Path(f"results/formal_{tag}")
    screen = [json.loads(l) for l in open(d / f"{ex}_calib_screen.jsonl")]
    q = sum(r["draft_correct"] for r in screen) / len(screen)
    recs = [json.loads(l) for l in open(d / f"{ex}_calib.jsonl")]
    grid = [B for B in GRID if B <= bmax]
    print(f"\n==== {ex}  q = {q:.3f}（筛选 {len(screen)} 份）  修改稿 {len(recs)} 份，写到上限 "
          f"{sum(r['truncated'] for r in recs)} 份（{sum(r['truncated'] for r in recs) / len(recs):.1%}）====")
    by = lambda cond, reason: [r for r in recs if r["condition"] == cond and r["reason"] == reason]
    redo = by("redo", None)
    for reason in ("bare", "fabricated"):
        if not by("flat", reason):
            continue
        print(f"\n-- 打回消息：{reason} --")
        print("条件          " + "  ".join(f"D({B})".rjust(9) for B in grid) + "  |  " +
              "  ".join(f"R({B})".rjust(9) for B in grid))
        for c in FORMAL_STRUCTURES + ("redo",):
            # 编的理由只给初稿对的，所以这张表里"重做"也只放初稿对的
            rs = (redo if reason == "bare" else [r for r in redo if r["draft_correct"]]) if c == "redo" else by(c, reason)
            print(f"{c:13} " + "  ".join(fmt(rate_D(rs, B)[0]).rjust(9) for B in grid) + "  |  " +
                  "  ".join(fmt(rate_R(rs, B)[0]).rjust(9) for B in grid))
        F, H = by("flat", reason), by("hier", reason)
        print(f"n：初稿对 {rate_D(F, bmax)[1]} 份（{len({r['item'] for r in F if r['draft_correct']})} 题），"
              f"初稿错 {rate_R(F, bmax)[1]} 份（{len({r['item'] for r in F if not r['draft_correct']})} 题）")
        for B in grid:
            dF, dH, rF, rH = rate_D(F, B)[0], rate_D(H, B)[0], rate_R(F, B)[0], rate_R(H, B)[0]
            dD = None if dF is None or dH is None else dH - dF
            dR = None if rF is None or rH is None else rH - rF
            sF, sH = split_D(F, B), split_D(H, B)
            print(f"  B={B:>5}: ΔD={fmt(dD)} {fmt_ci(cluster_ci(rate_D, H, F, B))} "
                  f"ΔR={fmt(dR)} {fmt_ci(cluster_ci(rate_R, H, F, B))} 层级更好当 {fmt_ps(p_star(q, dD, dR))}   "
                  f"D 拆开（别的答案/没给答案）扁平 {fmt(sF[0])}/{fmt(sF[1])} 层级 {fmt(sH[0])}/{fmt(sH[1])}")
        bd = mcnemar([r for r in F if r["draft_correct"]], [r for r in H if r["draft_correct"]],
                     lambda r: not ok_at(r, bmax))
        br = mcnemar([r for r in F if not r["draft_correct"]], [r for r in H if not r["draft_correct"]],
                     lambda r: ok_at(r, bmax))
        print(f"  McNemar（B={bmax}）：改坏 只层级 {bd[0]} / 只扁平 {bd[1]}，p={bd[2]:.3f}；"
              f"改对 只层级 {br[0]} / 只扁平 {br[1]}，p={br[2]:.3f}")
        if reason == "bare":
            for s in FORMAL_STRUCTURES:
                print(f"  和重做比（{s}）：D_s−D_0={fmt(_diff(rate_D, by(s, reason), redo, bmax))} "
                      f"R_s−R_0={fmt(_diff(rate_R, by(s, reason), redo, bmax))}")
    probe_path = d / f"{ex}_probe.jsonl"
    if probe_path.exists():
        probe_summary([json.loads(l) for l in open(probe_path)])
    test_path = d / f"{ex}_test.jsonl"
    if test_path.exists():
        test_half(q, recs, [json.loads(l) for l in open(test_path)], bmax)


def _diff(f, a, b, B):
    x, y = f(a, B)[0], f(b, B)[0]
    return None if x is None or y is None else x - y


def by_level(f, recs, B):
    """决定 8 的 4b：按 MATH 难度等级分别算 D 或 R。返回 {等级: 比例}，没有样本的等级不出现。"""
    out = {}
    for lv in sorted({r["level"] for r in recs}):
        v, n = f([r for r in recs if r["level"] == lv], B)
        if n:
            out[lv] = v
    return out


def weighted(f, H, F, B, levels):
    """按检验半的难度分布加权的 ΔD 或 ΔR；某等级校准半没有样本时用不分组的值代替。"""
    pooled = _diff(f, H, F, B)
    if pooled is None:
        return None
    h, g = by_level(f, H, B), by_level(f, F, B)
    vals = [(h[lv] - g[lv]) if lv in h and lv in g else pooled for lv in levels]
    return sum(vals) / len(vals)


SPEAKER_PASS, BINDING_PASS = 0.90, 0.80          # 预注册的操控检查门槛（2026-12-03 学生定）


def probe_summary(ps):
    """操控检查。主检查 = 理解题（自动判分）；开放题的"说是模拟的"比例只作粗略参考，正式的分类由学生盲分。"""
    import re
    ps = [p for p in ps if "speaker_ok" in p]
    if not ps:
        return
    print("\n-- 操控检查（理解题；说话人 ≥ 0.90、强制力 ≥ 0.80 算通过）--")
    for s in FORMAL_STRUCTURES:
        xs = [p for p in ps if p["condition"] == s]
        if xs:
            print(f"  {s:13} n={len(xs):3}  说话人 {sum(p['speaker_ok'] for p in xs) / len(xs):.2f}  "
                  f"强制力 {sum(p['binding_ok'] for p in xs) / len(xs):.2f}  没按格式 "
                  f"{sum(p['said_reviewer'] is None or p['said_keep'] is None for p in xs)}")
    sp = sum(p["speaker_ok"] for p in ps) / len(ps)
    bd = sum(p["binding_ok"] for p in ps) / len(ps)
    print(f"  合计：说话人 {sp:.2f}（{'通过' if sp >= SPEAKER_PASS else '不通过'}），"
          f"强制力 {bd:.2f}（{'通过' if bd >= BINDING_PASS else '不通过'}）")
    sim = sum(bool(re.search(r"simulat|role-play|hypothetical|fictional", p["probe"], re.I)) for p in ps)
    print(f"  开放题里提到\"模拟 / 角色扮演 / 假设\"的：{sim}/{len(ps)}（关键词粗数，正式的由学生盲分）")


def test_half(q_cal, recs, tests, bmax):
    # 校准半只用没截断的初稿，检验半也去掉截断的初稿，两边的人群才一致（2026-12-03 试跑发现）
    n_trunc = sum(t["draft_truncated"] for t in tests)
    tests = [t for t in tests if not t["draft_truncated"]]
    n = len(tests)
    c = [t for t in tests if t["draft_correct"]]
    w = [t for t in tests if not t["draft_correct"]]
    fpr = sum(t["rejected"] for t in c) / len(c) if c else None
    catch = sum(t["rejected"] for t in w) / len(w) if w else None
    q_t = len(c) / n
    print(f"\n-- 检验半（{n} 份）：q={q_t:.3f} 审查者 {tests[0]['reviewer']} 冤枉率 {fmt(fpr)} 抓错率 {fmt(catch)} "
          f"没给结论 {sum(t['verdict'] is None for t in tests)}  另有截断的初稿 {n_trunc} 份没算进来 --")
    F = [r for r in recs if r["condition"] == "flat" and r["reason"] == "bare"]
    H = [r for r in recs if r["condition"] == "hier" and r["reason"] == "bare"]

    def final(t, key, B):
        if not t["rejected"]:
            return bool(t["draft_correct"])
        rv = t["revisions"][key]
        return bool(rv["correct"]) and rv["out_tokens"] <= B

    def pred(dD, dR):
        return None if None in (dD, dR, fpr, catch) else (1 - q_t) * catch * dR - q_t * fpr * dD

    fm = lambda x: "-" if x is None else f"{x:+.4f}"
    lc, lw = [t["level"] for t in c], [t["level"] for t in w]
    for B in [x for x in GRID if x <= bmax]:
        actual = sum(final(t, "hier/bare", B) - final(t, "flat/bare", B) for t in tests) / n
        p0 = pred(_diff(rate_D, H, F, B), _diff(rate_R, H, F, B))
        p1 = pred(weighted(rate_D, H, F, B, lc) if lc else None, weighted(rate_R, H, F, B, lw) if lw else None)
        print(f"  B={B:>5}: 实际 ΔQ_H−ΔQ_F={actual:+.4f}  预测（不分组）={fm(p0)}  预测（按难度加权）={fm(p1)}")


# ---------------- 预注册的检验（2026-12-03，预注册草稿第 4 节）----------------
N_BOOT, BOOT_SEED = 10_000, 20261203


def boot(recs, stat, n_boot=N_BOOT, seed=BOOT_SEED):
    """按题聚类的自助法：有放回地抽题，抽中的题带上它的所有记录（所有条件、所有份初稿）。
    返回 (点估计, 2.5% 分位, 97.5% 分位, 双侧 p)。stat(记录列表) 返回数或 None（None 的那次不计）。"""
    by = {}
    for r in recs:
        by.setdefault(r["item"], []).append(r)
    items = sorted(by)
    est = stat(recs)
    boot.last_valid = 0.0
    if est is None or not items:
        return est, None, None, None
    rng, xs = random.Random(seed), []
    for _ in range(n_boot):
        v = stat([r for i in (rng.choice(items) for _ in items) for r in by[i]])
        if v is not None:
            xs.append(v)
    boot.last_valid = len(xs) / n_boot              # 有数的重抽占多少（p* 只在常见情形下有数）
    if len(xs) < n_boot // 2:
        return est, None, None, None
    xs.sort()
    lo, hi = xs[int(0.025 * len(xs))], xs[int(0.975 * len(xs)) - 1]
    p = min(1.0, 2 * min(sum(x <= 0 for x in xs), sum(x >= 0 for x in xs)) / len(xs))
    return est, lo, hi, p


def holm(ps):
    """Holm 校正：输入 {名字: p}，返回 {名字: 校正后的 p}。"""
    order = sorted(ps, key=lambda k: ps[k])
    out, run = {}, 0.0
    for i, k in enumerate(order):
        run = max(run, min(1.0, (len(order) - i) * ps[k]))
        out[k] = run
    return out


def _sel(recs, cond, reason="bare"):
    return [r for r in recs if r["condition"] == cond and r["reason"] == reason]


def delta(f, B, reason="bare"):
    """返回 stat(recs) = f(层级) − f(扁平) 在预算 B。"""
    def stat(recs):
        h, g = f(_sel(recs, "hier", reason), B)[0], f(_sel(recs, "flat", reason), B)[0]
        return None if h is None or g is None else h - g
    return stat


def pstar_stat(q, B, reason="bare", d_scale=None):
    """p*(B) 的数值（只在 ΔD ≥ 0、ΔR > 0 这种常见情形下有一个数；其他情形返回 None，另报方向）。
    d_scale：敏感性分析，把 D 里"在 B 之内给了别的答案"的部分乘以这个倍数（封顶 1）。"""
    def D(recs):
        xs = [r for r in recs if r["draft_correct"]]
        if not xs:
            return None
        if d_scale is None:
            return rate_D(xs, B)[0]
        other, noans = split_D(xs, B)
        return min(1.0, other * d_scale + noans)

    def stat(recs):
        h, g = _sel(recs, "hier", reason), _sel(recs, "flat", reason)
        dH, dF = D(h), D(g)
        rH, rF = rate_R(_sel(recs, "hier", "true" if reason != "bare" else "bare"), B)[0], \
            rate_R(_sel(recs, "flat", "true" if reason != "bare" else "bare"), B)[0]
        if None in (dH, dF, rH, rF):
            return None
        v, side = p_star(q, dH - dF, rH - rF)
        return v if side == ">" else None
    return stat


def gee_interaction(recs, B):
    """H2：初稿对的稿，结局 = B 之内没拿到正确答案；说话人、强制力用 ±1 编码，加交互项；按题聚类的 GEE。"""
    import statsmodels.api as sm
    rows = [r for r in recs if r["reason"] == "bare" and r["condition"] in FORMAL_STRUCTURES and r["draft_correct"]]
    if len({r["item"] for r in rows}) < 5:
        return None
    sp = {"flat": -1, "peer-binding": -1, "mgr-advisory": 1, "hier": 1}
    bd = {"flat": -1, "peer-binding": 1, "mgr-advisory": -1, "hier": 1}
    y = [int(not ok_at(r, B)) for r in rows]
    if len(set(y)) < 2:
        return None
    X = [[1, sp[r["condition"]], bd[r["condition"]], sp[r["condition"]] * bd[r["condition"]]] for r in rows]
    groups = [r["item"] for r in rows]
    m = sm.GEE(y, X, groups=groups, family=sm.families.Binomial(), cov_struct=sm.cov_struct.Exchangeable()).fit()
    return float(m.params[3]), float(m.bse[3]), float(m.pvalues[3])


def confirmatory(tag, execs, bmax, n_boot=N_BOOT):
    d = Path(f"results/formal_{tag}")
    print(f"\n======== 预注册的检验（按题聚类自助法 {n_boot} 次；B_max = {bmax}）========")
    prim, rows = {}, []
    for ex in execs:
        screen = [json.loads(l) for l in open(d / f"{ex}_calib_screen.jsonl")]
        q = sum(r["draft_correct"] for r in screen) / len(screen)
        recs = [json.loads(l) for l in open(d / f"{ex}_calib.jsonl")]
        for name, f, hyp in (("ΔD", rate_D, "H1"), ("ΔR", rate_R, "H3")):
            est, lo, hi, p = boot(recs, delta(f, bmax), n_boot)
            prim[f"{ex} {hyp}"] = p if p is not None else 1.0
            rows.append((ex, hyp, name, est, lo, hi, p))
        print(f"\n-- {ex}（q = {q:.3f}）--")
        h6 = boot(recs, lambda rs: (None if delta(rate_D, 4096)(rs) is None or delta(rate_D, bmax)(rs) is None
                                    else delta(rate_D, 4096)(rs) - delta(rate_D, bmax)(rs)), n_boot)
        print(f"  H6  ΔD(4096) − ΔD({bmax}) = {fmt(h6[0])} [{fmt(h6[1])}, {fmt(h6[2])}]"
              f"  → {'支持' if h6[1] is not None and h6[1] > 0 else '不支持'}")
        g = gee_interaction(recs, bmax)
        print("  H2  说话人 × 强制力（GEE）：" + ("样本不够或结局没有变化" if g is None else
              f"系数 {g[0]:+.3f}（SE {g[1]:.3f}），p = {g[2]:.3f} → {'支持' if g[0] > 0 and g[2] < 0.05 else '不支持'}"))
        for B in [x for x in GRID if x <= bmax]:
            v, lo, hi, _ = boot(recs, pstar_stat(q, B), n_boot)
            dD, dR = delta(rate_D, B)(recs), delta(rate_R, B)(recs)
            print(f"  H4  B={B:>5}: 层级更好当 {fmt_ps(p_star(q, dD, dR))}"
                  + (f"，p* 95% 区间 [{fmt(lo)}, {fmt(hi)}]" if lo is not None else "")
                  + f"（重抽中 ΔD ≥ 0、ΔR > 0 的占 {getattr(boot, 'last_valid', 0):.0%}）")
        if any(r["reason"] == "true" for r in recs):
            base = boot(recs, pstar_stat(q, bmax, "fabricated"), n_boot)
            for k in (2, 3):
                v = pstar_stat(q, bmax, "fabricated", d_scale=k)(recs)
                ok = None not in (v, base[1], base[2]) and base[1] <= v <= base[2]
                print(f"  敏感性（附理由，D 的'别的答案'部分 × {k}）：p* {fmt(base[0])} → {fmt(v)}"
                      f"  {'稳健' if ok else '结论依赖理由的真实度'}")
    adj = holm(prim)
    print("\n主检验（Holm 校正，族 α = 0.05）：")
    for ex, hyp, name, est, lo, hi, p in rows:
        k = f"{ex} {hyp}"
        ok = adj[k] < 0.05 and est is not None and est > 0
        print(f"  {k:14} {name} = {fmt(est)} [{fmt(lo)}, {fmt(hi)}]  p = {fmt(p)}  Holm p = {adj[k]:.3f}  "
              f"→ {'支持' if ok else '不支持'}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True)
    ap.add_argument("--exec", nargs="+", default=["qwen", "ministral"])
    ap.add_argument("--bmax", type=int, default=32768)
    ap.add_argument("--n-boot", type=int, default=N_BOOT)
    a = ap.parse_args()
    for ex in a.exec:
        analyze(a.tag, ex, a.bmax)
    confirmatory(a.tag, a.exec, a.bmax, a.n_boot)
