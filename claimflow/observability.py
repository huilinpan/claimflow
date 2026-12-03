"""轻量可观测性：trace / request ID、JSON 结构化日志、Prometheus 文本指标。

不依赖 OpenTelemetry / Prometheus 客户端，把能落地的事情做完整：
- 每个 HTTP 请求有 request_id 与 trace_id，支持 W3C traceparent 透传；
- 业务计数与耗时直方图可在 /metrics 抓取；
- 审计日志附带 request_id，后台评测任务继承提交请求的 trace_id。
"""

import json
import re
import threading
import uuid
from collections import defaultdict
from contextvars import ContextVar
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_request_id = ContextVar("claimflow_request_id", default="-")
_trace_id = ContextVar("claimflow_trace_id", default="-")

_TRACE_RE = re.compile(r"^[0-9a-f]{32}$")
_SPAN_RE = re.compile(r"^[0-9a-f]{16}$")
HISTOGRAM_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)


def set_request_id(value):
    return _request_id.set(value)


def reset_request_id(token):
    _request_id.reset(token)


def current_request_id():
    return _request_id.get()


def set_trace_id(value):
    return _trace_id.set(value)


def reset_trace_id(token):
    _trace_id.reset(token)


def current_trace_id():
    return _trace_id.get()


def new_trace_id():
    return uuid.uuid4().hex


def normalize_trace_id(value):
    """校验 32 位小写十六进制 trace id；非法返回 None。"""
    if not isinstance(value, str):
        return None
    candidate = value.strip().lower()
    if _TRACE_RE.match(candidate) and candidate != "0" * 32:
        return candidate
    return None


def parse_traceparent(value):
    """解析 W3C traceparent，返回 trace_id；缺失或格式非法返回 None。"""
    if not value:
        return None
    parts = value.strip().lower().split("-")
    if len(parts) != 4:
        return None
    version, trace_id, span_id, flags = parts
    if len(version) != 2 or version == "ff":
        return None
    if not _TRACE_RE.match(trace_id) or trace_id == "0" * 32:
        return None
    if not _SPAN_RE.match(span_id) or span_id == "0" * 16:
        return None
    if len(flags) != 2:
        return None
    return trace_id


def format_traceparent(trace_id):
    """生成带采样标记的 traceparent，用于响应头透传给上游。"""
    return f"00-{trace_id}-{uuid.uuid4().hex[:16]}-01"


def log_event(event, **fields):
    record = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "event": event,
        "request_id": current_request_id(),
        "trace_id": current_trace_id(),
    }
    record.update(fields)
    print(json.dumps(record, ensure_ascii=False, default=str), flush=True)


class Metrics:
    """进程内指标注册表：计数器 + 固定桶耗时直方图。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._counters = defaultdict(float)
        self._histograms = {}

    @staticmethod
    def _key(name, labels):
        return name, tuple(sorted((str(key), str(value)) for key, value in labels.items()))

    def inc(self, name, value=1.0, **labels):
        key = self._key(name, labels)
        with self._lock:
            self._counters[key] += value

    def observe(self, name, seconds, **labels):
        key = self._key(name, labels)
        value = float(seconds)
        with self._lock:
            item = self._histograms.get(key)
            if item is None:
                item = {"buckets": [0] * len(HISTOGRAM_BUCKETS), "count": 0, "sum": 0.0}
                self._histograms[key] = item
            # 只记录第一个命中的桶，render 时再累加成 Prometheus 需要的累计桶。
            for index, bound in enumerate(HISTOGRAM_BUCKETS):
                if value <= bound:
                    item["buckets"][index] += 1
                    break
            item["count"] += 1
            item["sum"] += value

    @staticmethod
    def _label_text(labels, extra=None):
        merged = dict(labels)
        if extra:
            merged.update(extra)
        if not merged:
            return ""
        body = ",".join(f'{key}="{value}"' for key, value in sorted(merged.items()))
        return "{" + body + "}"

    def render(self):
        with self._lock:
            counters = sorted(self._counters.items())
            histograms = sorted(self._histograms.items())
            snapshot = {
                key: {"buckets": list(item["buckets"]), "count": item["count"], "sum": item["sum"]}
                for key, item in histograms
            }
        lines = []
        for (name, labels), value in counters:
            lines.append(f"{name}{self._label_text(labels)} {value:g}")
        for (name, labels), item in sorted(snapshot.items()):
            cumulative = 0
            for bound, count in zip(HISTOGRAM_BUCKETS, item["buckets"]):
                cumulative += count
                lines.append(
                    f"{name}_bucket{self._label_text(labels, {'le': f'{bound:g}'})} {cumulative}"
                )
            lines.append(f"{name}_bucket{self._label_text(labels, {'le': '+Inf'})} {item['count']}")
            lines.append(f"{name}_count{self._label_text(labels)} {item['count']}")
            lines.append(f"{name}_sum{self._label_text(labels)} {item['sum']:.6f}")
        return "\n".join(lines) + ("\n" if lines else "")


METRICS = Metrics()


def start_metrics_server(port, host="0.0.0.0"):
    """给 worker 进程暴露一个独立 /metrics 端口，供 Prometheus 分别抓取。

    返回 HTTPServer，端口为 0 时由系统分配；绑定失败返回 None，不影响 worker 主流程。
    """

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path == "/metrics":
                body = METRICS.render().encode("utf-8")
                content_type = "text/plain; version=0.0.4; charset=utf-8"
            elif path == "/health":
                body = b"ok\n"
                content_type = "text/plain; charset=utf-8"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):
            return

    try:
        server = ThreadingHTTPServer((host, int(port)), Handler)
    except OSError as exc:
        log_event("metrics.server_failed", port=port, error=str(exc))
        return None
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, name="claimflow-metrics", daemon=True).start()
    return server
