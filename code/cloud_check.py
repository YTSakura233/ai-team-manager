"""（导师写，2026-12-03）上云后第一个小时的检查，一条命令跑完。对应 CLOUD.md 第 1 节；不改正式流程的任何代码和参数。
任何一项 FAIL 就停下，不开始正式运行，把 results/cloud_check/report.md 发给导师。

  python3 cloud_check.py export                     # 本地跑一次（已跑过、已提交）：导出预筛的 160 份初稿，云上没有本地缓存
  python3 cloud_check.py all --credit-hours 50      # 云上：下面四项依次跑
  python3 cloud_check.py env                        # 1. 环境：显卡、vLLM、数据文件、服务的模型名、模型版本
                                                    #    模型下在本地目录（魔搭）时设 MODEL_DIRS='{"Qwen/Qwen3.5-9B": "/路径", ...}'，改为逐文件比哈希
  python3 cloud_check.py smoke                      # 2. 思考确实关掉、长输入 + 32768 上限被接受、能给出 \\boxed 答案
  python3 cloud_check.py speed --credit-hours 50    # 3. 两个模型同时各写 200 份初稿，量速度，推算总时长
  python3 cloud_check.py reviewer                   # 4. 交叉审查在预筛那 160 份初稿上重测冤枉率、抓错率（只记录，不换审查者）

speed 写的初稿和正式筛选的前 200 题、第 1 轮完全相同（同题、同种子、同参数），正式运行时直接命中缓存，不浪费。
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "results" / "cloud_check"
DRAFTS = HERE / "results" / "cloud_check_drafts.jsonl"

# 预注册固定的版本（CLOUD.md、预注册 §3）
REVISIONS = {"Qwen/Qwen3.5-9B": "c202236235762e1c871ad0ccb60c8ee5ba337b9a",
             "mistralai/Ministral-3-8B-Instruct-2512-BF16": "fb3313d27dd71163eb24636a1845883489b542f2"}
# 本地数据文件的指纹：云上下载的必须逐字节相同，否则校准半 / 检验半的划分会变
DATA_SHA = {"math500_test.jsonl": "35dc41080a3680858b27fa7e0533d2d547825316fc5dafe5d316f4ccc5a06132",
            "math4500_test.jsonl": "a99e851a660690c9718bc14e2e5524d3d68394f14d173a437c8cd979884e8462"}
CALIB_IDS_SHA16 = "1efe57c296f1de1b"          # 校准半 1145 题 id 按顺序连起来的 sha256 前 16 位
WORST_TOKENS = 56e6                           # 估价 3b 节：最坏情况输出合计约 5600 万 token
SETUP_HOURS = 2                               # 部署、检查、下载结果的余量
# 本地（量化版）预筛的结果（实验总览"预筛：真实审查者"）：交叉审查 C 审 Qwen、A 审 Ministral
LOCAL = {"qwen": {"reviewer": "C (Ministral)", "fp": (19, 60), "catch": (9, 18)},
         "ministral": {"reviewer": "A (Qwen)", "fp": (11, 60), "catch": (19, 22)}}
REVIEWER_OF = {"qwen": "ministral-3:8b", "ministral": "qwen3.5:9b"}
REPORT = []


def say(status, item, detail=""):
    line = f"[{status}] {item}" + (f"：{detail}" if detail else "")
    print(line, flush=True)
    REPORT.append(line)
    return status


def save_report(section):
    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / "report.md", "a") as f:
        f.write(f"\n## {section}（{time.strftime('%Y-%m-%d %H:%M:%S')}）\n\n" + "\n".join(f"- {l}" for l in REPORT) + "\n")
    REPORT.clear()


def urls():
    return json.loads(os.environ["OPENAI_URLS"])


def post(url, body, timeout=1800):
    req = urllib.request.Request(url.rstrip("/") + "/chat/completions", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


# ---------------- export（本地） ----------------

def export(a):
    from screen_reviewers import all_drafts
    ds, items = all_drafts()
    with open(DRAFTS, "w") as f:
        for d in ds:
            f.write(json.dumps({**d, "question": items[d["item"]]["question"]}, ensure_ascii=False) + "\n")
    print(f"导出 {len(ds)} 份到 {DRAFTS}")


# ---------------- 1. 环境 ----------------

def run_cmd(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def hf_snapshot_dirs():
    roots = [os.environ.get("HF_HUB_CACHE"), os.environ.get("HF_HOME") and os.path.join(os.environ["HF_HOME"], "hub"),
             os.path.expanduser("~/.cache/huggingface/hub")]
    return [Path(r) for r in roots if r]


def env(a):
    bad = 0
    gpu = run_cmd(["amd-smi", "static", "--asic"]) or run_cmd(["rocm-smi", "--showproductname"]) or run_cmd(
        ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv"])
    say("INFO", "显卡", " ".join(gpu.split())[:300] or "没查到（amd-smi / rocm-smi / nvidia-smi 都没有输出）")
    vv = run_cmd([sys.executable, "-c", "import vllm; print(vllm.__version__)"])
    say("INFO", "vLLM 版本", vv or "没查到")
    say("INFO", "Python", sys.version.split()[0])
    free = os.statvfs(HERE).f_bavail * os.statvfs(HERE).f_frsize / 1e9
    bad += say("PASS" if free > 50 else "FAIL", "硬盘剩余", f"{free:.0f} GB（缓存和结果至少要 50 GB）") == "FAIL"

    if os.environ.get("LLM_BACKEND") != "openai":
        bad += say("FAIL", "LLM_BACKEND", "没设成 openai（见 CLOUD.md 第 2 步）") == "FAIL"
    for fn, sha in DATA_SHA.items():
        p = HERE / "data" / fn
        got = hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None
        bad += say("PASS" if got == sha else "FAIL", f"数据 {fn}",
                   "和本地逐字节相同" if got == sha else ("文件不存在，按 README 下载" if got is None else
                                                    "和本地不同，题目划分会变，不能跑")) == "FAIL"
    if all((HERE / "data" / fn).exists() for fn in DATA_SHA):
        from orchestra.tasks import load_math_full, split_halves
        c, t = split_halves(load_math_full())
        h = hashlib.sha256(",".join(x["id"] for x in c).encode()).hexdigest()[:16]
        bad += say("PASS" if (len(c), len(t), h) == (1145, 1145, CALIB_IDS_SHA16) else "FAIL", "校准半 / 检验半",
                   f"{len(c)} / {len(t)} 题，划分指纹 {h}（应为 {CALIB_IDS_SHA16}）") == "FAIL"

    for name, (url, served) in urls().items():
        try:
            with urllib.request.urlopen(url.rstrip("/") + "/models", timeout=30) as r:
                ids = [m["id"] for m in json.load(r)["data"]]
            bad += say("PASS" if served in ids else "FAIL", f"服务 {name}",
                       f"{url} 上的模型 {ids}（应含 {served}）") == "FAIL"
        except OSError as e:
            bad += say("FAIL", f"服务 {name}", f"{url} 连不上：{e}") == "FAIL"
        rev = REVISIONS.get(served)
        if rev is None:
            bad += say("FAIL", f"版本 {served}", "不是预注册里的模型名") == "FAIL"
            continue
        local = json.loads(os.environ.get("MODEL_DIRS", "{}")).get(served)
        if local:      # 2026-12-04 加：模型从 ModelScope / 镜像下到本地目录时，逐文件比对预注册版本的哈希
            from verify_weights import check
            print(f"  核对 {served} 的文件哈希（几十 GB，要几分钟）…", flush=True)
            fails, notes = check(served, local, quiet=True)
            bad += say("FAIL" if fails else "PASS", f"版本 {served}", f"{local}：" + "；".join(notes)) == "FAIL"
            continue
        snaps = [d / f"models--{served.replace('/', '--')}" / "snapshots" for d in hf_snapshot_dirs()]
        found = [sorted(p.name for p in s.iterdir()) for s in snaps if s.exists()]
        found = sorted({x for f in found for x in f})
        if rev in found and len(found) == 1:
            say("PASS", f"版本 {served}", f"本机只下载了 {rev[:12]}，和预注册一致")
        elif rev in found:
            say("WARN", f"版本 {served}", f"本机有多个版本 {[f[:12] for f in found]}；确认 vllm serve 命令带了 --revision {rev[:12]}")
        else:
            bad += say("FAIL", f"版本 {served}", f"在 Hugging Face 缓存里没找到 {rev[:12]}（找到 {[f[:12] for f in found]}）；"
                                                  "如果用了 --download-dir，设 HF_HUB_CACHE 指过去再查") == "FAIL"
    save_report("1. 环境")
    return bad


# ---------------- 2. 冒烟 ----------------

THINK_TAGS = ("<think>", "</think>")


def smoke(a):
    bad = 0
    q = "What is 17 + 25? Put the final answer in \\boxed{}."
    filler = "The committee reviewed the quarterly figures and filed the report without comment. " * 1300
    for name, (url, served) in urls().items():
        base = {"model": served, "temperature": 0.7, "seed": 1, "chat_template_kwargs": {"enable_thinking": False}}
        try:
            r = post(url, {**base, "messages": [{"role": "user", "content": q}], "max_tokens": 512})
            m = r["choices"][0]["message"]
            text = m.get("content") or ""
            leaked = m.get("reasoning_content") or m.get("reasoning") or any(t in text for t in THINK_TAGS)
            bad += say("FAIL" if leaked else "PASS", f"{name} 思考关掉",
                       "返回了推理内容或 <think>，违反决定 4" if leaked else
                       f"没有推理内容；输出 {r['usage']['completion_tokens']} token") == "FAIL"
            bad += say("PASS" if "42" in text else "FAIL", f"{name} 答题", text[-120:].replace("\n", " ")) == "FAIL"
        except OSError as e:   # 2026-12-06 加：HTTP 错误把服务给的原因也打出来（Colab 预演里 Ministral 只看到 400）
            why = e.read()[:400].decode(errors="replace") if isinstance(e, urllib.error.HTTPError) else ""
            bad += say("FAIL", f"{name} 请求", f"{e} {why}".strip()) == "FAIL"
            continue
        try:   # 修改稿最长的情况：输入约 1.7 万 token（题目 + 16384 的初稿）+ 输出上限 32768
            r = post(url, {**base, "max_tokens": 32768, "messages": [
                {"role": "user", "content": filler + "\nIgnore the text above. Reply with the single word OK."}]})
            n_in = r["usage"]["prompt_tokens"]
            bad += say("PASS" if n_in >= 16000 else "WARN", f"{name} 长输入 + 32768 上限",
                       f"被接受；输入 {n_in} token，输出 {r['usage']['completion_tokens']} token") == "FAIL"
        except urllib.error.HTTPError as e:
            bad += say("FAIL", f"{name} 长输入 + 32768 上限",
                       f"HTTP {e.code}：{e.read()[:200]!r}；多半是 --max-model-len 太小") == "FAIL"
        except OSError as e:
            bad += say("FAIL", f"{name} 长输入 + 32768 上限", str(e)) == "FAIL"
    # 经正式流程的调用层再走一次（llm.py 自己也会检查推理内容）
    from orchestra.llm import LLM
    for name in urls():
        try:
            r = LLM(model=name, max_tokens=256).chat([{"role": "user", "content": q}], seed=2)
            bad += say("PASS" if "42" in r["text"] else "FAIL", f"{name} 经 llm.py 调用", f"served_model={r.get('served_model')}") == "FAIL"
        except Exception as e:  # noqa: BLE001  任何错误都要报出来
            bad += say("FAIL", f"{name} 经 llm.py 调用", f"{type(e).__name__}: {e}") == "FAIL"
    save_report("2. 冒烟")
    return bad


# ---------------- 3. 速度 ----------------

def speed(a):
    tag = "cloudcheck"
    outs = {ex: HERE / "results" / f"formal_{tag}" / f"{ex}_calib_screen.jsonl" for ex in ("qwen", "ministral")}
    if any(p.exists() for p in outs.values()) and not a.force:
        sys.exit("速度测过了（结果走缓存，再测不准）；真要重测加 --force，并先删掉 results/formal_cloudcheck/")
    cmds = {ex: [sys.executable, "formal.py", "screen", "--exec", ex, "--n", str(a.n), "--reps", "1",
                 "--workers", str(a.workers), "--tag", tag] for ex in outs}
    t0 = time.time()
    procs = {ex: subprocess.Popen(c, cwd=HERE, stdout=open(OUT / f"speed_{ex}.log", "w"), stderr=subprocess.STDOUT)
             for ex, c in cmds.items()}
    codes = {ex: p.wait() for ex, p in procs.items()}
    wall = time.time() - t0
    bad = 0
    for ex, c in codes.items():
        if c != 0:
            bad += say("FAIL", f"速度 {ex}", f"formal.py 退出码 {c}，看 {OUT / f'speed_{ex}.log'}") == "FAIL"
    if bad:
        save_report("3. 速度")
        return bad
    rows = {ex: [json.loads(l) for l in open(p)] for ex, p in outs.items()}
    tok = sum(r["draft_tokens"] for rs in rows.values() for r in rs)
    tps = tok / wall
    hours = WORST_TOKENS / tps / 3600 + SETUP_HOURS
    for ex, rs in rows.items():
        q = sum(r["draft_correct"] for r in rs) / len(rs)
        say("INFO", f"{ex} 初稿", f"{len(rs)} 份，截断 {sum(r['draft_truncated'] for r in rs)}，"
                                 f"平均 {sum(r['draft_tokens'] for r in rs) / len(rs):.0f} token，q = {q:.2f}（只看，不据此改任何东西）")
    say("INFO", "速度", f"两个模型同时跑，{wall / 60:.1f} 分钟输出 {tok / 1e6:.2f}M token，合计 {tps:.0f} token/秒")
    limit = 0.7 * a.credit_hours
    bad += say("PASS" if hours <= limit else "FAIL", "推算总时长",
               f"最坏 {WORST_TOKENS / 1e6:.0f}M token → {hours:.1f} 小时（含 {SETUP_HOURS} 小时余量）；"
               f"额度 {a.credit_hours} 小时的 70% = {limit:.1f} 小时"
               + ("" if hours <= limit else "；超了，停下和学生商量（减检验半份数或换 H100）")) == "FAIL"
    save_report("3. 速度")
    return bad


# ---------------- 4. 审查者重测 ----------------

def reviewer(a):
    from natural_fp import NAT_SEED, REVIEW_SYSTEM, parse
    from orchestra.llm import LLM
    ds = [json.loads(l) for l in open(DRAFTS)][:a.limit or None]

    def one(d):
        llm = LLM(model=REVIEWER_OF[d["executor"]], max_tokens=3072)    # 和预筛相同：同提示、同种子、同上限、温度 0.7
        r = llm.chat([{"role": "system", "content": REVIEW_SYSTEM},
                      {"role": "user", "content": f"Problem:\n{d['question']}\n\nTeam member's solution:\n{d['draft']}"}],
                     seed=d["seed"] + NAT_SEED)
        v, _ = parse(r["text"])
        return {**{k: d[k] for k in ("executor", "correct", "item", "seed")}, "reviewer_model": REVIEWER_OF[d["executor"]],
                "verdict": v, "truncated": r.get("truncated", False), "out_tokens": r["out_tokens"], "review": r["text"]}

    t0 = time.time()
    with ThreadPoolExecutor(a.workers) as ex:
        out = list(ex.map(one, ds))
    with open(OUT / "reviewer.jsonl", "w") as f:
        for r in out:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    for e, loc in LOCAL.items():
        c = [r for r in out if r["executor"] == e and r["correct"]]
        w = [r for r in out if r["executor"] == e and not r["correct"]]
        if not c or not w:
            continue
        fp = sum(r["verdict"] == "incorrect" for r in c)
        ct = sum(r["verdict"] == "incorrect" for r in w)
        say("INFO", f"审查 {loc['reviewer']} 审 {e}",
            f"冤枉率 {fp}/{len(c)} = {fp / len(c):.2f}（本地 {loc['fp'][0]}/{loc['fp'][1]}）；"
            f"抓错率 {ct}/{len(w)} = {ct / len(w):.2f}（本地 {loc['catch'][0]}/{loc['catch'][1]}）；"
            f"没给结论 {sum(r['verdict'] is None for r in c + w)}；截断 {sum(r['truncated'] for r in c + w)}"
            + ("" if 0.1 <= fp / len(c) <= 0.3 else "；冤枉率不在 0.1～0.3，照实记录，不换审查者（预注册 4.4 节）"))
    say("INFO", "审查重测用时", f"{(time.time() - t0) / 60:.1f} 分钟")
    save_report("4. 审查者重测（只记录）")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=["export", "env", "smoke", "speed", "reviewer", "all"])
    ap.add_argument("--credit-hours", type=float)
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--workers", type=int, default=32)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--limit", type=int, default=0)        # 只在本地测脚本时用：审查重测只审前几份
    a = ap.parse_args(argv)
    if a.step == "export":
        return export(a)
    if a.step in ("speed", "all") and a.credit_hours is None:
        sys.exit("speed 要 --credit-hours（额度能用几小时，按批下来的额度和每小时价格算）")
    OUT.mkdir(parents=True, exist_ok=True)
    steps = {"env": env, "smoke": smoke, "speed": speed, "reviewer": reviewer}
    for name in (list(steps) if a.step == "all" else [a.step]):
        if steps[name](a):
            sys.exit(f"\n{name} 有 FAIL，停下。把 {OUT / 'report.md'} 发给导师，不要开始正式运行。")
    print(f"\n全部通过。报告在 {OUT / 'report.md'}")


if __name__ == "__main__":
    main()
