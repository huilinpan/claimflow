"""独立告警接收器：接收 Alertmanager webhook，落日志并可选转发到飞书/企微/Slack。

它不依赖 FastAPI 进程，因此 API 宕机时仍然能收到告警；默认只监听容器内 8088。
"""

import json
import os
import threading
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_RECENT = 50
_recent = []
_lock = threading.Lock()


def format_message(payload):
    """把 Alertmanager v4 webhook 转成一条适合 IM 展示的纯文本。"""
    alerts = payload.get("alerts") or []
    status = str(payload.get("status") or "firing").upper()
    lines = [f"[{status}] ClaimFlow 告警（{len(alerts)} 条）"]
    for alert in alerts:
        labels = alert.get("labels") or {}
        annotations = alert.get("annotations") or {}
        name = labels.get("alertname") or "unknown"
        severity = labels.get("severity") or "info"
        summary = annotations.get("summary") or ""
        description = annotations.get("description") or ""
        lines.append(f"- {name} [{severity}] {summary}")
        if description:
            lines.append(f"  {description}")
    return "\n".join(lines)


def build_forward_body(url, payload):
    """按目标类型组装请求体，方便测试不同 IM 渠道。"""
    message = format_message(payload)
    if "open.feishu.cn" in url or "open.larksuite.com" in url:
        return {"msg_type": "text", "content": {"text": message}}
    if "qyapi.weixin.qq.com" in url:
        return {"msgtype": "text", "text": {"content": message}}
    if "hooks.slack.com" in url:
        return {"text": message}
    return {"text": message, "payload": payload}


def forward_payload(url, payload):
    """按目标类型组装 payload 并 POST；返回 HTTP 状态码。"""
    body = build_forward_body(url, payload)
    request = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        return response.status


def handle_payload(payload, forward_url=None):
    """记录并可选转发，供 HTTP handler 和测试复用。"""
    record = {
        "received_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "status": payload.get("status"),
        "group_key": payload.get("groupKey"),
        "alert_count": len(payload.get("alerts") or []),
        "message": format_message(payload),
        "payload": payload,
    }
    with _lock:
        _recent.append(record)
        del _recent[:-MAX_RECENT]

    print(json.dumps(record, ensure_ascii=False), flush=True)
    if not forward_url:
        return record, None
    try:
        return record, forward_payload(forward_url, payload)
    except Exception as exc:
        return record, {"error": str(exc)}


def recent_alerts():
    with _lock:
        return list(reversed(_recent))


class Handler(BaseHTTPRequestHandler):
    def _send_json(self, status, body):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/health":
            self._send_json(200, {"status": "ok"})
        elif path == "/alerts":
            self._send_json(200, {"count": len(_recent), "alerts": recent_alerts()})
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path.split("?", 1)[0] != "/alerts/webhook":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except (ValueError, json.JSONDecodeError):
            self._send_json(400, {"error": "invalid json"})
            return
        record, result = handle_payload(payload, os.environ.get("CLAIMFLOW_ALERT_FORWARD_URL"))
        if isinstance(result, dict) and result.get("error"):
            # 先记录再返回 502，让 Alertmanager 按 group_interval 重试，避免转发失败被当成成功。
            self._send_json(
                502,
                {"ok": False, "received": record["alert_count"], "forward": result},
            )
            return
        self._send_json(200, {"ok": True, "received": record["alert_count"], "forward": result})

    def log_message(self, fmt, *args):
        return


def main():
    port = int(os.environ.get("CLAIMFLOW_ALERT_SINK_PORT", "8088"))
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    server.daemon_threads = True
    print(f"alert-sink 已启动：0.0.0.0:{port}/alerts/webhook", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
