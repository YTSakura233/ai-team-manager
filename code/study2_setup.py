"""（2026-12-14）研究 2 的开机准备（在云上执行，runpod_formal.sh 用 SETUP_PY=study2_setup.py 调）。
和 colab_formal_setup.py 相同的部分：解包代码和之前的缓存、装 vLLM 0.34.0、在后台起 RUN_SCRIPT。
不同：不在这里起模型服务（研究 2 一次只服务一个模型，由 RUN_SCRIPT 里的 study2_serve.sh 起停），不需要 DeepSeek key。
"""
import glob
import os
import subprocess
import sys
import time

C = "/content/code"
RUN_SCRIPT = os.environ.get("RUN_SCRIPT", "study2_pilot_run.sh")
VLLM = "0.34.0"
T0 = time.time()


def sh(cmd, tail=2500):
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    print((r.stdout + r.stderr)[-tail:], flush=True)
    return r.returncode


def step(msg):
    print(f"\n### {msg}", flush=True)


step("显卡")
sh("nvidia-smi --query-gpu=name,memory.total,memory.used,driver_version --format=csv,noheader; df -h /root | tail -1")
step("解包代码和之前的缓存")
if not os.path.exists(f"{C}/study2.py"):
    sh("cd /content && tar xzf colab_formal_code.tar.gz && ls code/data")
for t in sorted(glob.glob("/content/in_*.tar.gz")):
    sh(f"cd {C} && tar xzf {t} && echo 解包 {os.path.basename(t)} && rm {t}")
step("装 vLLM")
have = subprocess.run("python3 -c 'import vllm; print(vllm.__version__)'", shell=True, capture_output=True,
                      text=True).stdout.strip()
if have != VLLM:
    sh(f"pip install -q uv && uv pip install --system -q 'vllm=={VLLM}' --torch-backend=auto 2>&1 | tail -3")
sh("uv pip uninstall --system torchaudio 2>&1 | tail -1 || true")
sh("python3 -c \"import vllm, torch; print('vllm', vllm.__version__, '| torch', torch.__version__)\"; which hf")
if subprocess.run(f"python3 -c 'import vllm; assert vllm.__version__ == \"{VLLM}\"'", shell=True).returncode != 0:
    print(f"vLLM 不是 {VLLM}，不往下走。SETUP_FAILED", flush=True)
    sys.exit(1)
step("本机测试（假服务）")
if sh(f"cd {C} && python3 -m pip install -q pytest >/dev/null 2>&1; python3 -m pytest -q test_study2.py 2>&1 | tail -2") != 0:
    print("测试没过。SETUP_FAILED", flush=True)
    sys.exit(1)
step("后台运行")
running = subprocess.run(f"pgrep -f '[{RUN_SCRIPT[0]}]{RUN_SCRIPT[1:]}'", shell=True, capture_output=True).returncode == 0
if os.path.exists("/content/formal_DONE"):
    print("已经跑完，不再起", flush=True)
elif running:
    print("已经在跑，不再起", flush=True)
else:
    os.makedirs("/content/logs", exist_ok=True)
    if os.path.exists("/content/formal_FAILED"):
        os.remove("/content/formal_FAILED")
    env = {**os.environ, "CUDA_HOME": "/usr/local/cuda", "PATH": "/usr/local/cuda/bin:" + os.environ["PATH"]}
    subprocess.Popen(["bash", RUN_SCRIPT], cwd=C, env=env, stdout=open("/content/logs/run.log", "a"),
                     stderr=subprocess.STDOUT, start_new_session=True)
    time.sleep(5)
    print(f"已在后台起 {RUN_SCRIPT}；进度见 /content/formal_status.txt", flush=True)
print(f"\n准备结束，用时 {int(time.time() - T0)} 秒。SETUP_OK", flush=True)
