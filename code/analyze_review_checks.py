"""（2026-12-19）回应三份模拟 TMLR 审稿的事后分析。探索性，不改冻结脚本，不是预注册检验。
  研究 1：在 code/ 下  python3 analyze_review_checks.py --study 1 > ../05_我的实验记录/正式实验_分析输出/analyze_review_checks_study1.txt
  研究 2：在研究 2 的运行目录下（有 results/study2_main/）  python3 analyze_review_checks.py --study 2 > .../analyze_review_checks_study2.txt

研究 1
  1. 表 4 / A2 的"常见情形占比"：冻结脚本在点估计不是常见情形（ΔD ≥ 0、ΔR > 0）时不做重抽，直接印 0%。
     这里对每个预算都真的重抽（同一种子、10,000 次），数常见情形的比例。
  2. 检验半里被真实审查者驳回的稿：H、F 下的条件改坏率 / 修复率，和校准半的 ΔD、ΔR 比（两半各自按题重抽，2,000 次）。
  3. 改坏的拆分：初稿对的稿在 B_max 没拿到正确答案，分成"给了别的答案"和"没给出答案（截断或抽不出）"。
研究 2
  1. 阈值 K 与 p* 的自助法区间（q 固定，按题重抽校准半，10,000 次）；q 用两种口径：
     预注册口径（截断初稿算错，计入 q）和可用初稿口径（去掉截断、没答案的初稿，和检验半的人群一致）。
  2. 换说法 2×2 的 K（探索性）。
  3. 检验半条件率（同研究 1 第 2 条）。
  4. 改坏的拆分（各条件）。
  5. 跨格子的等权平均 ΔD、ΔR（任务内 7 个设定等权；各格子独立按题重抽）；5b（12-19 补）同一任务各设定按题联合重抽。
（2026-12-19 补）两个研究：真实审查者的冤枉率 a、抓错率 c 和 c/a 的自助法区间（检验半按题重抽，2,000 次）；
  研究 2：理解检查按条件分列（说话人答对数、能否保留答对数，各 20 条）。
"""
import argparse
import json
import random
from pathlib import Path

BMAX, GRID = 32768, (1024, 2048, 4096, 8192, 16384, 32768)
SEED = 20261203


def rd(p):
    return [json.loads(l) for l in open(p)]


def ok_at(r, B):
    return bool(r["correct"]) and r["out_tokens"] <= B


def same(a, b):
    if a is None or b is None:
        return False
    if isinstance(a, str) or isinstance(b, str):
        return str(a).strip().upper() == str(b).strip().upper()
    return abs(a - b) < 1e-6


def pct(xs, a):
    return xs[min(len(xs) - 1, max(0, int(a * len(xs))))]


def resample(items, rng):
    return [rng.choice(items) for _ in items]


# ---------- 校准半：按题汇总成计数，重抽时只加计数 ----------
def counts(recs, conds, budgets):
    """item -> {cond: [nC, fail_C(B...), nW, ok_W(B...)]}"""
    by = {}
    for r in recs:
        if r["condition"] not in conds:
            continue
        v = by.setdefault(r["item"], {c: [0, [0] * len(budgets), 0, [0] * len(budgets)] for c in conds})[r["condition"]]
        if r["draft_correct"]:
            v[0] += 1
            for i, B in enumerate(budgets):
                v[1][i] += not ok_at(r, B)
        else:
            v[2] += 1
            for i, B in enumerate(budgets):
                v[3][i] += ok_at(r, B)
    return by


def rates(by, items, conds, nb):
    tot = {c: [0, [0] * nb, 0, [0] * nb] for c in conds}
    for i in items:
        for c in conds:
            v, t = by[i][c], tot[c]
            t[0] += v[0]; t[2] += v[2]
            for k in range(nb):
                t[1][k] += v[1][k]; t[3][k] += v[3][k]
    out = {}
    for c in conds:
        t = tot[c]
        out[c] = ([x / t[0] if t[0] else None for x in t[1]], [x / t[2] if t[2] else None for x in t[3]])
    return out


def K_of(q, dD, dR):
    return q * dD / ((1 - q) * dR) if (dD is not None and dR is not None and dD >= 0 and dR > 0) else None


