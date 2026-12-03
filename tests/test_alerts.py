"""Alertmanager webhook 接收与多渠道 payload 组装。"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import alert_sink


def payload(status="firing"):
    return {
        "version": "4",
        "status": status,
        "groupKey": "{}:{alertname=\"ClaimFlowApiDown\"}",
        "alerts": [
            {
                "status": status,
                "labels": {
                    "alertname": "ClaimFlowApiDown",
                    "severity": "critical",
                },
                "annotations": {
                    "summary": "ClaimFlow API 不可达",
                    "description": "Prometheus 已连续 1 分钟抓不到 API 指标。",
                },
            },
            {
                "status": status,
                "labels": {
                    "alertname": "ClaimFlowQueueBacklog",
                    "severity": "warning",
                },
                "annotations": {"summary": "评测队列积压"},
            },
        ],
    }


def test_format_message_and_channel_payloads():
    body = payload()
    text = alert_sink.format_message(body)
    assert "FIRING" in text
    assert "ClaimFlowApiDown" in text
    assert "ClaimFlowQueueBacklog" in text
    assert "ClaimFlow API 不可达" in text

    feishu = alert_sink.build_forward_body("https://open.feishu.cn/open-apis/bot/v2/hook/x", body)
    assert feishu["msg_type"] == "text"
    assert "ClaimFlowApiDown" in feishu["content"]["text"]

    wecom = alert_sink.build_forward_body("https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=x", body)
    assert wecom["msgtype"] == "text"

    slack = alert_sink.build_forward_body("https://hooks.slack.com/services/x", body)
    assert "ClaimFlowApiDown" in slack["text"]

    generic = alert_sink.build_forward_body("http://example.com/hook", body)
    assert generic["payload"]["version"] == "4"


def test_handle_payload_records_recent_alerts():
    alert_sink._recent.clear()
    record, result = alert_sink.handle_payload(payload(), forward_url=None)
    assert result is None
    assert record["alert_count"] == 2
    assert alert_sink.recent_alerts()[0]["message"] == record["message"]


def test_forward_payload_posts_json():
    received = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            received.update(json.loads(self.rfile.read(length).decode("utf-8")))
            self.send_response(200)
            self.end_headers()

        def log_message(self, fmt, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status = alert_sink.forward_payload(
            f"http://127.0.0.1:{server.server_address[1]}/hook", payload()
        )
    finally:
        server.shutdown()
        server.server_close()
    assert status == 200
    assert "ClaimFlowApiDown" in received["text"]
