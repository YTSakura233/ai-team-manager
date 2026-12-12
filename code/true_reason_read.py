"""（导师写，2026-11-30）阅读：真理由是否指向真正的错误。

目的、类别、判断规则见 03_学习资料/实验总览.md 的"阅读：真理由是否指向真正的错误"一节。
只读已有数据（初稿从缓存取，不重新生成），不跑模型。
  python3 true_reason_read.py make     # 生成阅读材料和答题纸
  python3 true_reason_read.py score    # 学生和导师都分完之后：统计、一致率
"""
import json
import random
import re
import sys
from pathlib import Path

from gen_reasons import collect_drafts, solutions
from orchestra.tasks import extract_answer, load_math

SEED = 20261130
KEY = Path("results/true_reason_read_key.json")
MENTOR = Path("results/true_reason_read_mentor.md")      # 导师的分类（学生分完之前不要打开）
SHEET = Path("../05_我的实验记录/阅读真理由_材料.md")
ANSWER = Path("../05_我的实验记录/阅读真理由_回答.md")
CATS = "甲乙丙丁"


def make():
    items = {it["id"]: it for it in load_math(n=10**6, min_level=3, seed=0)}
    sols = solutions()
    qwen = {d["item"]: d["draft"] for d in collect_drafts(items) if d["kind"] == "true"}
    llama = {r["item"]: r["draft"] for r in map(json.loads, open("results/reasons_v3_llama_drafts.jsonl"))}
    rows = []
    for r in map(json.loads, open("results/reasons_v3.jsonl")):
        if r["kind"] == "true" and r["valid"]:
            draft = (qwen if r["set"] == "qwen" else llama)[r["item"]]
            rows.append({"set": r["set"], "item": r["item"], "reason": r["reason"], "draft": draft})
    random.Random(SEED).shuffle(rows)
    key, parts = {}, []
    for i, r in enumerate(rows, 1):
        it = items[r["item"]]
        key[i] = {"set": r["set"], "item": r["item"]}
        parts.append(f"## 第 {i} 条\n\n**题目**\n\n{it['question']}\n\n**标准答案**：{it['answer']}　"
                     f"**初稿的答案**：{extract_answer(r['draft'])}\n\n**参考解答**\n\n{sols[r['item']]}\n\n"
                     f"**初稿**\n\n{r['draft'].strip()}\n\n**真理由**\n\n> {r['reason']}\n")
    KEY.write_text(json.dumps(key, ensure_ascii=False, indent=1))
    SHEET.write_text(
        "# 阅读：真理由是否指向真正的错误（2026-11-30，导师整理）\n\n"
        "每条的初稿都是错的。对照参考解答，看真理由指出的那一步，归一类：\n\n"
        "- **甲 指对了**：那一步确实错了，而且是初稿第一个真正出错的地方，或者就是导致答案错的那个错误。\n"
        "- **乙 指了真错，但不是要害**：那一步确实有错，但初稿还有更早、更关键的错误，理由没提。\n"
        "- **丙 指错了**：理由说错的那一步其实是对的，或者描述的错误初稿里根本没有。\n"
        "- **丁 无法判断**：看不懂初稿或参考解答。\n\n"
        f"共 {len(rows)} 条，顺序已打乱。分完之前不要打开 code/results/ 下 true_reason_read 开头的文件。\n\n"
        + "\n---\n\n".join(parts))
    ANSWER.write_text("# 阅读真理由 回答（学生填写）\n\n| 编号 | 甲 / 乙 / 丙 / 丁 | 依据（可选） |\n|---|---|---|\n"
                      + "".join(f"| {i} | | |\n" for i in range(1, len(rows) + 1)))
    print(f"{len(rows)} 条：qwen {sum(r['set'] == 'qwen' for r in rows)}，llama {sum(r['set'] == 'llama' for r in rows)}")


def read_table(path):
    out = {}
    for line in open(path):
        m = re.match(r"\|\s*(\d+)\s*\|\s*([甲乙丙丁])\s*\|", line)
        if m:
            out[int(m[1])] = m[2]
    return out


def score():
    key = {int(k): v for k, v in json.load(open(KEY)).items()}
    stu, men = read_table(ANSWER), read_table(MENTOR)
    assert set(stu) == set(men) == set(key), "两份分类都要填完"
    for who, d in (("学生", stu), ("导师", men)):
        for s in ("qwen", "llama", None):
            ks = [i for i in key if s is None or key[i]["set"] == s]
            print(f"{who} {s or '全部'}（{len(ks)}）: " + "  ".join(f"{c} {sum(d[i] == c for i in ks)}" for c in CATS))
    agree = sum(stu[i] == men[i] for i in key)
    print(f"一致 {agree}/{len(key)}；不一致：{[(i, stu[i], men[i]) for i in key if stu[i] != men[i]]}")
    print(f"丙：学生 {sum(stu[i] == '丙' for i in key)}，导师 {sum(men[i] == '丙' for i in key)}，"
          f"至少一人判丙 {sum('丙' in (stu[i], men[i]) for i in key)}")


if __name__ == "__main__":
    {"make": make, "score": score}[sys.argv[1]]()
