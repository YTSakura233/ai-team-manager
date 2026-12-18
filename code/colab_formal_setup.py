"""（2026-12-08）Colab G4 上的正式实验：开机准备，在云上执行（本机用 colab_formal.sh 驱动）。

可以重复执行（机器断了换一台、或同一台再跑一次都行）：
  解包代码 → 按顺序解包 /content/in_*.tar.gz（测速缓存、之前同步回来的缓存和结果）→ 装 vLLM（卸掉冲突的 torchaudio）
  → 按预注册 revision 下两个模型 → 服务没起就起（Qwen 8001、Ministral 8002、转发层 8012）
  → 写 DeepSeek key（/content/dsk.env → code/.env，权限 600，上传的那份删掉）→ cloud_check.py env + smoke
  → 全过才在后台起 colab_formal_run.sh（已经在跑或已经跑完就不再起）。
"""
import glob
import os
import shutil
import subprocess
import sys
import time
import urllib.request

C = "/content/code"
MODELS = [("Qwen/Qwen3.5-9B", "c202236235762e1c871ad0ccb60c8ee5ba337b9a", 8001),
          ("mistralai/Ministral-3-8B-Instruct-2512-BF16", "fb3313d27dd71163eb24636a1845883489b542f2", 8002)]
URLS = ('{"qwen3.5:9b": ["http://localhost:8001/v1", "Qwen/Qwen3.5-9B"], '
        '"ministral-3:8b": ["http://localhost:8012/v1", "mistralai/Ministral-3-8B-Instruct-2512-BF16"]}')
T0 = time.time()
# 12-12 加（RQ2 实验 A）：后台跑哪个脚本、要不要 DeepSeek key。默认值和 RQ1 一样
RUN_SCRIPT = os.environ.get("RUN_SCRIPT", "colab_formal_run.sh")
NEED_DSK = os.environ.get("NEED_DSK", "1") == "1"


def sh(cmd, tail=2500):
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    print((r.stdout + r.stderr)[-tail:], flush=True)
    return r.returncode


def step(msg):
    print(f"\n### [{int(time.time() - T0)} 秒] {msg}", flush=True)


def healthy(port):
    try:
        urllib.request.urlopen(f"http://localhost:{port}/health" if port != 8012 else f"http://localhost:{port}/v1/models",
                               timeout=5)
        return True
    except Exception:
        return False


def background(args, log, cwd="/content"):
    """和本次执行脱钩（新会话 + nohup），执行结束后照样在跑。"""
    return subprocess.Popen(["nohup"] + args, cwd=cwd, stdout=open(log, "a"), stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, start_new_session=True)


