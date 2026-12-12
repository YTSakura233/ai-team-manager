"""（导师写，2026-12-02）正式实验样本量模拟。设计和判断规则见 03_学习资料/实验总览.md 的"模拟：正式实验要多少份初稿"。
不调用模型，只用随机数。  python3 sim_power.py > results/sim_power.txt
"""
import numpy as np
from scipy.stats import binom

rng = np.random.default_rng(20261202)
SIMS = 4000
MODELS = {  # q, D_F, R_H（R_F = R_H − ΔR）
    "qwen3.5-9b": dict(q=0.90, DF=0.02, RH=0.78),
    "ministral-3-8b": dict(q=0.83, DF=0.05, RH=0.32),
}
DD = (0.03, 0.05, 0.08)
DR = (0.08, 0.12, 0.18)
NC = (100, 150, 200, 250, 300, 400)
NW = (50, 75, 100, 125, 150, 200)


def pair(n, pF, pH, nested, size):
    """返回 (扁平事件, 层级事件) 两个 0/1 矩阵，形状 (size, n)。"""
    u = rng.random((size, n))
    if nested:
        return u < pF, u < pH
    return u < pF, rng.random((size, n)) < pH


def mcnemar_p(b, c):
    """b = 只有层级发生，c = 只有扁平发生；双侧精确检验。"""
    n = b + c
    k = np.minimum(b, c)
    p = np.where(n > 0, 2 * binom.cdf(k, np.maximum(n, 1), 0.5), 1.0)
    return np.minimum(p, 1.0)


def power(n, pF, pH, nested):
    F, H = pair(n, pF, pH, nested, SIMS)
    b, c = (H & ~F).sum(1), (F & ~H).sum(1)
    return ((mcnemar_p(b, c) < 0.05) & (b > c)).mean()


def q1():
    print("== 问题 1：检验力（McNemar 双侧 0.05，且方向正确）==")
    for m, P in MODELS.items():
        for nested in (False, True):
            tag = "嵌套" if nested else "独立"
            print(f"\n[{m}] 配对={tag}")
            print("  ΔD 检验力（行 ΔD，列 N_c）  " + "  ".join(f"{n:>5}" for n in NC))
            for dd in DD:
                print(f"    ΔD={dd:.2f}               " + "  ".join(f"{power(n, P['DF'], P['DF'] + dd, nested):5.2f}" for n in NC))
            print("  ΔR 检验力（行 ΔR，列 N_w）  " + "  ".join(f"{n:>5}" for n in NW))
            for dr in DR:
                # 层级修复为事件；扁平 R_F = R_H − ΔR
                print(f"    ΔR={dr:.2f}               " + "  ".join(f"{power(n, P['RH'] - dr, P['RH'], nested):5.2f}" for n in NW))


def q2():
    print("\n== 问题 2：p* 估计的 95% 范围（中间场景 ΔD=0.05、ΔR=0.12，独立配对）==")
    dd, dr = 0.05, 0.12
    for m, P in MODELS.items():
        q = P["q"]
        true = q * dd / (q * dd + (1 - q) * dr)
        for nc, nw in ((200, 100), (250, 125), (300, 150), (400, 200)):
            Fd, Hd = pair(nc, P["DF"], P["DF"] + dd, False, SIMS)
            Fr, Hr = pair(nw, P["RH"] - dr, P["RH"], False, SIMS)
            dD = Hd.mean(1) - Fd.mean(1)
            dR = Hr.mean(1) - Fr.mean(1)
            ok = dR > 0
            ps = np.where(ok & (dD >= 0), q * dD / np.where(ok, q * dD + (1 - q) * dR, 1), np.nan)
            ps = np.where(ok & (dD < 0), 0.0, ps)
            lo, hi = np.nanpercentile(ps, [2.5, 97.5])
            print(f"  [{m}] 真 p*={true:.2f}  N_c={nc} N_w={nw}: 95% 范围 {lo:.2f}～{hi:.2f}  ΔR≤0 的比例 {1 - ok.mean():.3f}")


