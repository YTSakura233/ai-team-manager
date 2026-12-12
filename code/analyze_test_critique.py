"""（导师写，2026-12-11，看到正式结果之后写；探索性分析，预注册第 5 节已列为探索性）
检验半里"附审查者自己的理由"的修改：实际 ΔQ_H − ΔQ_F，和同一批稿的不附理由结果并排。
只用被打回、并且审查者写了理由的稿（没写理由的稿没有这种修改）；没被打回的稿保持初稿答案，差为 0。
分母是检验半全部没截断的初稿，和预注册检验半的算法一致。区间：按题重抽 2000 次（种子 20261203）。
  python3 analyze_test_critique.py --tag main
"""
import argparse
import json
import random
from pathlib import Path

GRID = (1024, 2048, 4096, 8192, 16384, 32768)


def ok(t, key, B):
    rv = t["revisions"][key]
    return bool(rv["correct"]) and rv["out_tokens"] <= B


def diff(ts, n, kind, B):
    return sum(ok(t, f"hier/{kind}", B) - ok(t, f"flat/{kind}", B) for t in ts) / n


def main(tag, n_boot=2000, seed=20261203):
    for ex in ("qwen", "ministral"):
        tests = [json.loads(l) for l in open(Path(f"results/formal_{tag}") / f"{ex}_test.jsonl")]
        tests = [t for t in tests if not t["draft_truncated"]]
        n = len(tests)
        sub = [t for t in tests if t["rejected"] and "flat/reviewer" in t["revisions"]]
        print(f"\n== {ex}：检验半 {n} 份，打回 {sum(t['rejected'] for t in tests)} 份，其中有理由的 {len(sub)} 份"
              f"（对初稿 {sum(t['draft_correct'] for t in sub)} 份）")
        by = {}
        for t in sub:
            by.setdefault(t["item"], []).append(t)
        items = sorted({t["item"] for t in tests})
        for B in GRID:
            est = {k: diff(sub, n, k, B) for k in ("bare", "reviewer")}
            rng, xs = random.Random(seed), {"bare": [], "reviewer": []}
            for _ in range(n_boot):
                s = [t for i in (rng.choice(items) for _ in items) for t in by.get(i, [])]
                for k in xs:
                    xs[k].append(diff(s, n, k, B))
            ci = {}
            for k, v in xs.items():
                v.sort()
                ci[k] = (v[int(0.025 * n_boot)], v[int(0.975 * n_boot) - 1])
            print(f"  B={B:>5}: 不附理由 {est['bare']:+.4f} [{ci['bare'][0]:+.4f}, {ci['bare'][1]:+.4f}]   "
                  f"附审查者理由 {est['reviewer']:+.4f} [{ci['reviewer'][0]:+.4f}, {ci['reviewer'][1]:+.4f}]")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True)
    main(ap.parse_args().tag)
