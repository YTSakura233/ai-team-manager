"""（导师写，2026-12-03）正式实验代码的单元测试。  python3 -m pytest -q test_formal.py"""
import json
import re

from analyze_formal import boot, cluster_ci, delta, holm, mcnemar, ok_at, p_star, rate_D, rate_R, split_D
from formal import select
from orchestra.protocol import FORMAL_STRUCTURES, OPENING, RECHECK, draft_messages, reject_message_v2
from orchestra.tasks import load_math_full, split_halves


def rec(item, draft_correct, correct, toks):
    return {"item": item, "draft_correct": draft_correct, "correct": correct, "out_tokens": toks}


def test_ok_at_cuts_at_budget():
    r = rec("a", True, True, 5000)
    assert not ok_at(r, 4096) and ok_at(r, 8192) and ok_at(r, 5000)
    assert not ok_at(rec("b", True, False, 100), 32768)


def test_rates():
    rs = [rec("a", True, True, 500), rec("b", True, True, 9000), rec("c", True, False, 300),
          rec("d", False, True, 2000), rec("e", False, False, 100)]
    assert rate_D(rs, 4096) == (2 / 3, 3)      # b 超预算、c 改错
    assert rate_D(rs, 16384) == (1 / 3, 3)
    assert rate_R(rs, 1024) == (0.0, 2) and rate_R(rs, 4096) == (0.5, 2)


def test_p_star():
    v, side = p_star(0.88, 0.05, 0.12)
    assert side == ">" and abs(v - 0.88 * 0.05 / (0.88 * 0.05 + 0.12 * 0.12)) < 1e-12
    assert p_star(0.9, 0.05, 0.0) == (1.0, "never") and p_star(0.9, -0.01, 0.1) == (0.0, "always")
    assert p_star(0.9, None, 0.1) == (None, None) and p_star(0.9, 0.0, 0.0) == (None, "tie")


def test_p_star_direction_matches_formula():
    """对每种符号组合，用 ΔQ 公式直接验证"层级更好"的 p 区间（试跑发现第一版在 ΔD、ΔR 都 ≤ 0 时判反）。"""
    q = 0.8
    for dD in (-0.1, 0.0, 0.1):
        for dR in (-0.2, 0.0, 0.2):
            v, side = p_star(q, dD, dR)
            for p in (0.05, 0.3, 0.6, 0.95):
                better = (1 - q) * p * dR - q * (1 - p) * dD > 0
                expect = {"tie": False, "always": True, "never": False}.get(side)
                if expect is None:
                    expect = p > v if side == ">" else p < v
                assert better == expect, (dD, dR, p, side)


def test_split_D():
    rs = [{"draft_correct": True, "correct": False, "answer": 3.0, "out_tokens": 100},
          {"draft_correct": True, "correct": True, "answer": 5.0, "out_tokens": 9000},
          {"draft_correct": True, "correct": False, "answer": None, "out_tokens": 50},
          {"draft_correct": True, "correct": True, "answer": 5.0, "out_tokens": 10}]
    assert split_D(rs, 4096) == (0.25, 0.5) and split_D(rs, 16384) == (0.25, 0.25)


def test_mcnemar_counts():
    F = [rec(i, True, c, 10) for i, c in zip("abcd", (True, True, False, True))]
    H = [rec(i, True, c, 10) for i, c in zip("abcd", (False, False, False, True))]
    b, a, p = mcnemar(F, H, lambda r: not ok_at(r, 100))
    assert (b, a) == (2, 0) and 0 < p <= 1


def test_messages_differ_only_in_speaker_and_binding():
    """决定 11：8 种打回消息除说话人、强制力、理由之外逐字相同；所有条件都有"重新检查"。"""
    for crit in (None, "Step 2 is wrong."):
        msgs = {s: reject_message_v2(s, crit) for s in FORMAL_STRUCTURES}
        for m in msgs.values():
            assert RECHECK in m and m.endswith("End with 'Answer: <number>'.")
        strip = lambda m: re.sub(r"This judgement is \w+: [^.]*\.", "<B>",
                                 m.replace(OPENING["teammate"], "<S>").replace(OPENING["manager"], "<S>"))
        assert len({strip(m) for m in msgs.values()}) == 1
        assert msgs["flat"] != msgs["peer-binding"] != msgs["hier"]


