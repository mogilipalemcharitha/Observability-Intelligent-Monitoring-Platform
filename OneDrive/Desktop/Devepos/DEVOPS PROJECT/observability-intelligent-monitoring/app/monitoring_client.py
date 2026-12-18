import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


GITHUB_REPO_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def is_running_in_docker() -> bool:
    """Detect whether the process is running inside a Docker container."""
    return os.path.exists("/.dockerenv")


def get_service_urls() -> Dict[str, str]:
    """Resolve internal backend URLs for Prometheus, Alertmanager, Grafana, and cAdvisor."""
    in_docker = is_running_in_docker()
    return {
        "prometheus": os.getenv(
            "PROMETHEUS_URL",
            "http://prometheus:9090" if in_docker else "http://localhost:9090",
        ).rstrip("/"),
        "alertmanager": os.getenv(
            "ALERTMANAGER_URL",
            "http://alertmanager:9093" if in_docker else "http://localhost:9093",
        ).rstrip("/"),
        "grafana": os.getenv(
            "GRAFANA_URL",
            "http://grafana:3000" if in_docker else "http://localhost:3000",
        ).rstrip("/"),
        "cadvisor": os.getenv(
            "CADVISOR_URL",
            "http://cadvisor:8080" if in_docker else "http://localhost:8080",
        ).rstrip("/"),
    }


def fetch_json(
    url: str,
    timeout: float = 3.0,
    headers: Optional[Dict[str, str]] = None,
) -> Tuple[Optional[Any], Optional[str]]:
    """Perform an HTTP GET request and parse JSON without raising exceptions."""
    req_headers = {"Accept": "application/json", "User-Agent": "Observability-Platform/1.0"}
    if headers:
        req_headers.update(headers)

    req = urllib.request.Request(url, headers=req_headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw), None
    except urllib.error.HTTPError as exc:
        return None, f"HTTP {exc.code}: {exc.reason}"
    except urllib.error.URLError as exc:
        return None, f"Connection error: {exc.reason}"
    except TimeoutError:
        return None, "Request timed out"
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)


def prom_query(prom_url: str, expr: str) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Run a Prometheus instant PromQL query."""
    qs = urllib.parse.urlencode({"query": expr})
    payload, err = fetch_json(f"{prom_url}/api/v1/query?{qs}")
    if err:
        return [], err
    if not isinstance(payload, dict) or payload.get("status") != "success":
        return [], (payload or {}).get("error", "Invalid Prometheus response")
    return payload.get("data", {}).get("result", []), None


def prom_query_range(
    prom_url: str,
    expr: str,
    minutes: int = 15,
    step_seconds: int = 30,
) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Run a Prometheus range PromQL query."""
    end_ts = int(time.time())
    start_ts = end_ts - max(60, minutes * 60)
    qs = urllib.parse.urlencode(
        {
            "query": expr,
            "start": str(start_ts),
            "end": str(end_ts),
            "step": f"{step_seconds}s",
        }
    )
    payload, err = fetch_json(f"{prom_url}/api/v1/query_range?{qs}")
    if err:
        return [], err
    if not isinstance(payload, dict) or payload.get("status") != "success":
        return [], (payload or {}).get("error", "Invalid Prometheus range response")
    return payload.get("data", {}).get("result", []), None


def _scalar_value(results: List[Dict[str, Any]]) -> Optional[float]:
    """Extract a single numeric value from an instant query result."""
    if not results:
        return None
    try:
        val = float(results[0]["value"][1])
        if val != val:  # NaN check
            return None
        return val
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def _format_series(results: List[Dict[str, Any]], label_key: str = "name", default_label: str = "series") -> List[Dict[str, Any]]:
    """Convert Prometheus range query matrices into chart-friendly series."""
    formatted = []
    for item in results:
        metric = item.get("metric", {})
        label = (
            metric.get(label_key)
            or metric.get("container_label_com_docker_compose_service")
            or metric.get("endpoint")
            or metric.get("job")
            or default_label
        )
        points = []
        for ts, raw_val in item.get("values", []):
            try:
                num = float(raw_val)
                if num != num:  # skip NaN
                    continue
                points.append({"t": int(float(ts) * 1000), "v": round(num, 4)})
            except (TypeError, ValueError):
                continue
        if points:
            formatted.append({"label": label, "points": points})
    return formatted


