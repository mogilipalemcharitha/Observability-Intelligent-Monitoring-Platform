# Observability & Intelligent Monitoring Platform

A complete, beginner-friendly local DevOps observability stack built with **Docker**, **Docker Compose**, **Python Flask**, **Prometheus**, **cAdvisor**, **Grafana**, **Alertmanager**, **Pytest**, and **GitHub Actions**.

This project runs entirely on your local machine without any cloud accounts (no AWS, Azure, GCP, or Kubernetes required).

---

## 1. Project Objectives

- Monitor containerized applications and Docker container resources from one centralized platform.
- Collect real-time application metrics (request count, response time, error count, health status) and container metrics (CPU, memory, network I/O).
- Visualize live operational data in pre-provisioned **Grafana** dashboards.
- Detect application downtime, high resource usage, and latency/error spikes automatically.
- Trigger and inspect local alerts via **Alertmanager** without external email or Slack credentials.
- Automate testing and Docker image builds using **GitHub Actions** CI/CD.

---

## 2. Technologies Used

| Technology | Role in the Platform |
| :--- | :--- |
| **Python Flask** | Sample web service instrumented with custom Prometheus metrics and health checks |
| **Pytest** | Automated unit testing framework for verifying Flask routes and error handling |
| **Docker** | Packages the Flask application and dependencies into a portable container image |
| **Docker Compose** | Orchestrates all 5 containers (`flask-app`, `prometheus`, `cadvisor`, `alertmanager`, `grafana`) on a shared bridge network |
| **Prometheus** | Scrapes `/metrics` from the Flask app and cAdvisor, stores time-series data, and evaluates alert rules |
| **cAdvisor** | Collects Docker container CPU, memory, and network resource utilization metrics |
| **Grafana** | Auto-provisions Prometheus as a data source and renders the monitoring dashboard |
| **Alertmanager** | Receives firing alerts from Prometheus and sends webhook notifications locally |
| **GitHub Actions** | Runs Pytest and builds/smoke-tests the Docker image on pushes and pull requests |

---

## 3. Architecture & Workflow

```
                        +--------------------+
                        |   User / Traffic   |
                        +---------+----------+
                                  | HTTP (:5000)
                                  v
+------------------+    +--------------------+    /alerts/webhook    +-------------------+
|     cAdvisor     |    |     Flask App      |<----------------------|   Alertmanager    |
|  (:8080 metrics) |    | (/health, /metrics)|                       |  (:9093 Web UI)   |
+--------+---------+    +---------+----------+                       +---------^---------+
         |                        |                                            |
         | scrape /metrics        | scrape /metrics                            | fire alerts
         +-----------+------------+                                            |
                     |                                                         |
                     v                                                         |
           +--------------------+                                              |
           |     Prometheus     |----------------------------------------------+
           | (:9090 & rules)    |
           +---------+----------+
                     | PromQL queries
                     v
           +--------------------+
           |      Grafana       |
           | (:3000 Dashboards) |
           +--------------------+
```

### How It Works Step by Step
1. The **Flask App** serves traffic on port `5000`, tracks request counts, response times, and errors, and exposes them at `/metrics`.
2. **cAdvisor** inspects running Docker containers and exposes CPU, memory, and network metrics on port `8080`.
3. **Prometheus** scrapes both `flask-app:5000/metrics` and `cadvisor:8080/metrics` every 10–15 seconds and evaluates `alert-rules.yml`.
4. **Grafana** connects to Prometheus automatically on startup and displays real-time graphs on the provisioned dashboard.
5. When an alert condition is met (for example, the app goes down or latency spikes), **Prometheus** sends the alert to **Alertmanager**, which logs it in its Web UI (`:9093`) and forwards a JSON webhook to `http://flask-app:5000/alerts/webhook` so you can see alert deliveries directly in the container console logs and at `http://localhost:5000/alerts`.

---

## 4. Project Folder Structure

```text
observability-intelligent-monitoring/
├── app/
│   ├── app.py                              # Flask application, Prometheus metrics & monitoring API routes
│   ├── monitoring_client.py                # Prometheus, cAdvisor, Alertmanager & GitHub Actions client
│   ├── requirements.txt                    # Python dependencies (Flask, prometheus-client, gunicorn, pytest)
│   ├── templates/
│   │   └── index.html                      # Dark-themed monitoring web dashboard UI
│   ├── static/
│   │   ├── css/dashboard.css               # Responsive sidebar/topbar dark dashboard styling
│   │   └── js/
│   │       ├── charts.js                   # Interactive Canvas time-series chart renderer
│   │       └── dashboard.js                # Live dashboard data polling, sections & error states
│   └── tests/
│       └── test_app.py                     # Pytest unit tests
├── monitoring/
│   ├── prometheus.yml                      # Prometheus scrape targets and alerting config
│   ├── alert-rules.yml                     # Alert rules (app down, CPU, memory, latency, errors)
│   └── alertmanager.yml                    # Alertmanager routing and local webhook config
├── grafana/
│   ├── dashboards/
│   │   └── dashboard.json                  # Pre-built Grafana dashboard JSON
│   └── provisioning/
│       ├── dashboards/
│       │   └── dashboard.yml               # Auto-loads dashboards from /var/lib/grafana/dashboards
│       └── datasources/
│           └── prometheus.yml              # Auto-configures Prometheus as default data source
├── .github/
│   └── workflows/
│       └── ci-cd.yml                       # GitHub Actions CI/CD pipeline
├── Dockerfile                              # Multi-layer production container build for Flask app
├── docker-compose.yml                      # Defines all 5 services, healthchecks, volumes, and network
├── .dockerignore                           # Files excluded from Docker build context
├── .gitignore                              # Files excluded from Git
└── README.md                               # Project documentation
```