def q3():
    print("\n== 问题 3：样本外检验（中间场景，独立配对；抓错率 0.5）==")
    dd, dr, catch = 0.05, 0.12, 0.5
    NCAL = {"qwen3.5-9b": (250, 125), "ministral-3-8b": (250, 125)}
    for m, P in MODELS.items():
        q = P["q"]
        nc, nw = NCAL[m]
        for fp in (0.1, 0.2, 0.3):
            row = []
            for nt in (300, 600, 1000, 2000):
                res = {}
                for alt in (False, True):
                    # 校准半：强制打回
                    Fd, Hd = pair(nc, P["DF"], P["DF"] + dd, False, SIMS)
                    Fr, Hr = pair(nw, P["RH"] - dr, P["RH"], False, SIMS)
                    dD_hat = Hd.mean(1) - Fd.mean(1)
                    dR_hat = Hr.mean(1) - Fr.mean(1)
                    # 检验半：自然初稿 + 真实审查者
                    nwr = rng.binomial(nt, 1 - q, SIMS)               # 错初稿数
                    kw = rng.binomial(nwr, catch)                     # 被抓到的错初稿
                    kc = rng.binomial(nt - nwr, fp)                   # 被冤枉的对初稿
                    dfac, rfac = (2.0, 0.7) if alt else (1.0, 1.0)
                    pDF, pDH = P["DF"] * dfac, (P["DF"] + dd) * dfac
                    pRF, pRH = (P["RH"] - dr), (P["RH"] - dr) + dr * rfac
                    # 配对差的和：独立配对下 H、F 分开抽
                    brk = rng.binomial(kc, pDH) - rng.binomial(kc, pDF)
                    fix = rng.binomial(kw, pRH) - rng.binomial(kw, pRF)
                    actual = (fix - brk) / nt
                    pred = (kw * dR_hat - kc * dD_hat) / nt
                    res[alt] = (actual - pred, actual)
                null_diff, null_act = res[False]
                sd = null_diff.std()
                fpr = (np.abs(null_diff) > 1.96 * sd).mean()
                pw = (np.abs(res[True][0]) > 1.96 * sd).mean()
                sign = (np.abs(null_act) > 1.96 * null_act.std()).mean()
                true_gap = ((1 - q) * catch * dr - q * fp * dd)
                row.append(f"n={nt}: 误判 {fpr:.2f} 检验力 {pw:.2f}")
            print(f"  [{m}] 冤枉率 {fp}（真 ΔQ_H−ΔQ_F = {true_gap:+.4f}）  " + " | ".join(row))


if __name__ == "__main__":
    q1(); q2(); q3()


# ---- 看了上面的结果之后加的（2026-12-02）----
# 1. 规则里"两种配对的中点"：每份初稿以 1/2 的概率按嵌套、1/2 按独立抽（配对相关介于两者之间）。
# 2. 探索性：样本外检验改成"富集"的检验半（错初稿全收、对初稿抽样，和校准半同样的做法），
#    直接比较被真实审查者打回的题上的 ΔD、ΔR 和校准半的 ΔD、ΔR。给学生讨论用，不是事先定的规则。
def pair_half(n, pF, pH, size):
    u = rng.random((size, n))
    v = np.where(rng.random((size, n)) < 0.5, u, rng.random((size, n)))
    return u < pF, v < pH


def power_half(n, pF, pH):
    F, H = pair_half(n, pF, pH, SIMS)
    b, c = (H & ~F).sum(1), (F & ~H).sum(1)
    return ((mcnemar_p(b, c) < 0.05) & (b > c)).mean()


def extra():
    print("\n== 补 1：中点配对，中间场景 ΔD=0.05、ΔR=0.12 ==")
    for m, P in MODELS.items():
        print(f"  [{m}] ΔD  " + "  ".join(f"N_c={n}:{power_half(n, P['DF'], P['DF'] + 0.05):.2f}" for n in NC))
        print(f"  [{m}] ΔR  " + "  ".join(f"N_w={n}:{power_half(n, P['RH'] - 0.12, P['RH']):.2f}" for n in NW))
    print("\n== 补 2（探索性）：富集检验半；校准半 N_c=300、N_w=150；抓错率 0.5；偏离 = ΔD×2、ΔR×0.7 ==")
    dd, dr, catch = 0.05, 0.12, 0.5
    for m, P in MODELS.items():
        q = P["q"]
        for fp in (0.2, 0.3):
            row = []
            for nct, nwt in ((300, 150), (600, 300), (1000, 400)):
                res = {}
                for alt in (False, True):
                    Fd, Hd = pair(300, P["DF"], P["DF"] + dd, False, SIMS)
                    Fr, Hr = pair(150, P["RH"] - dr, P["RH"], False, SIMS)
                    dD_hat, dR_hat = Hd.mean(1) - Fd.mean(1), Hr.mean(1) - Fr.mean(1)
                    kc = rng.binomial(nct, fp, SIMS)
                    kw = rng.binomial(nwt, catch, SIMS)
                    dfac, rfac = (2.0, 0.7) if alt else (1.0, 1.0)
                    brk = rng.binomial(kc, (P["DF"] + dd) * dfac) - rng.binomial(kc, P["DF"] * dfac)
                    fix = rng.binomial(kw, P["RH"] - dr + dr * rfac) - rng.binomial(kw, P["RH"] - dr)
                    # 按真实比例加权回去：每份错初稿权重 (1−q)/N_w_t，每份对初稿权重 q/N_c_t
                    actual = (1 - q) * fix / nwt - q * brk / nct
                    pred = (1 - q) * kw / nwt * dR_hat - q * kc / nct * dD_hat
                    res[alt] = actual - pred
                sd = res[False].std()
                row.append(f"对{nct}/错{nwt}: 误判 {(np.abs(res[False]) > 1.96 * sd).mean():.2f} "
                           f"检验力 {(np.abs(res[True]) > 1.96 * sd).mean():.2f}")
            print(f"  [{m}] 冤枉率 {fp}  " + " | ".join(row))


if __name__ == "__main__":
    extra()