def _container_label(metric: Dict[str, Any]) -> str:
    """Resolve a clean human-readable container name from cAdvisor metric labels."""
    name = metric.get("name")
    if name:
        return name
    compose_service = metric.get("container_label_com_docker_compose_service")
    if compose_service:
        return compose_service
    cid = metric.get("id", "")
    if cid:
        return cid.rstrip("/").split("/")[-1][:16]
    return "unknown"


def _format_targets(targets_payload: Any) -> Tuple[List[Dict[str, Any]], Optional[bool]]:
    """Extract Prometheus scrape target health entries and cAdvisor status."""
    targets: List[Dict[str, Any]] = []
    cadvisor_up: Optional[bool] = None
    if isinstance(targets_payload, dict) and targets_payload.get("status") == "success":
        for t in targets_payload.get("data", {}).get("activeTargets", []):
            job = t.get("labels", {}).get("job", "unknown")
            health = t.get("health", "unknown")
            if job == "cadvisor":
                cadvisor_up = health == "up"
            targets.append(
                {
                    "job": job,
                    "instance": t.get("labels", {}).get("instance", ""),
                    "health": health,
                    "scrape_url": t.get("scrapeUrl", ""),
                    "last_scrape": t.get("lastScrape", ""),
                    "last_error": t.get("lastError", ""),
                    "scrape_duration_ms": round(float(t.get("lastScrapeDuration", 0)) * 1000, 2),
                }
            )
    targets.sort(key=lambda item: item["job"])
    return targets, cadvisor_up


def _get_aggregate_docker_metrics(prom_url: str) -> Optional[Dict[str, Any]]:
    """Query aggregate Docker cgroup (/docker) and host bridge network (/) metrics."""
    docker_cpu_res, _ = prom_query(prom_url, 'sum(rate(container_cpu_usage_seconds_total{id="/docker"}[1m])) * 100')
    docker_mem_res, _ = prom_query(prom_url, 'sum(container_memory_working_set_bytes{id="/docker"})')
    docker_rx_res, _ = prom_query(prom_url, 'sum(rate(container_network_receive_bytes_total{id="/"}[1m]))')
    docker_tx_res, _ = prom_query(prom_url, 'sum(rate(container_network_transmit_bytes_total{id="/"}[1m]))')

    cpu_val = _scalar_value(docker_cpu_res)
    mem_val = _scalar_value(docker_mem_res)
    rx_val = _scalar_value(docker_rx_res)
    tx_val = _scalar_value(docker_tx_res)

    if cpu_val is None and mem_val is None and rx_val is None and tx_val is None:
        return None

    return {
        "scope": "aggregate",
        "cgroup": "/docker",
        "cpu_percent": round(cpu_val, 2) if cpu_val is not None else None,
        "memory_mib": round(mem_val / (1024 * 1024), 2) if mem_val is not None else None,
        "network_rx_kbps": round(rx_val / 1024, 2) if rx_val is not None else None,
        "network_tx_kbps": round(tx_val / 1024, 2) if tx_val is not None else None,
    }


