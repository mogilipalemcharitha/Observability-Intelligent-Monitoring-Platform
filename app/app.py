
import logging
import os
import time
from datetime import datetime, timezone

from flask import Flask, Response, g, jsonify, render_template, request
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)
from werkzeug.exceptions import HTTPException

from monitoring_client import (
    get_alerts_status_data,
    get_cicd_status_data,
    get_containers_data,
    get_health_and_targets_data,
    get_overview_data,
)

# Configure logging
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

logger = logging.getLogger("observability-app")

APP_START_TIME = time.time()
RECENT_ALERTS = []
MAX_STORED_ALERTS = 50

# Prometheus metrics
REQUEST_COUNT = Counter(
    "app_requests_total",
    "Total number of HTTP requests",
    ["method", "endpoint", "http_status"],
)

REQUEST_LATENCY = Histogram(
    "app_request_duration_seconds",
    "HTTP request latency",
    ["method", "endpoint"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
)

ERROR_COUNT = Counter(
    "app_errors_total",
    "Total application errors",
    ["endpoint", "error_type"],
)

IN_PROGRESS = Gauge(
    "app_in_progress_requests",
    "Requests currently being processed",
)

APP_UP = Gauge(
    "app_status_up",
    "Application health status",
)

APP_UP.set(1)


def create_app() -> Flask:

    app = Flask(__name__)

    service_name = os.getenv(
        "SERVICE_NAME",
        "observability-flask-app"
    )

    # Before request
    @app.before_request
    def before_request_hook():
        g.start_time = time.perf_counter()
        IN_PROGRESS.inc()

    # After request
    @app.after_request
    def after_request_hook(response):

        IN_PROGRESS.dec()

        endpoint = (
            request.url_rule.rule
            if request.url_rule
            else request.path
        )

        duration = (
            time.perf_counter()
            - getattr(g, "start_time", time.perf_counter())
        )

        if endpoint != "/metrics":

            REQUEST_COUNT.labels(
                method=request.method,
                endpoint=endpoint,
                http_status=str(response.status_code),
            ).inc()

            REQUEST_LATENCY.labels(
                method=request.method,
                endpoint=endpoint,
            ).observe(duration)

        return response

    # Home route
    @app.route("/", methods=["GET"])
    def home():

        uptime = round(time.time() - APP_START_TIME, 2)

        return render_template(
            "index.html",
            service_name=service_name,
            uptime_seconds=uptime,
        ), 200

    # Application status
    @app.route("/api/status", methods=["GET"])
    def api_status():

        uptime = round(time.time() - APP_START_TIME, 2)

        return jsonify({
            "service": service_name,
            "status": "running",
            "uptime_seconds": uptime,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }), 200

    # Monitoring overview
    @app.route("/api/monitoring/overview", methods=["GET"])
    def api_monitoring_overview():

        try:
            minutes = int(request.args.get("minutes", "15"))
            minutes = max(1, min(minutes, 1440))

        except ValueError:
            return jsonify({
                "error": "Invalid minutes parameter"
            }), 400

        try:
            data = get_overview_data(minutes=minutes)

            data["local_app"] = {
                "service": service_name,
                "status": "healthy",
                "uptime_seconds": round(
                    time.time() - APP_START_TIME, 2
                ),
            }

            return jsonify(data), 200

        except Exception:
            app.logger.exception("Overview API failed")

            return jsonify({
                "error": "Failed to load overview data"
            }), 500

    # Containers API
    @app.route("/api/monitoring/containers", methods=["GET"])
    def api_monitoring_containers():

        return jsonify(get_containers_data()), 200

    # Health monitoring API
    @app.route("/api/monitoring/health", methods=["GET"])
    def api_monitoring_health():

        local_info = {
            "service": service_name,
            "status": "healthy",
            "uptime_seconds": round(
                time.time() - APP_START_TIME, 2
            ),
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

        return jsonify(
            get_health_and_targets_data(local_info)
        ), 200

    # Alerts API
    @app.route("/api/monitoring/alerts", methods=["GET"])
    def api_monitoring_alerts():

        return jsonify(
            get_alerts_status_data(RECENT_ALERTS)
        ), 200

    # CI/CD API
    @app.route("/api/monitoring/cicd", methods=["GET"])
    def api_monitoring_cicd():

        repo = request.args.get("repo")

        return jsonify(
            get_cicd_status_data(repo_override=repo)
        ), 200

    # Health check
    @app.route("/health", methods=["GET"])
    def health():

        APP_UP.set(1)

        return jsonify({
            "status": "healthy",
            "service": service_name,
            "uptime_seconds": round(
                time.time() - APP_START_TIME, 2
            ),
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }), 200

    # Prometheus metrics
    @app.route("/metrics", methods=["GET"])
    def metrics():

        return Response(
            generate_latest(),
            mimetype=CONTENT_TYPE_LATEST
        )

    # Slow endpoint
    @app.route("/slow", methods=["GET"])
    def slow():

        try:
            delay = float(
                request.args.get("delay", "0.5")
            )

        except ValueError:
            ERROR_COUNT.labels(
                endpoint="/slow",
                error_type="ValueError"
            ).inc()

            return jsonify({
                "error": "Invalid delay parameter"
            }), 400

        delay = max(0.0, min(delay, 5.0))

        time.sleep(delay)

        return jsonify({
            "status": "completed",
            "delay_seconds": delay
        }), 200

    # Simulate error
    @app.route("/simulate-error", methods=["GET"])
    def simulate_error():

        raise RuntimeError(
            "Simulated internal server error for observability testing."
        )

    # List alerts
    @app.route("/alerts", methods=["GET"])
    def list_alerts():

        return jsonify({
            "count": len(RECENT_ALERTS),
            "alerts": RECENT_ALERTS
        }), 200

    # Alertmanager webhook
    @app.route("/alerts/webhook", methods=["POST"])
    def alerts_webhook():

        payload = request.get_json(silent=True) or {}

        alerts = payload.get("alerts", [])

        for alert in alerts:

            entry = {
                "status": alert.get(
                    "status",
                    payload.get("status", "unknown")
                ),
                "alertname": alert.get(
                    "labels", {}
                ).get("alertname", "unknown"),
                "severity": alert.get(
                    "labels", {}
                ).get("severity", "unknown"),
                "summary": alert.get(
                    "annotations", {}
                ).get("summary", ""),
                "received_at": datetime.now(
                    timezone.utc
                ).isoformat(),
            }

            RECENT_ALERTS.insert(0, entry)

            del RECENT_ALERTS[MAX_STORED_ALERTS:]

            logger.warning(
                "ALERT [%s] %s (%s): %s",
                entry["status"].upper(),
                entry["alertname"],
                entry["severity"],
                entry["summary"],
            )

        return jsonify({
            "status": "received",
            "alerts_processed": len(alerts)
        }), 200

    # HTTP exception handler
    @app.errorhandler(HTTPException)
    def handle_http_exception(exc):

        endpoint = (
            request.url_rule.rule
            if request.url_rule
            else request.path
        )

        ERROR_COUNT.labels(
            endpoint=endpoint,
            error_type=exc.name
        ).inc()

        logger.warning(
            "HTTP error %s on %s: %s",
            exc.code,
            request.path,
            exc.description
        )

        return jsonify({
            "error": exc.name,
            "message": exc.description,
            "status_code": exc.code,
        }), exc.code

    # General exception handler
    @app.errorhandler(Exception)
    def handle_unexpected_exception(exc):

        endpoint = (
            request.url_rule.rule
            if request.url_rule
            else request.path
        )

        ERROR_COUNT.labels(
            endpoint=endpoint,
            error_type=type(exc).__name__
        ).inc()

        logger.exception(
            "Unhandled exception on %s",
            request.path
        )

        return jsonify({
            "error": "Internal Server Error",
            "message": str(exc),
            "status_code": 500,
        }), 500

    return app


# Create Flask application
app = create_app()


if __name__ == "__main__":

    port = int(os.getenv("PORT", "5000"))

    app.run(
        host="0.0.0.0",
        port=port
    )
