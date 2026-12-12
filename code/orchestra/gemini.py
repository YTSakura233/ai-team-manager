"""Gemini API 调用层（2026-11-30，导师写）：接口和 orchestra/llm.py 的 LLM 相同，带同样的磁盘缓存。

用途：试做 5c 用 Gemini 免费层写真理由（决定 10 的退路）。key 从 code/.env 的 GEMINI_API_KEY 读，不进版本库。
key 只放在请求头里，不放进 URL，也不写进缓存和日志。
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
URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


def api_key():
    key = os.environ.get("GEMINI_API_KEY")
    if not key and ENV.exists():
        for line in ENV.read_text().splitlines():
            if line.strip().startswith("GEMINI_API_KEY="):
                key = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not key:
        raise SystemExit("找不到 GEMINI_API_KEY：请放进 code/.env")
    return key


def list_models():
    req = urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models?pageSize=200",
                                 headers={"x-goog-api-key": api_key()})
    with urllib.request.urlopen(req, timeout=60) as r:
        return [m["name"].removeprefix("models/") for m in json.load(r)["models"]
                if "generateContent" in m.get("supportedGenerationMethods", [])]


class GeminiLLM:
    def __init__(self, model, temperature=0.7, max_tokens=8192):
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens

    def chat(self, messages, seed=0):
        """返回 dict: text, in_tokens, out_tokens, think_tokens, seconds, truncated, cached"""
        system = "\n".join(m["content"] for m in messages if m["role"] == "system")
        contents = [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                    for m in messages if m["role"] != "system"]
        payload = {"contents": contents,
                   "generationConfig": {"temperature": self.temperature, "seed": seed,
                                        "maxOutputTokens": self.max_tokens}}
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        key = hashlib.sha256(json.dumps({"backend": "gemini", "model": self.model, **payload},
                                        sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        path = CACHE_DIR / f"{key}.json"
        if path.exists():
            out = json.loads(path.read_text())
            out["cached"] = True
            return out

        req = urllib.request.Request(URL.format(model=self.model), json.dumps(payload).encode(),
                                     {"Content-Type": "application/json", "x-goog-api-key": api_key()})
        t = time.time()
        for wait in (20, 40, 80, 160, 320, None):          # 429 / 5xx：等一会儿再试（免费层有每分钟限额）
            try:
                with urllib.request.urlopen(req, timeout=300) as resp:
                    r = json.load(resp)
                break
            except urllib.error.HTTPError as e:
                body = e.read().decode()
                if e.code == 429 and "per day" in body:   # 每天的免费额度用完：重试没用，直接停（重跑走缓存）
                    raise SystemExit("Gemini 免费层今天的额度用完了（太平洋时间午夜重置），明天重跑即可")
                if e.code in (429, 500, 503) and wait:
                    print(f"  [gemini {e.code}] 等 {wait} 秒", flush=True)
                    time.sleep(wait)
                    continue
                raise SystemExit(f"Gemini 出错 {e.code}: {body[:500]}")
            except (TimeoutError, urllib.error.URLError) as e:   # 2026-11-30 加：服务器不回复也等一会儿再试
                if not wait:
                    raise
                print(f"  [gemini 超时/网络 {type(e).__name__}] 等 {wait} 秒", flush=True)
                time.sleep(wait)
        cand = r["candidates"][0]
        parts = cand.get("content", {}).get("parts", [])
        u = r.get("usageMetadata", {})
        out = {
            "text": "".join(p.get("text", "") for p in parts if not p.get("thought")),
            "in_tokens": u.get("promptTokenCount", 0),
            "out_tokens": u.get("candidatesTokenCount", 0),
            "think_tokens": u.get("thoughtsTokenCount", 0),
            "seconds": round(time.time() - t, 2),
            "truncated": cand.get("finishReason") == "MAX_TOKENS",
            "finish": cand.get("finishReason"),
            "model_version": r.get("modelVersion"),
        }
        path.write_text(json.dumps(out, ensure_ascii=False))
        out["cached"] = False
        return out
