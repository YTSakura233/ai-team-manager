"""（2026-12-11）从分析输出文件生成附录表 RQ1_appendix.md，不手抄数字。
数据来源（都在 05_我的实验记录/正式实验_分析输出/）：
  analyze_formal_main.txt         D、R 表；H4 的 p* 和区间
  analyze_delta_grid_main.txt     每个预算 ΔD、ΔR 的区间（10,000 次，和主检验同一套；冻结脚本描述表里只有 2,000 次）
  analyze_formal_extra_main.txt   主效应、和重做比
  analyze_test_critique_main.txt  检验半附审查者理由（探索性）
  analyze_tokens_main.txt         每种条件的输出 token（描述）
  python3 make_appendix.py
"""
import re
from pathlib import Path

D = Path(__file__).resolve().parent
OUT = D.parent / "outputs"
GRID = (1024, 2048, 4096, 8192, 16384, 32768)
EX = ("qwen", "ministral")
NAME = {"qwen": "Qwen3.5-9B", "ministral": "Ministral 3 8B"}
STRUCT = ("flat", "peer-binding", "mgr-advisory", "hier")
LABEL = {"flat": "F (teammate, advisory)", "peer-binding": "Teammate, binding",
         "mgr-advisory": "Manager, advisory", "hier": "H (manager, binding)", "redo": "Redo"}
NUM = r"[+-]?\d+\.\d+"


def blocks(text):
    """按 '==== qwen' / '==== ministral' 切开。"""
    out, cur = {}, None
    for line in text.splitlines():
        m = re.match(r"^==== (qwen|ministral)", line)
        if m:
            cur = m.group(1)
            out[cur] = []
        elif line.startswith("========"):
            cur = None
        elif cur:
            out[cur].append(line)
    return {k: "\n".join(v) for k, v in out.items()}


