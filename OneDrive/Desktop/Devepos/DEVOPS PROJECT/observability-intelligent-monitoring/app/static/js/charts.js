(function (global) {
  "use strict";

  const PALETTE = [
    "#38bdf8",
    "#10b981",
    "#f59e0b",
    "#a78bfa",
    "#f43f5e",
    "#22d3ee",
    "#84cc16",
  ];

  function formatTime(ms) {
    const d = new Date(ms);
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }

  function formatValue(val, unit) {
    if (val === null || val === undefined || Number.isNaN(val)) return "—";
    const num = Number(val);
    if (Math.abs(num) >= 100) return `${num.toFixed(1)}${unit ? " " + unit : ""}`;
    if (Math.abs(num) >= 1) return `${num.toFixed(2)}${unit ? " " + unit : ""}`;
    return `${num.toFixed(3)}${unit ? " " + unit : ""}`;
  }

  class TimeSeriesChart {
    constructor(canvas, overlayEl, options = {}) {
      this.canvas = canvas;
      this.overlayEl = overlayEl;
      this.unit = options.unit || "";
      this.emptyMessage = options.emptyMessage || "No Prometheus time-series data available yet.";
      this.series = [];
      this.hoverX = null;

      this._onMouseMove = this._onMouseMove.bind(this);
      this._onMouseLeave = this._onMouseLeave.bind(this);
      this._onResize = this._onResize.bind(this);

      this.canvas.addEventListener("mousemove", this._onMouseMove);
      this.canvas.addEventListener("mouseleave", this._onMouseLeave);
      window.addEventListener("resize", this._onResize);
    }

    setOverlay(message) {
      if (!this.overlayEl) return;
      if (message) {
        this.overlayEl.textContent = message;
        this.overlayEl.classList.remove("hidden");
      } else {
        this.overlayEl.classList.add("hidden");
      }
    }

    update(series, errorMessage = null) {
      this.series = Array.isArray(series) ? series : [];
      if (errorMessage) {
        this.setOverlay(errorMessage);
        this.draw();
        return;
      }
      if (this.series.length === 0) {
        this.setOverlay(this.emptyMessage);
      } else {
        this.setOverlay(null);
      }
      this.draw();
    }

    _onResize() {
      this.draw();
    }

    _onMouseMove(evt) {
      const rect = this.canvas.getBoundingClientRect();
      this.hoverX = evt.clientX - rect.left;
      this.draw();
    }

    _onMouseLeave() {
      this.hoverX = null;
      this.draw();
    }

    draw() {
      const parent = this.canvas.parentElement;
      if (!parent) return;
      const width = parent.clientWidth || 400;
      const height = parent.clientHeight || 260;
      const dpr = window.devicePixelRatio || 1;

      this.canvas.width = Math.floor(width * dpr);
      this.canvas.height = Math.floor(height * dpr);

      const ctx = this.canvas.getContext("2d");
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, width, height);

      if (!this.series.length) return;

      const padLeft = 52;
      const padRight = 14;
      const padTop = 28;
      const padBottom = 30;
      const plotW = Math.max(40, width - padLeft - padRight);
      const plotH = Math.max(40, height - padTop - padBottom);

      let minT = Infinity;
      let maxT = -Infinity;
      let minV = Infinity;
      let maxV = -Infinity;

      this.series.forEach((s) => {
        s.points.forEach((pt) => {
          if (pt.t < minT) minT = pt.t;
          if (pt.t > maxT) maxT = pt.t;
          if (pt.v < minV) minV = pt.v;
          if (pt.v > maxV) maxV = pt.v;
        });
      });

      if (!Number.isFinite(minT) || !Number.isFinite(minV)) return;
      if (minT === maxT) maxT = minT + 60000;
      if (minV === maxV) {
        minV = Math.max(0, minV - 1);
        maxV = maxV + 1;
      } else {
        minV = Math.min(0, minV);
        maxV = maxV * 1.1;
      }

      const xOf = (t) => padLeft + ((t - minT) / (maxT - minT)) * plotW;
      const yOf = (v) => padTop + plotH - ((v - minV) / (maxV - minV)) * plotH;

      // Grid lines & Y-axis labels
      ctx.strokeStyle = "rgba(148, 163, 184, 0.14)";
      ctx.fillStyle = "#94a3b8";
      ctx.font = "11px -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif";
      ctx.lineWidth = 1;

      const yTicks = 4;
      for (let i = 0; i <= yTicks; i++) {
        const frac = i / yTicks;
        const val = minV + (maxV - minV) * (1 - frac);
        const y = padTop + plotH * frac;
        ctx.beginPath();
        ctx.moveTo(padLeft, y);
        ctx.lineTo(padLeft + plotW, y);
        ctx.stroke();

        ctx.textAlign = "right";
        ctx.textBaseline = "middle";
        ctx.fillText(formatValue(val, ""), padLeft - 8, y);
      }

      // X-axis time ticks
      const xTicks = 4;
      ctx.textAlign = "center";
      ctx.textBaseline = "top";
      for (let i = 0; i <= xTicks; i++) {
        const frac = i / xTicks;
        const t = minT + (maxT - minT) * frac;
        const x = padLeft + plotW * frac;
        ctx.fillText(formatTime(t), x, padTop + plotH + 8);
      }

      // Legend at top
      let legendX = padLeft;
      ctx.textAlign = "left";
      ctx.textBaseline = "middle";
      this.series.slice(0, 6).forEach((s, idx) => {
        const color = PALETTE[idx % PALETTE.length];
        const label = s.label.length > 18 ? `${s.label.slice(0, 17)}…` : s.label;
        ctx.fillStyle = color;
        ctx.fillRect(legendX, 8, 10, 4);
        ctx.fillStyle = "#cbd5e1";
        ctx.fillText(label, legendX + 14, 10);
        legendX += ctx.measureText(label).width + 26;
      });

      // Draw each series
      this.series.forEach((s, idx) => {
        const color = PALETTE[idx % PALETTE.length];
        if (!s.points.length) return;

        ctx.save();
        ctx.strokeStyle = color;
        ctx.lineWidth = 2;
        ctx.beginPath();
        s.points.forEach((pt, pIdx) => {
          const x = xOf(pt.t);
          const y = yOf(pt.v);
          if (pIdx === 0) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
        });
        ctx.stroke();

        // Subtle area fill for single/dual series
        if (this.series.length <= 2) {
          const grad = ctx.createLinearGradient(0, padTop, 0, padTop + plotH);
          grad.addColorStop(0, `${color}33`);
          grad.addColorStop(1, `${color}00`);
          ctx.lineTo(xOf(s.points[s.points.length - 1].t), padTop + plotH);
          ctx.lineTo(xOf(s.points[0].t), padTop + plotH);
          ctx.closePath();
          ctx.fillStyle = grad;
          ctx.fill();
        }
        ctx.restore();
      });

      // Interactive hover crosshair & tooltip
      if (this.hoverX !== null && this.hoverX >= padLeft && this.hoverX <= padLeft + plotW) {
        const hoverT = minT + ((this.hoverX - padLeft) / plotW) * (maxT - minT);

        ctx.strokeStyle = "rgba(248, 250, 252, 0.35)";
        ctx.setLineDash([4, 4]);
        ctx.beginPath();
        ctx.moveTo(this.hoverX, padTop);
        ctx.lineTo(this.hoverX, padTop + plotH);
        ctx.stroke();
        ctx.setLineDash([]);

        const tooltipLines = [formatTime(hoverT)];
        this.series.slice(0, 6).forEach((s, idx) => {
          let nearest = s.points[0];
          let minDiff = Math.abs(nearest.t - hoverT);
          for (let i = 1; i < s.points.length; i++) {
            const diff = Math.abs(s.points[i].t - hoverT);
            if (diff < minDiff) {
              minDiff = diff;
              nearest = s.points[i];
            }
          }
          tooltipLines.push({
            color: PALETTE[idx % PALETTE.length],
            text: `${s.label}: ${formatValue(nearest.v, this.unit)}`,
          });

          // Draw focus dot
          ctx.fillStyle = PALETTE[idx % PALETTE.length];
          ctx.beginPath();
          ctx.arc(xOf(nearest.t), yOf(nearest.v), 3.5, 0, Math.PI * 2);
          ctx.fill();
        });

        // Tooltip box
        ctx.font = "11px -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif";
        let boxW = 120;
        tooltipLines.forEach((line) => {
          const txt = typeof line === "string" ? line : line.text;
          boxW = Math.max(boxW, ctx.measureText(txt).width + 26);
        });
        const boxH = tooltipLines.length * 16 + 12;
        const boxX = this.hoverX + boxW + 14 > width ? this.hoverX - boxW - 10 : this.hoverX + 10;
        const boxY = padTop + 6;

        ctx.fillStyle = "rgba(15, 23, 42, 0.94)";
        ctx.strokeStyle = "#334155";
        ctx.lineWidth = 1;
        ctx.fillRect(boxX, boxY, boxW, boxH);
        ctx.strokeRect(boxX, boxY, boxW, boxH);

        tooltipLines.forEach((line, i) => {
          const lineY = boxY + 14 + i * 16;
          if (typeof line === "string") {
            ctx.fillStyle = "#f8fafc";
            ctx.textAlign = "left";
            ctx.fillText(line, boxX + 8, lineY);
          } else {
            ctx.fillStyle = line.color;
            ctx.fillRect(boxX + 8, lineY - 4, 7, 7);
            ctx.fillStyle = "#e2e8f0";
            ctx.textAlign = "left";
            ctx.fillText(line.text, boxX + 20, lineY);
          }
        });
      }
    }
  }

  global.TimeSeriesChart = TimeSeriesChart;
})(window);
