(function () {
  "use strict";

  const SECTION_TITLES = {
    overview: "Platform Overview",
    containers: "Docker Containers",
    health: "Application Health",
    alerts: "Alerts & Rules",
    cicd: "GitHub Actions CI/CD",
  };

  const state = {
    activeSection: "overview",
    minutes: 15,
    autoRefresh: true,
    timerId: null,
    cicdRepo: localStorage.getItem("obs_cicd_repo") || "",
  };

  const charts = {};

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatDuration(seconds) {
    if (seconds === null || seconds === undefined) return "—";
    const s = Number(seconds);
    if (s < 60) return `${Math.floor(s)}s`;
    if (s < 3600) return `${Math.floor(s / 60)}m ${Math.floor(s % 60)}s`;
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    return `${h}h ${m}m`;
  }

  function formatNumber(value, suffix = "", decimals = 2) {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
    const num = Number(value);
    const formatted = Number.isInteger(num) ? num.toString() : num.toFixed(decimals);
    return suffix ? `${formatted} ${suffix}` : formatted;
  }

  function configureExternalToolLinks() {
    const host = window.location.hostname || "localhost";
    const protocol = window.location.protocol === "https:" ? "https:" : "http:";
    const grafanaUrl = `${protocol}//${host}:3000`;
    const promUrl = `${protocol}//${host}:9090`;
    const amUrl = `${protocol}//${host}:9093`;
    const cadvisorUrl = `${protocol}//${host}:8080`;

    document.getElementById("openGrafanaBtn").href = grafanaUrl;
    document.getElementById("linkGrafanaSidebar").href = grafanaUrl;
    document.getElementById("linkPrometheusSidebar").href = promUrl;
    document.getElementById("linkAlertmanagerSidebar").href = amUrl;
    document.getElementById("linkCadvisorSidebar").href = cadvisorUrl;
  }

  function setPrometheusChip(available) {
    const chip = document.getElementById("prometheusStatusChip");
    if (available) {
      chip.innerHTML = `<span class="dot dot-green"></span><span>Prometheus: Connected</span>`;
    } else {
      chip.innerHTML = `<span class="dot dot-red"></span><span>Prometheus: Unavailable</span>`;
    }
  }

  function renderGlobalBanners(messages) {
    const container = document.getElementById("globalBannerArea");
    if (!messages.length) {
      container.innerHTML = "";
      return;
    }
    container.innerHTML = messages
      .map(
        (m) => `
      <div class="alert-banner ${escapeHtml(m.level || "error")}">
        <span>${escapeHtml(m.text)}</span>
        <button class="btn btn-secondary" onclick="window.__obsRefresh()">Retry</button>
      </div>`
      )
      .join("");
  }

  function switchSection(sectionId) {
    state.activeSection = sectionId;
    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.section === sectionId);
    });
    document.querySelectorAll(".section").forEach((sec) => {
      sec.classList.toggle("active", sec.id === `section-${sectionId}`);
    });
    document.getElementById("pageTitle").textContent = SECTION_TITLES[sectionId] || "Dashboard";
    document.getElementById("sidebar").classList.remove("open");

    if (sectionId === "overview") {
      Object.values(charts).forEach((c) => c.draw());
    }
  }

  async function fetchJsonSafe(url) {
    const resp = await fetch(url, { headers: { Accept: "application/json" } });
    if (!resp.ok) {
      throw new Error(`HTTP ${resp.status} from ${url}`);
    }
    return resp.json();
  }

  function updateOverviewUI(data) {
    setPrometheusChip(Boolean(data.prometheus_available));

    const kpis = data.kpis || {};
    const localApp = data.local_app || {};
    const appHealthEl = document.getElementById("kpiAppHealth");
    const appUptimeEl = document.getElementById("kpiAppUptime");

    if (!data.prometheus_available) {
      appHealthEl.textContent = localApp.status === "healthy" ? "LOCAL UP" : "UNAVAILABLE";
      appHealthEl.className = "kpi-value healthy";
      appUptimeEl.textContent = `Uptime: ${formatDuration(localApp.uptime_seconds)} (Prometheus offline)`;
    } else if (kpis.app_up === true) {
      appHealthEl.textContent = "HEALTHY";
      appHealthEl.className = "kpi-value healthy";
      appUptimeEl.textContent = `Uptime: ${formatDuration(localApp.uptime_seconds)}`;
    } else if (kpis.app_up === false) {
      appHealthEl.textContent = "DOWN";
      appHealthEl.className = "kpi-value down";
      appUptimeEl.textContent = "Prometheus target flask-app is down";
    } else {
      appHealthEl.textContent = "—";
      appHealthEl.className = "kpi-value";
    }

    document.getElementById("kpiCpuUsage").textContent = formatNumber(kpis.total_cpu_percent, "%");
    document.getElementById("kpiMemoryUsage").textContent = formatNumber(kpis.total_memory_mib, "MiB");
    document.getElementById("kpiContainerCount").textContent =
      kpis.running_containers !== null && kpis.running_containers !== undefined
        ? String(kpis.running_containers)
        : "—";

    const scope = kpis.metrics_scope;
    document.getElementById("kpiCpuSub").textContent =
      scope === "per-container"
        ? "Sum of per-container cAdvisor metrics"
        : scope === "aggregate"
        ? "Aggregate Docker cgroup (/docker)"
        : "Total across monitored containers";
    document.getElementById("kpiMemorySub").textContent =
      scope === "per-container"
        ? "Per-container working set (MiB)"
        : scope === "aggregate"
        ? "Aggregate Docker memory (/docker)"
        : "Active working set (MiB)";
    document.getElementById("kpiContainerSub").textContent =
      scope === "per-container"
        ? "Individual containers via cAdvisor"
        : scope === "aggregate"
        ? "Monitored Prometheus targets"
        : "Discovered via cAdvisor";

    if (kpis.network_rx_kbps !== null && kpis.network_rx_kbps !== undefined) {
      document.getElementById("kpiNetworkIo").textContent = `${formatNumber(kpis.network_rx_kbps, "", 1)} / ${formatNumber(kpis.network_tx_kbps, "", 1)}`;
      document.getElementById("kpiNetworkSub").textContent = "RX / TX KB/s across containers";
    } else {
      document.getElementById("kpiNetworkIo").textContent = "—";
    }

    if (kpis.request_rate !== null && kpis.request_rate !== undefined) {
      const latText = kpis.p95_latency_ms !== null ? `${kpis.p95_latency_ms} ms` : "—";
      document.getElementById("kpiTraffic").textContent = `${kpis.request_rate} req/s • ${latText}`;
    } else {
      document.getElementById("kpiTraffic").textContent = "—";
    }
    document.getElementById("kpiErrorsSub").textContent = `Total Requests: ${formatNumber(kpis.total_requests, "", 0)} • Errors: ${formatNumber(kpis.total_errors, "", 0)}`;

    const errMsg = data.prometheus_available ? null : data.error || "Prometheus is unavailable.";
    const chartData = data.charts || {};
    charts.cpu.update(chartData.cpu || [], errMsg);
    charts.memory.update(chartData.memory || [], errMsg);
    charts.network.update(chartData.network || [], errMsg);
    charts.appPerf.update(chartData.app_performance || [], errMsg);
  }

  function renderScopeBadge(scope) {
    if (scope === "per-container") {
      return `<span class="badge badge-green">Per-Container</span>`;
    }
    if (scope === "aggregate") {
      return `<span class="badge badge-amber">Aggregate (/docker)</span>`;
    }
    return `<span class="badge badge-slate">Target Probe Only</span>`;
  }

  function updateContainersUI(data) {
    const modeChip = document.getElementById("containersModeChip");
    const chip = document.getElementById("cadvisorStatusChip");
    const aggCard = document.getElementById("aggregateRuntimeCard");
    const notice = document.getElementById("containersNotice");
    const tbody = document.getElementById("containersTableBody");
    const targetsBody = document.getElementById("containersTargetsBody");

    if (!data.available) {
      modeChip.innerHTML = `<span class="dot dot-red"></span><span>Scope: Unavailable</span>`;
      chip.innerHTML = `<span class="dot dot-red"></span><span>cAdvisor: Unavailable</span>`;
      aggCard.classList.add("hidden");
      notice.innerHTML = `<div class="alert-banner error"><span>${escapeHtml(data.error || "Container metrics unavailable.")}</span></div>`;
      tbody.innerHTML = `<tr><td colspan="8" class="empty-cell">Unable to load container metrics from Prometheus.</td></tr>`;
      targetsBody.innerHTML = `<tr><td colspan="6" class="empty-cell">Prometheus scrape target health unavailable.</td></tr>`;
      return;
    }

    if (data.mode === "per-container") {
      modeChip.innerHTML = `<span class="dot dot-green"></span><span>Scope: Per-Container</span>`;
    } else if (data.mode === "aggregate") {
      modeChip.innerHTML = `<span class="dot dot-amber"></span><span>Scope: Aggregate (/docker)</span>`;
    } else {
      modeChip.innerHTML = `<span class="dot dot-amber"></span><span>Scope: Target Probes Only</span>`;
    }

    if (data.cadvisor_up === true) {
      chip.innerHTML = `<span class="dot dot-green"></span><span>cAdvisor: UP (${data.count})</span>`;
    } else if (data.cadvisor_up === false) {
      chip.innerHTML = `<span class="dot dot-red"></span><span>cAdvisor: Down</span>`;
    } else {
      chip.innerHTML = `<span class="dot dot-amber"></span><span>Containers: ${data.count}</span>`;
    }

    if (data.aggregate) {
      aggCard.classList.remove("hidden");
      document.getElementById("aggCpuVal").textContent = formatNumber(data.aggregate.cpu_percent, "%");
      document.getElementById("aggMemVal").textContent = formatNumber(data.aggregate.memory_mib, "MiB");
      document.getElementById("aggRxVal").textContent = formatNumber(data.aggregate.network_rx_kbps, "KB/s");
      document.getElementById("aggTxVal").textContent = formatNumber(data.aggregate.network_tx_kbps, "KB/s");
    } else {
      aggCard.classList.add("hidden");
    }

    notice.innerHTML = data.error
      ? `<div class="alert-banner ${data.cgroup_fallback ? "info" : "warning"}"><span>${escapeHtml(data.error)}</span></div>`
      : "";

    if (!data.containers || !data.containers.length) {
      tbody.innerHTML = `<tr><td colspan="8" class="empty-cell">No Docker container metrics reported by cAdvisor yet.</td></tr>`;
    } else {
      tbody.innerHTML = data.containers
        .map((c) => {
          const memPct =
            c.memory_limit_mib && c.memory_mib !== null
              ? Math.min(100, Math.round((c.memory_mib / c.memory_limit_mib) * 100))
              : null;
          const memLimitStr = c.memory_limit_mib ? ` / ${c.memory_limit_mib} MiB` : "";
          const barHtml =
            memPct !== null
              ? `<div class="mem-bar"><div class="mem-bar-fill" style="width:${memPct}%"></div></div>`
              : "";
          const statusCls = c.status === "down" ? "badge-red" : "badge-green";

          return `
          <tr>
            <td><strong>${escapeHtml(c.name)}</strong></td>
            <td><span class="badge ${statusCls}">${escapeHtml(c.status)}</span></td>
            <td>${renderScopeBadge(c.metric_scope)}</td>
            <td>${formatNumber(c.cpu_percent, "%")}</td>
            <td>${formatNumber(c.memory_mib, "MiB")}${escapeHtml(memLimitStr)}${barHtml}</td>
            <td>${formatNumber(c.network_rx_kbps, "KB/s")}</td>
            <td>${formatNumber(c.network_tx_kbps, "KB/s")}</td>
            <td>${formatDuration(c.uptime_seconds)}</td>
          </tr>`;
        })
        .join("");
    }

    const targets = data.targets || [];
    if (!targets.length) {
      targetsBody.innerHTML = `<tr><td colspan="6" class="empty-cell">No Prometheus scrape targets found.</td></tr>`;
    } else {
      targetsBody.innerHTML = targets
        .map((t) => {
          const badgeCls = t.health === "up" ? "badge-green" : "badge-red";
          return `
          <tr>
            <td><strong>${escapeHtml(t.job)}</strong></td>
            <td>${escapeHtml(t.instance)}</td>
            <td><span class="badge ${badgeCls}">${escapeHtml(t.health)}</span></td>
            <td><code>${escapeHtml(t.scrape_url || "—")}</code></td>
            <td>${formatNumber(t.scrape_duration_ms, "ms")}</td>
            <td class="muted">${escapeHtml(t.last_error || "—")}</td>
          </tr>`;
        })
        .join("");
    }
  }

  function updateHealthUI(data) {
    const local = data.local_app || {};
    document.getElementById("healthUptimeVal").textContent = formatDuration(local.uptime_seconds);
    const localBadge = document.getElementById("localServiceBadge");
    localBadge.textContent = (local.status || "healthy").toUpperCase();

    const notice = document.getElementById("targetsNotice");
    const targetsBody = document.getElementById("targetsTableBody");
    const endpointsBody = document.getElementById("endpointsTableBody");

    if (!data.prometheus_available) {
      notice.innerHTML = `<div class="alert-banner error"><span>${escapeHtml(data.error || "Prometheus unavailable.")}</span></div>`;
      targetsBody.innerHTML = `<tr><td colspan="5" class="empty-cell">Prometheus target status unavailable.</td></tr>`;
      endpointsBody.innerHTML = `<tr><td colspan="4" class="empty-cell">Prometheus endpoint metrics unavailable.</td></tr>`;
      return;
    }

    notice.innerHTML = "";
    const targets = data.targets || [];
    if (!targets.length) {
      targetsBody.innerHTML = `<tr><td colspan="5" class="empty-cell">No Prometheus scrape targets found.</td></tr>`;
    } else {
      targetsBody.innerHTML = targets
        .map((t) => {
          const badgeCls = t.health === "up" ? "badge-green" : "badge-red";
          return `
          <tr>
            <td><strong>${escapeHtml(t.job)}</strong></td>
            <td>${escapeHtml(t.instance)}</td>
            <td><span class="badge ${badgeCls}">${escapeHtml(t.health)}</span></td>
            <td>${formatNumber(t.scrape_duration_ms, "ms")}</td>
            <td class="muted">${escapeHtml(t.last_error || "—")}</td>
          </tr>`;
        })
        .join("");
    }

    const endpoints = data.endpoints || [];
    if (!endpoints.length) {
      endpointsBody.innerHTML = `<tr><td colspan="4" class="empty-cell">No endpoint traffic scraped yet. Use the probe buttons above to generate traffic.</td></tr>`;
    } else {
      endpointsBody.innerHTML = endpoints
        .map((e) => {
          const codeNum = Number(e.http_status);
          const badgeCls = codeNum >= 500 ? "badge-red" : codeNum >= 400 ? "badge-amber" : "badge-green";
          return `
          <tr>
            <td><code>${escapeHtml(e.endpoint)}</code></td>
            <td><span class="badge ${badgeCls}">${escapeHtml(e.http_status)}</span></td>
            <td>${escapeHtml(e.requests)}</td>
            <td>${e.avg_latency_ms !== null && e.avg_latency_ms !== undefined ? `${e.avg_latency_ms} ms` : "—"}</td>
          </tr>`;
        })
        .join("");
    }
  }

  function updateAlertsUI(data) {
    const amChip = document.getElementById("alertmanagerStatusChip");
    const activeNotice = document.getElementById("activeAlertsNotice");
    const activeList = document.getElementById("activeAlertsList");
    const webhookList = document.getElementById("webhookAlertsList");
    const rulesNotice = document.getElementById("rulesNotice");
    const rulesBody = document.getElementById("alertRulesTableBody");
    const badge = document.getElementById("alertsBadge");

    if (data.alertmanager_available) {
      amChip.innerHTML = `<span class="dot dot-green"></span><span>Alertmanager: Connected</span>`;
      activeNotice.innerHTML = "";
    } else {
      amChip.innerHTML = `<span class="dot dot-red"></span><span>Alertmanager: Unavailable</span>`;
      activeNotice.innerHTML = `<div class="alert-banner error"><span>${escapeHtml(data.alertmanager_error || "Alertmanager unavailable.")}</span></div>`;
    }

    const active = data.active_alerts || [];
    if (active.length > 0) {
      badge.textContent = String(active.length);
      badge.classList.remove("hidden");
      activeList.innerHTML = active
        .map((a) => {
          const cls = a.severity === "critical" ? "badge-red" : "badge-amber";
          return `
          <div class="stack-item">
            <div class="stack-item-head">
              <strong>${escapeHtml(a.alertname)}</strong>
              <span class="badge ${cls}">${escapeHtml(a.severity)}</span>
            </div>
            <div class="small">${escapeHtml(a.summary || a.description)}</div>
          </div>`;
        })
        .join("");
    } else {
      badge.classList.add("hidden");
      activeList.innerHTML = data.alertmanager_available
        ? `<div class="empty-box">No active firing alerts in Alertmanager.</div>`
        : `<div class="empty-box">Alertmanager connection required to list active alerts.</div>`;
    }

    const webhooks = data.webhook_history || [];
    if (!webhooks.length) {
      webhookList.innerHTML = `<div class="empty-box">No local webhook alerts delivered yet.</div>`;
    } else {
      webhookList.innerHTML = webhooks
        .slice(0, 8)
        .map((w) => {
          const cls = w.status === "firing" ? "badge-red" : "badge-green";
          return `
          <div class="stack-item">
            <div class="stack-item-head">
              <strong>${escapeHtml(w.alertname)}</strong>
              <span class="badge ${cls}">${escapeHtml(w.status)}</span>
            </div>
            <div class="small">${escapeHtml(w.summary || "No summary")}</div>
            <div class="muted small">${escapeHtml(w.received_at)}</div>
          </div>`;
        })
        .join("");
    }

    if (!data.prometheus_available) {
      rulesNotice.innerHTML = `<div class="alert-banner error"><span>${escapeHtml(data.prometheus_error || "Prometheus unavailable.")}</span></div>`;
      rulesBody.innerHTML = `<tr><td colspan="5" class="empty-cell">Prometheus alert rules unavailable.</td></tr>`;
    } else {
      rulesNotice.innerHTML = "";
      const rules = data.rules || [];
      if (!rules.length) {
        rulesBody.innerHTML = `<tr><td colspan="5" class="empty-cell">No alert rules configured.</td></tr>`;
      } else {
        rulesBody.innerHTML = rules
          .map((r) => {
            const stateCls =
              r.state === "firing" ? "badge-red" : r.state === "pending" ? "badge-amber" : "badge-green";
            const sevCls = r.severity === "critical" ? "badge-red" : "badge-amber";
            return `
            <tr>
              <td><strong>${escapeHtml(r.name)}</strong></td>
              <td><span class="badge ${sevCls}">${escapeHtml(r.severity)}</span></td>
              <td><span class="badge ${stateCls}">${escapeHtml(r.state)}</span></td>
              <td>${escapeHtml(r.summary || "—")}</td>
              <td>${escapeHtml(r.active_alerts)}</td>
            </tr>`;
          })
          .join("");
      }
    }
  }

  function updateCicdUI(data) {
    const notice = document.getElementById("cicdNotice");
    const tbody = document.getElementById("cicdTableBody");
    const input = document.getElementById("cicdRepoInput");

    if (data.repo && !input.value) {
      input.value = data.repo;
    }

    if (data.error) {
      notice.innerHTML = `<div class="alert-banner error"><span>${escapeHtml(data.error)}</span></div>`;
      tbody.innerHTML = `<tr><td colspan="7" class="empty-cell">Unable to load GitHub Actions workflow runs.</td></tr>`;
      return;
    }

    if (!data.configured) {
      const wfHint = data.workflow_file_present
        ? "Workflow file .github/workflows/ci-cd.yml detected locally. "
        : "";
      notice.innerHTML = `<div class="alert-banner info"><span>${escapeHtml(wfHint)}Enter your GitHub repository (owner/repo) above or set GITHUB_REPOSITORY to fetch real workflow runs.</span></div>`;
      tbody.innerHTML = `<tr><td colspan="7" class="empty-cell">No GitHub repository connected yet.</td></tr>`;
      return;
    }

    notice.innerHTML = "";
    const runs = data.runs || [];
    if (!runs.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="empty-cell">No GitHub Actions runs found for ${escapeHtml(data.repo)}.</td></tr>`;
      return;
    }

    tbody.innerHTML = runs
      .map((r) => {
        const result = r.conclusion || r.status || "unknown";
        const badgeCls =
          result === "success"
            ? "badge-green"
            : result === "failure" || result === "cancelled"
            ? "badge-red"
            : result === "in_progress" || result === "queued"
            ? "badge-amber"
            : "badge-slate";

        return `
        <tr>
          <td><strong>${escapeHtml(r.name)}</strong></td>
          <td><span class="badge ${badgeCls}">${escapeHtml(result)}</span></td>
          <td><code>${escapeHtml(r.branch || "—")}</code></td>
          <td><code>${escapeHtml(r.commit_sha || "—")}</code> ${escapeHtml(r.commit_message || "")}</td>
          <td>${escapeHtml(r.actor || "—")}</td>
          <td class="muted">${escapeHtml(r.created_at ? new Date(r.created_at).toLocaleString() : "—")}</td>
          <td>${r.html_url ? `<a href="${escapeHtml(r.html_url)}" target="_blank" rel="noopener noreferrer">View</a>` : "—"}</td>
        </tr>`;
      })
      .join("");
  }

  async function refreshAll() {
    const spinner = document.getElementById("refreshSpinner");
    spinner.classList.remove("hidden");
    const banners = [];

    try {
      const cicdQuery = state.cicdRepo ? `?repo=${encodeURIComponent(state.cicdRepo)}` : "";
      const [overview, containers, health, alerts, cicd] = await Promise.allSettled([
        fetchJsonSafe(`/api/monitoring/overview?minutes=${state.minutes}`),
        fetchJsonSafe("/api/monitoring/containers"),
        fetchJsonSafe("/api/monitoring/health"),
        fetchJsonSafe("/api/monitoring/alerts"),
        fetchJsonSafe(`/api/monitoring/cicd${cicdQuery}`),
      ]);

      if (overview.status === "fulfilled") {
        updateOverviewUI(overview.value);
        if (!overview.value.prometheus_available) {
          banners.push({
            level: "error",
            text: overview.value.error || "Prometheus service is currently unreachable.",
          });
        }
      } else {
        setPrometheusChip(false);
        banners.push({ level: "error", text: `Overview API error: ${overview.reason.message}` });
      }

      if (containers.status === "fulfilled") {
        updateContainersUI(containers.value);
      }
      if (health.status === "fulfilled") {
        updateHealthUI(health.value);
      }
      if (alerts.status === "fulfilled") {
        updateAlertsUI(alerts.value);
      }
      if (cicd.status === "fulfilled") {
        updateCicdUI(cicd.value);
      }

      renderGlobalBanners(banners);
      document.getElementById("lastUpdatedText").textContent =
        `Last updated: ${new Date().toLocaleTimeString()}`;
    } finally {
      spinner.classList.add("hidden");
    }
  }

  function startAutoRefresh() {
    stopAutoRefresh();
    if (state.autoRefresh) {
      state.timerId = setInterval(refreshAll, 10000);
    }
  }

  function stopAutoRefresh() {
    if (state.timerId) {
      clearInterval(state.timerId);
      state.timerId = null;
    }
  }

  function init() {
    configureExternalToolLinks();

    charts.cpu = new window.TimeSeriesChart(
      document.getElementById("chartCpu"),
      document.getElementById("chartCpuOverlay"),
      { unit: "%", emptyMessage: "Waiting for cAdvisor CPU metrics from Prometheus..." }
    );
    charts.memory = new window.TimeSeriesChart(
      document.getElementById("chartMemory"),
      document.getElementById("chartMemoryOverlay"),
      { unit: "MiB", emptyMessage: "Waiting for cAdvisor memory metrics from Prometheus..." }
    );
    charts.network = new window.TimeSeriesChart(
      document.getElementById("chartNetwork"),
      document.getElementById("chartNetworkOverlay"),
      { unit: "KB/s", emptyMessage: "Waiting for container network metrics from Prometheus..." }
    );
    charts.appPerf = new window.TimeSeriesChart(
      document.getElementById("chartAppPerf"),
      document.getElementById("chartAppPerfOverlay"),
      { unit: "", emptyMessage: "Waiting for Flask /metrics scrape data from Prometheus..." }
    );

    // Sidebar navigation
    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.addEventListener("click", () => switchSection(btn.dataset.section));
    });

    // Mobile drawer controls
    document.getElementById("sidebarOpenBtn").addEventListener("click", () => {
      document.getElementById("sidebar").classList.add("open");
    });
    document.getElementById("sidebarCloseBtn").addEventListener("click", () => {
      document.getElementById("sidebar").classList.remove("open");
    });

    // Time range & refresh controls
    document.getElementById("timeRangeSelect").addEventListener("change", (evt) => {
      state.minutes = Number(evt.target.value) || 15;
      refreshAll();
    });

    document.getElementById("autoRefreshBtn").addEventListener("click", (evt) => {
      state.autoRefresh = !state.autoRefresh;
      evt.target.textContent = state.autoRefresh ? "Auto: ON" : "Auto: OFF";
      if (state.autoRefresh) startAutoRefresh();
      else stopAutoRefresh();
    });

    document.getElementById("refreshNowBtn").addEventListener("click", refreshAll);

    // Interactive probe buttons in Application Health
    document.querySelectorAll("[data-probe]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const path = btn.dataset.probe;
        const outEl = document.getElementById("probeOutput");
        outEl.classList.remove("hidden");
        outEl.textContent = `Requesting ${path}...`;
        try {
          const resp = await fetch(path);
          const text = await resp.text();
          outEl.textContent = `HTTP ${resp.status} (${path}):\n${text}`;
        } catch (err) {
          outEl.textContent = `Probe failed: ${err.message}`;
        }
        refreshAll();
      });
    });

    // GitHub Actions repo form
    const repoInput = document.getElementById("cicdRepoInput");
    if (state.cicdRepo) repoInput.value = state.cicdRepo;
    document.getElementById("cicdRepoForm").addEventListener("submit", (evt) => {
      evt.preventDefault();
      state.cicdRepo = repoInput.value.trim();
      if (state.cicdRepo) localStorage.setItem("obs_cicd_repo", state.cicdRepo);
      else localStorage.removeItem("obs_cicd_repo");
      refreshAll();
    });

    window.__obsRefresh = refreshAll;
    refreshAll();
    startAutoRefresh();
  }

  document.addEventListener("DOMContentLoaded", init);
})();
