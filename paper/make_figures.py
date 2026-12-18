"""（2026-12-11）从分析输出画论文的两张图，数字和附录表同源（make_appendix.parse）。
  图 1  fig1_budget.png/pdf   各预算下 F、H、重做的 D 和 R
  图 2  fig2_gain.png/pdf     层级比扁平多出的预期正确率，随审查者准确率 p 变化
  python3 make_figures.py   （需要 matplotlib；本机用 /opt/anaconda3/bin/python3）
配色：图 1 用 dataviz 参考调色板第 1、2 槽（蓝 = F，橙 = H），重做是参照线，用灰色虚线；另加不同标记，黑白打印也能分。
图 2 的线是同一个量在不同预算下，用蓝色色阶的深浅加实线 / 虚线，避免和图 1 的 F / H 颜色混淆。
"""
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from make_appendix import GRID, NAME, parse  # noqa: E402

D = Path(__file__).resolve().parent / "figures"
BLUE, ORANGE, GRAY, INK, INK2 = "#257de0", "#f47230", "#666666", "#191919", "#666666"
Q = {"qwen": 0.960, "ministral": 0.845}   # 校准半初稿正确率，同结果节
plt.rcParams.update({"pdf.fonttype": 42, "font.size": 9, "axes.edgecolor": INK2, "axes.labelcolor": INK, "xtick.color": INK2,
                     "ytick.color": INK2, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.grid": True, "grid.color": "#e6e6e6", "grid.linewidth": 0.6, "axes.axisbelow": True})
SERIES = (("flat", "F", BLUE, "-", "o"), ("hier", "H", ORANGE, "-", "s"), ("redo", "Redo", GRAY, "--", "^"))


def save(fig, stem):
    D.mkdir(exist_ok=True)
    for ext in ("png", "pdf"):
        fig.savefig(D / f"{stem}.{ext}", dpi=300, bbox_inches="tight")
    plt.close(fig)


def fig1(data):
    fig, axes = plt.subplots(2, 2, figsize=(6.6, 4.6), sharex=True)
    x = np.log2(GRID)
    for r, ex in enumerate(("qwen", "ministral")):
        for c, (key, ylab) in enumerate((("D", "Damage rate D"), ("R", "Repair rate R"))):
            ax = axes[r, c]
            for s, lab, col, ls, mk in SERIES:
                y = data[ex][key][s]
                ax.plot(x, y, color=col, ls=ls, lw=2, marker=mk, ms=4.5, label=lab)
            ax.set_ylim(0, 0.85 if key == "D" else 0.6)
            ax.set_xticks(x, [f"{B // 1024}k" for B in GRID])
            ax.set_ylabel(ylab)
            ax.set_title(f"{NAME[ex]}: {ylab.split()[0].lower()}", fontsize=9, color=INK, loc="left")
            if r == 1:
                ax.set_xlabel("Token budget B")
    h, l = axes[0, 0].get_legend_handles_labels()
    fig.legend(h, ["F (teammate, advisory)", "H (manager, binding)", "Redo (solve again)"], loc="upper center",
               ncol=3, frameon=False, bbox_to_anchor=(0.5, 1.03))
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    save(fig, "fig1_budget")


def fig2(data):
    p = np.linspace(0.80, 1.0, 201)
    fig, axes = plt.subplots(1, 2, figsize=(6.6, 3.2))
    for ax, ex in zip(axes, ("qwen", "ministral")):
        q = Q[ex]
        for B, col, ls in ((4096, "#6aabf1", "--"), (32768, "#1757ac", "-")):   # 蓝色色阶：同一量、不同预算
            dD, dR = data[ex]["dD"][B][0], data[ex]["dR"][B][0]
            gain = (1 - q) * p * dR - q * (1 - p) * dD
            val = data[ex]["pstar"][B][0]
            tag = "Flat" if val == "Flat" else f"p* = {float(val):.3f}"     # 和表 4、附录表 A2 同一个标签
            ax.plot(p, 100 * gain, color=col, lw=2, ls=ls, label=f"B = {B:,} ({tag})")
            if val != "Flat":
                ax.plot([float(val)], [0], marker="o", ms=6, color=col, mec="white", mew=1.2, zorder=3)
        ax.axhline(0, color=INK2, lw=0.8)
        ax.set_xlim(0.80, 1.0)
        ax.set_xlabel("Reviewer accuracy p")
        ax.set_title(f"{NAME[ex]} (q = {q:.3f})", fontsize=9, color=INK, loc="left")
        ax.legend(frameon=False, fontsize=8, loc="upper center", bbox_to_anchor=(0.5, -0.25))
    axes[0].set_ylabel("Accuracy of H − F\n(percentage points)")
    fig.tight_layout()
    save(fig, "fig2_gain")


if __name__ == "__main__":
    data = parse()
    fig1(data)
    fig2(data)
    print("图写好：figures/fig1_budget.*, figures/fig2_gain.*")
