"""trace 透传、Prometheus 指标、worker 指标端点和健康检查告警。"""

import urllib.request
from datetime import datetime, timedelta, timezone

from claimflow import __version__, jobstore, observability

TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736"


def test_trace_headers(client):
    response = client.get(
        "/health",
        headers={"traceparent": f"00-{TRACE_ID}-00f067aa0ba902b7-01"},
    )
    assert response.status_code == 200
    assert response.headers["X-Trace-ID"] == TRACE_ID
    assert response.headers["traceparent"].startswith(f"00-{TRACE_ID}-")
    assert response.json()["version"] == __version__

    echo = client.get("/health", headers={"X-Trace-ID": "a" * 32})
    assert echo.headers["X-Trace-ID"] == "a" * 32

    generated = client.get("/health", headers={"traceparent": "invalid"})
    trace_id = generated.headers["X-Trace-ID"]
    assert len(trace_id) == 32
    assert trace_id != "0" * 32


def test_metrics_include_histogram_and_gauges(client, login):
    headers, _ = login("u_emp")
    client.post(
        "/claims",
        headers=headers,
        json={"scenario": "normal", "project": "P001", "reason": "指标检查"},
    )

    text = client.get("/metrics").text
    assert "claimflow_http_request_duration_seconds_bucket" in text
    assert 'le="+Inf"' in text
    assert "claimflow_http_request_duration_seconds_count" in text
    assert 'claimflow_claims{status="approved"}' in text
    assert 'claimflow_queue_depth{backend="inline"}' in text
    assert "claimflow_tool_duration_seconds_count" in text
    assert 'tool="extract_invoice"' in text
    assert 'claimflow_agent_steps_total{stage="extract",status="ok"}' in text
    assert "claimflow_db_latency_ms" in text


def test_histogram_buckets_are_cumulative_once():
    metrics = observability.Metrics()
    metrics.observe("demo_seconds", 0.01)
    metrics.observe("demo_seconds", 0.2)
    text = metrics.render()
    assert 'demo_seconds_bucket{le="0.01"} 1' in text
    assert 'demo_seconds_bucket{le="0.1"} 1' in text
    assert 'demo_seconds_bucket{le="0.25"} 2' in text
    assert "demo_seconds_count 2" in text


def test_worker_metrics_server():
    observability.METRICS.inc("claimflow_metrics_server_test_total")
    server = observability.start_metrics_server(0, "127.0.0.1")
    assert server is not None
    try:
        port = server.server_address[1]
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=3) as response:
            body = response.read().decode("utf-8")
        assert "claimflow_metrics_server_test_total" in body
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=3) as response:
            assert response.read().decode("utf-8") == "ok\n"
    finally:
        server.shutdown()
        server.server_close()


def test_health_ok(client):
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["queue_backend"] == "inline"
    assert body["alerts"] == []


def test_health_degrades_on_stale_heartbeat(client):
    old = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat(timespec="seconds")
    jobstore.create(
        {
            "id": "Jstale_test",
            "status": "queued",
            "created_at": old,
            "started_at": None,
            "finished_at": None,
            "heartbeat_at": None,
            "attempt": 99,
            "request": {},
            "progress": {"completed": 0, "total": 1},
            "summary": None,
            "report_path": None,
            "error": None,
        }
    )
    jobstore.update("Jstale_test", status="running", started_at=old, heartbeat_at=old)

    body = client.get("/health").json()
    assert body["status"] == "degraded"
    assert "worker_heartbeat_stale" in {alert["code"] for alert in body["alerts"]}

    metrics = client.get("/metrics").text
    age_lines = [
        line
        for line in metrics.splitlines()
        if line.startswith("claimflow_eval_heartbeat_age_seconds")
    ]
    assert age_lines
    assert float(age_lines[0].split()[-1]) > 500
