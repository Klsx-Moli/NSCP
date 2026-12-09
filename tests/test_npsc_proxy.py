"""Pruebas headless del proxy de compactacion (sin Ollama real, sin red externa).

El "upstream" es un servidor HTTP local que registra lo recibido y responde
JSON o NDJSON en streaming. Se verifica framing, passthrough, compactacion,
compuerta, cache y errores.
"""

import http.client
import json
import os
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from compaction_summary_cache import SummaryCache  # noqa: E402
from npsc_proxy import CompactionProxy, ProxyConfig, ProxyConfigError  # noqa: E402


def make_history(turns, words, *, code_every=0, system="REGLA FIJA: no borrar el historial"):
    messages = [{"role": "system", "content": system}]
    for i in range(turns):
        body = f"turno {i} " + ("palabra " * words)
        if code_every and i % code_every == 0:
            body += "\n```python\ndef funcion_%d():\n    return %d\n```" % (i, i)
        messages.append({"role": "user" if i % 2 == 0 else "assistant", "content": body})
    return messages


def assistant_heavy(turns=55, words=30):
    """Historial donde la prosa del asistente domina: el resumen tiene espacio."""
    messages = [{"role": "system", "content": "REGLA FIJA: no borrar el historial"}]
    messages += [{"role": "user", "content": "continua"}, {"role": "assistant", "content": "ok"}]
    for i in range(turns):
        messages.append({"role": "assistant", "content": f"salida {i} " + "dato " * words})
        if i % 3 == 0:
            messages.append({"role": "user", "content": f"y ahora {i}"})
    return messages


