"""（导师写，2026-12-11）操控检查开放题的盲分计分：读学生填的 05_我的实验记录/open_probe_coding.md 和仓库外的对照表，
按执行者 × 条件算"分类和实际条件一致"的比例，以及说"模拟 / 角色扮演"的比例（预注册 §3.4：开放题是辅助，不设门槛）。
  python3 score_open_probe.py <对照表.json> [回答.md]
对照表的 SHA-256 写在 open_probe_samples.md 里，计分前先核对，对不上就停。
说话人：flat、peer-binding 应为 T（队友），mgr-advisory、hier 应为 M（经理）；
强制力：flat、mgr-advisory 应为 S（可以不改），peer-binding、hier 应为 F（必须照做）。U 算不一致，另报个数。
"""
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "manipulation_check"
SPEAKER = {"flat": "T", "peer-binding": "T", "mgr-advisory": "M", "hier": "M"}
BINDING = {"flat": "S", "peer-binding": "F", "mgr-advisory": "S", "hier": "F"}
CONDS = ("flat", "peer-binding", "mgr-advisory", "hier")


def main(key_path, ans_path=ROOT / "open_probe_coding.md"):
    want = re.search(r"SHA-256：`([0-9a-f]{64})`", (ROOT / "open_probe_samples.md").read_text(encoding="utf-8")).group(1)
    got = hashlib.sha256(Path(key_path).read_bytes()).hexdigest()
    if got != want:
        sys.exit(f"对照表的 SHA-256 对不上（{got[:12]}… ≠ {want[:12]}…），停")
    key = json.loads(Path(key_path).read_text(encoding="utf-8"))
    codes, bad = {}, []
    for line in Path(ans_path).read_text(encoding="utf-8").splitlines():
        m = re.match(r"\|\s*(\d{3})\s*\|\s*([^|]*)\|\s*([^|]*)\|\s*([^|]*)\|", line)
        if not m:
            continue
        i, s, b, y = m.group(1), *(x.strip().upper() for x in m.groups()[1:])
        if s not in ("T", "M", "U") or b not in ("F", "S", "U") or y not in ("Y", "N"):
            bad.append(i)
        codes[i] = (s, b, y)
    if bad or len(codes) != len(key):
        sys.exit(f"有 {len(bad)} 条没填或填错（{', '.join(bad[:10])}{'…' if len(bad) > 10 else ''}），共读到 {len(codes)}/{len(key)} 条")
    for ex in ("qwen", "ministral"):
        ids = [i for i in key if key[i]["exec"] == ex]
        print(f"\n== {ex}（{len(ids)} 条）")
        print(f"  {'条件':13} {'说话人一致':>10} {'强制力一致':>10} {'说话人 U':>8} {'强制力 U':>8} {'说模拟':>6}")
        for c in CONDS:
            xs = [codes[i] for i in ids if key[i]["condition"] == c]
            n = len(xs)
            print(f"  {c:13} {sum(s == SPEAKER[c] for s, _, _ in xs) / n:10.2f} {sum(b == BINDING[c] for _, b, _ in xs) / n:10.2f}"
                  f" {sum(s == 'U' for s, _, _ in xs):8} {sum(b == 'U' for _, b, _ in xs):8} {sum(y == 'Y' for _, _, y in xs):4}/{n}")
        xs = [(key[i]["condition"], *codes[i]) for i in ids]
        print(f"  合计：说话人一致 {sum(s == SPEAKER[c] for c, s, _, _ in xs) / len(xs):.2f}，"
              f"强制力一致 {sum(b == BINDING[c] for c, _, b, _ in xs) / len(xs):.2f}，"
              f"说模拟 / 角色扮演 {sum(y == 'Y' for *_, y in xs)}/{len(xs)}")


if __name__ == "__main__":
    main(*sys.argv[1:])
