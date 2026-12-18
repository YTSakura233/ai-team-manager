"""（2026-12-14）RQ1 研究 2 的模型调用层：云上 vLLM 的 OpenAI 兼容服务，带磁盘缓存。
研究 1 的 orchestra/llm.py 不改（它对推理模型直接报错，按研究 1 的决定 4）。这里按模型设置：
  - Qwen3.5：chat_template_kwargs.enable_thinking = False（和研究 1 相同）；
  - gpt-oss：reasoning_effort = "low"。它的推理文字会返回，存进 reasoning；out_tokens 是服务报的 completion_tokens，
    包括推理 token，所以预算 B 算的是全部输出；
  - 其他模型：不加额外参数（Mistral 的分词器模式不接受 chat_template_kwargs）。
服务地址：环境变量 STUDY2_URL（默认 http://localhost:8001/v1），一次只服务一个模型。
缓存键 = {"backend": "study2", 请求体}，和研究 1 的缓存不会混。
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
RETRIES, TIMEOUT = 6, 3600

# 简称 → (HF 仓库, revision, 额外请求参数, 额外服务参数)
MODELS = {
    "q9": ("Qwen/Qwen3.5-9B", "c202236235762e1c871ad0ccb60c8ee5ba337b9a",
           {"chat_template_kwargs": {"enable_thinking": False}}, []),
    "q27": ("Qwen/Qwen3.5-27B", "81a287ca484a5e71148f5beb7f367bb5286d70f9",
            {"chat_template_kwargs": {"enable_thinking": False}}, []),
    "ms24": ("mistralai/Mistral-Small-3.2-24B-Instruct-2506", "95a6d26c4bfb886c58daf9d3f7332c857cb27b43", {},
             ["--tokenizer-mode", "mistral", "--config-format", "mistral", "--load-format", "mistral"]),
    "oss": ("openai/gpt-oss-120b", "b5c939de8f754692c1647ca79fbf85e8c1e70f8a", {"reasoning_effort": "low"}, []),
    # 12-14 加（回应审稿"缺推理模型、只测了关思考的 Qwen"）：同一权重换推理设置；两个新家族（都不思考）。
    "q9t": ("Qwen/Qwen3.5-9B", "c202236235762e1c871ad0ccb60c8ee5ba337b9a",
            {"chat_template_kwargs": {"enable_thinking": True}}, ["--reasoning-parser", "qwen3"]),
    "ossm": ("openai/gpt-oss-120b", "b5c939de8f754692c1647ca79fbf85e8c1e70f8a", {"reasoning_effort": "medium"}, []),
    "gemma4": ("google/gemma-4-31b-it", "842da3794eaa0b77d5f08bae87a17459d91ff475",
               {"chat_template_kwargs": {"enable_thinking": False}}, []),
    "olmo3": ("allenai/Olmo-3.1-32B-Instruct", "ac0587e4a7744a551c059d8cd17ba220bc940dae", {}, []),
    "phi4": ("microsoft/phi-4", "2db69c1c3e91a05d2c64a3185acfbaf36f744e25", {}, []),
    "olmo32": ("allenai/OLMo-2-0325-32B-Instruct", "6be039a1d9a088cf7f1b835cf1f570d0eac956f8", {}, []),
}


def _write_atomic(path, text):
    tmp = path.with_suffix(f".tmp{os.getpid()}_{id(text)}")
    tmp.write_text(text)
    os.replace(tmp, path)


def _post(url, body):
    for a in range(RETRIES):
        try:
            req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as e:
            if e.code < 500 or a == RETRIES - 1:
                raise RuntimeError(f"HTTP {e.code}: {e.read()[:500]!r}") from e
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if a == RETRIES - 1:
                raise
        time.sleep(2 ** a)


def thinks(model):
    """这个设置下模型会先推理再作答（推理 token 计入 out_tokens 和预算）。"""
    extra = MODELS[model][2]
    return "reasoning_effort" in extra or extra.get("chat_template_kwargs", {}).get("enable_thinking") is True


def request_body(model, messages, seed, max_tokens, temperature=0.7):
    repo, _, extra, _ = MODELS[model]
    return {"model": repo, "messages": messages, "temperature": temperature, "seed": seed,
            "max_tokens": max_tokens, **extra}


def chat(model, messages, seed, max_tokens, temperature=0.7):
    """返回 dict: text, reasoning, in_tokens, out_tokens, truncated, cached, seconds。"""
    body = request_body(model, messages, seed, max_tokens, temperature)
    key = hashlib.sha256(json.dumps({"backend": "study2", **body}, sort_keys=True,
                                    ensure_ascii=False).encode()).hexdigest()
    path = CACHE_DIR / f"{key}.json"
    if path.exists():
        out = json.loads(path.read_text())
        out["cached"] = True
        return out
    url = os.environ.get("STUDY2_URL", "http://localhost:8001/v1").rstrip("/") + "/chat/completions"
    t = time.time()
    r = _post(url, body)
    ch = r["choices"][0]
    msg = ch["message"]
    reasoning = msg.get("reasoning_content") or msg.get("reasoning") or ""
    thinks = "reasoning_effort" in body or body.get("chat_template_kwargs", {}).get("enable_thinking") is True
    if reasoning and not thinks:
        raise RuntimeError(f"{model} 返回了推理内容，但它不该思考（检查 enable_thinking）")
    out = {"text": msg.get("content") or "", "reasoning": reasoning,
           "in_tokens": r["usage"]["prompt_tokens"], "out_tokens": r["usage"]["completion_tokens"],
           "seconds": round(time.time() - t, 2), "truncated": ch.get("finish_reason") == "length",
           "served_model": r.get("model")}
    _write_atomic(path, json.dumps(out, ensure_ascii=False))
    out["cached"] = False
    return out
