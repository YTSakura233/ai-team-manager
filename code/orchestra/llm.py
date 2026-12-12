"""LLM 调用层：本地 Ollama，或云上的 OpenAI 兼容服务（vLLM），带磁盘缓存。

缓存的意义：同样的输入（模型、消息、参数、随机种子）只算一次。
中断后重跑不会重复花时间；以后换成付费 API，也不会重复花钱。

后端（2026-12-03 加，正式实验上云用）：
  环境变量 LLM_BACKEND=ollama（默认，和以前完全一样）或 openai。
  openai 后端：OPENAI_URLS 是 JSON，把模型名映射到服务地址和服务里的模型名，例如
    {"qwen3.5:9b": ["http://localhost:8001/v1", "Qwen/Qwen3.5-9B"],
     "ministral-3:8b": ["http://localhost:8002/v1", "mistralai/Ministral-3-8B-Instruct-2512"]}
  （服务里的模型名部署时核对。）两种后端的缓存键不同，结果不会混在一起。
"""

import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

CACHE_DIR = Path(__file__).resolve().parent.parent / "cache"
CACHE_DIR.mkdir(exist_ok=True)

OLLAMA_URL = "http://localhost:11434/api/chat"
BACKEND = os.environ.get("LLM_BACKEND", "ollama")
RETRIES, TIMEOUT = 5, 1800


def _write_atomic(path, text):
    """先写临时文件再改名：多线程或中途被杀时，缓存里不会留下写了一半的文件。"""
    tmp = path.with_suffix(f".tmp{os.getpid()}_{id(text)}")
    tmp.write_text(text)
    os.replace(tmp, path)


def openai_payload(model, messages, seed, temperature, max_tokens, think):
    """vLLM 的 OpenAI 兼容请求。思考一律关掉（决定 4：不能有看不到的推理 token）。"""
    url, served = json.loads(os.environ["OPENAI_URLS"])[model]
    body = {"model": served, "messages": messages, "temperature": temperature, "seed": seed,
            "max_tokens": max_tokens, "chat_template_kwargs": {"enable_thinking": bool(think)}}
    return url, body


def _post(url, body):
    """连接错误和 5xx 重试（云上服务偶尔忙）；4xx 直接报错（请求本身有问题，重试没用）。"""
    for a in range(RETRIES):
        try:
            req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as e:
            if e.code < 500 or a == RETRIES - 1:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if a == RETRIES - 1:
                raise
        time.sleep(2 ** a)


class LLM:
    def __init__(self, model="qwen3.5:9b", temperature=0.7, think=False, max_tokens=2048, num_ctx=None):
        self.model = model
        self.temperature = temperature
        self.think = think
        self.max_tokens = max_tokens
        self.num_ctx = num_ctx  # （2026-11-26 加）None = 不写进请求，旧的缓存仍然能命中

    def chat(self, messages, seed=0):
        """返回 dict: text, in_tokens, out_tokens, seconds, cached, truncated"""
        if BACKEND == "openai":
            return self._chat_openai(messages, seed)
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "think": self.think,
            "options": {
                "temperature": self.temperature,
                "seed": seed,
                "num_predict": self.max_tokens,
            },
        }
        if self.num_ctx:
            payload["options"]["num_ctx"] = self.num_ctx
        key = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        path = CACHE_DIR / f"{key}.json"
        if path.exists():
            out = json.loads(path.read_text())
            out["cached"] = True
            return out

        t = time.time()
        req = urllib.request.Request(
            OLLAMA_URL, json.dumps(payload).encode(), {"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=900) as resp:
            r = json.load(resp)
        out = {
            "text": r["message"]["content"],
            "in_tokens": r.get("prompt_eval_count", 0),
            "out_tokens": r.get("eval_count", 0),
            "seconds": round(time.time() - t, 2),
            "truncated": r.get("done_reason") == "length",  # 写到上限还没写完
        }
        _write_atomic(path, json.dumps(out, ensure_ascii=False))
        out["cached"] = False
        return out

    def _chat_openai(self, messages, seed):
        url, body = openai_payload(self.model, messages, seed, self.temperature, self.max_tokens, self.think)
        # 缓存键：后端名 + 请求体（不含地址；服务里的模型名在请求体里）
        key = hashlib.sha256(json.dumps({"backend": "openai", **body}, sort_keys=True,
                                        ensure_ascii=False).encode()).hexdigest()
        path = CACHE_DIR / f"{key}.json"
        if path.exists():
            out = json.loads(path.read_text())
            out["cached"] = True
            return out
        t = time.time()
        r = _post(url.rstrip("/") + "/chat/completions", body)
        ch = r["choices"][0]
        msg = ch["message"]
        if msg.get("reasoning_content") or msg.get("reasoning"):
            raise RuntimeError("服务返回了推理内容：思考没有关掉，违反决定 4")
        out = {
            "text": msg.get("content") or "",
            "in_tokens": r["usage"]["prompt_tokens"],
            "out_tokens": r["usage"]["completion_tokens"],
            "seconds": round(time.time() - t, 2),
            "truncated": ch.get("finish_reason") == "length",
            "served_model": r.get("model"),
        }
        _write_atomic(path, json.dumps(out, ensure_ascii=False))
        out["cached"] = False
        return out