def get_containers_data(prom_url: Optional[str] = None) -> Dict[str, Any]:
    """Fetch live Docker container CPU, memory, and network metrics from Prometheus/cAdvisor."""
    prom_url = prom_url or get_service_urls()["prometheus"]

    # Probe Prometheus availability and scrape targets first
    targets_payload, prom_err = fetch_json(f"{prom_url}/api/v1/targets")
    if prom_err:
        return {
            "available": False,
            "mode": "unavailable",
            "cadvisor_up": False,
            "cgroup_fallback": False,
            "count": 0,
            "containers": [],
            "aggregate": None,
            "targets": [],
            "error": f"Prometheus unavailable: {prom_err}",
        }

    targets, cadvisor_up = _format_targets(targets_payload)

    # Detect which per-container selector has real Docker metrics (exclude Kubernetes /kubepods noise)
    selector_candidates = [
        ('name!=""', "name"),
        ('container_label_com_docker_compose_service!=""', "container_label_com_docker_compose_service"),
        ('id=~"/docker/[a-f0-9]{12,}"', "id"),
    ]

    chosen_selector = None
    chosen_group_by = None
    mem_res: List[Dict[str, Any]] = []
    cpu_res: List[Dict[str, Any]] = []

    for selector, group_by in selector_candidates:
        probe_mem, _ = prom_query(
            prom_url,
            f"sum by ({group_by}) (container_memory_working_set_bytes{{{selector}}})",
        )
        probe_cpu, _ = prom_query(
            prom_url,
            f"sum by ({group_by}) (rate(container_cpu_usage_seconds_total{{{selector}}}[1m])) * 100",
        )
        # Filter out Kubernetes pause/pod entries if Docker Desktop K8s is running
        probe_mem = [r for r in probe_mem if not _container_label(r.get("metric", {})).startswith("k8s_")]
        probe_cpu = [r for r in probe_cpu if not _container_label(r.get("metric", {})).startswith("k8s_")]

        if probe_mem or probe_cpu:
            chosen_selector = selector
            chosen_group_by = group_by
            mem_res = probe_mem
            cpu_res = probe_cpu
            break

    containers: Dict[str, Dict[str, Any]] = {}
    now_ts = time.time()

    def ensure_entry(
        name: str,
        metric_scope: str = "per-container",
        metric_source: str = "cAdvisor (per-container)",
    ) -> Dict[str, Any]:
        if name not in containers:
            containers[name] = {
                "name": name,
                "status": "running",
                "metric_scope": metric_scope,
                "metric_source": metric_source,
                "cpu_percent": None,
                "memory_mib": None,
                "memory_limit_mib": None,
                "network_rx_kbps": None,
                "network_tx_kbps": None,
                "uptime_seconds": None,
            }
        return containers[name]

    if chosen_selector and chosen_group_by:
        limit_res, _ = prom_query(
            prom_url,
            f"sum by ({chosen_group_by}) (container_spec_memory_limit_bytes{{{chosen_selector}}})",
        )
        rx_res, _ = prom_query(
            prom_url,
            f"sum by ({chosen_group_by}) (rate(container_network_receive_bytes_total{{{chosen_selector}}}[1m]))",
        )
        tx_res, _ = prom_query(
            prom_url,
            f"sum by ({chosen_group_by}) (rate(container_network_transmit_bytes_total{{{chosen_selector}}}[1m]))",
        )
        start_res, _ = prom_query(
            prom_url,
            f"max by ({chosen_group_by}) (container_start_time_seconds{{{chosen_selector}}})",
        )

        for row in cpu_res:
            label = _container_label(row["metric"])
            val = _scalar_value([row])
            if val is not None:
                ensure_entry(label)["cpu_percent"] = round(val, 2)

        for row in mem_res:
            label = _container_label(row["metric"])
            val = _scalar_value([row])
            if val is not None:
                ensure_entry(label)["memory_mib"] = round(val / (1024 * 1024), 2)

        for row in limit_res:
            label = _container_label(row["metric"])
            if label.startswith("k8s_"):
                continue
            val = _scalar_value([row])
            if val is not None and val > 0 and val < (1024 ** 5) and label in containers:
                containers[label]["memory_limit_mib"] = round(val / (1024 * 1024), 2)

        for row in rx_res:
            label = _container_label(row["metric"])
            if label.startswith("k8s_"):
                continue
            val = _scalar_value([row])
            if val is not None:
                ensure_entry(label)["network_rx_kbps"] = round(val / 1024, 2)

        for row in tx_res:
            label = _container_label(row["metric"])
            if label.startswith("k8s_"):
                continue
            val = _scalar_value([row])
            if val is not None:
                ensure_entry(label)["network_tx_kbps"] = round(val / 1024, 2)

        for row in start_res:
            label = _container_label(row["metric"])
            if label.startswith("k8s_"):
                continue
            val = _scalar_value([row])
            if val is not None and val > 0:
                ensure_entry(label)["uptime_seconds"] = max(0, int(now_ts - val))

    per_container_found = len(containers) > 0
    aggregate_metrics = _get_aggregate_docker_metrics(prom_url) if cadvisor_up else None

    # Fallback when per-container metrics are unavailable: show aggregate /docker + target health
    cgroup_fallback = False
    if not per_container_found:
        if aggregate_metrics is not None:
            cgroup_fallback = True
            agg_entry = ensure_entry(
                "docker-engine (/docker)",
                metric_scope="aggregate",
                metric_source="cAdvisor (/docker cgroup aggregate)",
            )
            agg_entry["cpu_percent"] = aggregate_metrics["cpu_percent"]
            agg_entry["memory_mib"] = aggregate_metrics["memory_mib"]
            agg_entry["network_rx_kbps"] = aggregate_metrics["network_rx_kbps"]
            agg_entry["network_tx_kbps"] = aggregate_metrics["network_tx_kbps"]

        # Surface monitored services from Prometheus scrape targets without inventing CPU/memory values
        for t in targets:
            job = t["job"]
            if job and job not in containers:
                t_entry = ensure_entry(
                    job,
                    metric_scope="target-probe",
                    metric_source="Prometheus scrape target",
                )
                t_entry["status"] = "running" if t["health"] == "up" else "down"

    mode = "per-container" if per_container_found else ("aggregate" if cgroup_fallback else "target-only")
    sorted_containers = sorted(
        containers.values(),
        key=lambda c: (0 if c["metric_scope"] == "per-container" else (1 if c["metric_scope"] == "aggregate" else 2), c["name"]),
    )

    note = None
    if cgroup_fallback:
        note = (
            "Individual per-container cAdvisor metrics are unavailable on this Docker host; "
            "displaying verified aggregate Docker runtime metrics (/docker) and Prometheus target states without inventing per-container values."
        )
    elif not per_container_found and cadvisor_up is False:
        note = "cAdvisor target is currently down; only Prometheus scrape target states are shown."

    return {
        "available": True,
        "mode": mode,
        "cadvisor_up": cadvisor_up,
        "cgroup_fallback": cgroup_fallback,
        "count": len(sorted_containers),
        "containers": sorted_containers,
        "aggregate": aggregate_metrics,
        "targets": targets,
        "error": note,
    }