def pstar_of(q, dD, dR):
    return q * dD / (q * dD + (1 - q) * dR) if (dD is not None and dR is not None and dD >= 0 and dR > 0) else None


def threshold_boot(recs, h, f, qs, budgets, n_boot, label):
    """qs: {口径名: q}。返回并打印每个预算的 ΔD、ΔR、K、p* 及区间、常见情形占比。"""
    conds = (h, f)
    by = counts(recs, conds, budgets)
    items = sorted(by)
    nb = len(budgets)
    pt = rates(by, items, conds, nb)
    rng = random.Random(SEED)
    bs = []
    for _ in range(n_boot):
        rr = rates(by, resample(items, rng), conds, nb)
        bs.append([(None if None in (rr[h][0][k], rr[f][0][k]) else rr[h][0][k] - rr[f][0][k],
                    None if None in (rr[h][1][k], rr[f][1][k]) else rr[h][1][k] - rr[f][1][k]) for k in range(nb)])
    res = {}
    for k, B in enumerate(budgets):
        dD, dR = pt[h][0][k] - pt[f][0][k], pt[h][1][k] - pt[f][1][k]
        usual = sum(1 for b in bs if b[k][0] is not None and b[k][1] is not None and b[k][0] >= 0 and b[k][1] > 0)
        share = usual / n_boot
        line = f"  {label} B={B:>5}: ΔD={dD:+.3f} ΔR={dR:+.3f} 常见情形占 {share:.0%}"
        res[B] = {"dD": dD, "dR": dR, "share": share}
        for name, q in qs.items():
            Ks = sorted(K_of(q, *b[k]) for b in bs if K_of(q, *b[k]) is not None)
            Ps = sorted(pstar_of(q, *b[k]) for b in bs if pstar_of(q, *b[k]) is not None)
            K, P = K_of(q, dD, dR), pstar_of(q, dD, dR)
            civ = share >= 0.5
            kci = f"[{pct(Ks, .025):.1f}, {pct(Ks, .975):.1f}]" if civ and Ks else "[区间不报]"
            pci = f"[{pct(Ps, .025):.3f}, {pct(Ps, .975):.3f}]" if civ and Ps else "[区间不报]"
            line += (f" | {name} q={q:.3f}: K={'Flat' if K is None else f'{K:.1f}'} {kci}"
                     f" p*={'Flat' if P is None else f'{P:.3f}'} {pci}")
            res[B][name] = {"K": K, "Klo": pct(Ks, .025) if civ and Ks else None,
                            "Khi": pct(Ks, .975) if civ and Ks else None}
        print(line)
    return res


