"""Proxy HTTP compatible con la API de Ollama que compacta el historial al vuelo.

`npsc-proxy` se coloca delante de un servidor Ollama local (`127.0.0.1:11434`)
y escucha en `127.0.0.1:11435`. Toda la API se reenvia sin tocar; solo
`POST /api/chat` pasa por el compactor:

```text
cliente (Hermes, Open WebUI, ...) -> 127.0.0.1:11435 (npsc-proxy)
    /api/chat  -> plan de compactacion -> compuerta -> Ollama 11434
    resto      -> passthrough byte a byte
```

Principios:

- Si no se compacta, el cuerpo se reenvia byte a byte (sin reserializar).
- Si el plan falla, se reenvia igualmente y el motivo va en el informe
  (`on_block=passthrough`); `on_block=error` responde 409 y no llama a Ollama.
- La respuesta de Ollama se retransmite en streaming, sin bufferizar el NDJSON.
- Ningun mensaje se registra en logs: solo contadores y digests.
- Escucha solo en loopback salvo `--allow-remote` explicito.

No es un servidor de produccion: sin TLS, sin autenticacion, un proceso local.
El numero de tokens es una estimacion (~4 caracteres/token), declarada como tal
en el informe; no es un conteo de tokenizer.
"""

from __future__ import annotations

import argparse
import functools
import json
import socket
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Dict, List, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, build_opener

from compaction_summary_cache import CachingSummarizer, SummaryCache, SummaryCacheError
from compaction_verifier import DEFAULT_GATE_POLICY, CompactionBlocked, compact_with_gate
from compression_policy import get_policy
from context_compactor import TurnView, estimate_tokens
from npsc_compact_cli import load_gate_policy

PROXY_SCHEMA = "neuroprompt/proxy-compaction/v1"
CHAT_PATH = "/api/chat"
DEFAULT_PORT = 11435
DEFAULT_UPSTREAM = "http://127.0.0.1:11434"
DEFAULT_NUM_CTX_FALLBACK = 4096
DEFAULT_MAX_BODY = 32 * 1024 * 1024
DEFAULT_MAX_CONCURRENCY = 4
DEFAULT_QUEUE_TIMEOUT = 30.0
DEFAULT_UPSTREAM_TIMEOUT = 900.0
MAX_REPORTS = 64
MAX_REPORT_BYTES = 24 * 1024
VALID_ROLES = ("system", "user", "assistant")
HOP_BY_HOP = frozenset({
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailer", "trailers", "transfer-encoding", "upgrade", "host",
    "content-length",
})
# BaseHTTPRequestHandler ya emite Server y Date propios; no se duplican.
_SKIP_UPSTREAM = HOP_BY_HOP | {"server", "date"}
_LOOPBACK = frozenset({"127.0.0.1", "::1", "localhost"})


class ProxyConfigError(ValueError):
    """Configuracion invalida; se detecta antes de abrir el socket."""


class _HttpError(Exception):
    def __init__(self, status, message, *, payload=None, close=False):
        super().__init__(message)
        self.status = status
        self.message = message
        self.payload = payload
        self.close = close


