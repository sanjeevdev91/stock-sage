// Chart.js wrappers that follow one visual system:
// thin 2px lines, ~10% area fills, bars ≤24px with 4px rounded data-ends,
// hairline grid, one y-axis, crosshair + tooltip on every chart, text in ink
// tokens (never the series colour), categorical hues in fixed slot order.
/* global Chart */

const THEMES = {
  light: {
    surface: "#ffffff", ink: "#191919", ink2: "#666666", grid: "#e7e7e7", axis: "#c2c2c2",
    border: "rgba(11,11,11,0.10)", ref: "#8c8c8c",
    series: ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"],
    div: { neg: [35, 112, 205], mid: [239, 239, 239], pos: [210, 63, 63] },
  },
  dark: {
    surface: "#141826", ink: "#eef0f6", ink2: "#a3a9ba", grid: "#2a3044", axis: "#4a5166",
    border: "rgba(255,255,255,0.09)", ref: "#7a8196",
    series: ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"],
    div: { neg: [51, 140, 237], mid: [56, 60, 70], pos: [235, 98, 99] },
  },
};
export const themeName = () => (document.documentElement.dataset.theme === "dark" ? "dark" : "light");
export const theme = (name) => THEMES[name || themeName()];

export function alpha(hex, a) {
  const v = hex.replace("#", "");
  const r = parseInt(v.slice(0, 2), 16), g = parseInt(v.slice(2, 4), 16), b = parseInt(v.slice(4, 6), 16);
  return `rgba(${r},${g},${b},${a})`;
}

/** Diverging fill for a value in [-1, 1] → {bg, fg}. */
export function diverging(v, t = theme()) {
  const x = Math.max(-1, Math.min(1, v || 0));
  const pole = x < 0 ? t.div.neg : t.div.pos;
  const k = Math.abs(x);
  const c = t.div.mid.map((m, i) => Math.round(m + (pole[i] - m) * k));
  const strong = k > 0.55;
  return { bg: `rgb(${c.join(",")})`, fg: strong ? "#ffffff" : t.ink };
}

// ── Plugins ─────────────────────────────────────────────────────────────
const background = {
  id: "ssBackground",
  beforeDraw(chart, _a, opts) {
    const { ctx, width, height } = chart;
    ctx.save();
    ctx.fillStyle = opts.color || "transparent";
    ctx.fillRect(0, 0, width, height);
    ctx.restore();
  },
};

const crosshair = {
  id: "ssCrosshair",
  afterDatasetsDraw(chart, _a, opts) {
    if (!opts || opts.enabled === false) return;
    const active = chart.tooltip && chart.tooltip.getActiveElements();
    if (!active || !active.length) return;
    const { ctx, chartArea } = chart;
    const x = active[0].element.x;
    ctx.save();
    ctx.strokeStyle = opts.color;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(x, chartArea.top);
    ctx.lineTo(x, chartArea.bottom);
    ctx.stroke();
    ctx.restore();
  },
};

const refLine = {
  id: "ssRefLine",
  afterDatasetsDraw(chart, _a, opts) {
    if (!opts || opts.value === undefined || opts.value === null) return;
    const y = chart.scales.y.getPixelForValue(opts.value);
    const { ctx, chartArea } = chart;
    if (y < chartArea.top || y > chartArea.bottom) return;
    ctx.save();
    ctx.strokeStyle = opts.color;
    ctx.setLineDash([4, 4]);
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(chartArea.left, y);
    ctx.lineTo(chartArea.right, y);
    ctx.stroke();
    if (opts.label) {
      ctx.setLineDash([]);
      ctx.font = "11px system-ui, sans-serif";
      ctx.fillStyle = opts.textColor;
      ctx.textAlign = "left";
      ctx.fillText(opts.label, chartArea.left + 6, y - 5);
    }
    ctx.restore();
  },
};

