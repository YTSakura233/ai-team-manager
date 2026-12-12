"""vllm_proxy 的测试：本机起一个假后端，经转发层发请求，看后端实际收到什么。"""
import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import vllm_proxy as vp

GOT = []


class Fake(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        GOT.append(body)
        if "chat_template_kwargs" in body:   # 模拟 vLLM 的 Mistral 分词器
            data, code = b'{"error":{"message":"chat_template is not supported for Mistral tokenizers."}}', 400
        else:
            data, code = json.dumps({"choices": [{"message": {"content": "\\boxed{42}"}}]}).encode(), 200
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        data = b'{"data":[{"id":"mistralai/Ministral-3-8B-Instruct-2512-BF16"}]}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


def serve(handler):
    s = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


@pytest.fixture(scope="module")
def proxy():
    back = serve(Fake)
    front = serve(vp.make_handler(f"http://127.0.0.1:{back.server_port}"))
    yield f"http://127.0.0.1:{front.server_port}/v1"
    back.shutdown()
    front.shutdown()


def post(url, body):
    req = urllib.request.Request(url + "/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r)


BODY = {"model": "m", "messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "q"}],
        "temperature": 0.7, "seed": 3, "max_tokens": 9}


def test_llm_py_body_is_forwarded_without_ctk(proxy):
    from orchestra.llm import openai_payload   # 冻结的 llm.py 实际发出的请求体
    import os
    os.environ["OPENAI_URLS"] = json.dumps({"ministral-3:8b": [proxy, "m"]})
    _, body = openai_payload("ministral-3:8b", BODY["messages"], 3, 0.7, 9, False)
    GOT.clear()
    r = post(proxy, body)
    assert r["choices"][0]["message"]["content"] == "\\boxed{42}"
    assert GOT == [{k: v for k, v in body.items() if k != "chat_template_kwargs"}]


def test_no_ctk_passes_unchanged(proxy):
    GOT.clear()
    post(proxy, BODY)
    assert GOT == [BODY]


def test_thinking_true_refused(proxy):
    GOT.clear()
    with pytest.raises(urllib.error.HTTPError) as e:
        post(proxy, {**BODY, "chat_template_kwargs": {"enable_thinking": True}})
    assert e.value.code == 400 and GOT == []


def test_models_get_passthrough(proxy):
    with urllib.request.urlopen(proxy + "/models", timeout=10) as r:
        assert "Ministral" in r.read().decode()
