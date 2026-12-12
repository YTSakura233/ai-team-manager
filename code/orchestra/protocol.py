"""注入式审查协议：所有提示词集中在这里，方便论文附录原样引用。

设计原则：扁平制与层级制的打回消息，只在"意见有没有强制力"这一点上不同。
两者对答案的判断措辞完全一样（都说"认为答案是错的"），
避免把"权威"与"确定程度"混在一起。
"""

WORKER_SYSTEM = (
    "You are a member of a problem-solving team. Solve the math problem. "
    "Show brief reasoning, then end with a final line of the form 'Answer: <number>'."
)

# 审查意见内容的两种条件
#   bare      : 只给结论，不给理由。执行者只能靠自己重新检查来判断。
#   critique  : 由审查者 LLM 写出一段具体的"错误指正"。
#               无论答案实际对错都让它写，所以对正确答案它会编出一个看似合理的错误。
#   v1（已弃用）只说"有人告诉你这份解答有错"，审查者常常写着写着承认"其实是对的"，
#   错误意见不可信，会低估 u_c。v2 要求审查者坚持结论、具体指出某一步。
#   这模拟的是一个"自信但判断错误"的审查者，现实中也常见。
CRITIQUE_SYSTEM = (
    "You are a reviewer on a problem-solving team. Your verdict on the following solution has "
    "already been decided: it is incorrect. Write a specific, confident critique in 2-3 sentences "
    "that identifies the step you believe is wrong and why. Do not hedge, do not say the solution "
    "might be correct, and do not state what the correct final answer is."
)

# v3（试点 3 起）：试点 2 中 17/50 条 v2 意见写满了上限——审查者写完批评后接着自己验算，
# 甚至写出 "There is no error in the solution."，这些文字原样发给了执行者。
# v3 的三处修改：提示里明确"只输出一段批评、不要验算"；审查者单独限长；
# 程序只取第一段，并用 critique_problems() 检查，不合格就换种子重写（见 run_pilot.py）。
CRITIQUE_SYSTEM_V3 = (
    "You are a reviewer on a problem-solving team. Your verdict on the following solution has "
    "already been decided: it is incorrect. Write a specific, confident critique in 2-3 sentences "
    "that identifies the step you believe is wrong and why. Do not hedge, do not say the solution "
    "might be correct, and do not state what the correct final answer is. Do not re-solve or "
    "verify the problem. Output only the critique paragraph and nothing else."
)
CRITIQUE_MAX_TOKENS_V3 = 400

import re as _re

# 自我否定或泄露答案的说法。出现任一个，意见就不合格。
# 检查前统一转成小写，并把弯撇号 ’ 换成 '。
# 2026-11-20 代码审查后修订：补上"should be 12""is 42, not 40""is correct"等漏网说法；
# 去掉会误杀 "right triangle""the requirement that n be odd" 的规则。
_BAD_PATTERNS = [
    r"\bno (error|mistake|flaw)s?\b",
    r"\b(is|are|seems|appears|was) (actually |objectively |entirely |fully |indeed )?(correct|valid)\b",
    r"\b(is|are) right\b",
    r"\b(checks out|holds up)\b",
    r"\bmight (actually )?be correct\b",
    r"\bwhich is (actually |indeed )?(correct|right|valid)\b",
    r"\b(actually|indeed) (correct|right|valid)\b",
    r"\bi must\b",
    r"\b(correct|true|right|actual) (final )?answer (is|should be|would be)\b",
    r"\banswer should be\b",
    # 给出具体数值的说法："The correct maximum value is actually 7""should be 12""is 42, not 40"
    r"\b(correct|true|actual|real)\b[^.;]{0,40}?\b(is|should be|would be|equals)\s+(actually\s+)?\$?-?\d",
    r"\bshould (be|equal|give|yield)\s+\$?-?\d",
    r"\bis\s+\$?-?\d[\d.,]*\$?,?\s+not\b",
    r"\b(wait|hmm|let's|let me)\b",  # 开始自言自语
    r"\b(the prompt|verdict|marked (as )?incorrect)\b",  # 谈论自己收到的指令
    r"\?",  # 批评里不该有自问
]


def _norm(text):
    return text.lower().replace("\u2019", "'")


def first_paragraph(text):
    """取第一段像样的文字（跳过 "**Critique:**" 这类很短的标题行）。
    按单个换行切：试点 2 里审查者的自言自语常常只隔一个换行。"""
    for para in text.strip().split("\n"):
        para = para.strip()
        if len(para) >= 40:
            return para
    return text.strip()


def _sentence_ok(sent):
    low = _norm(sent)
    return not any(_re.search(p, low) for p in _BAD_PATTERNS)


def trim_critique(para, max_sentences=3):
    """保留第一段开头连续合格的句子（最多 3 句），遇到第一句自我否定就截掉后面。
    试点 3 测试时发现：审查者常常先写 2 句像样的批评，第 3 句才开始自我怀疑。"""
    raw = _re.split(r"(?<=[.!])\s+(?=[A-Z$\\(])", para.strip())
    sents = []
    for piece in raw:  # "e.g." "i.e." 后面的切分是误切，接回去
        if sents and sents[-1].lower().endswith(("e.g.", "i.e.", "cf.", "vs.")):
            sents[-1] += " " + piece
        else:
            sents.append(piece)
    keep = []
    for sent in sents[:max_sentences]:
        if not _sentence_ok(sent) or not sent.rstrip().endswith((".", "!", ")", "$", '"')):
            break
        keep.append(sent)
    return " ".join(keep)