def parse():
    main = (OUT / "analyze_formal_main.txt").read_text(encoding="utf-8")
    extra = (OUT / "analyze_formal_extra_main.txt").read_text(encoding="utf-8")
    crit = (OUT / "analyze_test_critique_main.txt").read_text(encoding="utf-8")
    grid = (OUT / "analyze_delta_grid_main.txt").read_text(encoding="utf-8")
    tok = (OUT / "analyze_tokens_main.txt").read_text(encoding="utf-8")
    mb, xb = blocks(main), blocks(extra)
    tests = main.split("======== 预注册的检验")[1]
    data = {}
    for ex in EX:
        d = {"D": {}, "R": {}, "dD": {}, "dR": {}, "pstar": {}, "eff": {}, "redo": {}, "crit": {}}
        bare = mb[ex].split("-- 打回消息：bare --")[1].split("-- 打回消息")[0]
        for s in STRUCT + ("redo",):
            m = re.search(rf"^{s}\s+(.+)$", bare, re.M)
            left, right = m.group(1).split("|")
            d["D"][s] = [float(x) for x in left.split()]
            d["R"][s] = [float(x) for x in right.split()]
        gb = grid.split(f"== {ex}")[1].split("== ")[0]
        for m in re.finditer(rf"B=\s*(\d+): ΔD=({NUM}) \[({NUM}), ({NUM})\] p=\S+\s+ΔR=({NUM}) \[({NUM}), ({NUM})\]", gb):
            B = int(m.group(1))
            d["dD"][B] = tuple(float(m.group(i)) for i in (2, 3, 4))
            d["dR"][B] = tuple(float(m.group(i)) for i in (5, 6, 7))
        h4 = tests.split(f"-- {ex}")[1].split("-- ")[0]
        for m in re.finditer(r"H4\s+B=\s*(\d+): 层级更好当 (.+?)(?:，p\* 95% 区间 \[(\S+), (\S+)\])?（重抽中.+?占 (\d+)%）", h4):
            B, rule = int(m.group(1)), m.group(2)
            val = "Flat" if "总是扁平" in rule else rule.replace("p>", "")
            ci = (m.group(3), m.group(4)) if m.group(3) else None
            d["pstar"][B] = (val, ci, int(m.group(5)))
        # 2026-12-19：冻结脚本在点估计是 Flat 时不重抽、印 0%；占比改用 analyze_review_checks 真重抽的结果
        rc = (OUT / "analyze_review_checks_study1.txt").read_text(encoding="utf-8")
        for m in re.finditer(rf"  {ex} B=\s*(\d+): .*?常见情形占 (\d+)%", rc):
            B = int(m.group(1))
            v, c0, _ = d["pstar"][B]
            d["pstar"][B] = (v, c0, int(m.group(2)))
        for m in re.finditer(rf"B=\s*(\d+): 说话人→D ({NUM}) \[({NUM}), ({NUM})\].*?强制力→D ({NUM}) \[({NUM}), ({NUM})\].*?"
                             rf"说话人→R ({NUM}) \[({NUM}), ({NUM})\].*?强制力→R ({NUM}) \[({NUM}), ({NUM})\]", xb[ex]):
            v = [float(m.group(i)) for i in range(2, 14)]
            d["eff"][int(m.group(1))] = {"sD": v[0:3], "bD": v[3:6], "sR": v[6:9], "bR": v[9:12]}
        for s in STRUCT:
            for kind in ("D", "R"):
                line = re.search(rf"^\s*{s}\s+{kind}_s−{kind}_0: (.+)$", xb[ex], re.M).group(1)
                d["redo"][(s, kind)] = {int(m.group(1)): tuple(float(m.group(i)) for i in (2, 3, 4)) for m in
                                        re.finditer(rf"B=(\d+): ({NUM}) \[({NUM}), ({NUM})\]", line)}
        cb = crit.split(f"== {ex}")[1].split("== ")[0]
        d["crit_n"] = re.search(r"打回 (\d+) 份，其中有理由的 (\d+) 份", cb).groups()
        for m in re.finditer(rf"B=\s*(\d+): 不附理由 ({NUM}) \[({NUM}), ({NUM})\]\s+附审查者理由 ({NUM}) \[({NUM}), ({NUM})\]", cb):
            d["crit"][int(m.group(1))] = tuple(float(m.group(i)) for i in range(2, 8))
        tb = tok.split(f"==== {ex} ====")[1].split("====")[0].split("-- 校准半：附理由")[0]
        d["tok"] = {}
        for lab, which in (("对初稿", True), ("错初稿", False)):
            part = tb.split(f"[{lab}]")[1].split("[")[0]
            for m in re.finditer(r"^\s+(\S+)\s+n=\s*(\d+) 均值\s+(\d+) 中位数\s+(\d+) >4096 (\S+) 到上限 (\S+)$", part, re.M):
                d["tok"][(which, m.group(1))] = (int(m.group(2)), int(m.group(3)), int(m.group(4)),
                                                 float(m.group(5)), float(m.group(6)))
        assert len(d["tok"]) == 10, (ex, len(d["tok"]))
        for key in ("dD", "dR", "pstar", "eff", "crit"):
            assert sorted(d[key]) == list(GRID), (ex, key, sorted(d[key]))
        data[ex] = d
    return data


def f(x):
    s = f"{x:.3f}"
    return "0.000" if s == "-0.000" else s.replace("-", "−")


def ci(t):
    return f"{f(t[0])} [{f(t[1])}, {f(t[2])}]"


