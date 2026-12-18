import sys
from pathlib import Path

import pytest

# Ensure the parent `app/` directory is importable regardless of where pytest is invoked
APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from app import create_app


@pytest.fixture
def client():
    """Create a Flask test client for unit testing."""
    flask_app = create_app()
    flask_app.config["TESTING"] = True
    flask_app.config["PROPAGATE_EXCEPTIONS"] = False
    with flask_app.test_client() as test_client:
        yield test_client


def test_home_page_returns_status(client):
    response = client.get("/")
    assert response.status_code == 200
    assert b"Observability &amp; Intelligent Monitoring Platform" in response.data
    assert b"ObsPlatform" in response.data
    assert b"Docker Containers" in response.data
    assert b"Application Health" in response.data
    assert b"GitHub Actions CI/CD" in response.data
    assert b"/static/js/dashboard.js" in response.data


def test_api_status_returns_json(client):
    response = client.get("/api/status")
    assert response.status_code == 200
    data = response.get_json()
    assert data["status"] == "running"
    assert "uptime_seconds" in data
    assert "timestamp" in data


def test_health_endpoint(client):
    response = client.get("/health")
    assert response.status_code == 200
    data = response.get_json()
    assert data["status"] == "healthy"
    assert "service" in data


def test_metrics_endpoint_exposes_prometheus_metrics(client):
    # Generate traffic first so labeled counters and histograms appear
    client.get("/health")
    response = client.get("/metrics")
    assert response.status_code == 200
    body = response.data.decode("utf-8")
    assert "app_requests_total" in body
    assert "app_request_duration_seconds" in body
    assert "app_status_up" in body


def test_slow_endpoint_handles_valid_and_invalid_delay(client):
    ok_resp = client.get("/slow?delay=0.01")
    assert ok_resp.status_code == 200
    assert ok_resp.get_json()["status"] == "completed"

    bad_resp = client.get("/slow?delay=invalid")
    assert bad_resp.status_code == 400
    assert "error" in bad_resp.get_json()


def test_not_found_error_handler(client):
    response = client.get("/nonexistent-route")
    assert response.status_code == 404
    data = response.get_json()
    assert data["status_code"] == 404
    assert data["error"] == "Not Found"


def test_internal_error_handler(client):
    response = client.get("/simulate-error")
    assert response.status_code == 500
    data = response.get_json()
    assert data["status_code"] == 500
    assert data["error"] == "Internal Server Error"


def test_alertmanager_webhook_and_alerts_list(client):
    payload = {
        "status": "firing",
        "alerts": [
            {
                "status": "firing",
                "labels": {"alertname": "HighApplicationLatency", "severity": "warning"},
                "annotations": {"summary": "Latency exceeded 0.5s"},
            }
        ],
    }
    post_resp = client.post("/alerts/webhook", json=payload)
    assert post_resp.status_code == 200
    assert post_resp.get_json()["alerts_processed"] == 1

    list_resp = client.get("/alerts")
    assert list_resp.status_code == 200
    list_data = list_resp.get_json()
    assert list_data["count"] >= 1
    assert list_data["alerts"][0]["alertname"] == "HighApplicationLatency"


def test_monitoring_overview_prometheus_unavailable(client, monkeypatch):
    import monitoring_client

    monkeypatch.setattr(
        monitoring_client,
        "fetch_json",
        lambda url, timeout=3.0, headers=None: (None, "Connection refused"),
    )
    resp = client.get("/api/monitoring/overview?minutes=15")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["prometheus_available"] is False
    assert "Connection refused" in data["error"]
    assert data["kpis"] == {}


def test_monitoring_overview_with_prometheus_data(client, monkeypatch):
    import monitoring_client

    def fake_prom_query(prom_url, expr):
        if 'up{job="flask-app"}' in expr:
            return [{"metric": {"job": "flask-app"}, "value": [1700000000, "1"]}], None
        if "sum(app_requests_total)" in expr:
            return [{"metric": {}, "value": [1700000000, "42"]}], None
        if "container_cpu_usage_seconds_total" in expr:
            return [{"metric": {"name": "flask-app"}, "value": [1700000000, "1.25"]}], None
        if "container_memory_working_set_bytes" in expr:
            return [{"metric": {"name": "flask-app"}, "value": [1700000000, str(64 * 1024 * 1024)]}], None
        return [], None

    def fake_prom_range(prom_url, expr, minutes=15, step_seconds=30):
        return [{"metric": {"name": "flask-app"}, "values": [[1700000000, "1.5"]]}], None

    monkeypatch.setattr(monitoring_client, "prom_query", fake_prom_query)
    monkeypatch.setattr(monitoring_client, "prom_query_range", fake_prom_range)
    monkeypatch.setattr(
        monitoring_client,
        "fetch_json",
        lambda url, timeout=3.0, headers=None: ({"status": "success", "data": {"activeTargets": []}}, None),
    )

    resp = client.get("/api/monitoring/overview?minutes=15")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["prometheus_available"] is True
    assert data["kpis"]["app_up"] is True
    assert data["kpis"]["total_requests"] == 42.0
    assert data["kpis"]["running_containers"] == 1
    assert data["kpis"]["total_cpu_percent"] == 1.25
    assert data["kpis"]["total_memory_mib"] == 64.0
    assert data["kpis"]["metrics_scope"] == "per-container"
    assert len(data["charts"]["cpu"]) == 1