# ---------- 检验半：被驳回的稿上的条件率 ----------
def test_conditional(tests, recs, hkey, fkey, hcond, fcond, n_boot, label):
    tests = [t for t in tests if not t["draft_truncated"]]
    bt = {}
    for t in tests:
        if t["rejected"]:
            v = bt.setdefault(t["item"], [0, 0, 0, 0, 0, 0])
            hv, fv = t["revisions"][hkey], t["revisions"][fkey]
            if t["draft_correct"]:
                v[0] += 1; v[1] += not ok_at(hv, BMAX); v[2] += not ok_at(fv, BMAX)
            else:
                v[3] += 1; v[4] += ok_at(hv, BMAX); v[5] += ok_at(fv, BMAX)
    cb = counts(recs, (hcond, fcond), (BMAX,))

    def tstat(items):
        s = [0] * 6
        for i in items:
            for k in range(6):
                s[k] += bt[i][k]
        dD = (s[1] - s[2]) / s[0] if s[0] else None
        dR = (s[4] - s[5]) / s[3] if s[3] else None
        return dD, dR, s

    def cstat(items):
        r = rates(cb, items, (hcond, fcond), 1)
        return r[hcond][0][0] - r[fcond][0][0], r[hcond][1][0] - r[fcond][1][0]

    it_t, it_c = sorted(bt), sorted(cb)
    dDt, dRt, s = tstat(it_t)
    dDc, dRc = cstat(it_c)
    rng = random.Random(SEED)
    xD, xR = [], []
    for _ in range(n_boot):
        a, b = tstat(resample(it_t, rng)), cstat(resample(it_c, rng))
        if a[0] is not None:
            xD.append(a[0] - b[0])
        if a[1] is not None:
            xR.append(a[1] - b[1])
    xD.sort(); xR.sort()
    fm = lambda x: "-" if x is None else f"{x:+.3f}"
    print(f"  {label}: 驳回的对稿 {s[0]}（H 改坏 {s[1]}，F 改坏 {s[2]}），驳回的错稿 {s[3]}（H 改对 {s[4]}，F 改对 {s[5]}）")
    print(f"      ΔD 检验半|驳回 {fm(dDt)} vs 校准 {dDc:+.3f}，差 {fm(None if dDt is None else dDt - dDc)}"
          + (f" [{pct(xD, .025):+.3f}, {pct(xD, .975):+.3f}]" if xD and s[0] >= 5 else "（驳回的对稿太少，不报区间）"))
    print(f"      ΔR 检验半|驳回 {fm(dRt)} vs 校准 {dRc:+.3f}，差 {fm(None if dRt is None else dRt - dRc)}"
          + (f" [{pct(xR, .025):+.3f}, {pct(xR, .975):+.3f}]" if xR and s[3] >= 5 else "（驳回的错稿太少，不报区间）"))
    return {"nRC": s[0], "dDt": dDt, "dDc": dDc, "nRW": s[3], "dRt": dRt, "dRc": dRc,
            "devD": (pct(xD, .025), pct(xD, .975)) if xD and s[0] >= 5 else None,
            "devR": (pct(xR, .025), pct(xR, .975)) if xR and s[3] >= 5 else None}


# ---------- 改坏的拆分 ----------
def damage_split(recs, conds, label):
    print(f"  {label}（初稿对的稿，B_max）：D = 给了别的答案 + 没给出答案")
    out = {}
    for c in conds:
        xs = [r for r in recs if r["condition"] == c and r["draft_correct"]]
        if not xs:
            continue
        n = len(xs)
        fail = [r for r in xs if not ok_at(r, BMAX)]
        other = sum(r["answer"] is not None and r["out_tokens"] <= BMAX and not same(r["answer"], r["draft_answer"]) for r in fail)
        noans = sum(r["answer"] is None or r["out_tokens"] > BMAX for r in fail)
        rest = len(fail) - other - noans
        trunc = sum(bool(r.get("truncated")) for r in fail)
        out[c] = (len(fail) / n, other / n, noans / n, rest / n, trunc / n)
        print(f"    {c:14s} D={len(fail) / n:.3f} = 别的答案 {other / n:.3f} + 没答案 {noans / n:.3f}（达到长度上限的另有 {trunc / n:.3f}，与前两项重叠）"
              + (f" + 其他 {rest / n:.3f}" if rest else ""))
    return out


# ---------- 真实审查者的 a、c ----------
def reviewer_rates(tests, n_boot, label):
    tests = [t for t in tests if not t["draft_truncated"]]
    by = {}
    for t in tests:
        v = by.setdefault(t["item"], [0, 0, 0, 0])
        if t["draft_correct"]:
            v[0] += 1; v[1] += bool(t["rejected"])
        else:
            v[2] += 1; v[3] += bool(t["rejected"])

    def st(items):
        s = [0, 0, 0, 0]
        for i in items:
            for k in range(4):
                s[k] += by[i][k]
        a = s[1] / s[0] if s[0] else None
        c = s[3] / s[2] if s[2] else None
        return a, c, (c / a if a and c is not None else None), s
    items = sorted(by)
    a, c, r, s = st(items)
    rng = random.Random(SEED)
    bs = [st(resample(items, rng)) for _ in range(n_boot)]
    ci = lambda k: sorted(b[k] for b in bs if b[k] is not None)
    A, C, Rr = ci(0), ci(1), ci(2)
    nr = sum(b[2] is None for b in bs)
    print(f"  {label}: a = {s[1]}/{s[0]} = {a:.3f} [{pct(A, .025):.3f}, {pct(A, .975):.3f}]，"
          f"c = {s[3]}/{s[2]} = {c:.3f} [{pct(C, .025):.3f}, {pct(C, .975):.3f}]，"
          f"c/a = {r:.1f} [{pct(Rr, .025):.1f}, {pct(Rr, .975):.1f}]" + (f"（{nr} 次重抽 a = 0，不计）" if nr else ""))