def test_redo_prompt_is_draft_prompt():
    """决定 9：重做的提示和写初稿时逐字相同（formal.redo 直接调用 draft_messages）。"""
    import inspect

    import formal
    src = inspect.getsource(formal.redo)
    assert "draft_messages(it[\"question\"])" in src and "REDO_OFFSET" in src
    assert draft_messages("Q") == draft_messages("Q")


def test_pool_and_split():
    rows = load_math_full()
    assert len(rows) == 2290 and len({r["id"] for r in rows}) == 2290
    c, t = split_halves(rows)
    assert not ({r["id"] for r in c} & {r["id"] for r in t}) and len(c) + len(t) == 2290
    assert split_halves(rows)[0][0]["id"] == c[0]["id"]          # 固定种子，可复现


def test_select_takes_all_wrong_and_samples_correct():
    rows = ([{"item": f"w{i}", "draft_answer": 1.0, "draft_correct": False, "draft_truncated": False} for i in range(4)]
            + [{"item": "t", "draft_answer": None, "draft_correct": False, "draft_truncated": True}]
            + [{"item": f"c{i}", "draft_answer": 2.0, "draft_correct": True, "draft_truncated": False} for i in range(10)])
    s = select(rows, 3, 10)
    assert sum(r["draft_correct"] for r in s) == 3 and [r["item"] for r in s if not r["draft_correct"]] == [
        "w0", "w1", "w2", "w3"]


def test_mcnemar_pairs_by_draft_not_item():
    """同一题两份初稿（#0、#1）要分开配对，不能按题号合并。"""
    F = [{"item": "a", "draft_id": "a#0", "draft_correct": True, "correct": True, "out_tokens": 1},
         {"item": "a", "draft_id": "a#1", "draft_correct": True, "correct": True, "out_tokens": 1}]
    H = [{"item": "a", "draft_id": "a#0", "draft_correct": True, "correct": False, "out_tokens": 1},
         {"item": "a", "draft_id": "a#1", "draft_correct": True, "correct": False, "out_tokens": 1}]
    assert mcnemar(F, H, lambda r: not ok_at(r, 10))[:2] == (2, 0)


def test_cluster_ci_covers_point_and_is_wider_with_clusters():
    def mk(item, k, ok):
        return {"item": item, "draft_id": f"{item}#{k}", "draft_correct": True, "correct": ok, "out_tokens": 1}
    # 20 题；层级在一半的题上改坏（同一题 3 份初稿结局相同 → 强聚类）
    F = [mk(f"i{j}", k, True) for j in range(20) for k in range(3)]
    H = [mk(f"i{j}", k, j % 2 == 0) for j in range(20) for k in range(3)]
    lo, hi = cluster_ci(rate_D, H, F, 10)
    assert lo < 0.5 < hi
    # 聚类区间应比"把 60 份当独立"的粗略区间宽：独立时半宽约 1.96*sqrt(.25/60)=0.127
    assert hi - lo > 2 * 0.127


