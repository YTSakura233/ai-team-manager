"""DeepSeek 官方 API 调用层（2026-12-01，导师写）：接口和 orchestra/llm.py 的 LLM 相同，带同样的磁盘缓存。

用途：试做 5d 用 deepseek-v4-pro 写真理由（决定 10 的退路，5c 因 Gemini 免费层每天 20 次等不及）。
key 从 code/.env 的 DEEPSEEK_API_KEY 读，不进版本库；只放在请求头里，不写进缓存和日志。
注意（见 02_导师意见/参考_免费算力与API.md §2d）：没有 seed 参数，开思考时 temperature 不起作用，
所以结果不能逐字复现；每次返回的实际模型名和 system_fingerprint 都记在缓存里。
"""

import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

from orchestra.llm import CACHE_DIR

ENV = Path(__file__).resolve().parent.parent / ".env"
URL = "https://api.deepseek.com/chat/completions"


def api_key():
    key = os.environ.get("DEEPSEEK_API_KEY")
    if not key and ENV.exists():
        for line in ENV.read_text().splitlines():
            if line.strip().startswith("DEEPSEEK_API_KEY="):
                key = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not key:
        raise SystemExit("找不到 DEEPSEEK_API_KEY：请放进 code/.env")
    return key


class DeepSeekLLM:
    def __init__(self, model, temperature=0.7, max_tokens=16384):
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens

    def _key(self, messages, seed):
        payload = {"model": self.model, "messages": messages, "temperature": self.temperature,
                   "max_tokens": self.max_tokens, "stream": False}
        return payload, hashlib.sha256(json.dumps({"backend": "deepseek", "seed": seed, **payload},
                                                  sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    def peek(self, messages, seed=0):
        """（2026-12-03 加）只查缓存，不联网、不花钱。没有就返回 None。"""
        path = CACHE_DIR / f"{self._key(messages, seed)[1]}.json"
        if not path.exists():
            return None
        out = json.loads(path.read_text())
        out["cached"] = True
        return out

    def chat(self, messages, seed=0):
        """返回 dict: text, in_tokens, out_tokens, think_tokens, seconds, truncated, cached。
        seed 不发给 API（不支持），只放进缓存键，让每次重试都是一次新调用。"""
        payload, key = self._key(messages, seed)
        path = CACHE_DIR / f"{key}.json"
        if path.exists():
            out = json.loads(path.read_text())
            out["cached"] = True
            return out

        req = urllib.request.Request(URL, json.dumps(payload).encode(),
                                     {"Content-Type": "application/json", "Authorization": f"Bearer {api_key()}"})
        t = time.time()
        for wait in (20, 40, 80, 160, None):
            try:
                with urllib.request.urlopen(req, timeout=900) as resp:
                    r = json.load(resp)
                break
            except urllib.error.HTTPError as e:
                body = e.read().decode()
                if e.code == 402:
                    raise SystemExit("DeepSeek 余额不足，请充值后重跑（已完成的调用走缓存）")
                if e.code in (429, 500, 502, 503) and wait:
                    print(f"  [deepseek {e.code}] 等 {wait} 秒", flush=True)
                    time.sleep(wait)
                    continue
                raise SystemExit(f"DeepSeek 出错 {e.code}: {body[:500]}")
            except (TimeoutError, urllib.error.URLError) as e:
                if not wait:
                    raise
                print(f"  [deepseek 超时/网络 {type(e).__name__}] 等 {wait} 秒", flush=True)
                time.sleep(wait)
        ch = r["choices"][0]
        u = r.get("usage", {})
        out = {
            "text": ch["message"].get("content") or "",
            "reasoning": ch["message"].get("reasoning_content") or "",
            "in_tokens": u.get("prompt_tokens", 0),
            "out_tokens": u.get("completion_tokens", 0),
            "think_tokens": (u.get("completion_tokens_details") or {}).get("reasoning_tokens", 0),
            "cache_hit_tokens": u.get("prompt_cache_hit_tokens", 0),
            "seconds": round(time.time() - t, 2),
            "truncated": ch.get("finish_reason") == "length",
            "finish": ch.get("finish_reason"),
            "model_version": r.get("model"),
            "fingerprint": r.get("system_fingerprint"),
        }
        path.write_text(json.dumps(out, ensure_ascii=False))
        out["cached"] = False
        return out