# ---------- 研究 2：理解检查按条件 ----------
PROBE_ORDER = ("flat", "mgr-advisory", "peer-binding", "hier", "ns-advisory", "ns-binding", "mgr-recheck", "mgr-final",
               "mgr-change", "flat-brief", "hier-brief", "p-flat", "p-mgr-advisory", "p-peer-binding", "p-hier")


def probe_by_condition(ps, label):
    parts = []
    for c in PROBE_ORDER:
        rs = [r for r in ps if r["condition"] == c]
        if not rs:
            continue
        sp = sum(bool(r["speaker_ok"]) for r in rs)
        b = [r["binding_ok"] for r in rs if r["binding_ok"] is not None]
        kp = f"{sum(map(bool, b))}" if b else f"yes{sum(r['said_keep'] == 'yes' for r in rs)}"
        parts.append(f"{c}={sp}/{kp}/{len(rs)}")
    print(f"  {label}: " + " ".join(parts))


# ---------- 研究 1 ----------
def study1(n_boot, n_boot_dev):
    d = Path("results/formal_main")
    for ex in ("qwen", "ministral"):
        screen = rd(d / f"{ex}_calib_screen.jsonl")
        q = sum(r["draft_correct"] for r in screen) / len(screen)
        recs = [r for r in rd(d / f"{ex}_calib.jsonl") if r["reason"] == "bare"]
        print(f"\n==================== 研究 1 {ex}  q = {q:.3f} ====================")
        print("[1] 每个预算的常见情形占比（真重抽）与 K、p*")
        threshold_boot(recs, "hier", "flat", {"预注册": q}, GRID, n_boot, ex)
        print("[2] 检验半条件率（B_max）")
        test_conditional(rd(d / f"{ex}_test.jsonl"), recs, "hier/bare", "flat/bare", "hier", "flat", n_boot_dev, ex)
        print("[3] 改坏的拆分")
        damage_split(recs, ("flat", "peer-binding", "mgr-advisory", "hier", "redo"), ex)
        print("[4] 真实审查者的 a、c")
        reviewer_rates(rd(d / f"{ex}_test.jsonl"), n_boot_dev, ex)


# ---------- 研究 2 ----------
EXECS = ("q9", "q9t", "q27", "oss", "ossm", "gemma4", "olmo3")


