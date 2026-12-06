from __future__ import annotations

import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from jaeger_models.llama_server import WarmLlamaServerModel, _to_openai_messages, _to_openai_tools


def test_openai_tool_schema_and_tool_call_conversion() -> None:
    tools = _to_openai_tools([
        {
            "name": "watch_along_recall",
            "description": "Recall watch-along clues",
            "schema": {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"]},
        }
    ])
    assert tools is not None
    assert tools[0]["type"] == "function"
    assert tools[0]["function"]["name"] == "watch_along_recall"
    assert "question" in tools[0]["function"]["parameters"]["properties"]

    msgs = _to_openai_messages([
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": "c1", "name": "watch_along_recall", "arguments": {"question": "brass key"}}],
        }
    ])
    tc = msgs[0]["tool_calls"][0]
    assert tc["type"] == "function"
    assert tc["function"]["name"] == "watch_along_recall"
    assert json.loads(tc["function"]["arguments"]) == {"question": "brass key"}


def test_warm_llama_server_model_streams_tools_and_vision() -> None:
    seen_payloads: list[dict] = []

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            seen_payloads.append(body)
            if body.get("stream"):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                chunks = [
                    {"choices": [{"delta": {"content": "Hello "}}]},
                    {"choices": [{"delta": {"content": "live!"}}]},
                ]
                for ch in chunks:
                    self.wfile.write(f"data: {json.dumps(ch)}\n\n".encode("utf-8"))
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
            else:
                out = {"choices": [{"message": {"content": "A coffee mug on a desk."}}], "usage": {"total_tokens": 12}}
                raw = json.dumps(out).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        client = WarmLlamaServerModel(base_url=f"http://127.0.0.1:{srv.server_port}", chat_slot=0, vision_slot=1)
        deltas: list[str] = []
        res = client.complete([{"role": "user", "content": "hi"}], on_delta=deltas.append)
        assert res["content"] == "Hello live!"
        assert deltas == ["Hello ", "live!"]
        assert res["timings"]["first_token_ms"] is not None

        vis = client.describe_image(b64_image=base64.b64encode(b"\xff\xd8\xff\xd9").decode("ascii"), prompt="What is this?")
        assert vis["ok"] is True
        assert "coffee mug" in vis["text"]
        assert seen_payloads[-1]["messages"][0]["content"][0]["type"] == "image_url"
        assert [p["id_slot"] for p in seen_payloads] == [0, 1]
    finally:
        srv.shutdown()
        srv.server_close()