@dataclass
class ProxyConfig:
    upstream: str = DEFAULT_UPSTREAM
    host: str = "127.0.0.1"
    port: int = DEFAULT_PORT
    level: str = "safe"
    num_ctx: int = DEFAULT_NUM_CTX_FALLBACK
    strict: bool = False
    protect_users: bool = True
    on_block: str = "passthrough"
    offload_dir: Optional[str] = None
    cache_path: Optional[str] = None
    cache_max_entries: int = 2048
    summarizer: str = "none"
    summarizer_model: str = "qwen3.5:4b-q4_K_M"
    max_body_bytes: int = DEFAULT_MAX_BODY
    max_concurrency: int = DEFAULT_MAX_CONCURRENCY
    queue_timeout: float = DEFAULT_QUEUE_TIMEOUT
    upstream_timeout: float = DEFAULT_UPSTREAM_TIMEOUT
    allow_remote: bool = False
    quiet: bool = False

    def validate(self):
        if not isinstance(self.upstream, str) or urlsplit(self.upstream).scheme not in ("http", "https"):
            raise ProxyConfigError("upstream debe ser una URL http(s)")
        if not urlsplit(self.upstream).netloc:
            raise ProxyConfigError("upstream necesita host:puerto")
        if type(self.port) is not int or not 0 <= self.port <= 65535:
            raise ProxyConfigError("puerto fuera de rango")
        get_policy(self.level)  # lanza si el nivel no existe
        if type(self.num_ctx) is not int or self.num_ctx < 0:
            raise ProxyConfigError("num_ctx debe ser un entero >= 0 (0 = no compactar sin num_ctx del cliente)")
        if self.strict and self.summarizer not in ("none", "ollama"):
            raise ProxyConfigError("summarizer desconocido")
        if self.summarizer not in ("none", "ollama"):
            raise ProxyConfigError("summarizer debe ser 'none' u 'ollama'")
        if self.on_block not in ("passthrough", "error"):
            raise ProxyConfigError("on_block debe ser 'passthrough' o 'error'")
        if type(self.max_body_bytes) is not int or self.max_body_bytes < 1024:
            raise ProxyConfigError("max_body_bytes demasiado pequeno")
        if type(self.max_concurrency) is not int or self.max_concurrency < 1:
            raise ProxyConfigError("max_concurrency debe ser >= 1")
        if self.queue_timeout <= 0 or self.upstream_timeout <= 0:
            raise ProxyConfigError("los timeouts deben ser positivos")
        if not self.allow_remote and self.host not in _LOOPBACK:
            raise ProxyConfigError(
                f"host {self.host!r} no es loopback; usa --allow-remote si es intencional")
        return self


@dataclass
class Plan:
    """Resultado del planificador: cuerpo a enviar y metadatos del informe."""
    body: bytes
    report: dict
    status: str = "skipped"


@dataclass
class Counters:
    requests: int = 0
    applied: int = 0
    skipped: int = 0
    blocked: int = 0
    errors: int = 0
    upstream_failures: int = 0
    busy: int = 0
    tokens_before: int = 0
    tokens_after: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def bump(self, name, amount=1):
        with self.lock:
            setattr(self, name, getattr(self, name) + amount)

    def snapshot(self):
        with self.lock:
            saved = self.tokens_before - self.tokens_after
            return {"requests": self.requests, "applied": self.applied, "skipped": self.skipped,
                    "blocked": self.blocked, "errors": self.errors,
                    "upstream_failures": self.upstream_failures, "busy": self.busy,
                    "tokens_before_total": self.tokens_before,
                    "tokens_after_total": self.tokens_after,
                    "tokens_saved_total": saved,
                    "token_accounting": "content_only_estimate"}


class ReportStore:
    """Ultimos informes en memoria, acotado y con acceso por id."""

    def __init__(self, max_items=MAX_REPORTS):
        self.max_items = max_items
        self._items: Dict[str, dict] = {}
        self._order: List[str] = []
        self._lock = threading.Lock()

    def put(self, report):
        rid = report.get("request_id")
        if not rid:
            return
        with self._lock:
            if rid not in self._items:
                self._order.append(rid)
            self._items[rid] = report
            while len(self._order) > self.max_items:
                self._items.pop(self._order.pop(0), None)

    def get(self, rid):
        with self._lock:
            return self._items.get(rid)

    def last(self):
        with self._lock:
            return self._items[self._order[-1]] if self._order else None


def _bounded_report(report):
    """Recorta el informe si excede el presupuesto de memoria del proxy."""
    encoded = json.dumps(report, ensure_ascii=False)
    if len(encoded.encode("utf-8")) <= MAX_REPORT_BYTES:
        return report
    trimmed = dict(report)
    ver = dict(trimmed.get("verification") or {})
    ver.pop("gate_reasons", None)
    trimmed["verification"] = ver
    trimmed["truncated"] = True
    return trimmed