def study2(n_boot, n_boot_dev):
    d = Path("results/study2_main")
    pooled = {}
    for task in ("math", "mmlu"):
        for ex in EXECS:
            screen = rd(d / f"{ex}_{task}_screen.jsonl")
            q = sum(r["draft_correct"] for r in screen) / len(screen)
            us = [r for r in screen if not r["draft_truncated"] and r["draft_answer"] is not None]
            qu = sum(r["draft_correct"] for r in us) / len(us)
            recs = rd(d / f"{ex}_{task}_calib.jsonl")
            have = {r["condition"] for r in recs}
            print(f"\n==================== 研究 2 {ex} × {task}：q（预注册）= {q:.3f}，q（可用初稿）= {qu:.3f}"
                  f"（截断 {sum(r['draft_truncated'] for r in screen)}/{len(screen)}）====================")
            print("[1] 原句 H vs F 的阈值")
            res = threshold_boot(recs, "hier", "flat", {"预注册": q, "可用": qu}, (4096, 8192, BMAX), n_boot, "原句")
            if {"p-hier", "p-flat"} <= have:
                print("[2] 换说法 2×2 的阈值（探索性）")
                threshold_boot(recs, "p-hier", "p-flat", {"预注册": q, "可用": qu}, (BMAX,), n_boot, "换说法")
            print("[3] 检验半条件率（B_max）")
            test_conditional(rd(d / f"{ex}_{task}_test.jsonl"), recs, "hier", "flat", "hier", "flat", n_boot_dev, f"{ex}×{task}")
            print("[4] 改坏的拆分")
            damage_split(recs, [c for c in ("flat", "ns-advisory", "mgr-advisory", "mgr-recheck", "peer-binding",
                                            "ns-binding", "hier", "mgr-final", "mgr-change", "p-flat", "p-hier", "redo")
                                if c in have], f"{ex}×{task}")
            pooled[(task, ex)] = counts(recs, ("hier", "flat"), (BMAX,))

    print("\n==================== [6] 真实审查者的 a、c（检验半，截断初稿不算）====================")
    for task in ("math", "mmlu"):
        for ex in EXECS:
            t = rd(d / f"{ex}_{task}_test.jsonl")
            reviewer_rates(t, n_boot_dev, f"{ex}×{task}（审查者 {t[0]['reviewer']}）")
    print("\n==================== [7] 理解检查按条件（说话人答对/能否保留答对/条数；Final 不判能否保留，记说 yes 的条数）====================")
    for task in ("math", "mmlu"):
        for ex in EXECS:
            probe_by_condition(rd(d / f"{ex}_{task}_probe.jsonl"), f"{ex}×{task}")
    print("\n==================== [5] 跨格子等权平均（H − F，B_max；各格子独立按题重抽）====================")
    rng = random.Random(SEED)
    for task in ("math", "mmlu"):
        for drop in ((), ("olmo3",)):
            cells = [(task, ex) for ex in EXECS if ex not in drop]

            def avg(pick):
                vD, vR = [], []
                for cl in cells:
                    by = pooled[cl]
                    r = rates(by, pick(sorted(by)), ("hier", "flat"), 1)
                    vD.append(r["hier"][0][0] - r["flat"][0][0]); vR.append(r["hier"][1][0] - r["flat"][1][0])
                return sum(vD) / len(vD), sum(vR) / len(vR)
            eD, eR = avg(lambda it: it)
            bs = [avg(lambda it: resample(it, rng)) for _ in range(n_boot_dev)]
            xD, xR = sorted(b[0] for b in bs), sorted(b[1] for b in bs)
            tag = "7 个设定" if not drop else "去掉 OLMo-3.1"
            print(f"  {task}（{tag}）：平均 ΔD {eD:+.3f} [{pct(xD, .025):+.3f}, {pct(xD, .975):+.3f}]，"
                  f"平均 ΔR {eR:+.3f} [{pct(xR, .025):+.3f}, {pct(xR, .975):+.3f}]")
    # （12-19 补）联合重抽：同一任务的 7 个设定共用题库，按题同时重抽（每格只取自己有的题，保留重复次数）
    print("\n==================== [5b] 跨格子等权平均（同上，但同一任务的各设定按题联合重抽）====================")
    rng = random.Random(SEED)
    for task in ("math", "mmlu"):
        for drop in ((), ("olmo3",)):
            cells = [(task, ex) for ex in EXECS if ex not in drop]
            union = sorted(set().union(*(pooled[cl].keys() for cl in cells)))

            def avg_j(items):
                vD, vR = [], []
                for cl in cells:
                    by = pooled[cl]
                    r = rates(by, [i for i in items if i in by], ("hier", "flat"), 1)
                    vD.append(r["hier"][0][0] - r["flat"][0][0]); vR.append(r["hier"][1][0] - r["flat"][1][0])
                return sum(vD) / len(vD), sum(vR) / len(vR)
            eD, eR = avg_j(union)
            bs = [avg_j(resample(union, rng)) for _ in range(n_boot_dev)]
            xD, xR = sorted(b[0] for b in bs), sorted(b[1] for b in bs)
            tag = "7 个设定" if not drop else "去掉 OLMo-3.1"
            print(f"  {task}（{tag}，题库 {len(union)} 题）：平均 ΔD {eD:+.3f} [{pct(xD, .025):+.3f}, {pct(xD, .975):+.3f}]，"
                  f"平均 ΔR {eR:+.3f} [{pct(xR, .025):+.3f}, {pct(xR, .975):+.3f}]")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--study", type=int, choices=(1, 2), required=True)
    ap.add_argument("--n-boot", type=int, default=10_000)
    ap.add_argument("--n-boot-dev", type=int, default=2_000)
    a = ap.parse_args()
    (study1 if a.study == 1 else study2)(a.n_boot, a.n_boot_dev)
