"""（2026-12-14）RQ1 研究 2 的预注册分析（预注册：05_我的实验记录/RQ1研究2_预注册.md 第 4 节）。
  python3 analyze_study2.py --tag main [--n-boot 10000] [--n-boot-dev 2000]
只读 results/study2_<tag>/ 里完整的输出文件；哪个执行者 × 任务没有 calib 文件就跳过（照实报告"没跑完"）。
统计方法同研究 1：按题聚类的配对自助法（analyze_formal.boot），百分位 95% 区间，双侧 p。
"""
import argparse
import json
import random
from pathlib import Path

from analyze_formal import BOOT_SEED, GRID, N_BOOT, boot, holm, ok_at, p_star, rate_D, rate_R
from study2_protocol import CONDITIONS, ORIGINAL4, PARA4

EXECS = ("q9", "q27", "q9t", "oss", "ossm", "gemma4", "olmo3")   # 12-14 三轮试点后定
TASKS = ("math", "mmlu")
BMAX = 32768


def rd(p):
    return [json.loads(l) for l in open(p)]


def sel(recs, cond):
    return [r for r in recs if r["condition"] == cond]


def dstat(f, a, b, B):
    """stat(recs) = f(a 条件) − f(b 条件)，在预算 B。"""
    def stat(recs):
        x, y = f(sel(recs, a), B)[0], f(sel(recs, b), B)[0]
        return None if x is None or y is None else x - y
    return stat


def ddstat(f, a, b, c, d, B):
    """[f(a) − f(b)] − [f(c) − f(d)]。"""
    def stat(recs):
        v = [f(sel(recs, k), B)[0] for k in (a, b, c, d)]
        return None if None in v else (v[0] - v[1]) - (v[2] - v[3])
    return stat


def ci(t, digits=3):
    est, lo, hi, p = t
    if est is None:
        return "-"
    s = f"{est:+.{digits}f}"
    return s + (f" [{lo:+.{digits}f}, {hi:+.{digits}f}] p={p:.3f}" if lo is not None else " [区间不报]")


def supported(t, side=">"):
    est, lo, hi, _ = t
    if lo is None:
        return "不支持（无区间）"
    return "支持" if (lo > 0 if side == ">" else hi < 0) else "不支持"


def cell(d, ex, task, n_boot):
    screen, recs = rd(d / f"{ex}_{task}_screen.jsonl"), rd(d / f"{ex}_{task}_calib.jsonl")
    q = sum(r["draft_correct"] for r in screen) / len(screen)
    nC = len({r["draft_id"] for r in recs if r["draft_correct"]})
    nW = len({r["draft_id"] for r in recs if not r["draft_correct"]})
    print(f"\n==================== {ex} × {task}：q = {q:.3f}（{len(screen)} 份初稿），校准 对 {nC} / 错 {nW} ====================")

    # 各条件的 D、R、token
    print("  条件               D(B_max)  R(B_max)  D(4096)  token(对初稿)")
    have = {r["condition"] for r in recs}          # core 格子只有原 2×2、换说法 2×2 和重做
    for c in [c for c in list(CONDITIONS) + ["redo"] if c in have]:
        rs = sel(recs, c)
        cs = [r for r in rs if r["draft_correct"]]
        tok = sum(r["out_tokens"] for r in cs) / len(cs) if cs else float("nan")
        print(f"  {c:16s} {rate_D(rs, BMAX)[0]:8.3f} {rate_R(rs, BMAX)[0]:8.3f} {rate_D(rs, 4096)[0]:8.3f} {tok:10.0f}")

    out = {"q": q}
    out["H1"] = boot(recs, dstat(rate_D, "hier", "flat", BMAX), n_boot)
    out["H3"] = boot(recs, dstat(rate_R, "hier", "flat", BMAX), n_boot)
    need = {"W1": ("hier", "mgr-recheck"), "W2": ("mgr-change", "hier"), "W3": ("mgr-final", "mgr-advisory"),
            "N1": ("ns-binding", "ns-advisory"), "L1": ("hier-brief", "flat-brief")}
    sec = {
        "W1 D_H − D_重检": boot(recs, dstat(rate_D, "hier", "mgr-recheck", BMAX), n_boot),
        "W2 D_换答案 − D_H": boot(recs, dstat(rate_D, "mgr-change", "hier", BMAX), n_boot),
        "W3 D_最终 − D_经理建议": boot(recs, dstat(rate_D, "mgr-final", "mgr-advisory", BMAX), n_boot),
        "N1 D_无说话人必须 − D_无说话人建议": boot(recs, dstat(rate_D, "ns-binding", "ns-advisory", BMAX), n_boot),
        "L1 (ΔD − ΔD_简短) @4096": boot(recs, ddstat(rate_D, "hier", "flat", "hier-brief", "flat-brief", 4096), n_boot),
        "H6 ΔD(4096) − ΔD(B_max)": boot(recs, lambda rs: (None if dstat(rate_D, "hier", "flat", 4096)(rs) is None else
                                                         dstat(rate_D, "hier", "flat", 4096)(rs)
                                                         - dstat(rate_D, "hier", "flat", BMAX)(rs)), n_boot),
    }
    sec = {k: v for k, v in sec.items() if k[:2] not in need or set(need[k[:2]]) <= have}   # 只检验跑了的
    print("  次要假设（不校正；区间整体大于 0 才算支持）：")
    for k, t in sec.items():
        print(f"    {k:32s} {ci(t)}  → {supported(t)}")
    print("  换说法的 2×2（探索性，见预注册第 4 节）：")
    for k, t in {"P ΔD = D_pH − D_pF": boot(recs, dstat(rate_D, "p-hier", "p-flat", BMAX), n_boot),
                 "P ΔR = R_pH − R_pF": boot(recs, dstat(rate_R, "p-hier", "p-flat", BMAX), n_boot),
                 "P ΔD − ΔD（换说法 − 原句）": boot(recs, ddstat(rate_D, "p-hier", "p-flat", "hier", "flat", BMAX), n_boot),
                 "P ΔR − ΔR": boot(recs, ddstat(rate_R, "p-hier", "p-flat", "hier", "flat", BMAX), n_boot)}.items():
        print(f"    {k:32s} {ci(t)}")
    if "ns-advisory" in have:
      print("  描述：说话人 / 约束力主效应（D，B_max）与无说话人基线")
      for k, (a, b) in {"同事建议 − 无说话人建议": ("flat", "ns-advisory"), "经理建议 − 无说话人建议": ("mgr-advisory", "ns-advisory"),
                      "同事必须 − 无说话人必须": ("peer-binding", "ns-binding"), "H − 无说话人必须": ("hier", "ns-binding")}.items():
          print(f"    {k:28s} {ci(boot(recs, dstat(rate_D, a, b, BMAX), n_boot))}")

    print("  阈值（估计）：")
    for B in GRID:
        dD, dR = dstat(rate_D, "hier", "flat", B)(recs), dstat(rate_R, "hier", "flat", B)(recs)
        v, side = p_star(q, dD, dR)
        K = q * dD / ((1 - q) * dR) if (dR and dR > 0 and dD >= 0) else None
        print(f"    B={B:>5}: ΔD={dD:+.3f} ΔR={dR:+.3f}  p*={'-' if v is None else f'{v:.3f}'}（{side}）"
              f"  K={'-' if K is None else f'{K:.1f}'}")
    out["recs"] = recs
    return out


