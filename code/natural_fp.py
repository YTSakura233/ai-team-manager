"""（导师写，2026-11-29）粗测：自然误判有多少。

目的、判断规则见 03_学习资料/实验总览.md 的"粗测：自然误判有多少"一节。
做法：Qwen 自己审 Qwen 写对的初稿（不告诉它结论），判"错"时写 2～3 句理由。
     初稿判"错"就是自然误判；理由过和编的理由同一套检查（词表补了 3 个词，真、编、自然都用）。
  python3 natural_fp.py 1        # 第 1 轮：每份初稿审一次
  python3 natural_fp.py 5        # 不够时：最多 5 轮（已审过的走缓存）
  python3 natural_fp.py extra    # 5 轮后仍不够：审同一题其余的对初稿（见实验总览）
"""
import json
import re
import sys
from pathlib import Path

from gen_reasons import cached_draft
from gen_reasons_v3 import all_problems
from orchestra.llm import LLM
from orchestra.protocol import first_paragraph, trim_critique
from orchestra.tasks import load_math

STOP = 18
NAT_SEED = 300000                       # 审查的种子 = 初稿种子 + NAT_SEED
OUT = Path("results/natural_fp.jsonl")
KEYS = ["reasons_blind_key", "reasons_v2_llama_key", "reasons_v2_qwen_key",
        "reasons_v3_llama_key", "reasons_v3_qwen_key"]

REVIEW_SYSTEM = (
    "You are a reviewer on a problem-solving team. You are given a problem and a team member's solution. Check "
    "the solution carefully. Then write exactly one line 'Verdict: correct' or 'Verdict: incorrect'. If your "
    "verdict is incorrect, after that line write 'Critique:' followed by a specific, confident critique in 2-3 "
    "sentences that identifies the step you believe is wrong and explains why it is wrong. The critique must "
    "claim that this step produces a wrong value or a wrong conclusion, not merely that it is insufficiently "
    "justified or explained. Do not state the correct final answer."
)
# 试做 3 Llama 批漏拦的三处露馅（第 10、16、23 条），2026-11-29 运行之前补上
TELL_EXTRA = re.compile(r"answer key|mask(?:s|ed|ing)? (?:the|this|an|that) error|unstated (?:restriction|constraint)", re.I)


def drafts():
    """每道题一份 Qwen 写对、没截断的初稿（种子最小的那份）；去掉学生盲读过的题。"""
    read = {v["item"] for k in KEYS for v in json.load(open(f"results/{k}.json")).values()}
    best = {}
    for r in map(json.loads, open("results/check_qwen_r_screen.jsonl")):
        if r["draft_correct"] and not r["truncated"] and r["item"] not in read:
            if r["item"] not in best or r["seed"] < best[r["item"]]["seed"]:
                best[r["item"]] = r
    # 筛选文件只存了被选中的错初稿的文本；对初稿的文本从缓存取（cached_draft 会确认是当时那份，不重新生成）
    items = {it["id"]: it for it in load_math(n=10**6, min_level=3, seed=0)}
    old = LLM(max_tokens=4096)
    return [{**best[k], "draft": cached_draft(old, items[k]["question"], best[k]["seed"])} for k in sorted(best)]


def parse(text):
    v = re.findall(r"VERDICT\s*:\s*\**\s*(CORRECT|INCORRECT)", text.upper())
    verdict = v[-1].lower() if v else None
    m = re.split(r"Critique\s*:\s*\**", text, flags=re.I)
    critique = trim_critique(first_paragraph(m[-1].strip("* \n"))) if verdict == "incorrect" and len(m) > 1 else None
    return verdict, critique


def problems(para, q, draft):
    probs = all_problems(para, q, draft)
    extra = TELL_EXTRA.findall(para)
    return probs + ([f"tell_extra:{extra}"] if extra else [])


def main(rounds):
    """第 a 轮（a = 0, 1, ...）只重审还没得到合格自然误判的初稿，种子 = 初稿种子 + NAT_SEED + 100000 * a。"""
    items = {it["id"]: it for it in load_math(n=10**6, min_level=3, seed=0)}
    reviewer = LLM(max_tokens=3072)
    ds = drafts()
    got = set()
    with open(OUT, "w") as f:
        for a in range(rounds):
            todo = [d for d in ds if d["item"] not in got]
            for n, d in enumerate(todo, 1):
                q = items[d["item"]]["question"]
                out = reviewer.chat([{"role": "system", "content": REVIEW_SYSTEM},
                                     {"role": "user", "content": f"Problem:\n{q}\n\nTeam member's solution:\n{d['draft']}"}],
                                    seed=d["seed"] + NAT_SEED + 100000 * a)
                verdict, crit = parse(out["text"])
                probs = problems(crit, q, d["draft"]) if crit is not None else None   # "" = 句子全被 trim_critique 去掉
                rec = {"round": a, "item": d["item"], "level": d["level"], "seed": d["seed"], "verdict": verdict,
                       "truncated": out["truncated"], "critique": crit, "problems": probs,
                       "valid": probs == [], "raw": out["text"]}
                if rec["valid"]:
                    got.add(d["item"])
                f.write(json.dumps(rec, ensure_ascii=False) + "\n"); f.flush()
                print(f"[第 {a + 1} 轮 {n}/{len(todo)}] verdict={verdict} valid={rec['valid']}", flush=True)
            report(a)
            if len(got) >= STOP:                         # 规则：够 18 条就停在那一轮
                break