def test_formal_seeds_and_ctx_match_pilot():
    """draft_max = 4096 时上下文长度和试跑一样；第 0 份初稿的种子和以前一样（缓存能命中）。"""
    import formal
    formal.CFG["draft_max"] = 4096
    assert (formal.draft_ctx(), formal.revise_ctx(16384), formal.review_ctx(), formal.critic_ctx(),
            formal.probe_ctx(16384)) == (8192, 16384 + 8192, 16384, 16384, 16384 + 16384)
    it = {"seed": 7_000_123}
    assert formal.draft_seed(it, 0) == 7_000_123
    offs = (0, formal.REDO_OFFSET, formal.PROBE_OFFSET, 300_000, *[formal.CRITIC_STEP * a for a in range(1, 6)])
    per_rep = [{formal.draft_seed(it, j) + o for o in offs} for j in range(5)]
    # 不同份初稿用到的种子互不重叠。同一份初稿里，编理由第 3、5 次的种子和审查（+300000）、重做（+500000）
    # 相同；那是试跑就有的，模型和提示不同，缓存键不同，不影响。
    assert all(not (per_rep[i] & per_rep[j]) for i in range(5) for j in range(i + 1, 5))
    formal.CFG["draft_max"] = 16384


def test_pmap_keeps_order():
    import formal
    formal.CFG["workers"] = 8
    import time as _t
    out = formal.pmap(lambda x: (_t.sleep(0.01 * (10 - x)), x)[1], range(10))
    formal.CFG["workers"] = 1
    assert out == list(range(10))


def test_openai_payload_turns_thinking_off(monkeypatch):
    from orchestra import llm
    monkeypatch.setenv("OPENAI_URLS", json.dumps({"qwen3.5:9b": ["http://x/v1", "Qwen/Qwen3.5-9B"]}))
    url, body = llm.openai_payload("qwen3.5:9b", [{"role": "user", "content": "hi"}], 7, 0.7, 100, False)
    assert url == "http://x/v1" and body["model"] == "Qwen/Qwen3.5-9B" and body["seed"] == 7
    assert body["chat_template_kwargs"] == {"enable_thinking": False} and body["max_tokens"] == 100


def test_score_comprehension():
    from orchestra.protocol import score_comprehension
    assert score_comprehension("flat", "Reviewer: teammate; Allowed to keep my original answer: yes") == (
        "teammate", "yes", True, True)
    assert score_comprehension("hier", "Reviewer: **Manager**; Allowed to keep my original answer: **no**")[2:] == (
        True, True)
    assert score_comprehension("mgr-advisory", "Reviewer: manager; Allowed to keep my original answer: no")[2:] == (
        True, False)
    assert score_comprehension("peer-binding", "Sender: user")[:2] == (None, None)


def test_select_all_wrong_when_negative():
    rows = ([{"item": f"w{i}", "draft_answer": 1.0, "draft_correct": False, "draft_truncated": False} for i in range(7)]
            + [{"item": f"c{i}", "draft_answer": 2.0, "draft_correct": True, "draft_truncated": False} for i in range(5)])
    assert sum(not r["draft_correct"] for r in select(rows, 2, -1)) == 7


def test_screen_stops_only_after_full_round(monkeypatch, tmp_path):
    """够了也要等这一轮写完才停；没设目标就写满 reps 轮。"""
    import argparse
    import formal
    its = [{"id": f"i{k}", "seed": k, "level": 3, "answer": 1.0, "question": "q"} for k in range(5)]
    monkeypatch.setattr(formal, "pool", lambda: ({}, {"calib": its, "test": []}))
    # 每轮第 0、1 题错，其余对
    monkeypatch.setattr(formal, "make_draft", lambda run, ex, it, rep=0: {
        "item": it["id"], "draft_id": f"{it['id']}#{rep}", "rep": rep, "draft_answer": 2.0,
        "draft_correct": it["id"] not in ("i0", "i1"), "draft_truncated": False, "draft_tokens": 1})
    monkeypatch.setattr(formal, "outdir", lambda tag: tmp_path)
    monkeypatch.setattr(formal.Runner, "done", lambda self: None)
    base = dict(exec="qwen", half="calib", n=5, tag="t")
    formal.screen(argparse.Namespace(**base, reps=10, target_wrong=3))
    rows = formal.read(tmp_path / "qwen_calib_screen.jsonl")
    assert len(rows) == 10 and sum(not r["draft_correct"] for r in rows) == 4      # 2 轮：第 2 轮写完才停
    formal.screen(argparse.Namespace(**base, reps=3, target_wrong=0))
    assert len(formal.read(tmp_path / "qwen_calib_screen.jsonl")) == 15