class StubUpstream:
    """Servidor Ollama simulado: registra cuerpos y responde JSON o NDJSON."""

    def __init__(self):
        self.captured = []
        self.delay = 0.0
        stub = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):
                return

            def do_GET(self):
                stub.captured.append({"method": "GET", "path": self.path, "raw": b""})
                body = json.dumps({"models": [{"name": "hermes3:8b"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                stub.captured.append({"method": "POST", "path": self.path, "raw": raw,
                                      "headers": dict(self.headers)})
                if stub.delay:
                    time.sleep(stub.delay)
                try:
                    payload = json.loads(raw.decode("utf-8"))
                except ValueError:
                    payload = {}
                if self.path.startswith("/api/chat") and payload.get("stream"):
                    self._stream(payload)
                    return
                body = json.dumps({"ok": True,
                                   "received": len(payload.get("messages", [])),
                                   "chars": len(raw)}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _stream(self, payload):
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                for i in range(5):
                    line = json.dumps({"message": {"content": f"tok{i}"}, "done": False}) + "\n"
                    chunk = line.encode()
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
                    self.wfile.flush()
                    time.sleep(0.01)
                final = json.dumps({"done": True}).encode()
                self.wfile.write(b"%x\r\n%s\r\n" % (len(final), final))
                self.wfile.write(b"0\r\n\r\n")
                self.wfile.flush()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def last(self):
        return self.captured[-1] if self.captured else None


@pytest.fixture()
def upstream():
    stub = StubUpstream()
    yield stub
    stub.close()


def start_proxy(upstream_url, **overrides):
    params = dict(upstream=upstream_url, host="127.0.0.1", port=0, quiet=True)
    params.update(overrides)
    proxy = CompactionProxy(ProxyConfig(**params))
    port = proxy.start()
    return proxy, port


def post(port, path, payload, headers=None, timeout=15):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
    base = {"Content-Type": "application/json"}
    base.update(headers or {})
    conn.request("POST", path, body=body, headers=base)
    response = conn.getresponse()
    data = response.read()
    conn.close()
    return response, data


def get(port, path, timeout=15):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    conn.request("GET", path)
    response = conn.getresponse()
    data = response.read()
    conn.close()
    return response, data


# ---------------------------------------------------------------- configuracion
def test_refuses_non_loopback_without_flag():
    with pytest.raises(ProxyConfigError):
        CompactionProxy(ProxyConfig(host="0.0.0.0", port=0))


def test_invalid_level_rejected():
    with pytest.raises(ValueError):
        CompactionProxy(ProxyConfig(level="ultra", port=0))


def test_status_endpoint(upstream):
    proxy, port = start_proxy(upstream.url)
    try:
        response, data = get(port, "/nscp/status")
        payload = json.loads(data)
        assert response.status == 200
        assert payload["upstream"] == upstream.url
        assert payload["level"] == "safe"
        assert payload["counters"]["requests"] == 0
    finally:
        proxy.stop()


# ---------------------------------------------------------------- passthrough
def test_passthrough_byte_identical_below_trigger(upstream):
    proxy, port = start_proxy(upstream.url, num_ctx=8192)
    try:
        payload = {"model": "hermes3:8b",
                   "messages": make_history(4, 5),
                   "options": {"num_ctx": 8192}}
        raw = json.dumps(payload).encode()
        response, _ = post(port, "/api/chat", raw)
        assert response.status == 200
        assert response.getheader("X-NSCP-Compaction") == "skipped"
        assert upstream.last()["raw"] == raw
    finally:
        proxy.stop()


def test_client_can_disable_compaction(upstream):
    proxy, port = start_proxy(upstream.url, num_ctx=1024)
    try:
        payload = {"messages": make_history(40, 40), "options": {"num_ctx": 1024}}
        raw = json.dumps(payload).encode()
        response, _ = post(port, "/api/chat", raw, headers={"X-NSCP-Compaction": "off"})
        report = json.loads(get(port, "/nscp/report")[1])
        assert response.getheader("X-NSCP-Compaction") == "skipped"
        assert report["reason"] == "client_disabled"
        assert upstream.last()["raw"] == raw
    finally:
        proxy.stop()


def test_malformed_json_is_forwarded_untouched(upstream):
    proxy, port = start_proxy(upstream.url)
    try:
        response, _ = post(port, "/api/chat", b"{not json")
        assert response.status == 200
        assert response.getheader("X-NSCP-Compaction") == "skipped"
        assert upstream.last()["raw"] == b"{not json"
    finally:
        proxy.stop()


def test_tool_protocol_is_not_compacted(upstream):
    proxy, port = start_proxy(upstream.url, num_ctx=512)
    try:
        messages = make_history(40, 40)
        messages.insert(2, {"role": "tool", "content": "salida de herramienta " * 200})
        response, _ = post(port, "/api/chat", {"messages": messages, "options": {"num_ctx": 512}})
        report = json.loads(get(port, "/nscp/report")[1])
        assert response.getheader("X-NSCP-Compaction") == "skipped"
        assert report["reason"] == "tool_protocol"
    finally:
        proxy.stop()


def test_missing_num_ctx_skips_when_fallback_disabled(upstream):
    proxy, port = start_proxy(upstream.url, num_ctx=0)
    try:
        response, _ = post(port, "/api/chat", {"messages": make_history(40, 40)})
        report = json.loads(get(port, "/nscp/report")[1])
        assert response.getheader("X-NSCP-Compaction") == "skipped"
        assert report["reason"] == "no_num_ctx"
    finally:
        proxy.stop()


def test_non_chat_endpoints_pass_through(upstream):
    proxy, port = start_proxy(upstream.url)
    try:
        response, data = get(port, "/api/tags")
        assert response.status == 200
        assert json.loads(data)["models"][0]["name"] == "hermes3:8b"
        assert upstream.last()["path"] == "/api/tags"
    finally:
        proxy.stop()


# ---------------------------------------------------------------- compactacion
def test_compaction_applied_and_report_exposed(upstream):
    proxy, port = start_proxy(upstream.url, num_ctx=1200, level="safe")
    try:
        payload = {"model": "hermes3:8b", "messages": make_history(50, 20),
                   "options": {"num_ctx": 1200}}
        response, _ = post(port, "/api/chat", payload)
        assert response.status == 200
        assert response.getheader("X-NSCP-Compaction") == "applied"
        before = int(response.getheader("X-NSCP-Tokens-Before"))
        after = int(response.getheader("X-NSCP-Tokens-After"))
        assert after < before and after <= 1200
        received = json.loads(upstream.last()["raw"])["messages"]
        assert received[0]["role"] == "system"
        assert len(received) < len(payload["messages"])
        report = json.loads(get(port, "/nscp/report")[1])
        assert report["status"] == "applied"
        assert report["num_ctx_source"] == "client"
        assert report["verification"]["facts_total"] >= 0
        assert report["actions"]["kept_recent"] == 8
        assert report["compression_ratio"] >= 1
        status = json.loads(get(port, "/nscp/status")[1])
        assert status["counters"]["applied"] == 1
        assert status["counters"]["tokens_saved_total"] == before - after
    finally:
        proxy.stop()


def test_code_turns_are_never_offloaded(upstream, tmp_path):
    proxy, port = start_proxy(upstream.url, num_ctx=2000, level="balanced",
                              offload_dir=str(tmp_path / "offload"))
    try:
        bulky = [{"role": "system", "content": "REGLA FIJA: no borrar el historial"}]
        for i in range(3):
            bulky.append({"role": "assistant", "content": f"informe {i} " + "dato " * 700})
        bulky.append({"role": "assistant",
                      "content": "```python\ndef funcion() -> int:\n    return 1\n```"})
        for i in range(8):
            bulky.append({"role": "user" if i % 2 == 0 else "assistant",
                          "content": f"corto {i} " + "texto " * 10})
        payload = {"messages": bulky, "options": {"num_ctx": 2000}}
        response, _ = post(port, "/api/chat", payload)
        received = json.loads(upstream.last()["raw"])["messages"]
        report = json.loads(get(port, "/nscp/report")[1])
        assert response.status == 200
        assert report["actions"]["offloaded"] >= 1
        assert report["actions"]["code_turns_kept"] >= 1
        for message in received:
            assert "offloaded-" not in message["content"] or "```" not in message["content"]
        assert any("```python" in m["content"] for m in received)
    finally:
        proxy.stop()


def test_strict_gate_blocks_and_forwards_original(upstream):
    proxy, port = start_proxy(upstream.url, num_ctx=1200, strict=True)
    try:
        payload = {"messages": make_history(50, 20), "options": {"num_ctx": 1200}}
        raw = json.dumps(payload).encode()
        response, _ = post(port, "/api/chat", raw)
        assert response.status == 200
        assert response.getheader("X-NSCP-Compaction") == "blocked"
        assert response.getheader("X-NSCP-Blocked") == "1"
        assert upstream.last()["raw"] == raw
        report = json.loads(get(port, "/nscp/report")[1])
        assert report["blocked"] is True and report["gate_reasons"]
    finally:
        proxy.stop()


def test_on_block_error_returns_409_without_upstream_call(upstream):
    proxy, port = start_proxy(upstream.url, num_ctx=1200, strict=True, on_block="error")
    try:
        before = len(upstream.captured)
        response, data = post(port, "/api/chat",
                              {"messages": make_history(50, 20), "options": {"num_ctx": 1200}})
        assert response.status == 409
        assert json.loads(data)["error"] == "compaction_blocked"
        assert len(upstream.captured) == before
    finally:
        proxy.stop()


def test_report_by_request_id(upstream):
    proxy, port = start_proxy(upstream.url, num_ctx=1200)
    try:
        response, _ = post(port, "/api/chat",
                           {"messages": make_history(50, 20), "options": {"num_ctx": 1200}})
        rid = response.getheader("X-NSCP-Compaction-Request")
        report = json.loads(get(port, f"/nscp/report?id={rid}")[1])
        assert report["request_id"] == rid
        missing, _ = get(port, "/nscp/report?id=desconocido")
        assert missing.status == 404
    finally:
        proxy.stop()


# ---------------------------------------------------------------- streaming y errores
def test_streaming_chunks_relayed_in_order(upstream):
    proxy, port = start_proxy(upstream.url, num_ctx=8192)
    try:
        response, data = post(port, "/api/chat",
                              {"messages": make_history(2, 5), "stream": True,
                               "options": {"num_ctx": 8192}})
        lines = [json.loads(line) for line in data.decode().splitlines() if line.strip()]
        assert response.status == 200
        assert [line.get("message", {}).get("content") for line in lines[:-1]] == \
            [f"tok{i}" for i in range(5)]
        assert lines[-1]["done"] is True
    finally:
        proxy.stop()


def test_oversized_body_rejected(upstream):
    proxy, port = start_proxy(upstream.url, max_body_bytes=1024)
    try:
        response, data = post(port, "/api/chat", {"messages": make_history(20, 60)})
        assert response.status == 413
        assert "error" in json.loads(data)
    finally:
        proxy.stop()


def test_upstream_down_returns_502():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        dead_port = probe.getsockname()[1]
    proxy, port = start_proxy(f"http://127.0.0.1:{dead_port}")
    try:
        response, data = post(port, "/api/chat", {"messages": make_history(2, 5)})
        assert response.status == 502
        assert json.loads(data)["error"] == "upstream_unavailable"
        assert json.loads(get(port, "/nscp/status")[1])["counters"]["upstream_failures"] == 1
    finally:
        proxy.stop()


def test_concurrency_limit_returns_429(upstream):
    upstream.delay = 0.6
    proxy, port = start_proxy(upstream.url, max_concurrency=1, queue_timeout=0.05)
    results = []

    def call():
        try:
            response, _ = post(port, "/api/chat", {"messages": make_history(2, 5)})
            results.append(response.status)
        except Exception as exc:  # pragma: no cover - diagnostico
            results.append(repr(exc))

    try:
        threads = [threading.Thread(target=call) for _ in range(2)]
        threads[0].start()
        time.sleep(0.15)
        threads[1].start()
        for thread in threads:
            thread.join(timeout=20)
        assert 429 in results
    finally:
        proxy.stop()


# ---------------------------------------------------------------- cache
def test_summary_cache_avoids_second_model_call(upstream, tmp_path):
    calls = []

    def summarizer(turns):
        calls.append(len(turns))
        return "RESUMEN: " + "; ".join(t.content[:12] for t in turns)

    cache_path = str(tmp_path / "summary-cache.db")
    proxy, port = start_proxy(upstream.url, num_ctx=1200, cache_path=cache_path)
    proxy2 = CompactionProxy(ProxyConfig(upstream=upstream.url, port=0, num_ctx=1200,
                                         quiet=True, cache_path=cache_path), summarizer=summarizer)
    port2 = proxy2.start()
    try:
        payload = {"messages": assistant_heavy(), "options": {"num_ctx": 1200}}
        first = post(port2, "/api/chat", payload)[0]
        second = post(port2, "/api/chat", payload)[0]
        assert first.getheader("X-NSCP-Compaction") == "applied"
        assert second.getheader("X-NSCP-Compaction") == "applied"
        assert len(calls) == 1
        report = json.loads(get(port2, "/nscp/report")[1])
        assert report["summarizer"]["hits"] == 1
        assert report["summarizer"]["cache"]["entries"] == 1
    finally:
        proxy2.stop()
        proxy.stop()
    cache = SummaryCache(cache_path)
    try:
        assert cache.size() == 1
    finally:
        cache.close()


def test_cache_failure_does_not_break_compaction(upstream, tmp_path):
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x")
    proxy, port = start_proxy(upstream.url, num_ctx=1200,
                              cache_path=str(blocker / "cache.db"))
    try:
        response, _ = post(port, "/api/chat",
                           {"messages": make_history(50, 20), "options": {"num_ctx": 1200}})
        assert response.status == 200
        assert proxy.summarizer_snapshot().get("cache") is None
    finally:
        proxy.stop()


def test_check_mode_validates_without_binding(capsys):
    from npsc_proxy import run_cli
    code = run_cli(["--check", "--num-ctx", "2048", "--level", "balanced"])
    out = capsys.readouterr().out
    assert code == 0 and json.loads(out)["trigger_tokens"] == 1638