def _container_range(
    prom_url: str,
    primary_expr: str,
    fallback_expr: str,
    minutes: int,
    step: int,
    cgroup_expr: Optional[str] = None,
    cgroup_label: str = "id",
) -> Tuple[List[Dict[str, Any]], str]:
    """Query container range metrics with fallbacks for compose labels and Docker cgroups."""
    res, _ = prom_query_range(prom_url, primary_expr, minutes=minutes, step_seconds=step)
    if res:
        return res, "name"
    alt, _ = prom_query_range(prom_url, fallback_expr, minutes=minutes, step_seconds=step)
    if alt:
        return alt, "container_label_com_docker_compose_service"
    if cgroup_expr:
        cg, _ = prom_query_range(prom_url, cgroup_expr, minutes=minutes, step_seconds=step)
        if cg:
            return cg, cgroup_label
    return [], "name"


def _filter_non_k8s_series(series: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Remove Kubernetes pod cgroup noise from Docker container series."""
    filtered = []
    for s in series:
        label = s.get("label", "")
        if label.startswith("k8s_"):
            continue
        if label == "/docker":
            s = {**s, "label": "docker-engine (/docker aggregate)"}
        filtered.append(s)
    return filtered


def get_overview_data(minutes: int = 15, prom_url: Optional[str] = None) -> Dict[str, Any]:
    """Collect live KPIs and Prometheus time-series charts for the dashboard overview."""
    prom_url = prom_url or get_service_urls()["prometheus"]
    minutes = max(5, min(int(minutes), 180))
    step = 15 if minutes <= 15 else (30 if minutes <= 60 else 60)

    # Probe Prometheus availability first
    app_up_res, err = prom_query(prom_url, 'up{job="flask-app"}')
    if err:
        return {
            "prometheus_available": False,
            "error": f"Unable to reach Prometheus at {prom_url}: {err}",
            "kpis": {},
            "charts": {},
        }

    req_total_res, _ = prom_query(prom_url, "sum(app_requests_total)")
    req_rate_res, _ = prom_query(prom_url, "sum(rate(app_requests_total[1m]))")
    err_total_res, _ = prom_query(prom_url, "sum(app_errors_total)")
    in_prog_res, _ = prom_query(prom_url, "app_in_progress_requests")
    p95_res, _ = prom_query(
        prom_url,
        "histogram_quantile(0.95, sum by (le) (rate(app_request_duration_seconds_bucket[2m])))",
    )

    containers_info = get_containers_data(prom_url=prom_url)
    container_list = containers_info.get("containers", [])
    cpu_values = [c["cpu_percent"] for c in container_list if c.get("cpu_percent") is not None]
    mem_values = [c["memory_mib"] for c in container_list if c.get("memory_mib") is not None]
    rx_values = [c["network_rx_kbps"] for c in container_list if c.get("network_rx_kbps") is not None]
    tx_values = [c["network_tx_kbps"] for c in container_list if c.get("network_tx_kbps") is not None]

    total_cpu = round(sum(cpu_values), 2) if cpu_values else None
    total_mem = round(sum(mem_values), 2) if mem_values else None
    total_rx = round(sum(rx_values), 2) if rx_values else None
    total_tx = round(sum(tx_values), 2) if tx_values else None

    # Range queries for live charts
    cpu_range, cpu_label = _container_range(
        prom_url,
        'sum by (name) (rate(container_cpu_usage_seconds_total{name!=""}[1m])) * 100',
        'sum by (container_label_com_docker_compose_service) (rate(container_cpu_usage_seconds_total{container_label_com_docker_compose_service!=""}[1m])) * 100',
        minutes,
        step,
        cgroup_expr='sum by (id) (rate(container_cpu_usage_seconds_total{id="/docker"}[1m])) * 100',
        cgroup_label="id",
    )
    mem_range, mem_label = _container_range(
        prom_url,
        'sum by (name) (container_memory_working_set_bytes{name!=""}) / 1024 / 1024',
        'sum by (container_label_com_docker_compose_service) (container_memory_working_set_bytes{container_label_com_docker_compose_service!=""}) / 1024 / 1024',
        minutes,
        step,
        cgroup_expr='sum by (id) (container_memory_working_set_bytes{id="/docker"}) / 1024 / 1024',
        cgroup_label="id",
    )
    net_rx_range, _ = _container_range(
        prom_url,
        'sum(rate(container_network_receive_bytes_total{name!=""}[1m])) / 1024',
        'sum(rate(container_network_receive_bytes_total{container_label_com_docker_compose_service!=""}[1m])) / 1024',
        minutes,
        step,
        cgroup_expr='sum(rate(container_network_receive_bytes_total{id="/"}[1m])) / 1024',
        cgroup_label="id",
    )
    net_tx_range, _ = _container_range(
        prom_url,
        'sum(rate(container_network_transmit_bytes_total{name!=""}[1m])) / 1024',
        'sum(rate(container_network_transmit_bytes_total{container_label_com_docker_compose_service!=""}[1m])) / 1024',
        minutes,
        step,
        cgroup_expr='sum(rate(container_network_transmit_bytes_total{id="/"}[1m])) / 1024',
        cgroup_label="id",
    )
    req_rate_range, _ = prom_query_range(
        prom_url,
        "sum(rate(app_requests_total[1m]))",
        minutes=minutes,
        step_seconds=step,
    )
    latency_range, _ = prom_query_range(
        prom_url,
        "histogram_quantile(0.95, sum by (le) (rate(app_request_duration_seconds_bucket[2m]))) * 1000",
        minutes=minutes,
        step_seconds=step,
    )

    network_series = []
    rx_formatted = _format_series(net_rx_range, default_label="Inbound (RX KB/s)")
    if rx_formatted:
        rx_formatted[0]["label"] = "Inbound RX (KB/s)"
        network_series.append(rx_formatted[0])
    tx_formatted = _format_series(net_tx_range, default_label="Outbound (TX KB/s)")
    if tx_formatted:
        tx_formatted[0]["label"] = "Outbound TX (KB/s)"
        network_series.append(tx_formatted[0])

    app_perf_series = []
    req_formatted = _format_series(req_rate_range, default_label="Requests / sec")
    if req_formatted:
        req_formatted[0]["label"] = "Request Rate (req/s)"
        app_perf_series.append(req_formatted[0])
    lat_formatted = _format_series(latency_range, default_label="p95 Latency (ms)")
    if lat_formatted:
        lat_formatted[0]["label"] = "p95 Latency (ms)"
        app_perf_series.append(lat_formatted[0])

    app_up_val = _scalar_value(app_up_res)
    p95_val = _scalar_value(p95_res)
    mode = containers_info.get("mode", "unavailable")
    per_container_count = sum(1 for c in container_list if c.get("metric_scope") == "per-container")
    up_targets_count = sum(1 for t in containers_info.get("targets", []) if t.get("health") == "up")

    return {
        "prometheus_available": True,
        "error": None,
        "kpis": {
            "app_up": app_up_val == 1.0 if app_up_val is not None else None,
            "total_requests": _scalar_value(req_total_res),
            "request_rate": round(_scalar_value(req_rate_res), 3) if _scalar_value(req_rate_res) is not None else None,
            "total_errors": _scalar_value(err_total_res),
            "in_progress_requests": _scalar_value(in_prog_res),
            "p95_latency_ms": round(p95_val * 1000, 2) if p95_val is not None else None,
            "total_cpu_percent": total_cpu,
            "total_memory_mib": total_mem,
            "network_rx_kbps": total_rx,
            "network_tx_kbps": total_tx,
            "metrics_scope": mode,
            "running_containers": per_container_count if mode == "per-container" else up_targets_count,
        },
        "charts": {
            "cpu": _filter_non_k8s_series(_format_series(cpu_range, label_key=cpu_label, default_label="container")),
            "memory": _filter_non_k8s_series(_format_series(mem_range, label_key=mem_label, default_label="container")),
            "network": network_series,
            "app_performance": app_perf_series,
        },
    }


def get_health_and_targets_data(
    local_app_status: Dict[str, Any],
    prom_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Fetch Prometheus scrape targets and per-endpoint HTTP metrics."""
    prom_url = prom_url or get_service_urls()["prometheus"]

    targets_payload, err = fetch_json(f"{prom_url}/api/v1/targets")
    targets, _ = _format_targets(targets_payload) if not err else ([], None)

    endpoints = []
    if not err:
        ep_counts, _ = prom_query(prom_url, "sum by (endpoint, http_status) (app_requests_total)")
        ep_avg_lat, _ = prom_query(
            prom_url,
            "sum by (endpoint) (rate(app_request_duration_seconds_sum[5m])) / sum by (endpoint) (rate(app_request_duration_seconds_count[5m]))",
        )
        lat_map = {}
        for row in ep_avg_lat:
            ep = row.get("metric", {}).get("endpoint")
            val = _scalar_value([row])
            if ep and val is not None:
                lat_map[ep] = round(val * 1000, 2)

        for row in ep_counts:
            metric = row.get("metric", {})
            ep = metric.get("endpoint", "/")
            status = metric.get("http_status", "200")
            count = _scalar_value([row])
            endpoints.append(
                {
                    "endpoint": ep,
                    "http_status": status,
                    "requests": int(count) if count is not None else 0,
                    "avg_latency_ms": lat_map.get(ep),
                }
            )
        endpoints.sort(key=lambda item: (-item["requests"], item["endpoint"]))

    return {
        "local_app": local_app_status,
        "prometheus_available": err is None,
        "error": f"Prometheus targets unavailable: {err}" if err else None,
        "targets": targets,
        "endpoints": endpoints,
    }


def get_alerts_status_data(
    recent_webhook_alerts: List[Dict[str, Any]],
    prom_url: Optional[str] = None,
    am_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Fetch Prometheus alert rules and Alertmanager active alerts."""
    urls = get_service_urls()
    prom_url = prom_url or urls["prometheus"]
    am_url = am_url or urls["alertmanager"]

    rules_payload, prom_err = fetch_json(f"{prom_url}/api/v1/rules?type=alert")
    rules = []
    if not prom_err and isinstance(rules_payload, dict) and rules_payload.get("status") == "success":
        for group in rules_payload.get("data", {}).get("groups", []):
            for rule in group.get("rules", []):
                rules.append(
                    {
                        "name": rule.get("name", ""),
                        "group": group.get("name", ""),
                        "state": rule.get("state", "inactive"),
                        "severity": rule.get("labels", {}).get("severity", "info"),
                        "summary": rule.get("annotations", {}).get("summary", ""),
                        "query": rule.get("query", ""),
                        "active_alerts": len(rule.get("alerts", [])),
                    }
                )

    am_payload, am_err = fetch_json(f"{am_url}/api/v2/alerts")
    active_alerts = []
    if not am_err and isinstance(am_payload, list):
        for alert in am_payload:
            active_alerts.append(
                {
                    "alertname": alert.get("labels", {}).get("alertname", "unknown"),
                    "severity": alert.get("labels", {}).get("severity", "unknown"),
                    "state": alert.get("status", {}).get("state", "active"),
                    "summary": alert.get("annotations", {}).get("summary", ""),
                    "description": alert.get("annotations", {}).get("description", ""),
                    "starts_at": alert.get("startsAt", ""),
                }
            )

    return {
        "prometheus_available": prom_err is None,
        "prometheus_error": f"Prometheus rules unavailable: {prom_err}" if prom_err else None,
        "alertmanager_available": am_err is None,
        "alertmanager_error": f"Alertmanager unavailable: {am_err}" if am_err else None,
        "rules": rules,
        "active_alerts": active_alerts,
        "webhook_history": recent_webhook_alerts,
    }


def _detect_git_repo_slug() -> Optional[str]:
    """Attempt to read owner/repo from GITHUB_REPOSITORY or local .git/config."""
    env_repo = os.getenv("GITHUB_REPOSITORY", "").strip()
    if env_repo and GITHUB_REPO_PATTERN.match(env_repo):
        return env_repo

    # Look upward for .git/config when running locally
    current = Path(__file__).resolve().parent
    for parent in [current, *current.parents]:
        git_cfg = parent / ".git" / "config"
        if git_cfg.is_file():
            try:
                text = git_cfg.read_text(encoding="utf-8", errors="ignore")
                match = re.search(r"github\.com[:/]([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?\s*$", text, re.MULTILINE)
                if match and GITHUB_REPO_PATTERN.match(match.group(1)):
                    return match.group(1)
            except OSError:
                break
            break
    return None


def get_cicd_status_data(repo_override: Optional[str] = None) -> Dict[str, Any]:
    """Fetch real GitHub Actions workflow runs for the configured repository."""
    repo = (repo_override or "").strip() or _detect_git_repo_slug()

    # Check if local workflow file exists to report pipeline definition metadata
    workflow_file_present = False
    current = Path(__file__).resolve().parent
    for parent in [current, *current.parents]:
        wf = parent / ".github" / "workflows" / "ci-cd.yml"
        if wf.is_file():
            workflow_file_present = True
            break

    if not repo:
        return {
            "configured": False,
            "repo": None,
            "workflow_file_present": workflow_file_present,
            "runs": [],
            "error": None,
        }

    if not GITHUB_REPO_PATTERN.match(repo):
        return {
            "configured": False,
            "repo": repo,
            "workflow_file_present": workflow_file_present,
            "runs": [],
            "error": "Repository must be in 'owner/repo' format.",
        }

    headers = {"Accept": "application/vnd.github+json"}
    token = os.getenv("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    api_url = f"https://api.github.com/repos/{repo}/actions/runs?per_page=10"
    payload, err = fetch_json(api_url, timeout=4.0, headers=headers)
    if err:
        return {
            "configured": True,
            "repo": repo,
            "workflow_file_present": workflow_file_present,
            "runs": [],
            "error": f"Unable to fetch GitHub Actions runs for '{repo}': {err}",
        }

    runs = []
    for run in (payload or {}).get("workflow_runs", []):
        runs.append(
            {
                "id": run.get("id"),
                "name": run.get("name", "CI/CD"),
                "status": run.get("status"),
                "conclusion": run.get("conclusion"),
                "branch": run.get("head_branch"),
                "commit_sha": (run.get("head_sha") or "")[:7],
                "commit_message": (run.get("head_commit") or {}).get("message", "").splitlines()[0] if run.get("head_commit") else "",
                "actor": (run.get("actor") or {}).get("login", ""),
                "created_at": run.get("created_at"),
                "updated_at": run.get("updated_at"),
                "html_url": run.get("html_url"),
            }
        )

    return {
        "configured": True,
        "repo": repo,
        "workflow_file_present": workflow_file_present,
        "runs": runs,
        "error": None,
    }