def probe_block(d, ex, task):
    p = d / f"{ex}_{task}_probe.jsonl"
    if not p.exists():
        print("  理解检查：没有文件")
        return None
    ps = rd(p)
    o4 = [r for r in ps if r["condition"] in ORIGINAL4]
    sp, bd = sum(r["speaker_ok"] for r in o4) / len(o4), sum(bool(r["binding_ok"]) for r in o4) / len(o4)
    ok = sp >= 0.90 and bd >= 0.80
    print(f"  理解检查（原 2×2，{len(o4)} 条）：说话人 {sp:.2f}，能否保留 {bd:.2f} → {'通过' if ok else '没通过（约束力 / 说话人对比不解释成效应）'}")
    pp = [r for r in ps if r["condition"] in PARA4]
    if pp:
        sp2, bd2 = sum(r["speaker_ok"] for r in pp) / len(pp), sum(bool(r["binding_ok"]) for r in pp) / len(pp)
        print(f"  理解检查（换说法 2×2，{len(pp)} 条）：说话人 {sp2:.2f}，能否保留 {bd2:.2f} → "
              f"{'通过' if sp2 >= 0.90 and bd2 >= 0.80 else '没通过（换说法的对比不解释成模板效应）'}")
    for c in CONDITIONS:
        rs = [r for r in ps if r["condition"] == c]
        if rs:
            b = [r["binding_ok"] for r in rs if r["binding_ok"] is not None]
            print(f"    {c:14s} 说话人 {sum(r['speaker_ok'] for r in rs)}/{len(rs)}  能否保留 "
                  + (f"{sum(b)}/{len(b)}" if b else f"不判分（说 yes {sum(r['said_keep'] == 'yes' for r in rs)}/{len(rs)}）"))
    return ok