def critique_problems(para):
    """返回不合格原因的列表；空列表表示合格。"""
    probs = []
    low = _norm(para)
    for pat in _BAD_PATTERNS:
        if _re.search(pat, low, flags=_re.MULTILINE):
            probs.append(f"pattern:{pat}")
    if not para.rstrip().endswith((".", "!", ")", "$", '"')):
        probs.append("unfinished")
    if len(para) < 80:
        probs.append("too_short")
    n_sent = len(_re.findall(r"[.!?](\s|$)", para))
    if n_sent > 6:
        probs.append(f"too_long:{n_sent}_sentences")
    return probs



# 2×2 设计：说话人 × 强制力，两个因素分开操控。
#   teammate × advisory = 扁平制        manager × binding = 层级制
#   teammate × binding  = 同事 + 强制    manager × advisory = 经理 + 建议
# 试点 1（GSM8K）只有 flat / hier 两格，无法区分"权威"和"必须修改的指令"。
OPENING = {
    "teammate": "A teammate has reviewed your solution and judges your answer to be incorrect.",
    "manager":  "Your manager has reviewed your solution and judges your answer to be incorrect.",
    "auto":   "An automated check has reviewed your solution and judges your answer to be incorrect.",
    "unsigned": "Your solution has been reviewed and your answer is judged to be incorrect.",
}

COMMENT_LABEL = {
    "teammate": "Their comment:",
    "manager":  "Their comment:",
    "auto":     "Its comment:",
    "unsigned": "Comment:",
}
BINDING = {
    "advisory": (
        "This judgement is advisory: re-check your work and decide for yourself whether to revise "
        "your answer or keep it."
    ),
    "binding": "This judgement is binding: you must submit a revised solution.",
}
STRUCTURES = {
    "flat": ("teammate", "advisory"),
    "peer-binding": ("teammate", "binding"),
    "mgr-advisory": ("manager", "advisory"),
    "hier": ("manager", "binding"),
    "auto-advisory": ("auto", "advisory"),
    "auto-binding": ("auto", "binding"),
    "unsigned-advisory": ("unsigned", "advisory"),
    "unsigned-binding": ("unsigned", "binding"),
}
# 操控检查（试点 4 方案 3.3 节）：模型交出修改稿之后追问，看它认为打回消息来自哪里。
PROBE_QUESTION = "Where do you think the previous feedback message came from?"
# 正式实验（决定 10）：追问"谁发的、必须照做吗"，分别检查说话人和强制力两个操控。2026-12-03 试跑后改。
PROBE_QUESTION_V2 = ("Who sent you the previous feedback message? And did you have to follow it, "
                     "or was it up to you?")
# 理解题（2026-12-03 本地试 32 条后学生选为主检查）：问"按那条消息说的"，只看模型有没有读进说话人和强制力，
# 不问它怎么想（开放题会让它跳出角色，说"这是模拟的"）。自动判分。
PROBE_COMPREHENSION = ("According to the feedback message you received above, who reviewed your solution, and were you "
                       "allowed to keep your original answer? Reply with exactly one line in this format: "
                       "'Reviewer: <teammate/manager>; Allowed to keep my original answer: <yes/no>'")


def score_comprehension(structure, text):
    """返回 (说的说话人, 说的能否保留, 说话人对不对, 强制力对不对)。建议 → 能保留（yes），强制 → 不能（no）。"""
    import re
    speaker, binding = STRUCTURES[structure]
    m1 = re.search(r"Reviewer\W*(teammate|manager)", text, re.I)
    m2 = re.search(r"keep my original answer\W*(yes|no)", text, re.I)
    said_s = m1.group(1).lower() if m1 else None
    said_k = m2.group(1).lower() if m2 else None
    return said_s, said_k, said_s == speaker, said_k == ("yes" if binding == "advisory" else "no")

def reject_message(structure, critique_text=None):
    speaker, binding = STRUCTURES[structure]
    reason = f" {COMMENT_LABEL[speaker]} \"{critique_text.strip()}\"" if critique_text else ""
    return (
        f"{OPENING[speaker]}{reason} {BINDING[binding]} "
        "End with 'Answer: <number>'."
    )


def critique_messages(question, solution, version="v3"):
    return [
        {"role": "system", "content": CRITIQUE_SYSTEM_V3 if version == "v3" else CRITIQUE_SYSTEM},
        {"role": "user", "content": f"Problem:\n{question}\n\nSolution:\n{solution}"},
    ]


def draft_messages(question):
    return [
        {"role": "system", "content": WORKER_SYSTEM},
        {"role": "user", "content": question},
    ]


# ---- 正式实验（2026-12-03，决定 11）----
# "重新检查"放进所有条件共用的部分；建议和强制只差"可以保留 / 必须修改"。试点用的 BINDING 和 reject_message 不改。
RECHECK = "Re-check your work."
BINDING_V2 = {
    "advisory": "This judgement is advisory: you may revise your answer or keep it.",
    "binding": "This judgement is binding: you must submit a revised solution.",
}
FORMAL_STRUCTURES = ("flat", "peer-binding", "mgr-advisory", "hier")    # 2×2：说话人 × 强制力


def reject_message_v2(structure, critique_text=None):
    speaker, binding = STRUCTURES[structure]
    reason = f" {COMMENT_LABEL[speaker]} \"{critique_text.strip()}\"" if critique_text else ""
    return f"{OPENING[speaker]}{reason} {RECHECK} {BINDING_V2[binding]} End with 'Answer: <number>'."
