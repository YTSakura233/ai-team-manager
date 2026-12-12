"""（导师写，2026-12-06）Ministral 服务前面的薄转发层。

问题：vLLM 0.34 对 Ministral-3 强制用 Mistral 分词器（--tokenizer-mode hf 会报错 "This model requires
`--tokenizer-mode mistral`"），而 Mistral 分词器不接受 chat_template_kwargs，返回 400。
冻结的 orchestra/llm.py 对每个请求都带 chat_template_kwargs={"enable_thinking": false}（决定 4）。

做法：不改 llm.py（缓存键不变），在 vLLM 前面转发请求，只去掉 {"enable_thinking": false} 这一项再转给 vLLM。
Ministral 没有思考模式，这个参数本来就不影响它看到的输入；llm.py 照样检查返回里有没有推理内容。
其他任何 chat_template_kwargs（比如 enable_thinking=true）不转发，直接报 400，免得悄悄改了请求的意思。

  python3 vllm_proxy.py 8012 http://localhost:8002     # 监听 8012，转给 8002 上的 vLLM
  然后 OPENAI_URLS 里 ministral-3:8b 指向 http://localhost:8012/v1
"""
import json
import sys
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ALLOWED = {"enable_thinking": False}


def rewrite(body):
    """返回 (新的请求体, 错误信息)。"""
    ctk = body.get("chat_template_kwargs")
    if ctk is None:
        return body, None
    if ctk != ALLOWED:
        return None, f"vllm_proxy 只允许 chat_template_kwargs={ALLOWED}，收到 {ctk}"
    return {k: v for k, v in body.items() if k != "chat_template_kwargs"}, None


def make_handler(backend):
    class H(BaseHTTPRequestHandler):
        def _send(self, code, data, ctype="application/json"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _forward(self, data=None):
            req = urllib.request.Request(backend + self.path, data, {"Content-Type": "application/json"},
                                         method="POST" if data is not None else "GET")
            try:
                with urllib.request.urlopen(req, timeout=3600) as r:
                    self._send(r.status, r.read(), r.headers.get("Content-Type", "application/json"))
            except urllib.error.HTTPError as e:
                self._send(e.code, e.read())
            except OSError as e:
                self._send(502, json.dumps({"error": {"message": f"vllm_proxy 连不上后端：{e}"}}).encode())

        def do_GET(self):
            self._forward()

        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            if self.path.rstrip("/").endswith("/chat/completions"):
                body, err = rewrite(json.loads(raw))
                if err:
                    return self._send(400, json.dumps({"error": {"message": err}}, ensure_ascii=False).encode())
                raw = json.dumps(body).encode()
            self._forward(raw)

        def log_message(self, *a):
            pass

    return H


def main(argv):
    if len(argv) != 2:
        sys.exit(__doc__)
    port, backend = int(argv[0]), argv[1].rstrip("/")
    print(f"vllm_proxy：:{port} → {backend}（去掉 chat_template_kwargs={ALLOWED}）", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), make_handler(backend)).serve_forever()


if __name__ == "__main__":
    main(sys.argv[1:])
