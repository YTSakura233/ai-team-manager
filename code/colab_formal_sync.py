"""（2026-12-08）正式实验进行中由 colab_formal.sh 一轮接一轮地执行：先在云上守 WATCH 秒（每分钟打一行心跳），
再报进度、打包上次同步以后新写的缓存和结果。
12-09 加"守着"：12-08/09 两台 G4 都在最后一个命令结束后约 20～25 分钟被 Colab 收回（后台 GPU 满载也不算），
所以让命令一直在执行，两轮之间只隔取回文件的几十秒。

打印：状态文件最后几行、每个日志的最后一行、显存；
打包：cache/ 里比上次新的文件 + results/（整个，体积小）+ 状态和日志 → /content/sync.tar.gz（本机取回后存成一份增量）。
最后一行是 SYNC_STATE=running / done / failed / idle。
"""
import glob
import os
import subprocess
import time

C, MARK = "/content/code", "/content/.last_sync"


def sh(cmd):
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    return (r.stdout + r.stderr).strip()


WATCH = int(os.environ.get("WATCH", "0"))
t0 = time.time()
while time.time() - t0 < WATCH:
    time.sleep(60)
    if os.path.exists("/content/formal_DONE") or (os.path.exists("/content/formal_FAILED")
                                                    and not os.path.exists("/content/formal_HOLD")):
        break
    print("心跳", time.strftime("%H:%M"), sh("tail -n 1 /content/formal_status.txt 2>/dev/null")[-80:], flush=True)

print(sh("tail -n 12 /content/formal_status.txt 2>/dev/null"))
for f in sorted(glob.glob("/content/logs/*.log")):
    last = sh(f"tail -c 400 {f} | tr '\\r' '\\n' | grep -v '^$' | tail -n 1")
    print(f"[{os.path.basename(f)}] {last[:200]}")
print("显存", sh("nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv,noheader"))

t = time.time()
newer = f"-newer {MARK}" if os.path.exists(MARK) else ""
n = sh(f"cd {C} && find cache -type f {newer} > /content/sync_list.txt && "
       "find results -type f >> /content/sync_list.txt && wc -l < /content/sync_list.txt")
sh("mkdir -p /content/code/run_logs && cp /content/formal_status.txt /content/logs/*.log /content/serve_*.log "
   "/content/code/run_logs/ 2>/dev/null; cd /content/code && find run_logs -type f >> /content/sync_list.txt")
sh(f"cd {C} && tar czf /content/sync.tar.gz -T /content/sync_list.txt")
open(MARK, "w").close()
os.utime(MARK, (t, t))                 # 记的是开始打包的时刻：打包期间新写的文件下次还会带上
print(f"同步包：{n} 个文件，{os.path.getsize('/content/sync.tar.gz') / 1e6:.1f} MB")

running = sh("pgrep -f '[c]olab_formal_run.sh|[c]olab_formal_fix.sh|[r]q2a_run.sh|[r]q2b_run.sh|[r]q2c_run.sh|[s]tudy2_pilot_run.sh|[s]tudy2_main_run.sh'") != ""   # 12-12 加 RQ2 实验 A，12-13 加实验 B、实验 C，12-14 加研究 2
hold = os.path.exists("/content/formal_HOLD") and sh("pgrep -f '[c]olab_formal_fix.sh'") != ""   # 补跑中：原脚本写的 FAILED 不算
state = ("running" if hold else "done" if os.path.exists("/content/formal_DONE") else "failed" if os.path.exists("/content/formal_FAILED")
         else "running" if running else "idle")
print(f"SYNC_STATE={state}")