/** Name + last value at the right end of each line (≤4 series), nudged apart. */
const endLabels = {
  id: "ssEndLabels",
  afterDatasetsDraw(chart, _a, opts) {
    if (!opts || !opts.enabled) return;
    const { ctx, chartArea } = chart;
    const items = [];
    chart.data.datasets.forEach((ds, i) => {
      const meta = chart.getDatasetMeta(i);
      if (meta.hidden || !meta.data.length) return;
      let j = meta.data.length - 1;
      while (j > 0 && (ds.data[j] === null || ds.data[j] === undefined)) j--;
      const pt = meta.data[j];
      items.push({ y: pt.y, x: pt.x, color: ds.borderColor, text: `${ds.label} ${opts.format ? opts.format(ds.data[j]) : ""}`.trim() });
    });
    items.sort((a, b) => a.y - b.y);
    for (let k = 1; k < items.length; k++) {
      if (items[k].y - items[k - 1].y < 15) items[k].y = items[k - 1].y + 15;
    }
    ctx.save();
    ctx.font = "600 11.5px system-ui, sans-serif";
    ctx.textBaseline = "middle";
    for (const it of items) {
      ctx.fillStyle = it.color;
      ctx.beginPath();
      ctx.arc(chartArea.right + 8, it.y, 3.5, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = opts.textColor;
      ctx.textAlign = "left";
      ctx.fillText(it.text, chartArea.right + 15, it.y);
    }
    ctx.restore();
  },
};

/** Value at the end of each bar (horizontal single-series charts). */
const barLabels = {
  id: "ssBarLabels",
  afterDatasetsDraw(chart, _a, opts) {
    if (!opts || !opts.enabled) return;
    const { ctx } = chart;
    const horizontal = chart.options.indexAxis === "y";
    ctx.save();
    ctx.font = "600 11.5px system-ui, sans-serif";
    ctx.fillStyle = opts.textColor;
    chart.data.datasets.forEach((ds, i) => {
      const meta = chart.getDatasetMeta(i);
      if (meta.hidden) return;
      meta.data.forEach((bar, j) => {
        const v = ds.data[j];
        if (v === null || v === undefined) return;
        const text = opts.format ? opts.format(v) : String(v);
        if (horizontal) {
          ctx.textBaseline = "middle";
          ctx.textAlign = v < 0 ? "right" : "left";
          ctx.fillText(text, bar.x + (v < 0 ? -6 : 6), bar.y);
        } else {
          ctx.textAlign = "center";
          ctx.textBaseline = v < 0 ? "top" : "bottom";
          ctx.fillText(text, bar.x, bar.y + (v < 0 ? 4 : -4));
        }
      });
    });
    ctx.restore();
  },
};

// ── Registry (rebuild on theme change, destroy on navigation) ───────────
const registry = new Map(); // canvas → {build, chart}

function baseOptions(t, { yFormat, xFormat, tooltipTitle, tooltipLabel, legend = false, maxXTicks = 8, horizontal = false, yMin, yMax, stacked = false }) {
  // Only set tick callbacks that exist: an explicit `undefined` replaces Chart.js's
  // default formatter and the axis would show indices instead of labels.
  const valueTicks = { color: t.ink2, padding: 8, maxTicksLimit: 6 };
  if (yFormat) valueTicks.callback = (v) => yFormat(v);
  const catTicks = { color: t.ink2, autoSkip: true, maxTicksLimit: maxXTicks, maxRotation: 0, padding: 6 };
  if (xFormat) catTicks.callback = function (v) { return xFormat(this.getLabelForValue(v)); };
  const valueAxis = { grid: { color: t.grid, drawTicks: false, lineWidth: 1 }, border: { display: false }, ticks: valueTicks, stacked };
  if (yMin !== undefined) valueAxis.min = yMin;
  if (yMax !== undefined) valueAxis.max = yMax;
  const catAxis = { grid: { display: false }, border: { color: t.axis }, ticks: catTicks, stacked };
  return {
    responsive: true,
    maintainAspectRatio: false,
    animation: { duration: 300 },
    indexAxis: horizontal ? "y" : "x",
    interaction: { mode: "index", intersect: false, axis: horizontal ? "y" : "x" },
    scales: horizontal ? { x: valueAxis, y: { ...catAxis, ticks: { ...catAxis.ticks, maxTicksLimit: 40 } } } : { x: catAxis, y: valueAxis },
    plugins: {
      legend: legend ? { display: true, position: "top", align: "start",
        labels: { color: t.ink2, usePointStyle: true, pointStyle: "rectRounded", boxWidth: 10, boxHeight: 10, padding: 14 } } : { display: false },
      tooltip: {
        backgroundColor: t.surface, titleColor: t.ink, bodyColor: t.ink, borderColor: t.border, borderWidth: 1,
        padding: 10, cornerRadius: 8, boxPadding: 4, usePointStyle: true, titleFont: { weight: "600" },
        callbacks: {
          title: tooltipTitle ? (items) => tooltipTitle(items[0].label, items) : undefined,
          label: (ctx) => {
            const v = horizontal ? ctx.parsed.x : ctx.parsed.y;
            if (tooltipLabel) return tooltipLabel(ctx, v);
            const name = ctx.dataset.label ? `${ctx.dataset.label}: ` : "";
            return `${name}${yFormat ? yFormat(v) : v}`;
          },
          labelColor: (ctx) => ({ borderColor: ctx.dataset.borderColor || ctx.dataset.backgroundColor,
            backgroundColor: ctx.dataset.borderColor || ctx.dataset.backgroundColor, borderRadius: 3 }),
        },
      },
      ssBackground: { color: t.surface },
      ssCrosshair: { enabled: !horizontal, color: t.axis },
    },
  };
}

function lineConfig(t, o) {
  const opts = baseOptions(t, { ...o, legend: o.series.length > 1 });
  if (o.endLabels && o.series.length <= 4) {
    opts.plugins.ssEndLabels = { enabled: true, textColor: t.ink, format: o.endFormat };
    opts.layout = { padding: { right: o.endPad || 110 } };
  }
  if (o.ref) opts.plugins.ssRefLine = { value: o.ref.value, label: o.ref.label, color: t.ref, textColor: t.ink2 };
  return {
    type: "line",
    data: {
      labels: o.labels,
      datasets: o.series.map((s, i) => {
        const color = t.series[s.slot ?? i];
        return {
          label: s.label, data: s.data, borderColor: color, borderWidth: 2, tension: 0.15, spanGaps: true,
          pointRadius: 0, pointHoverRadius: 4, pointHoverBorderWidth: 2, pointHoverBorderColor: t.surface,
          pointHoverBackgroundColor: color, pointBackgroundColor: color,
          fill: s.area ? (s.fillTo || "start") : false, backgroundColor: s.area ? alpha(color, 0.10) : color,
        };
      }),
    },
    options: opts,
    plugins: [background, crosshair, refLine, endLabels],
  };
}

function barConfig(t, o) {
  const opts = baseOptions(t, { ...o, legend: o.series.length > 1 });
  if (o.labelsOnBars) {
    opts.plugins.ssBarLabels = { enabled: true, textColor: t.ink2, format: o.barFormat || o.yFormat };
    opts.layout = { padding: o.horizontal ? { right: 56, left: 4 } : { top: 18 } };
  }
  const hist = o.histogram;
  return {
    type: "bar",
    data: {
      labels: o.labels,
      datasets: o.series.map((s, i) => {
        const color = t.series[s.slot ?? i];
        return {
          label: s.label, data: s.data,
          backgroundColor: s.colors ? s.colors : color, borderColor: color,
          borderRadius: hist ? 2 : 4, borderSkipped: "start",
          maxBarThickness: hist ? undefined : 24,
          categoryPercentage: hist ? 1 : 0.72, barPercentage: hist ? 0.94 : 0.9,
        };
      }),
    },
    options: opts,
    plugins: [background, crosshair, barLabels],
  };
}

function mount(canvas, build) {
  const prev = registry.get(canvas);
  if (prev) prev.chart.destroy();
  const chart = new Chart(canvas, build(theme()));
  registry.set(canvas, { build, chart });
  return chart;
}

export const lineChart = (canvas, o) => mount(canvas, (t) => lineConfig(t, o));
export const barChart = (canvas, o) => mount(canvas, (t) => barConfig(t, o));

export function destroyAll() {
  for (const { chart } of registry.values()) chart.destroy();
  registry.clear();
}

export function rerenderAll() {
  for (const [canvas, entry] of registry) {
    if (!canvas.isConnected) { entry.chart.destroy(); registry.delete(canvas); continue; }
    entry.chart.destroy();
    entry.chart = new Chart(canvas, entry.build(theme()));
  }
}

/** Light-theme PNG of a mounted chart, for the PDF report. */
export function exportPng(canvas, width = 1100, height = 420) {
  const entry = registry.get(canvas);
  if (!entry) return null;
  const off = document.createElement("canvas");
  off.width = width; off.height = height;
  off.style.width = `${width}px`; off.style.height = `${height}px`;
  const cfg = entry.build(theme("light"));
  cfg.options = { ...cfg.options, responsive: false, animation: false, devicePixelRatio: 2 };
  const holder = document.createElement("div");
  holder.style.cssText = "position:fixed;left:-99999px;top:0;";
  holder.append(off);
  document.body.append(holder);
  const chart = new Chart(off, cfg);
  const url = off.toDataURL("image/png");
  chart.destroy();
  holder.remove();
  return url;
}

export function setupDefaults() {
  Chart.defaults.font.family = 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif';
  Chart.defaults.font.size = 12;
}
