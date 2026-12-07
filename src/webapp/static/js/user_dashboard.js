/* Creative Intelligence · User persona · Dashboard (#/dashboard, #/dashboard/<performance|features|affinity>).
   Registers window.CI_PAGES.dashboard(main, CI, hash). Native in the app (theme tokens, js/charts.js), from
   GET /api/dashboard/{tab}: campaign_kpis, feature_performance_metrics (filter- and period-aware) and, for the index
   lens, audience_feature_affinity (over all data). All of it is SIMULATED. */
"use strict";
window.CI_PAGES = window.CI_PAGES || {};
(() => {
  const U = () => window.CI_USER, C = () => window.CI_CHARTS;
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const pretty = (s) => (s == null ? "" : String(s).replace(/_/g, " "));
  const TABS = [["performance", "Performance", "KPIs by channel, audience, format and week"],
    ["features", "What works", "Which creative features go with each KPI"],
    ["affinity", "Audience × Creative", "Which features go with which audience"]];
  const PERF_KPIS = [["spend", "Spend"], ["ctr", "CTR"], ["vcr", "VCR"], ["cvr", "CVR"], ["cpa", "CPA"], ["roas", "ROAS"]];
  const LIFT_KPIS = [["ctr", "CTR"], ["vcr", "VCR"], ["cvr", "CVR"], ["cpa", "CPA"], ["roas", "ROAS"]];
  const LOWER_BETTER = new Set(["cpa", "cpm"]);
  const st = { kpi: "ctr", liftKpi: "ctr", lens: "lift_audience", period: null };
  const featLabel = (f) => ((window.CI_PAGES.analyze && window.CI_PAGES.analyze.LABEL) || {})[f] || pretty(f);

  /** The dimension of a breakdown row: the named key, else the first non-numeric field. */
  function dim(row, prefer) {
    for (const k of prefer) if (row[k] != null) return row[k];
    const k = Object.keys(row).find((x) => typeof row[x] === "string");
    return k ? row[k] : "";
  }
  const kpiOf = (row, k) => row[k] ?? row[k.toUpperCase()] ?? (row.kpis && row.kpis[k]);

  function kpiSeg(list, cur, action) {
    return `<div class="seg" role="tablist" aria-label="KPI">${list.map(([k, l]) => `<button type="button" role="tab" aria-selected="${k === cur}" data-u="${action}" data-kpi="${k}">${l}</button>`).join("")}</div>`;
  }

  // ---------------------------------------------------------------------------------------- performance
  function perfHTML(d) {
    const k = st.kpi, f = C().formatFor(k), name = (PERF_KPIS.find((x) => x[0] === k) || [k, k.toUpperCase()])[1];
    const block = (title, rows, prefer, opts = {}) => {
      const r = (rows || []).map((row) => ({ label: pretty(dim(row, prefer)), value: kpiOf(row, k) })).filter((x) => x.value != null);
      if (opts.sort !== false) r.sort((a, b) => (LOWER_BETTER.has(k) ? a.value - b.value : b.value - a.value));
      return `<div class="panel u-chart"><div class="u-sec-h"><h3>${esc(title)}</h3>${U().SIM()}</div>
        ${C().bars(r, { format: f, label: `${name} ${title.toLowerCase()} (simulated)`, tone: LOWER_BETTER.has(k) ? "amber" : "teal" })}
        ${C().dataTable([{ key: "label", label: title.replace(/^By /, "") }, { key: "value", label: name, format: f }], r)}</div>`;
    };
    const weeks = (d.by_week || []).map((row) => ({ x: dim(row, ["week", "date"]), y: kpiOf(row, k) })).filter((p) => p.y != null);
    const note = { ctr: "clicks / impressions, CTV excluded", cvr: "conversions / clicks, CTV excluded", cpa: "spend / conversions, CTV excluded · lower is better", roas: "revenue / spend, CTV excluded", vcr: "completes / starts, video only", spend: "all channels" }[k] || "";
    return `<div class="u-dash-tools">${kpiSeg(PERF_KPIS, k, "perf-kpi")}<span class="note small">${esc(name)}: ${esc(note)}</span></div>
      <div class="panel u-chart u-wide"><div class="u-sec-h"><h3>${esc(name)} by week</h3>${U().SIM()}</div>
        ${C().line(weeks, { format: f, label: `${name} by week (simulated)` })}
        ${C().dataTable([{ key: "x", label: "Week" }, { key: "y", label: name, format: f }], weeks)}</div>
      <div class="u-grid3">${block("By channel", d.by_channel, ["channel"])}${block("By audience", d.by_segment, ["segment_name", "segment"])}${block("By format", d.by_media_type, ["media_type"])}</div>`;
  }

  // ---------------------------------------------------------------------------------------- what works
  function goodOf(r, kpi) {
    const e = String(r.effect || "").toLowerCase();
    if (/(help|positive|good|better|works)/.test(e)) return true;
    if (/(hurt|negative|bad|worse|avoid)/.test(e)) return false;
    if (/(neutral|none|flat)/.test(e)) return null;
    const v = Number(r.lift_pct);
    return Number.isNaN(v) || v === 0 ? null : LOWER_BETTER.has(kpi) ? v < 0 : v > 0;
  }
  function featuresHTML(d) {
    const kpi = d.kpi || st.liftKpi, all = d.rows || [];
    const rows = all.length > 16 ? [...all.slice(0, 8), ...all.slice(-8)] : all;  // the API sorts best first: show both ends
    const data = rows.map((r) => ({ label: r.label || `${featLabel(r.feature)}: ${pretty(r.level)}`, value: r.bar_pct ?? r.lift_pct, good: r.better ?? goodOf(r, kpi),
      sub: `${r.n_creatives} ads · ${r.evidence === "strong" ? "●" : "○"}`, flag: r.evaluated === false ? "This feature is not yet checked against reference labels" : "" }));
    const name = d.kpi_name || (LIFT_KPIS.find((x) => x[0] === kpi) || [kpi, String(kpi).toUpperCase()])[1];
    return `<div class="u-dash-tools">${kpiSeg(LIFT_KPIS, kpi, "lift-kpi")}<span class="note small">${esc(d.note || "")}${LOWER_BETTER.has(kpi) ? " For CPA, below 0 is better." : ""}</span></div>
      <div class="panel u-chart u-wide"><div class="u-sec-h"><h3>Creative features and ${esc(name)}</h3>${U().SIM()}</div>
        <div class="u-legend"><span><i style="background:var(--good)"></i>goes with a better ${esc(name)}</span><span><i style="background:var(--bad)"></i>goes with a worse ${esc(name)}</span><span>● strong evidence · ○ weaker</span><span>◔ not yet checked against reference labels</span></div>
        ${all.length > 16 ? `<p class="note small">The 8 feature levels that go with the best ${esc(name)} and the 8 that go with the worst, of ${all.length}.</p>` : ""}
        ${C().diverging(data, { label: `Feature lift on ${name} (simulated)`, max: 16, format: "pp" })}
        ${C().dataTable([{ key: "label", label: "Creative trait" }, { key: "value", label: `Lift on ${name}`, format: "pp" }, { key: "sub", label: "Based on" }], data)}
        <p class="note small">Associations in simulated campaign data built from planted effects: the method, not a result to expect on real ads.</p></div>`;
  }

  // ---------------------------------------------------------------------------------------- audience x creative
  // Features (grouped like the Analyze page) x audiences, one KPI, three lenses: the KPI value, the lift vs the
  // audience's own baseline (both filterable), the index vs the other audiences (computed over all data).
  function matrixCells(d) {
    const idx = new Map((d.cells || []).map((c) => [`${c.key}|${c.segment}`, c]));
    return idx;
  }
  function tint(c, d, rowMean) {
    if (!c || c.value == null) return "";
    let rel, good;
    if (d.lens === "value") { rel = rowMean ? c.value / rowMean - 1 : 0; good = d.lower_is_better ? rel <= 0 : rel >= 0; }
    else { rel = c.value / 100; good = c.good == null ? rel >= 0 : c.good; }
    const a = Math.round(10 + Math.min(1, Math.abs(rel) / 0.4) * 55);
    return `background:color-mix(in srgb, var(--${good ? "teal" : "coral"}) ${a}%, var(--panel))`;
  }
  function matrixHTML(d) {
    const segs = d.segments || [], groups = d.groups || [];
    const name = d.kpi_name || String(d.kpi || "").toUpperCase();
    const lensSeg = `<div class="seg" role="tablist" aria-label="Lens">${(d.lenses || []).map((l) => `<button type="button" role="tab" aria-selected="${l.key === d.lens}" data-u="lens" data-lens="${esc(l.key)}">${esc(l.label)}</button>`).join("")}</div>`;
    const tools = `<div class="u-dash-tools">${kpiSeg(LIFT_KPIS, d.kpi, "lift-kpi")}${lensSeg}<span class="note small">${esc(d.note || "")}</span></div>`;
    if (!segs.length || !groups.length) return tools + '<div class="empty panel">No data for this selection. <button type="button" class="btn btn-sm" data-u="clear-filters">Clear filters</button></div>';
    const cells = matrixCells(d), fmt = (v) => C().fmt(v, d.format);
    const table = [];
    groups.forEach((g) => {
      table.push(`<tr class="hm-group"><th scope="rowgroup" colspan="${segs.length + 1}">${esc(g.group)}</th></tr>`);
      g.features.forEach((f) => f.levels.forEach((lv) => {
        const row = segs.map((s) => cells.get(`${lv.key}|${s}`));
        const vals = row.filter((c) => c && c.value != null).map((c) => c.value);
        const mean = vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : null;
        table.push(`<tr><th scope="row" title="${esc(f.label)}">${esc(lv.label)}</th>${row.map((c, i) => {
          if (!c || c.value == null) return `<td class="hm-na" title="${esc(lv.label)} × ${esc(segs[i])}: no data">·</td>`;
          const tip = `${lv.label} × ${segs[i]}: ${fmt(c.value)} · ${c.n_creatives} ads${c.volume != null ? " · volume " + C().fmt(c.volume, "number") : ""}${c.weak ? " · fewer than " + (d.min_creatives || 5) + " ads: weak evidence" : ""}`;
          return `<td class="${c.weak ? "hm-weak" : ""}" style="${tint(c, d, mean)}" title="${esc(tip)}">${esc(fmt(c.value))}</td>`;
        }).join("")}</tr>`);
      }));
    });
    const flat = (d.cells || []).map((c) => ({ trait: ((d.levels || []).find((l) => l.key === c.key) || {}).label || c.key, segment: c.segment, value: c.value, n: c.n_creatives }));
    return tools + `<div class="panel u-chart u-wide"><div class="u-sec-h"><h3>Creative traits × audiences, ${esc(name)}</h3>${U().SIM()}</div>
        <div class="hm-wrap" role="region" aria-label="Creative traits by audience, ${esc(name)} (simulated)" tabindex="0"><table class="hm hm-matrix">
          <thead><tr><th scope="col"><span class="sr-only">Creative trait</span></th>${segs.map((s) => `<th scope="col"><span>${esc(s)}</span></th>`).join("")}</tr></thead>
          <tbody>${table.join("")}</tbody></table></div>
        ${C().dataTable([{ key: "trait", label: "Creative trait" }, { key: "segment", label: "Audience" }, { key: "value", label: name, format: d.format }, { key: "n", label: "Ads" }], flat)}
        <p class="note small">${d.lens === "value" ? "Colour: above (teal) or below (coral) the trait's average across audiences." : "Teal: better, coral: worse" + (d.lower_is_better ? " (for CPA, lower is better)" : "") + "."} Faded cells: fewer than ${esc(d.min_creatives || 5)} ads. Simulated data from planted effects: associations, not causes.</p></div>`;
  }

  // ---------------------------------------------------------------------------------------- page
  async function render(main, CI, hash) {
    const m = (hash || "").match(/^#\/dashboard\/(performance|features|affinity)/);
    const tab = m ? m[1] : "performance";
    const links = (CI.S.meta && CI.S.meta.links) || {};
    main.innerHTML = `<div class="u-page">
      <header class="u-head"><div><div class="kicker">Dashboard</div><h1>Creative intelligence dashboard</h1>
        <p class="note">${U().SIM("Simulated campaign data")} <span id="u-dash-period">${esc(TABS.find((t) => t[0] === tab)[2])}</span></p></div>
        <div class="u-head-r">${links.dashboard ? `<a class="btn btn-sm" href="${esc(links.dashboard)}" target="_blank" rel="noopener">Open the full AI/BI dashboard ↗</a>` : ""}${U().seeHow("#/how")}</div></header>
      <nav class="u-tabs" aria-label="Dashboard pages">${TABS.map(([k, l]) => `<a href="#/dashboard/${k}"${k === tab ? ' aria-current="page"' : ""}>${esc(l)}</a>`).join("")}</nav>
      <div id="u-dash-filters">${tab === "performance" ? U().skel(1) : ""}</div>
      <div id="u-dash-body" aria-live="polite">${Array.from({ length: 2 }, () => `<div class="panel u-chart">${U().skel(5)}</div>`).join("")}</div></div>`;
    const gen = CI.S._rt = (CI.S._rt || 0) + 1;
    const body = document.getElementById("u-dash-body");
    const live = () => gen === CI.S._rt && document.body.contains(body);
    let data = null;
    const draw = () => {
      if (!data) return;
      body.innerHTML = tab === "performance" ? perfHTML(data) : tab === "features" ? featuresHTML(data) : matrixHTML(data);
      if (data.period) { const p = document.getElementById("u-dash-period"); if (p) p.textContent = U().periodText(data.period); }
    };
    async function load() {
      body.setAttribute("aria-busy", "true");
      try {
        data = await CI.api(`api/dashboard/${tab}` + U().query({ ...(st.period ? { period: st.period } : {}), ...(tab === "performance" ? {} : { kpi: st.liftKpi }), ...(tab === "affinity" ? { lens: st.lens } : {}) }));
        if (!live()) return;
        const empty = tab === "performance" ? !["by_channel", "by_segment", "by_week", "by_media_type"].some((k) => (data[k] || []).length) : !((data.rows || data.cells || []).length);
        if (empty) body.innerHTML = '<div class="empty panel">No data for this selection. <button type="button" class="btn btn-sm" data-u="clear-filters">Clear filters</button></div>';
        else draw();
      } catch (e) {
        if (live()) body.innerHTML = U().errBox("Could not load this dashboard page", e.message, "reload");
      } finally { body.setAttribute("aria-busy", "false"); }
    }
    const drawFilters = () => {
      const el = document.getElementById("u-dash-filters");
      if (!el) return;
      const per = data && (data.periods || []).length > 1 ? `<div class="seg" role="group" aria-label="Period">${data.periods.map((o) => `<button type="button" data-u="period" data-period="${esc(o.key)}" aria-pressed="${o.key === data.period_key}">${esc(o.label)}</button>`).join("")}</div>` : "";
      el.innerHTML = `<div class="ov-tools">${per}${U().filtersHTML()}</div>` + (tab === "affinity" && st.lens === "index" ? '<p class="note small">Filters do not apply to the index lens: it compares the same ads across audiences over all data.</p>' : "");
      U().bindFilters(el, () => { drawFilters(); load(); });
    };
    main.querySelector(".u-page").addEventListener("click", (e) => {
      const b = e.target.closest("[data-u]");
      if (!b) return;
      const a = b.dataset.u;
      if (a === "perf-kpi") { st.kpi = b.dataset.kpi; draw(); focusTab(a, st.kpi); }
      else if (a === "lift-kpi") { st.liftKpi = b.dataset.kpi; load().then(() => focusTab(a, st.liftKpi)); }
      else if (a === "lens") { st.lens = b.dataset.lens; load().then(() => { drawFilters(); const t = main.querySelector(`[data-u="lens"][data-lens="${st.lens}"]`); if (t) t.focus(); }); }
      else if (a === "period") { st.period = b.dataset.period; load().then(drawFilters); }
      else if (a === "clear-filters") { U().state.filters = {}; drawFilters(); load(); }
      else if (a === "reload") load();
    });
    const focusTab = (a, k) => { const t = main.querySelector(`[data-u="${a}"][data-kpi="${k}"]`); if (t) t.focus(); };
    await U().loadOptions(CI);
    if (!live()) return;
    drawFilters();
    load().then(drawFilters);  // the period picker comes with the data
  }

  window.CI_PAGES.dashboard = (main, CI, hash) => render(main, CI, hash || location.hash);
})();