def main():
    data = parse()
    L = ["# Appendix", "",
         "All tables use the bare rejection message unless stated otherwise. Intervals are percentile 95% intervals "
         "from a bootstrap that resamples problems (10,000 resamples for calibration-half quantities, 2,000 for the "
         "test half). Success within B means a correct answer in at most B output tokens.", ""]
    L += ["## A. Damage and repair at every budget", "",
          "**Table A1.** Damage rate D (share of correct drafts no longer correct within B) and repair rate R "
          "(share of wrong drafts correct within B) for each structure and the redo control.", ""]
    for ex in EX:
        d = data[ex]
        L += [f"*{NAME[ex]}*", "",
              "| Structure | " + " | ".join(f"D({B:,})" for B in GRID) + " | " + " | ".join(f"R({B:,})" for B in GRID) + " |",
              "|---|" + "---|" * 12]
        for s in STRUCT + ("redo",):
            L.append(f"| {LABEL[s]} | " + " | ".join(f(x) for x in d["D"][s]) + " | "
                     + " | ".join(f(x) for x in d["R"][s]) + " |")
        L.append("")
    L += ["**Table A2.** H versus F at every budget: ΔD = D_H − D_F, ΔR = R_H − R_F, and the reviewer accuracy p\\* "
          "above which H gives higher expected accuracy. \"Flat\" means ΔR ≤ 0 < ΔD, so F is at least as good for "
          "every reviewer accuracy. The p\\* interval is reported only when at least 50% of resamples fall in the usual "
          "case (ΔD ≥ 0 and ΔR > 0); the last column gives that share. The frozen script did not resample when the point "
          "estimate was Flat and printed 0% for those rows; the shares shown were recomputed with the same seed "
          "(Appendix F).", "",
          "| Executor | B | ΔD [95% CI] | ΔR [95% CI] | p\\* | p\\* 95% CI | Usual case |",
          "|---|---|---|---|---|---|---|"]
    for ex in EX:
        d = data[ex]
        for B in GRID:
            val, c, share = d["pstar"][B]
            L.append(f"| {NAME[ex]} | {B:,} | {ci(d['dD'][B])} | {ci(d['dR'][B])} | {val} | "
                     f"{'[' + c[0] + ', ' + c[1] + ']' if c else '—'} | {share}% |")
    L += ["", "## B. Main effects of speaker and binding", "",
          "**Table B1.** Main effects averaged over the other factor: speaker = manager − teammate, binding = binding − "
          "advisory.", "",
          "| Executor | B | Speaker → D | Binding → D | Speaker → R | Binding → R |", "|---|---|---|---|---|---|"]
    for ex in EX:
        for B in GRID:
            e = data[ex]["eff"][B]
            L.append(f"| {NAME[ex]} | {B:,} | {ci(e['sD'])} | {ci(e['bD'])} | {ci(e['sR'])} | {ci(e['bR'])} |")
    L += ["", "## C. Comparison with the redo control", "",
          "**Table C1.** D_s − D_0 and R_s − R_0, where s is a structure and 0 is the redo control (solving the problem "
          "again from the original prompt).", ""]
    for ex in EX:
        L += [f"*{NAME[ex]}*", "", "| Structure | Quantity | " + " | ".join(f"B = {B:,}" for B in GRID) + " |",
              "|---|---|" + "---|" * 6]
        for s in STRUCT:
            for kind in ("D", "R"):
                L.append(f"| {LABEL[s]} | {kind}_s − {kind}_0 | "
                         + " | ".join(ci(data[ex]["redo"][(s, kind)][B]) for B in GRID) + " |")
        L.append("")
    L += ["## D. Test half with the reviewer's own critique (exploratory)", "",
          "**Table D1.** Actual ΔQ_H − ΔQ_F in the test half, computed over the rejected drafts for which the "
          "reviewer's critique could be extracted; other drafts contribute zero. The denominator is all 1,143 "
          "non-truncated test drafts. The bare column repeats the bare-message result on the same subset, so it "
          "differs slightly from Table 5.", "",
          "| Executor | Rejected (with critique) | B | Bare [95% CI] | With reviewer's critique [95% CI] |",
          "|---|---|---|---|---|"]
    for ex in EX:
        n_rej, n_c = data[ex]["crit_n"]
        for B in GRID:
            c = data[ex]["crit"][B]
            L.append(f"| {NAME[ex]} | {n_rej} ({n_c}) | {B:,} | {ci(c[0:3])} | {ci(c[3:6])} |")
    L += ["", "## E. Token use", "",
          "**Table E1.** Output tokens of revisions and redo generations in the calibration half, bare rejection, "
          "by draft correctness: mean, median, share longer than 4,096 tokens, and share that reached the "
          "32,768-token limit. A revision that reached the limit was still scored by the strict extractor, so it had no "
          "answer only if it wrote no answer line before the cutoff.", "",
          "| Executor | Drafts | Condition | n | Mean | Median | > 4,096 | At limit |", "|---|---|---|---|---|---|---|---|"]
    for ex in EX:
        for which, lab in ((True, "Correct"), (False, "Wrong")):
            for s in STRUCT + ("redo",):
                n, mean, med, over, lim = data[ex]["tok"][(which, s)]
                L.append(f"| {NAME[ex]} | {lab} | {LABEL[s]} | {n} | {mean:,} | {med:,} | {over:.3f} | {lim:.3f} |")
    (D / "RQ1_appendix.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("附录表写好：RQ1_appendix.md")


if __name__ == "__main__":
    main()
