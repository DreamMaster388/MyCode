"""固定回复的本地 OpenAI 兼容假模型服务。"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Optional

from .scenario import ModelResponse


class _HTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, owner: "FakeModelServer"):
        super().__init__(address, _Handler)
        self.owner = owner


class FakeModelServer:
    """按场景脚本逐次返回固定回复，并记录收到的每个请求 body。"""

    def __init__(self, responses: list[ModelResponse]):
        self._responses = list(responses)
        self._next_index = 0
        self._requests: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._server: Optional[_HTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    def start(self) -> str:
        self._server = _HTTPServer(("127.0.0.1", 0), self)
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="baseline-fake-model",
            daemon=True,
        )
        self._thread.start()
        port = self._server.server_address[1]
        return f"http://127.0.0.1:{port}/v1"

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    @property
    def requests(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(body) for body in self._requests]

    def next_response(
        self, body: dict[str, Any]
    ) -> tuple[Optional[ModelResponse], int]:
        with self._lock:
            self._requests.append(body)
            number = len(self._requests)
            if self._next_index >= len(self._responses):
                return None, number
            response = self._responses[self._next_index]
            self._next_index += 1
            return response, number


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._send_json(
                400,
                {"error": {"message": f"invalid request body: {exc}", "type": "bad_request"}},
            )
            return
        if not isinstance(body, dict):
            self._send_json(
                400,
                {"error": {"message": "request body must be a JSON object", "type": "bad_request"}},
            )
            return

        response, number = self.server.owner.next_response(body)  # type: ignore[attr-defined]
        if response is None:
            self._send_json(
                400,
                {
                    "error": {
                        "message": "baseline fake model script exhausted",
                        "type": "bad_request",
                        "code": "baseline_script_exhausted",
                    }
                },
            )
            return

        model = str(body.get("model") or "baseline-model")
        request_id = f"chatcmpl-baseline-{number}"
        if body.get("stream"):
            self._send_stream(response, model=model, request_id=request_id)
        else:
            self._send_json(200, _completion(response, model=model, request_id=request_id))

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_stream(self, response: ModelResponse, *, model: str, request_id: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()

        created = 0
        if response.reasoning:
            self._write_sse(
                _chunk(
                    request_id=request_id,
                    model=model,
                    created=created,
                    delta={"role": "assistant", "reasoning_content": response.reasoning},
                )
            )
        if response.content:
            self._write_sse(
                _chunk(
                    request_id=request_id,
                    model=model,
                    created=created,
                    delta={"role": "assistant", "content": response.content},
                )
            )
        if response.tool_calls:
            tool_calls = [
                {
                    "index": index,
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.name, "arguments": call.arguments},
                }
                for index, call in enumerate(response.tool_calls)
            ]
            self._write_sse(
                _chunk(
                    request_id=request_id,
                    model=model,
                    created=created,
                    delta={"role": "assistant", "tool_calls": tool_calls},
                )
            )

        final: dict[str, Any] = {
            "id": request_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "delta": {},
                    "finish_reason": "tool_calls" if response.tool_calls else "stop",
                }
            ],
        }
        if response.usage is not None:
            final["usage"] = response.usage
        self._write_sse(final)
        self.wfile.write(b"data: [DONE]\n\n")

    def _write_sse(self, payload: dict[str, Any]) -> None:
        data = f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")
        self.wfile.write(data)


def _chunk(
    *,
    request_id: str,
    model: str,
    created: int,
    delta: dict[str, Any],
) -> dict[str, Any]:
    return {
        "id": request_id,
        "object": "chat.completion.chunk",
        "created": created,
        "model": model,
        "choices": [{"index": 0, "delta": delta, "finish_reason": None}],
    }


def _completion(response: ModelResponse, *, model: str, request_id: str) -> dict[str, Any]:
    message: dict[str, Any] = {
        "role": "assistant",
        "content": response.content,
    }
    if response.reasoning:
        message["reasoning_content"] = response.reasoning
    if response.tool_calls:
        message["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": call.arguments},
            }
            for call in response.tool_calls
        ]
    payload: dict[str, Any] = {
        "id": request_id,
        "object": "chat.completion",
        "created": 0,
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": message,
                "finish_reason": "tool_calls" if response.tool_calls else "stop",
            }
        ],
    }
    if response.usage is not None:
        payload["usage"] = response.usage
    return payload


__all__ = ["FakeModelServer"]
