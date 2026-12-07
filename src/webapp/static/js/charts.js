/* Creative Intelligence · small chart helpers for the User pages. Registers window.CI_CHARTS.
   No library: horizontal bars, diverging bars and the heatmap are HTML (readable labels, wraps on small screens),
   the line and the sparkline are inline SVG. Colours are the theme tokens of app.css (:root), never new hex values.
   Every chart has a text alternative (aria-label) and a "Show the numbers" table. */
"use strict";
(() => {
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const num = (x) => (x == null || x === "" || Number.isNaN(Number(x)) ? null : Number(x));

  /** KPI formats: currency (USD), percent (a fraction: 0.012 -> 1.20%), ratio (2.5 -> 2.50×), number (compact),
   *  lift (a fraction: +0.12 -> +12%), pp (percent points, as the dashboard API sends lifts: 38.2 -> +38%), index (1.53 -> ×1.53). */
  function fmt(v, format, opts = {}) {
    const x = num(v);
    if (x == null) return "–";
    switch (format) {
      case "currency": {
        const d = opts.decimals != null ? opts.decimals : Math.abs(x) >= 1000 ? 0 : 2;
        if (Math.abs(x) >= 1e6) return "$" + (x / 1e6).toFixed(2) + "M";
        if (Math.abs(x) >= 1e4) return "$" + (x / 1e3).toFixed(1) + "K";
        return "$" + x.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
      }
      case "percent": return (x * 100).toFixed(opts.decimals != null ? opts.decimals : x < 0.1 ? 2 : 1) + "%";
      case "ratio": return x.toFixed(2) + "×";
      case "lift": return (x >= 0 ? "+" : "−") + Math.abs(x * 100).toFixed(opts.decimals != null ? opts.decimals : 0) + "%";
      case "pp": return (x >= 0 ? "+" : "−") + Math.abs(x).toFixed(opts.decimals != null ? opts.decimals : Math.abs(x) < 10 ? 1 : 0) + "%";  // percent points: 38.2 -> +38%
      case "index": return "×" + x.toFixed(2);
      default:
        if (Math.abs(x) >= 1e9) return (x / 1e9).toFixed(1) + "B";
        if (Math.abs(x) >= 1e6) return (x / 1e6).toFixed(1) + "M";
        if (Math.abs(x) >= 1e4) return (x / 1e3).toFixed(1) + "K";
        return x.toLocaleString("en-US", { maximumFractionDigits: 2 });
    }
  }
  /** The format a KPI key implies (when the API does not say). */
  function formatFor(key) {
    const k = String(key || "").toLowerCase();
    if (/(spend|cpa|revenue|cpm|cost|budget)/.test(k)) return "currency";
    if (/(ctr|cvr|vcr|rate)/.test(k)) return "percent";
    if (/roas/.test(k)) return "ratio";
    if (/lift/.test(k)) return "lift";
    return "number";
  }

  /** Sparkline of a series (values only). */
  function spark(values, { w = 120, h = 32, label = "trend" } = {}) {
    const v = (values || []).map(num).filter((x) => x != null);
    if (v.length < 2) return "";
    const lo = Math.min(...v), hi = Math.max(...v), span = hi - lo || 1;
    const pts = v.map((x, i) => [(i / (v.length - 1)) * (w - 4) + 2, h - 3 - ((x - lo) / span) * (h - 6)]);
    const d = pts.map((p, i) => (i ? "L" : "M") + p[0].toFixed(1) + " " + p[1].toFixed(1)).join(" ");
    const last = pts[pts.length - 1];
    return `<svg class="spark" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" role="img" aria-label="${esc(label)}">
      <path d="${d}" fill="none" stroke="var(--teal)" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round"/>
      <circle cx="${last[0].toFixed(1)}" cy="${last[1].toFixed(1)}" r="2.4" fill="var(--teal)"/></svg>`;
  }

  /** Line chart: points [{x: label, y: value}]. */
  function line(points, { format = "number", label = "", h = 180 } = {}) {
    const p = (points || []).filter((q) => num(q.y) != null);
    if (p.length < 2) return '<div class="empty small">Not enough points for a trend.</div>';
    const W = 1000, H = h, L = 64, R = 24, T = 12, B = 28;
    const ys = p.map((q) => num(q.y)), lo = Math.min(...ys), hi = Math.max(...ys);
    // zero baseline for non-negative series: a zoomed axis makes week-to-week noise look like a swing
    const pad = (hi - lo) * 0.1 || Math.abs(hi) * 0.1 || 1, y0 = lo >= 0 ? 0 : lo - pad, y1 = hi + pad;
    const X = (i) => L + (i / (p.length - 1)) * (W - L - R), Y = (y) => T + (1 - (y - y0) / (y1 - y0)) * (H - T - B);
    const d = p.map((q, i) => (i ? "L" : "M") + X(i).toFixed(1) + " " + Y(num(q.y)).toFixed(1)).join(" ");
    const area = d + ` L${X(p.length - 1).toFixed(1)} ${(H - B).toFixed(1)} L${L} ${(H - B).toFixed(1)} Z`;
    const ticks = [y0 + (y1 - y0) * 0.1, (y0 + y1) / 2, y1 - (y1 - y0) * 0.1];
    const every = Math.max(1, Math.ceil(p.length / 7));
    return `<svg class="line-chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(label)}">
      ${ticks.map((t) => `<line x1="${L}" x2="${W - R}" y1="${Y(t).toFixed(1)}" y2="${Y(t).toFixed(1)}" stroke="var(--line)" stroke-dasharray="3 4"/>
        <text x="${L - 6}" y="${(Y(t) + 4).toFixed(1)}" text-anchor="end" class="ax">${esc(fmt(t, format))}</text>`).join("")}
      <path d="${area}" fill="var(--teal)" fill-opacity=".08"/>
      <path d="${d}" fill="none" stroke="var(--teal)" stroke-width="2" stroke-linejoin="round"/>
      ${p.map((q, i) => `<circle cx="${X(i).toFixed(1)}" cy="${Y(num(q.y)).toFixed(1)}" r="2.6" fill="var(--teal)"><title>${esc(q.x)}: ${esc(fmt(q.y, format))}</title></circle>`).join("")}
      ${p.map((q, i) => (i % every === 0 || i === p.length - 1 ? `<text x="${X(i).toFixed(1)}" y="${H - 8}" text-anchor="${i === 0 ? "start" : i === p.length - 1 ? "end" : "middle"}" class="ax">${esc(shortDate(q.x))}</text>` : "")).join("")}
    </svg>`;
  }
  function shortDate(x) {
    const d = new Date(x);
    if (Number.isNaN(d.getTime()) || !/\d{4}-\d{2}/.test(String(x))) return String(x);
    return d.toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
  }

  /** Horizontal bars: rows [{label, value, sub?, href?}] scaled to the largest value. */
  function bars(rows, { format = "number", label = "", tone = "teal", max = 12 } = {}) {
    const r = (rows || []).filter((q) => num(q.value) != null).slice(0, max);
    if (!r.length) return '<div class="empty small">No data for this selection.</div>';
    const top = Math.max(...r.map((q) => Math.abs(num(q.value)))) || 1;
    return `<ul class="hbars" role="list" aria-label="${esc(label)}">${r.map((q) => {
      const w = Math.max(2, (Math.abs(num(q.value)) / top) * 100);
      const name = q.href ? `<a href="${esc(q.href)}">${esc(q.label)}</a>` : esc(q.label);
      return `<li><span class="hb-l" title="${esc(q.label)}">${name}${q.sub ? `<small>${esc(q.sub)}</small>` : ""}</span>
        <span class="hb-t"><i style="width:${w.toFixed(1)}%;background:var(--${tone})"></i></span><b class="hb-v">${esc(fmt(q.value, format))}</b></li>`;
    }).join("")}</ul>`;
  }

  /** Diverging bars around 0: rows [{label, value (a fraction), good: true|false|null, sub?, flag?}]. */
  function diverging(rows, { label = "", format = "lift", max = 14 } = {}) {
    const r = (rows || []).filter((q) => num(q.value) != null).slice(0, max);
    if (!r.length) return '<div class="empty small">No data for this selection.</div>';
    const top = Math.max(...r.map((q) => Math.abs(num(q.value)))) || 1;
    return `<ul class="dbars" role="list" aria-label="${esc(label)}">${r.map((q) => {
      const v = num(q.value), w = (Math.abs(v) / top) * 50;
      const tone = q.good == null ? "muted" : q.good ? "good" : "bad";
      const bar = `<i class="${v >= 0 ? "pos" : "neg"}" style="width:${w.toFixed(1)}%;background:var(--${tone})"></i>`;
      return `<li><span class="db-l" title="${esc(q.label)}">${esc(q.label)}${q.sub ? `<small>${esc(q.sub)}</small>` : ""}</span>
        <span class="db-t"><span class="db-zero"></span>${bar}</span>
        <b class="db-v">${esc(fmt(v, format))}${q.flag ? ` <span class="db-flag" title="${esc(q.flag)}">◔</span>` : ""}</b></li>`;
    }).join("")}</ul>`;
  }

  /** Heatmap: rows x cols with a value per cell (index_pct: a fraction around 0). Teal above 0, coral below. */
  function heatmap({ rows = [], cols = [], value, title = "", format = "lift", note = (r, c) => "" } = {}) {
    if (!rows.length || !cols.length) return '<div class="empty small">No data for this selection.</div>';
    const all = [];
    rows.forEach((r) => cols.forEach((c) => { const v = num(value(r, c)); if (v != null) all.push(Math.abs(v)); }));
    const top = Math.max(...all, 0) || 1;
    const cell = (r, c) => {
      const v = num(value(r, c));
      if (v == null) return `<td class="hm-na" title="${esc(r.label)} × ${esc(c.label)}: no data">·</td>`;
      const a = Math.round(12 + (Math.abs(v) / top) * 58);
      const bg = `color-mix(in srgb, var(--${v >= 0 ? "teal" : "coral"}) ${a}%, var(--panel))`;
      const extra = note(r, c);
      return `<td style="background:${bg}" title="${esc(r.label)} × ${esc(c.label)}: ${esc(fmt(v, format))}${extra ? " · " + esc(extra) : ""}">${esc(fmt(v, format))}</td>`;
    };
    return `<div class="hm-wrap" role="region" aria-label="${esc(title)}" tabindex="0"><table class="hm">
      <thead><tr><th scope="col"><span class="sr-only">Segment</span></th>${cols.map((c) => `<th scope="col" title="${esc(c.sub ? c.sub + ": " + c.label : c.label)}">${c.sub ? `<small>${esc(c.sub)}</small>` : ""}<span>${esc(c.label)}</span></th>`).join("")}</tr></thead>
      <tbody>${rows.map((r) => `<tr><th scope="row">${esc(r.label)}</th>${cols.map((c) => cell(r, c)).join("")}</tr>`).join("")}</tbody></table></div>`;
  }

  /** A plain table, collapsed under "Show the numbers" (the text alternative of a chart). */
  function dataTable(columns, rows, { summary = "Show the numbers", formats = {}, open = false } = {}) {
    if (!rows || !rows.length) return "";
    return `<details class="u-data"${open ? " open" : ""}><summary>${esc(summary)}</summary><div class="tbl-wrap"><table class="t">
      <thead><tr>${columns.map((c) => `<th scope="col">${esc(c.label || c.key)}</th>`).join("")}</tr></thead>
      <tbody>${rows.map((r) => `<tr>${columns.map((c) => `<td${formats[c.key] || c.format ? ' class="num"' : ""}>${esc(formats[c.key] || c.format ? fmt(r[c.key], formats[c.key] || c.format) : r[c.key])}</td>`).join("")}</tr>`).join("")}</tbody>
    </table></div></details>`;
  }

  window.CI_CHARTS = { fmt, formatFor, spark, line, bars, diverging, heatmap, dataTable, num };
})();