def test_monitoring_containers_per_container_mode(client, monkeypatch):
    import monitoring_client

    def fake_prom_query(prom_url, expr):
        if 'name!=""' in expr and "container_cpu_usage_seconds_total" in expr:
            return [
                {"metric": {"name": "flask-app"}, "value": [1700000000, "2.5"]},
                {"metric": {"name": "k8s_POD_coredns"}, "value": [1700000000, "0.5"]},
            ], None
        if 'name!=""' in expr and "container_memory_working_set_bytes" in expr:
            return [
                {"metric": {"name": "flask-app"}, "value": [1700000000, str(32 * 1024 * 1024)]},
                {"metric": {"name": "k8s_POD_coredns"}, "value": [1700000000, str(16 * 1024 * 1024)]},
            ], None
        return [], None

    monkeypatch.setattr(monitoring_client, "prom_query", fake_prom_query)
    monkeypatch.setattr(
        monitoring_client,
        "fetch_json",
        lambda url, timeout=3.0, headers=None: (
            {
                "status": "success",
                "data": {
                    "activeTargets": [
                        {"labels": {"job": "cadvisor", "instance": "cadvisor:8080"}, "health": "up", "lastScrapeDuration": 0.02},
                        {"labels": {"job": "flask-app", "instance": "flask-app:5000"}, "health": "up", "lastScrapeDuration": 0.01},
                    ]
                },
            },
            None,
        ),
    )

    resp = client.get("/api/monitoring/containers")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["available"] is True
    assert data["mode"] == "per-container"
    assert data["cgroup_fallback"] is False
    assert data["count"] == 1
    assert data["containers"][0]["name"] == "flask-app"
    assert data["containers"][0]["metric_scope"] == "per-container"
    assert data["containers"][0]["cpu_percent"] == 2.5
    assert data["containers"][0]["memory_mib"] == 32.0
    assert len(data["targets"]) == 2


def test_monitoring_containers_aggregate_fallback_never_invents_values(client, monkeypatch):
    import monitoring_client

    def fake_prom_query(prom_url, expr):
        if 'id="/docker"' in expr and "container_cpu_usage_seconds_total" in expr:
            return [{"metric": {"id": "/docker"}, "value": [1700000000, "14.2"]}], None
        if 'id="/docker"' in expr and "container_memory_working_set_bytes" in expr:
            return [{"metric": {"id": "/docker"}, "value": [1700000000, str(256 * 1024 * 1024)]}], None
        return [], None

    monkeypatch.setattr(monitoring_client, "prom_query", fake_prom_query)
    monkeypatch.setattr(
        monitoring_client,
        "fetch_json",
        lambda url, timeout=3.0, headers=None: (
            {
                "status": "success",
                "data": {
                    "activeTargets": [
                        {"labels": {"job": "cadvisor", "instance": "cadvisor:8080"}, "health": "up", "lastScrapeDuration": 0.02},
                        {"labels": {"job": "flask-app", "instance": "flask-app:5000"}, "health": "up", "lastScrapeDuration": 0.01},
                    ]
                },
            },
            None,
        ),
    )

    resp = client.get("/api/monitoring/containers")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["available"] is True
    assert data["mode"] == "aggregate"
    assert data["cgroup_fallback"] is True
    assert data["aggregate"]["cpu_percent"] == 14.2
    assert data["aggregate"]["memory_mib"] == 256.0
    by_name = {c["name"]: c for c in data["containers"]}
    assert by_name["docker-engine (/docker)"]["metric_scope"] == "aggregate"
    assert by_name["flask-app"]["metric_scope"] == "target-probe"
    assert by_name["flask-app"]["cpu_percent"] is None
    assert by_name["flask-app"]["memory_mib"] is None


def test_monitoring_containers_and_alerts_endpoints(client, monkeypatch):
    import monitoring_client

    monkeypatch.setattr(
        monitoring_client,
        "fetch_json",
        lambda url, timeout=3.0, headers=None: (None, "Service offline"),
    )

    c_resp = client.get("/api/monitoring/containers")
    assert c_resp.status_code == 200
    assert c_resp.get_json()["available"] is False

    h_resp = client.get("/api/monitoring/health")
    assert h_resp.status_code == 200
    assert h_resp.get_json()["prometheus_available"] is False
    assert h_resp.get_json()["local_app"]["status"] == "healthy"

    a_resp = client.get("/api/monitoring/alerts")
    assert a_resp.status_code == 200
    a_data = a_resp.get_json()
    assert a_data["prometheus_available"] is False
    assert a_data["alertmanager_available"] is False


def test_monitoring_cicd_validation(client, monkeypatch):
    import monitoring_client

    monkeypatch.setattr(monitoring_client, "_detect_git_repo_slug", lambda: None)
    unconfigured = client.get("/api/monitoring/cicd")
    assert unconfigured.status_code == 200
    assert unconfigured.get_json()["configured"] is False

    invalid = client.get("/api/monitoring/cicd?repo=invalid-slug")
    assert invalid.status_code == 200
    assert invalid.get_json()["configured"] is False
    assert "owner/repo" in invalid.get_json()["error"]