def wait_health(port, proc, log, limit=1200):
    for _ in range(limit // 10):
        if healthy(port):
            return True
        if proc is not None and proc.poll() is not None:
            print(f"{port} 进程退出了：", open(log).read()[-3000:], flush=True)
            return False
        time.sleep(10)
    print(f"{port} 20 分钟没起来：", open(log).read()[-3000:], flush=True)
    return False


step("显卡")
sh("nvidia-smi --query-gpu=name,memory.total,memory.used,driver_version --format=csv,noheader")
print("显存比例 UTILS =", os.environ.get("UTILS", "0.45 0.45"), flush=True)

step("解包代码和之前的缓存")
if not os.path.exists(f"{C}/formal.py"):
    sh("cd /content && tar xzf colab_formal_code.tar.gz && ls code/data")
for t in sorted(glob.glob("/content/in_*.tar.gz")):
    sh(f"cd {C} && tar xzf {t} && echo 解包 {os.path.basename(t)} && rm {t}")
sh(f"ls {C}/cache | wc -l; ls {C}/results/formal_main 2>/dev/null")

step("装 vLLM")
VLLM = "0.34.0"      # 12-06 在 G4 上验证过的版本（偏离记录里写的也是它）。12-08 不固定版本时装到了新出的 0.35.0，起服务就崩，所以固定版本
have = subprocess.run("python3 -c 'import vllm; print(vllm.__version__)'", shell=True, capture_output=True, text=True).stdout.strip()
if have != VLLM:
    print(f"现有 vLLM：{have or '没有'}，装 {VLLM}", flush=True)
    sh(f"pip install -q uv && uv pip install --system -q 'vllm=={VLLM}' --torch-backend=auto 2>&1 | tail -3")
sh("uv pip uninstall --system torchaudio 2>&1 | tail -1 || pip uninstall -y torchaudio 2>&1 | tail -1")
sh("python3 -c \"import vllm, torch; print('vllm', vllm.__version__, '| torch', torch.__version__)\"")
if subprocess.run(f"python3 -c 'import vllm; assert vllm.__version__ == \"{VLLM}\"'", shell=True).returncode != 0:
    print(f"vLLM 不是 {VLLM}，不往下走。SETUP_FAILED", flush=True)
    sys.exit(1)

step("下载两个模型（预注册 revision）")
sh(" & ".join(f"hf download {m} --revision {r} > /content/dl_{p}.log 2>&1" for m, r, p in MODELS) + " ; wait; "
   "tail -n 1 /content/dl_*.log; du -sh ~/.cache/huggingface/hub/models--*")

UTILS = dict(zip((8001, 8002), os.environ.get("UTILS", "0.45 0.45").split()))   # 各服务占的显存比例（驱动按卡传）
ok = True
for m, r, p in MODELS:
    step(f"服务 {m} :{p}")
    log = f"/content/serve_{p}.log"
    if healthy(p):
        print(p, "已经在跑", flush=True)
        continue
    extra = os.environ.get(f"SERVE_EXTRA_{p}", "").split()   # 12-11 加：RunPod H100 上 Qwen 要 --max-num-seqs 512（部署参数，不改输出）
    proc = background(["vllm", "serve", m, "--revision", r, "--port", str(p), "--max-model-len", "65536",
                       "--gpu-memory-utilization", UTILS[p]] + extra, log)
    ok = wait_health(p, proc, log) and ok
    print(p, "就绪" if ok else "失败", flush=True)
step("转发层 8012 → 8002")
if not healthy(8012):
    background([sys.executable, "vllm_proxy.py", "8012", "http://localhost:8002"], "/content/proxy.log", cwd=C)
    time.sleep(3)
ok = healthy(8012) and ok
print("转发层", "就绪" if healthy(8012) else "失败", flush=True)

step("DeepSeek key")
if os.path.exists("/content/dsk.env"):
    shutil.move("/content/dsk.env", f"{C}/.env")
    os.chmod(f"{C}/.env", 0o600)
has_key = os.path.exists(f"{C}/.env") and "DEEPSEEK_API_KEY=" in open(f"{C}/.env").read()
print("code/.env 里有 DEEPSEEK_API_KEY" if has_key else "没有 DEEPSEEK_API_KEY", flush=True)   # 不打印 key 本身

env = {**os.environ, "LLM_BACKEND": "openai", "OPENAI_URLS": URLS}
for s in ("env", "smoke"):
    step(f"cloud_check.py {s}")
    r = subprocess.run([sys.executable, "cloud_check.py", s], cwd=C, env=env, capture_output=True, text=True)
    print((r.stdout + r.stderr)[-2500:], flush=True)
    ok = ok and r.returncode == 0

step("后台正式运行")
running = subprocess.run(f"pgrep -f '[{RUN_SCRIPT[0]}]{RUN_SCRIPT[1:]}'", shell=True, capture_output=True).returncode == 0
if os.path.exists("/content/formal_DONE"):
    print("已经跑完（/content/formal_DONE），不再起", flush=True)
elif running:
    print("已经在跑，不再起", flush=True)
elif not (ok and (has_key or not NEED_DSK)):
    print("准备没全过（或没有 key），不起正式运行。SETUP_FAILED", flush=True)
    sys.exit(1)
else:
    os.makedirs("/content/logs", exist_ok=True)
    if os.path.exists("/content/formal_FAILED"):
        os.remove("/content/formal_FAILED")       # 上次失败后重起：已完成的调用都走缓存
    background(["bash", RUN_SCRIPT], "/content/logs/run.log", cwd=C)
    time.sleep(5)
    print(f"已在后台起 {RUN_SCRIPT}；进度见 /content/formal_status.txt", flush=True)
sh("tail -n 5 /content/formal_status.txt 2>/dev/null")
print(f"\n准备结束，用时 {int(time.time() - T0)} 秒。SETUP_OK", flush=True)