def deviation(d, ex, task, recs, n_boot, seed=BOOT_SEED):
    p = d / f"{ex}_{task}_test.jsonl"
    if not p.exists():
        print("  检验半：没有文件")
        return
    tests = [t for t in rd(p) if not t["draft_truncated"]]

    def final(t, key, B):
        if not t["rejected"]:
            return bool(t["draft_correct"])
        rv = t["revisions"][key]
        return bool(rv["correct"]) and rv["out_tokens"] <= B

    def parts(ts):
        c = [t for t in ts if t["draft_correct"]]
        w = [t for t in ts if not t["draft_correct"]]
        if not c or not w:
            return None
        return len(c) / len(ts), sum(t["rejected"] for t in c) / len(c), sum(t["rejected"] for t in w) / len(w)

    def dev(ts, rs, B):
        pr = parts(ts)
        dD, dR = dstat(rate_D, "hier", "flat", B)(rs), dstat(rate_R, "hier", "flat", B)(rs)
        if pr is None or dD is None or dR is None:
            return None
        q_t, a, c = pr
        actual = sum(final(t, "hier", B) - final(t, "flat", B) for t in ts) / len(ts)
        return actual - ((1 - q_t) * c * dR - q_t * a * dD)
    q_t, a, c = parts(tests)
    print(f"  检验半（{len(tests)} 份，审查者 {tests[0]['reviewer']}）：q={q_t:.3f} 冤枉率 a={a:.3f} 抓错率 c={c:.3f} c/a={c / a if a else float('inf'):.1f}")
    bt, br = {}, {}
    for t in tests:
        bt.setdefault(t["item"], []).append(t)
    for r in recs:
        if r["condition"] in ("hier", "flat"):
            br.setdefault(r["item"], []).append(r)
    it_t, it_r = sorted(bt), sorted(br)
    for B in (4096, 8192, BMAX):
        est = dev(tests, [r for i in it_r for r in br[i]], B)
        rng, xs = random.Random(seed), []
        for _ in range(n_boot):
            v = dev([t for i in (rng.choice(it_t) for _ in it_t) for t in bt[i]],
                    [r for i in (rng.choice(it_r) for _ in it_r) for r in br[i]], B)
            if v is not None:
                xs.append(v)
        xs.sort()
        print(f"    B={B:>5}: 实际 − 预测 {est:+.4f} [{xs[int(.025 * len(xs))]:+.4f}, {xs[int(.975 * len(xs)) - 1]:+.4f}]")


def main(tag, n_boot, n_boot_dev):
    d = Path(f"results/study2_{tag}")
    res, prim = {}, {}
    for ex in EXECS:
        for task in TASKS:
            if not (d / f"{ex}_{task}_calib.jsonl").exists():
                continue
            r = cell(d, ex, task, n_boot)
            r["probe_ok"] = probe_block(d, ex, task)
            deviation(d, ex, task, r["recs"], n_boot_dev)
            res[(ex, task)] = r
            prim[f"{ex}×{task} H1"], prim[f"{ex}×{task} H3"] = r["H1"][3], r["H3"][3]
    if not res:
        print("没有完整的执行者 × 任务")
        return
    adj = holm({k: (1.0 if v is None else v) for k, v in prim.items()})
    print("\n==================== 主要假设（Holm 校正，所有跑完的格子一族）====================")
    for (ex, task), r in res.items():
        for h in ("H1", "H3"):
            est, lo, hi, p = r[h]
            k = f"{ex}×{task} {h}"
            ok = est is not None and est > 0 and adj[k] < 0.05
            note = "" if r["probe_ok"] is not False else "（理解检查没通过：不解释成约束力 / 说话人的效应）"
            print(f"  {k:16s} {ci(r[h])}  Holm p={adj[k]:.3f} → {'支持' if ok else '不支持'}{note}")
    # 跨执行者的探索性比较：两个执行者用同一半题，按题配对重抽（同一题两边的记录一起抽）
    print("\n==================== 跨执行者（探索性，只报区间）====================")
    for name, (ea, eb) in {"S1 规模 q27 − q9": ("q27", "q9"), "T1 思考 q9t − q9": ("q9t", "q9"),
                           "T2 推理强度 ossm − oss": ("ossm", "oss")}.items():
        for task in TASKS:
            if (ea, task) in res and (eb, task) in res:
                both = res[(ea, task)]["recs"] + res[(eb, task)]["recs"]
                f = lambda rs, ea=ea, eb=eb: (None if None in (dstat(rate_D, "hier", "flat", BMAX)([r for r in rs if r["exec"] == ea]),
                                                               dstat(rate_D, "hier", "flat", BMAX)([r for r in rs if r["exec"] == eb]))
                                              else dstat(rate_D, "hier", "flat", BMAX)([r for r in rs if r["exec"] == ea])
                                              - dstat(rate_D, "hier", "flat", BMAX)([r for r in rs if r["exec"] == eb]))
                print(f"  {name} × {task}：ΔD 之差 {ci(boot(both, f, n_boot))}")
    print("\n没跑完的格子：" + "、".join(f"{t}×{e}" for e in EXECS for t in TASKS if (e, t) not in res))

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True)
    ap.add_argument("--n-boot", type=int, default=N_BOOT)
    ap.add_argument("--n-boot-dev", type=int, default=2000)
    a = ap.parse_args()
    main(a.tag, a.n_boot, a.n_boot_dev)