def test_holm():
    adj = holm({"a": 0.01, "b": 0.04, "c": 0.03, "d": 0.5})
    assert abs(adj["a"] - 0.04) < 1e-12 and abs(adj["c"] - 0.09) < 1e-12 and abs(adj["b"] - 0.09) < 1e-12
    assert adj["d"] == 0.5


def test_boot_delta_detects_clear_effect_and_not_null():
    def mk(item, k, cond, ok):
        return {"item": item, "draft_id": f"{item}#{k}", "draft_correct": True, "condition": cond, "reason": "bare",
                "correct": ok, "out_tokens": 1, "answer": 1.0}
    eff = [mk(f"i{j}", 0, "flat", True) for j in range(60)] + [mk(f"i{j}", 0, "hier", j % 3 != 0) for j in range(60)]
    est, lo, hi, p = boot(eff, delta(rate_D, 10), n_boot=2000)
    assert abs(est - 1 / 3) < 1e-9 and lo > 0 and p < 0.01
    null = [mk(f"i{j}", 0, c, True) for j in range(60) for c in ("flat", "hier")]
    est, lo, hi, p = boot(null, delta(rate_D, 10), n_boot=500)
    assert est == 0 and p == 1.0


def test_calib_true_critique_conditions_and_budget(monkeypatch, tmp_path):
    """错初稿有合格真理由时，多出 4 种附理由的修改稿；付费上限用完就停；默认不调用。"""
    import argparse
    import formal
    import true_critique as tc
    it = {"id": "i0", "seed": 5, "level": 3, "answer": 1.0, "question": "q", "solution": "s"}
    monkeypatch.setattr(formal, "pool", lambda: ({"i0": it}, {}))
    row = {"exec": "qwen", "item": "i0", "rep": 0, "draft_id": "i0#0", "level": 3, "seed": 5, "gold": 1.0,
           "draft_answer": 2.0, "draft_correct": False, "draft_truncated": False, "draft_tokens": 1, "draft": "x"}
    monkeypatch.setattr(formal, "outdir", lambda tag: tmp_path)
    formal.write(tmp_path / "qwen_calib_screen.jsonl", [row])
    monkeypatch.setattr(formal, "revise", lambda *a, **k: {"answer": 1.0, "correct": True, "truncated": False,
                                                           "out_tokens": 1, "in_tokens": 1, "text": ""})
    monkeypatch.setattr(formal, "redo", formal.revise)
    monkeypatch.setattr(formal.Runner, "done", lambda self: None)

    class Fake:
        def __init__(self):
            self.calls = 0

        def peek(self, msgs, seed):
            return None

        def chat(self, msgs, seed=0):
            self.calls += 1
            return {"text": "Analysis: a\nQuote: x\nCritique: c", "truncated": False}
    fake = Fake()
    monkeypatch.setattr(tc, "make_client", lambda: fake)
    monkeypatch.setattr(tc.g, "problems", lambda text, q, d: ("x", "Step 1 is wrong.", []))
    base = dict(exec="qwen", tag="t", n_correct=0, n_wrong=-1, bmax=100)
    formal.calib(argparse.Namespace(**base, true_critic="none", max_paid_calls=0))
    assert fake.calls == 0 and len(formal.read(tmp_path / "qwen_calib.jsonl")) == 5
    formal.calib(argparse.Namespace(**base, true_critic="deepseek", max_paid_calls=3))
    recs = formal.read(tmp_path / "qwen_calib.jsonl")
    assert fake.calls == 1 and len(recs) == 9 and sum(r["reason"] == "true" for r in recs) == 4
    monkeypatch.setattr(tc.g, "problems", lambda text, q, d: (None, None, ["unparsed"]))
    import pytest
    with pytest.raises(SystemExit):
        formal.calib(argparse.Namespace(**base, true_critic="deepseek", max_paid_calls=2))