---

## 5. Prerequisites & Installation

Install the following tools on your laptop:
- **Docker Desktop** (includes Docker Engine and Docker Compose v2)
- **Python 3.10+** (only needed if you want to run Pytest locally outside Docker)
- **Git** (optional, for pushing to GitHub and triggering GitHub Actions)

Clone or navigate to the project directory:

```bash
cd observability-intelligent-monitoring
```

---

## 6. Running the Monitoring Platform

### Start all services
```bash
docker compose up -d --build
```

### Verify all containers are running and healthy
```bash
docker compose ps
```

### View live logs (especially useful to watch Flask + Alertmanager webhook logs)
```bash
docker compose logs -f flask-app
```

### Stop all services
```bash
docker compose down
```

*(To also remove stored Prometheus/Grafana volumes and start fresh, run `docker compose down -v`.)*

---

## 7. Dashboard & Service Access Details

| Service | URL | Credentials | Purpose |
| :--- | :--- | :--- | :--- |
| **ObsPlatform Web Dashboard** | `http://localhost:5000` | None | Integrated dark-themed monitoring dashboard (Overview, Containers, App Health, Alerts, CI/CD) |
| **Flask Health** | `http://localhost:5000/health` | None | JSON health check response |
| **Flask Metrics** | `http://localhost:5000/metrics` | None | Raw Prometheus metrics |
| **Flask Alerts** | `http://localhost:5000/alerts` | None | Recent alerts received from Alertmanager |
| **Grafana** | `http://localhost:3000` | `admin` / `admin` | Live monitoring dashboards |
| **Prometheus** | `http://localhost:9090` | None | Targets (`/targets`), PromQL queries, and Alerts (`/alerts`) |
| **Alertmanager** | `http://localhost:9093` | None | Active alert notifications UI |
| **cAdvisor** | `http://localhost:8080` | None | Raw container resource metrics UI |

### Opening the Grafana Dashboard
1. Open `http://localhost:3000` in your browser.
2. Log in with username `admin` and password `admin` (you can skip changing the password if prompted).
3. Click **Dashboards** in the left sidebar and open **Observability & Intelligent Monitoring Platform**.

---

## 8. Testing Instructions

### A. Run Unit Tests with Pytest
```bash
pip install -r app/requirements.txt
pytest -v app/tests
```

### B. Verify Prometheus Targets
1. Open `http://localhost:9090/targets`.
2. Confirm that `flask-app`, `cadvisor`, `prometheus`, and `alertmanager` all show state **UP**.

### C. Generate Traffic & Test Latency / Error Alerts
Generate normal traffic:
```bash
curl http://localhost:5000/
curl http://localhost:5000/health
curl http://localhost:5000/api/status
```

Trigger an error spike (3+ errors within 2 minutes triggers `HighApplicationErrorRate`):
```bash
curl http://localhost:5000/simulate-error
curl http://localhost:5000/simulate-error
curl http://localhost:5000/simulate-error
```

Trigger slow responses (p95 > 0.5s for 30s triggers `HighApplicationLatency`):
```bash
curl "http://localhost:5000/slow?delay=1.0"
```

Trigger the `FlaskAppDown` alert:
```bash
docker compose stop flask-app
```
Wait ~45 seconds, then check `http://localhost:9090/alerts` and `http://localhost:9093`. Bring it back up with:
```bash
docker compose start flask-app
```

Check delivered alerts in logs or endpoint:
```bash
docker compose logs flask-app | grep ALERT
curl http://localhost:5000/alerts
```

---

## 9. GitHub Actions CI/CD Workflow

The workflow file [`.github/workflows/ci-cd.yml`](.github/workflows/ci-cd.yml) runs automatically whenever you push code or open a pull request targeting `main` or `master`.

It performs these steps:
1. Checks out the repository code.
2. Installs Python 3.12 and dependencies from `app/requirements.txt`.
3. Runs `pytest -v app/tests` to verify all application endpoints and error handlers.
4. Validates `docker-compose.yml` syntax using `docker compose config -q`.
5. Builds the `Dockerfile` image and runs a quick container smoke test against `/health` and `/metrics`.
6. Prints a clear pass/fail summary in the GitHub Actions job summary.

---

## 10. Expected Output & Screenshots to Capture

When demonstrating or documenting your project, capture screenshots of:
1. **`docker compose ps` terminal output**: All 5 containers (`flask-app`, `prometheus`, `cadvisor`, `alertmanager`, `grafana`) showing `Up (healthy)`.
2. **Pytest execution**: All 8 unit tests passing in green.
3. **Flask Home Page (`http://localhost:5000`)**: Showing `STATUS: RUNNING` and endpoint cards.
4. **Prometheus Targets (`http://localhost:9090/targets`)**: All 4 scrape jobs marked `UP`.
5. **Grafana Dashboard (`http://localhost:3000`)**: Showing live request rates, response times, container CPU%, and container memory usage.
6. **Alertmanager (`http://localhost:9093`) & Prometheus Alerts (`http://localhost:9090/alerts`)**: Showing a triggered alert (such as `HighApplicationErrorRate` or `FlaskAppDown`).
7. **GitHub Actions Run**: Green checkmarks on the `test-and-build` job in your GitHub repository's **Actions** tab.