def _summarize_detail(report):
    ver = report.get("verification") or {}
    keys = ("score", "fact_retention", "facts_total", "facts_lost", "code_blocks_lost",
            "critical_losses", "status", "gate_reasons")
    out = {k: ver[k] for k in keys if k in ver}
    if isinstance(out.get("critical_losses"), list):
        out["critical_losses"] = out["critical_losses"][:8]
    return out


class CompactionProxy:
    """Servidor proxy + planificador. `start()` no bloquea; `serve_forever()` si."""

    def __init__(self, config: ProxyConfig, *, summarizer: Optional[Callable] = None):
        self.config = config.validate()
        self.counters = Counters()
        self.reports = ReportStore()
        self._semaphore = threading.BoundedSemaphore(config.max_concurrency)
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._cache: Optional[SummaryCache] = None
        self.summarizer_stats: Dict[str, object] = {}
        self._summarizer = self._build_summarizer(summarizer)
        self._gate_policy = load_gate_policy() or dict(DEFAULT_GATE_POLICY)

    # -- construccion -------------------------------------------------------
    def _build_summarizer(self, injected):
        if injected is not None:
            inner = injected
            model = "injected"
        elif self.config.summarizer == "ollama":
            from summarizer import summarize_turns
            model = self.config.summarizer_model
            inner = functools.partial(summarize_turns, model=model,
                                      strict=False, timeout=240.0)
        else:
            return None
        if self.config.cache_path is None:
            self.summarizer_stats = {"model": model, "cache": None}
            return inner
        try:
            self._cache = SummaryCache(self.config.cache_path,
                                       max_entries=self.config.cache_max_entries)
        except (SummaryCacheError, OSError) as exc:
            # La cache es una optimizacion: sin ella se resume igual.
            self.summarizer_stats = {"model": model, "cache": None,
                                     "cache_error": str(exc)}
            return inner
        wrapped = CachingSummarizer(inner, self._cache, level=self.config.level, model=model)
        self.summarizer_stats = {"model": model}
        return wrapped

    def summarizer_snapshot(self):
        snap = dict(self.summarizer_stats)
        if isinstance(self._summarizer, CachingSummarizer):
            snap.update(self._summarizer.stats())
        return snap

    # -- ciclo de vida ------------------------------------------------------
    def start(self):
        proxy = self
        handler = _make_handler(proxy)

        class _Server(ThreadingHTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        self._server = _Server((self.config.host, self.config.port), handler)
        self._thread = threading.Thread(target=self._server.serve_forever,
                                        name="npsc-proxy", daemon=True)
        self._thread.start()
        return self.port

    @property
    def port(self):
        return self._server.server_address[1] if self._server else self.config.port

    def serve_forever(self):
        proxy = self
        handler = _make_handler(proxy)

        class _Server(ThreadingHTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        self._server = _Server((self.config.host, self.config.port), handler)
        try:
            self._server.serve_forever(poll_interval=0.2)
        finally:
            self.stop()

    def stop(self):
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=5)
        self._thread = None
        if self._cache is not None:
            self._cache.close()
            self._cache = None

    # -- planificador -------------------------------------------------------
    def plan_chat(self, raw: bytes, headers) -> Plan:
        """Decide y construye el cuerpo que se enviara a Ollama."""
        rid = uuid.uuid4().hex[:12]
        report = {"schema": PROXY_SCHEMA, "request_id": rid, "status": "skipped",
                  "reason": None, "level": self.config.level, "strict": self.config.strict,
                  "token_accounting": "content_only_estimate"}
        if str(headers.get("X-NSCP-Compaction", "")).lower() == "off":
            return self._skip(report, raw, "client_disabled")
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return self._skip(report, raw, "invalid_json")
        if not isinstance(data, dict) or not isinstance(data.get("messages"), list):
            return self._skip(report, raw, "no_messages")
        messages = data["messages"]
        if not messages:
            return self._skip(report, raw, "empty_messages")
        for message in messages:
            if not isinstance(message, dict):
                return self._skip(report, raw, "unsupported_message_shape")
            if message.get("role") == "tool" or message.get("tool_calls"):
                return self._skip(report, raw, "tool_protocol")
            if message.get("role") not in VALID_ROLES:
                return self._skip(report, raw, "unsupported_role")
            if not isinstance(message.get("content"), str):
                return self._skip(report, raw, "non_text_content")
            if message.get("images"):
                return self._skip(report, raw, "non_text_content")

        num_ctx, source = self._num_ctx(data)
        report["num_ctx"] = num_ctx
        report["num_ctx_source"] = source
        if not num_ctx:
            reason = ("invalid_num_ctx" if source.startswith("invalid") else "no_num_ctx")
            return self._skip(report, raw, reason)

        views = [TurnView(str(m["role"]), m["content"], estimate_tokens(m["content"]),
                          bool(m.get("pinned", False))) for m in messages]
        before = sum(v.token_count for v in views)
        report["tokens_before"] = before
        self.counters.bump("tokens_before", before)
        if before < get_policy(self.config.level).triggers_at(num_ctx):
            report["tokens_after"] = before
            self.counters.bump("tokens_after", before)
            return self._skip(report, raw, "below_trigger")

        try:
            compacted, comp = compact_with_gate(
                views, num_ctx, self.config.level, self._summarizer,
                self.config.offload_dir, None, self.config.strict, self._gate_policy,
                protect_users=self.config.protect_users)
        except CompactionBlocked as exc:
            report["blocked"] = True
            report["gate_reasons"] = list(exc.reasons)[:8]
            report["compaction"] = exc.report.get("actions", {})
            report["verification"] = _summarize_detail({"verification": exc.report.get("verification", {})})
            report["tokens_after"] = before
            self.counters.bump("tokens_after", before)
            self.counters.bump("blocked")
            if self.config.on_block == "error":
                raise _HttpError(409, "compaction_blocked",
                                 payload={"error": "compaction_blocked",
                                          "reasons": report["gate_reasons"],
                                          "request_id": rid,
                                          "report": report["request_id"]})
            report["reason"] = "blocked_strict"
            report["status"] = "blocked"
            self.reports.put(_bounded_report(report))
            return Plan(raw, report, "blocked")
        except ValueError as exc:
            report["error"] = str(exc)
            report["tokens_after"] = before
            self.counters.bump("tokens_after", before)
            return self._skip(report, raw, "compaction_error")

        after = int(comp.get("tokens_after") or 0)
        if after >= before:
            # Envolver el historial sin reducirlo empeora el prompt: no se aplica.
            report["no_gain"] = True
            report["tokens_after_planned"] = after
            return self._skip(report, raw, "no_gain")
        new_data = dict(data)
        new_data["messages"] = compacted
        body = json.dumps(new_data, ensure_ascii=False).encode("utf-8")
        report.update({"status": "applied", "reason": "compacted",
                       "tokens_after": after,
                       "compression_ratio": comp.get("compression_ratio"),
                       "actions": comp.get("actions", {}),
                       "verification": _summarize_detail(comp),
                       "summarizer": self.summarizer_snapshot()})
        self.counters.bump("applied")
        self.counters.bump("tokens_after", after)
        self.reports.put(_bounded_report(report))
        return Plan(body, report, "applied")

    def _skip(self, report, raw, reason):
        report["reason"] = reason
        if report.get("tokens_before") is not None and report.get("tokens_after") is None:
            report["tokens_after"] = report["tokens_before"]
        self.counters.bump("skipped")
        self.reports.put(_bounded_report(report))
        return Plan(raw, report, "skipped")

    def _num_ctx(self, data):
        options = data.get("options")
        if isinstance(options, dict):
            value = options.get("num_ctx")
            if type(value) is int and value > 0:
                return value, "client"
            if value is not None:
                return 0, "invalid_client_num_ctx"
        if self.config.num_ctx > 0:
            return self.config.num_ctx, "fallback_assumed"
        return 0, "absent"

    # -- HTTP -------------------------------------------------------------
    def dispatch(self, handler: BaseHTTPRequestHandler):
        parsed = urlsplit(handler.path)
        method = handler.command.upper()
        try:
            if method in ("GET", "HEAD") and parsed.path == "/nscp/status":
                return self._send_json(handler, 200, self.status_payload())
            if method in ("GET", "HEAD") and parsed.path == "/nscp/report":
                query = parse_qs(parsed.query)
                rid = (query.get("id") or [""])[0]
                report = self.reports.get(rid) if rid else self.reports.last()
                if report is None:
                    return self._send_json(handler, 404, {"error": "no_report"})
                return self._send_json(handler, 200, report)
            if method == "POST" and parsed.path == CHAT_PATH:
                return self._chat(handler)
            return self._passthrough(handler, method)
        except _HttpError as exc:
            self.counters.bump("errors")
            payload = exc.payload if exc.payload is not None else {"error": exc.message}
            self._send_json(handler, exc.status, payload,
                            close=exc.close or exc.status >= 500)

    def _chat(self, handler):
        if not self._semaphore.acquire(timeout=self.config.queue_timeout):
            self.counters.bump("busy")
            raise _HttpError(429, "proxy ocupado: demasiadas peticiones simultaneas")
        started = time.monotonic()
        plan = None
        try:
            raw = self._read_body(handler)
            plan = self.plan_chat(raw, handler.headers)
            report = plan.report
            report["client"] = _client_label(handler)
            extra = {"X-NSCP-Compaction": plan.status,
                     "X-NSCP-Compaction-Request": report.get("request_id", "")}
            if plan.status == "applied":
                extra["X-NSCP-Tokens-Before"] = str(report.get("tokens_before", ""))
                extra["X-NSCP-Tokens-After"] = str(report.get("tokens_after", ""))
                score = (report.get("verification") or {}).get("score")
                if score is not None:
                    extra["X-NSCP-Verification-Score"] = str(score)
            elif plan.status == "blocked":
                extra["X-NSCP-Blocked"] = "1"
            self._forward(handler, "POST", handler.path, plan.body,
                          content_type="application/json", extra_headers=extra)
        finally:
            elapsed = int((time.monotonic() - started) * 1000)
            if plan is not None:
                self._log(f"/api/chat {plan.status} {plan.report.get('reason', '-')} {elapsed}ms")
            else:
                self._log(f"/api/chat error {elapsed}ms")
            self._semaphore.release()

    def _passthrough(self, handler, method):
        body = b""
        if method in ("POST", "PUT", "PATCH"):
            body = self._read_body(handler)
        self._forward(handler, method, handler.path, body or None)

    def _read_body(self, handler):
        if handler.headers.get("Transfer-Encoding"):
            raise _HttpError(411, "cuerpo con Transfer-Encoding no soportado; envia Content-Length", close=True)
        raw_length = handler.headers.get("Content-Length")
        if raw_length is None:
            return b""
        try:
            length = int(raw_length)
        except ValueError:
            raise _HttpError(400, "Content-Length invalido", close=True)
        if length < 0 or length > self.config.max_body_bytes:
            raise _HttpError(413, f"cuerpo mayor que {self.config.max_body_bytes} bytes", close=True)
        data = handler.rfile.read(length)
        if len(data) != length:
            raise _HttpError(400, "cuerpo incompleto", close=True)
        return data

    def _forward(self, handler, method, path, body, *, content_type=None, extra_headers=None):
        url = self.config.upstream.rstrip("/") + path
        headers = {}
        for name, value in handler.headers.items():
            if name.lower() in HOP_BY_HOP or name.lower().startswith("x-nscp-"):
                continue
            headers[name] = value
        headers.setdefault("Accept-Encoding", "identity")
        if content_type:
            headers["Content-Type"] = content_type
        request = Request(url, data=body, headers=headers, method=method)
        try:
            response = build_opener().open(request, timeout=self.config.upstream_timeout)
        except HTTPError as exc:
            response = exc  # se relaya tal cual (4xx/5xx del upstream)
        except (URLError, socket.timeout, OSError) as exc:
            self.counters.bump("upstream_failures")
            self._send_json(handler, 502, {"error": "upstream_unavailable",
                                          "detail": str(getattr(exc, "reason", exc))},
                            close=True)
            return
        try:
            self._relay(handler, response, extra_headers or {})
        finally:
            try:
                response.close()
            except Exception:  # noqa: BLE001 - cierre best-effort del socket upstream
                pass

    def _relay(self, handler, response, extra_headers):
        status = getattr(response, "status", None) or getattr(response, "code", 502)
        upstream_headers = list(response.headers.items())
        length = None
        for name, value in upstream_headers:
            if name.lower() == "content-length":
                try:
                    length = int(value)
                except ValueError:
                    length = None
        handler.send_response(status)
        for name, value in upstream_headers:
            if name.lower() in _SKIP_UPSTREAM:
                continue
            handler.send_header(name, value)
        for name, value in extra_headers.items():
            handler.send_header(name, value)
        chunked = length is None
        if chunked:
            handler.send_header("Transfer-Encoding", "chunked")
        else:
            handler.send_header("Content-Length", str(length))
        handler.end_headers()
        try:
            handler.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            return
        sent = 0
        try:
            while True:
                chunk = response.read(8192)
                if not chunk:
                    break
                if chunked:
                    handler.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
                else:
                    handler.wfile.write(chunk)
                handler.wfile.flush()
                sent += len(chunk)
                if length is not None and sent >= length:
                    break
        except (BrokenPipeError, ConnectionResetError, socket.timeout):
            return
        if chunked:
            try:
                handler.wfile.write(b"0\r\n\r\n")
                handler.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                return

    def _send_json(self, handler, status, payload, *, close=False):
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        try:
            handler.send_response(status)
            handler.send_header("Content-Type", "application/json; charset=utf-8")
            handler.send_header("Content-Length", str(len(body)))
            handler.send_header("X-NSCP-Proxy", "1")
            if close:
                handler.send_header("Connection", "close")
                handler.close_connection = True
            handler.end_headers()
            if handler.command.upper() != "HEAD":
                handler.wfile.write(body)
                handler.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            return

    def status_payload(self):
        return {"schema": "neuroprompt/proxy-status/v1",
                "upstream": self.config.upstream,
                "listen": f"http://{self.config.host}:{self.port}",
                "level": self.config.level, "strict": self.config.strict,
                "protect_users": self.config.protect_users,
                "num_ctx_fallback": self.config.num_ctx,
                "summarizer": self.summarizer_snapshot(),
                "counters": self.counters.snapshot(),
                "last_report": (self.reports.last() or {}).get("request_id")}

    def _log(self, text):
        if not self.config.quiet:
            print(f"[npsc-proxy] {text}", file=sys.stderr, flush=True)


def _client_label(handler):
    try:
        host = handler.client_address[0]
    except (IndexError, TypeError):
        host = "?"
    agent = str(handler.headers.get("User-Agent", ""))[:60]
    return {"host": host, "user_agent": agent}


def _make_handler(proxy: CompactionProxy):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "npsc-proxy/0.1"
        sys_version = ""

        def setup(self):
            super().setup()
            try:
                self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass

        def do_GET(self):
            proxy.dispatch(self)

        def do_HEAD(self):
            proxy.dispatch(self)

        def do_POST(self):
            proxy.dispatch(self)

        def do_PUT(self):
            proxy.dispatch(self)

        def do_DELETE(self):
            proxy.dispatch(self)

        def log_message(self, fmt, *args):
            return  # el proxy registra su propia linea, sin contenido del prompt

        def log_error(self, fmt, *args):
            return

    return Handler


def build_parser():
    p = argparse.ArgumentParser(
        prog="npsc-proxy",
        description="Proxy compatible con Ollama que compacta el historial de /api/chat")
    p.add_argument("--upstream", default=DEFAULT_UPSTREAM)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=DEFAULT_PORT)
    p.add_argument("--level", choices=["safe", "balanced", "aggressive"], default="safe")
    p.add_argument("--num-ctx", type=int, default=DEFAULT_NUM_CTX_FALLBACK,
                   help="ventana usada si la peticion no trae options.num_ctx (0 = no compactar)")
    p.add_argument("--strict", action="store_true",
                   help="compuerta estricta: una compactacion con perdida se reenvia sin compactar")
    p.add_argument("--protect-users", action=argparse.BooleanOptionalAction, default=True,
                   help="conserva verbatim cada turno de usuario (por defecto si)")
    p.add_argument("--on-block", choices=["passthrough", "error"], default="passthrough")
    p.add_argument("--offload-dir")
    p.add_argument("--cache", dest="cache_path",
                   help="ruta SQLite para cache de resumenes (recomendado con --summarizer ollama)")
    p.add_argument("--summarizer", choices=["none", "ollama"], default="none")
    p.add_argument("--summarizer-model", default="qwen3.5:4b-q4_K_M")
    p.add_argument("--max-body-bytes", type=int, default=DEFAULT_MAX_BODY)
    p.add_argument("--max-concurrency", type=int, default=DEFAULT_MAX_CONCURRENCY)
    p.add_argument("--queue-timeout", type=float, default=DEFAULT_QUEUE_TIMEOUT)
    p.add_argument("--upstream-timeout", type=float, default=DEFAULT_UPSTREAM_TIMEOUT)
    p.add_argument("--allow-remote", action="store_true")
    p.add_argument("--check", action="store_true", help="valida la configuracion y sale")
    p.add_argument("--quiet", action="store_true")
    return p