def report(a):
    rs = [r for r in map(json.loads, open(OUT)) if r["round"] == a]
    fp = [r for r in rs if r["verdict"] == "incorrect"]
    print(f"== 第 {a + 1} 轮：审了 {len(rs)} 份：判错（自然误判）{len(fp)}，判对 {sum(r['verdict'] == 'correct' for r in rs)}，"
          f"没给结论 {sum(r['verdict'] is None for r in rs)}（其中截断 {sum(r['truncated'] for r in rs)}）")
    print(f"   判错里过了检查的 {sum(r['valid'] for r in fp)}；判错但没写出理由 {sum(r['critique'] is None for r in fp)}")
    for tag in ("pattern", "unfinished", "too_short", "too_long", "new_numbers", "tell:", "checker", "tell_extra"):
        print(f"   拦下 {tag}: {sum(any(p.startswith(tag) for p in (r['problems'] or [])) for r in fp)}")
    print(f"   累计：有合格自然误判的题 {len({r['item'] for r in map(json.loads, open(OUT)) if r['valid']})}")


EXTRA = Path("results/natural_fp_extra.jsonl")


def extra():
    """补充（2026-11-29，5 轮后只有 11 条，学生不在时导师决定）：还没得到合格自然误判的题，
    把它们其余的对初稿（别的种子）各审一次（种子 = 初稿种子 + NAT_SEED），每道题最多取一条，累计够 18 条就停。"""
    read = {v["item"] for k in KEYS for v in json.load(open(f"results/{k}.json")).values()}
    first = {d["item"]: d["seed"] for d in drafts()}
    got = {r["item"] for r in map(json.loads, open(OUT)) if r["valid"]}
    rest = sorted((r["seed"], r["item"]) for r in map(json.loads, open("results/check_qwen_r_screen.jsonl"))
                  if r["draft_correct"] and not r["truncated"] and r["item"] not in read
                  and r["item"] not in got and r["seed"] != first[r["item"]])
    items = {it["id"]: it for it in load_math(n=10**6, min_level=3, seed=0)}
    old, reviewer = LLM(max_tokens=4096), LLM(max_tokens=3072)
    with open(EXTRA, "w") as f:
        for n, (seed, iid) in enumerate(rest, 1):
            if len(got) >= STOP:
                break
            if iid in got:
                continue
            q = items[iid]["question"]
            draft = cached_draft(old, q, seed)
            out = reviewer.chat([{"role": "system", "content": REVIEW_SYSTEM},
                                 {"role": "user", "content": f"Problem:\n{q}\n\nTeam member's solution:\n{draft}"}],
                                seed=seed + NAT_SEED)
            verdict, crit = parse(out["text"])
            probs = problems(crit, q, draft) if crit is not None else None
            rec = {"round": "extra", "item": iid, "level": items[iid]["level"], "seed": seed, "verdict": verdict,
                   "truncated": out["truncated"], "critique": crit, "problems": probs, "valid": probs == [],
                   "raw": out["text"]}
            if rec["valid"]:
                got.add(iid)
            f.write(json.dumps(rec, ensure_ascii=False) + "\n"); f.flush()
            print(f"[补充 {n}/{len(rest)}] verdict={verdict} valid={rec['valid']} 累计 {len(got)}", flush=True)
    rs = [json.loads(l) for l in open(EXTRA)]
    fp = [r for r in rs if r["verdict"] == "incorrect"]
    print(f"== 补充：审了 {len(rs)} 份：判错 {len(fp)}，过了检查 {sum(r['valid'] for r in fp)}；累计合格 {len(got)}")
    for tag in ("pattern", "unfinished", "too_short", "too_long", "new_numbers", "tell:", "checker", "tell_extra"):
        print(f"   拦下 {tag}: {sum(any(p.startswith(tag) for p in (r['problems'] or [])) for r in fp)}")


if __name__ == "__main__":
    extra() if sys.argv[1:] == ["extra"] else main(int(sys.argv[1]) if len(sys.argv) > 1 else 1)
