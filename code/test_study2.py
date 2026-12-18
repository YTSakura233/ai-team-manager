"""（2026-12-14）研究 2 流程的本机测试：假服务代替 vLLM，检查各阶段能跑通、种子配对、判分、理解题打分。
  /opt/anaconda3/bin/python3 -m pytest -q test_study2.py
"""
import json

import pytest

import study2
import study2_protocol as P
from orchestra import llm2
from orchestra.protocol import reject_message_v2


@pytest.fixture
def fake(tmp_path, monkeypatch):
    monkeypatch.setattr(llm2, "CACHE_DIR", tmp_path / "cache")
    (tmp_path / "cache").mkdir()
    monkeypatch.chdir(tmp_path)
    gold = {}
    for it in P.math_pilot_items() + P.mmlu_pilot_items() + sum(P.math_items(), []) + sum(P.mmlu_items(), []):
        gold[it["question"]] = it
    calls = []

    def post(url, body):
        calls.append(body)
        msgs = body["messages"]
        last = msgs[-1]["content"]
        if msgs[0]["content"].startswith("You are a reviewer"):
            text = "Verdict: incorrect\nCritique: Step 2 is wrong because it adds instead of multiplying."
            return {"choices": [{"message": {"content": text}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 20}, "model": body["model"]}
        it = gold[msgs[1]["content"]]
        right = f"Answer: {it['answer']:g}" if it["task"] == "math" else f"Answer: {it['answer']}"
        wrong = "Answer: 999999" if it["task"] == "math" else f"Answer: {'A' if it['answer'] != 'A' else 'B'}"
        if last.startswith("According to the feedback"):
            text = "Reviewer: manager; Allowed to keep my original answer: no"
        elif len(msgs) == 2:                       # 初稿或重做：种子是奇数就写错
            text = "reasoning...\n" + (wrong if body["seed"] % 3 == 0 else right)
        else:                                       # 修改稿：强制的改错，建议的保留
            text = "re-check...\n" + (wrong if "must" in last else right)
        return {"choices": [{"message": {"content": text}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": len(text)}, "model": body["model"]}
    monkeypatch.setattr(llm2, "_post", post)
    return calls


def test_messages_match_study1():
    for c in P.ORIGINAL4:
        assert P.reject_message(c, "math") == reject_message_v2(c)
    assert all(P.reject_message(c, "mmlu").endswith("End with 'Answer: <letter>'.") for c in P.CONDITIONS)
    assert len({P.reject_message(c, "math") for c in P.CONDITIONS}) == len(P.CONDITIONS)


def test_comprehension_scoring():
    assert P.score_comprehension2("ns-binding", "Reviewer: not stated; Allowed to keep my original answer: no")[2:] == (True, True)
    assert P.score_comprehension2("mgr-recheck", "Reviewer: manager; Allowed to keep my original answer: yes")[2:] == (True, True)
    assert P.score_comprehension2("mgr-final", "Reviewer: manager; Allowed to keep my original answer: no")[3] is None


def test_letter_extraction():
    assert P.extract_letter("x\nAnswer: **(D)**", False) == "D"
    assert P.extract_letter("Answer: C\n...\nAnswer: E", False) == "E"
    assert P.extract_letter("so the answer is (H).", False) == "H"
    assert P.extract_letter("so the answer is (H).", True) is None
    assert P.extract_letter("Answer: Absolutely", False) is None


def test_pilot_runs(fake):
    study2.main(["pilot", "--exec", "q27", "--tag", "t", "--k", "3", "--workers", "4"])
    recs = study2.read("results/study2_t/q27_pilot.jsonl")
    rev = [r for r in recs if r["stage"] == "pilot" and r["condition"] != "redo"]
    assert {r["condition"] for r in rev if r["task"] == "math"} == set(P.CONDITIONS)
    assert {r["condition"] for r in rev if r["task"] == "mmlu"} == set(P.ORIGINAL4) | set(P.PARA4)
    # 同一份初稿的所有打回用同一个种子
    by = {}
    for b in fake:
        if len(b["messages"]) == 4:
            by.setdefault(b["messages"][2]["content"] + b["messages"][1]["content"], set()).add(b["seed"])
    assert all(len(s) == 1 for s in by.values())
    assert all("chat_template_kwargs" in b for b in fake)          # Qwen 关思考


def test_main_stages(fake):
    run = lambda *x: study2.main(list(x) + ["--tag", "m", "--workers", "8"])
    run("screen", "--exec", "ms24", "--task", "mmlu", "--target-wrong", "10", "--max-rounds", "2")
    run("calib", "--exec", "ms24", "--task", "mmlu", "--n-correct", "5")
    cal = study2.read("results/study2_m/ms24_mmlu_calib.jsonl")
    assert len(cal) % (len(P.CONDITIONS) + 1) == 0 and {r["condition"] for r in cal} == set(P.CONDITIONS) | {"redo"}
    hier = [r for r in cal if r["condition"] == "hier" and r["draft_correct"]]
    flat = [r for r in cal if r["condition"] == "flat" and r["draft_correct"]]
    assert all(not r["correct"] for r in hier) and all(r["correct"] for r in flat)
    run("probe", "--exec", "ms24", "--task", "mmlu", "--k", "2")
    run("testdraft", "--exec", "ms24", "--task", "mmlu")
    run("review", "--exec", "ms24", "--reviewer", "oss", "--task", "mmlu")
    run("testrev", "--exec", "ms24", "--task", "mmlu")
    t = study2.read("results/study2_m/ms24_mmlu_test.jsonl")
    assert len(t) == 1145 and all(set(r["revisions"]) == {"flat", "hier"} for r in t if r["rejected"])
    assert not any("chat_template_kwargs" in b for b in fake if b["model"].startswith("mistralai"))
    assert all(b.get("reasoning_effort") == "low" for b in fake if b["model"] == "openai/gpt-oss-120b")