def run_cli(argv=None):
    args = build_parser().parse_args(argv)
    config = ProxyConfig(
        upstream=args.upstream, host=args.host, port=args.port, level=args.level,
        num_ctx=args.num_ctx, strict=args.strict, protect_users=args.protect_users,
        on_block=args.on_block,
        offload_dir=args.offload_dir, cache_path=args.cache_path,
        summarizer=args.summarizer, summarizer_model=args.summarizer_model,
        max_body_bytes=args.max_body_bytes, max_concurrency=args.max_concurrency,
        queue_timeout=args.queue_timeout, upstream_timeout=args.upstream_timeout,
        allow_remote=args.allow_remote, quiet=args.quiet)
    try:
        proxy = CompactionProxy(config)
    except (ProxyConfigError, ValueError) as exc:
        print(f"[npsc-proxy] configuracion invalida: {exc}", file=sys.stderr)
        return 2
    policy = get_policy(config.level)
    plan = {"upstream": config.upstream,
            "listen": f"http://{config.host}:{config.port}",
            "level": config.level,
            "trigger_tokens": policy.triggers_at(config.num_ctx) if config.num_ctx else None,
            "keep_recent_turns": policy.keep_recent_turns,
            "strict": config.strict,
            "protect_users": config.protect_users,
            "summarizer": proxy.summarizer_snapshot(),
            "cache": config.cache_path}
    if args.check:
        print(json.dumps(plan, indent=2, ensure_ascii=False))
        proxy.stop()
        return 0
    print(json.dumps(plan, indent=2, ensure_ascii=False), file=sys.stderr)
    print(f"[npsc-proxy] escuchando en http://{config.host}:{config.port} -> {config.upstream}",
          file=sys.stderr, flush=True)
    try:
        proxy.serve_forever()
    except KeyboardInterrupt:
        print("[npsc-proxy] parada solicitada", file=sys.stderr)
    finally:
        proxy.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli())
