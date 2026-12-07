/* Creative Intelligence: single-page frontend (vanilla JS, no build step, no external assets).
   Router, home (upload + library), and the creative page in three modes that share one chapter layout:
   library (stored result, no model call), live run (real step timings, run receipt) and tour (one chapter at a time).
   Labels and engine facts come from js/engines.js; the flow map from js/flowmap.js; glossary terms from js/glossary.js. */
"use strict";
(() => {
  const main = document.getElementById("main");
  const footer = document.getElementById("footer");
  const who = document.getElementById("who");
  const DEFAULT_Q = "Which audience segments does the simulated data associate with this creative's features, and what patterns stand out?";
  const S = {
    meta: null, library: null, libraryError: null, filter: "all", query: "", timers: new Set(), sections: {}, kpi: "ctr",
    page: null, c: null, v: null, run: null, steps: null, genie: null, clockOffset: 0, cur: "asset",
    io: null, vis: new Set(), fmSig: null, stages: {}, stageStatus: {}, libStages: null, stagesRev: -1, stagesPending: null,
    mediaUrl: null, assetBase: "",
    prompts: null, promptRef: "",  // the prompt versions a live run can use, and the one picked ("" = @production)
  };
  const E = window.CI_ENGINES;
  const CHAPTERS = E.CHAPTERS;
  const CH_KEYS = CHAPTERS.map((c) => c.key);
  let RT = 0; // route generation: async work from an older route checks it and stops

  // ------------------------------------------------------------------------------------------
  // utilities
  // ------------------------------------------------------------------------------------------
  const $ = (sel, el = document) => el.querySelector(sel);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const pretty = (s) => (s == null ? "" : String(s).replace(/_/g, " "));
  const fmt = {
    pct(x, d = 1) { if (x == null || Number.isNaN(x)) return "–"; const v = x * 100; return (v >= 0 ? "+" : "−") + Math.abs(v).toFixed(d) + "%"; },
    idx(x) { return x == null ? "–" : "×" + Number(x).toFixed(2); },
    secs(s) {
      if (s == null) return "";
      if (s < 10) return s.toFixed(1) + " s";
      if (s < 120) return Math.round(s) + " s";
      return Math.floor(s / 60) + " min " + String(Math.round(s % 60)).padStart(2, "0") + " s";
    },
    mb(b) { return b == null ? "–" : (b / 1e6).toFixed(1) + " MB"; },
    date(iso) { if (!iso) return "–"; const d = new Date(iso); return Number.isNaN(d.getTime()) ? String(iso) : d.toISOString().replace("T", " ").slice(0, 16) + " UTC"; },
    num(n) { return n == null ? "–" : Number(n).toLocaleString("en-US"); },
  };

  class ApiError extends Error { constructor(msg, status) { super(msg); this.status = status; } }
  async function api(path, opts) {
    let r;
    try { r = await fetch(path, opts); } catch (e) { throw new ApiError("Network error: " + e.message, 0); }
    const text = await r.text();
    let body = null;
    try { body = text ? JSON.parse(text) : null; } catch (_) { body = null; }
    if (!r.ok) {
      let msg = body && (body.error || body.detail);
      if (Array.isArray(msg)) msg = msg.map((m) => m.msg || JSON.stringify(m)).join("; ");
      throw new ApiError(msg || `HTTP ${r.status}: ${text.slice(0, 300)}`, r.status);
    }
    return body;
  }
  const postJSON = (path, data) => api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data || {}) });

  function later(fn, ms) { const t = setTimeout(() => { S.timers.delete(t); fn(); }, ms); S.timers.add(t); return t; }
  function every(fn, ms) { const t = setInterval(fn, ms); S.timers.add(t); return t; }
  function clearTimers() { S.timers.forEach((t) => { clearTimeout(t); clearInterval(t); }); S.timers.clear(); }
  const reducedMotion = () => !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);

  /** Replace a region only when its HTML changed; keeps <details data-key> open state. */
  function setSection(id, html) {
    const el = document.getElementById(id);
    if (!el || S.sections[id] === html) return el;
    const open = new Set([...el.querySelectorAll("details[open][data-key]")].map((d) => d.dataset.key));
    el.innerHTML = html;
    el.querySelectorAll("details[data-key]").forEach((d) => { if (open.has(d.dataset.key)) d.open = true; });
    S.sections[id] = html;
    return el;
  }

  // ------------------------------------------------------------------------------------------
  // icons and badges
  // ------------------------------------------------------------------------------------------
  const ICON = {
    pending: '<svg class="ico" viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="7" fill="none" stroke="#62728E" stroke-width="2"/></svg>',
    queued: '<svg class="ico" viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="7" fill="none" stroke="#97A7C0" stroke-width="2" stroke-dasharray="3 3"/></svg>',
    running: '<svg class="ico spin" viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="7" fill="none" stroke="#2E3F62" stroke-width="2.5"/><path d="M10 3a7 7 0 0 1 7 7" fill="none" stroke="#FF3621" stroke-width="2.5" stroke-linecap="round"/></svg>',
    done: '<svg class="ico" viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="8" fill="#2BD4C5"/><path d="m6.2 10.3 2.5 2.5 5.1-5.3" fill="none" stroke="#0A1020" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    failed: '<svg class="ico" viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="8" fill="#FF6B57"/><path d="M7 7l6 6M13 7l-6 6" fill="none" stroke="#0A1020" stroke-width="2.2" stroke-linecap="round"/></svg>',
    skipped: '<svg class="ico" viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="7" fill="none" stroke="#62728E" stroke-width="2"/><path d="M6.5 10h7" stroke="#62728E" stroke-width="2" stroke-linecap="round"/></svg>',
    upload: '<svg width="40" height="40" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 16V4m0 0-4.5 4.5M12 4l4.5 4.5" fill="none" stroke="#FF5A47" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/><path d="M4 15v3.5A1.5 1.5 0 0 0 5.5 20h13a1.5 1.5 0 0 0 1.5-1.5V15" fill="none" stroke="#97A7C0" stroke-width="1.8" stroke-linecap="round"/></svg>',
  };
  const badge = (cls, text, title) => `<span class="badge ${cls}"${title ? ` title="${esc(title)}"` : ""}>${esc(text)}</span>`;
  const SIMSTAMP = () => `<span class="simstamp" title="Campaign performance, audiences and spend are simulated from documented planted effects; brand names label simulated data, not any real campaign">Simulated</span>`;
  const APPROX = () => badge("b-approx", "≈ Approximate", "Model estimate of a timestamp, share, rate or tempo: not a measurement");
  // hybrid frames mode (an image-only model): values the audio tools filled, and values judged from their transcript
  const TOOLS_FILLED = () => badge("b-measured", "⚙ Measured by tools", "Frames mode: copied from the soundtrack measurement (ffmpeg, loudness and beat detection, faster-whisper), not read by the model; left out of the model's accuracy");
  const FROM_TRANSCRIPT = () => badge("b-neutral", "✎ From transcript", "Frames mode: the model judged this from the tools' transcript and audio measurements, given as text; it did not hear the sound");
  const MEASURED = (t) => badge("b-measured", t || "Measured", "Computed with deterministic tools (ffmpeg, numpy, librosa, faster-whisper)");
  const AI = (t) => badge("b-ai", t || "AI-generated", "Generated by a model: verify before acting");
  const srcBadge = (s) => (s === "measured" ? MEASURED() : s === "dataset" ? badge("b-dataset", "Dataset", "Annotation shipped with an open dataset")
    : s === "human" ? badge("b-human", "Human", "Labelled by people in an MLflow labeling session") : badge("b-neutral", s || "reference"));
  const appBadge = (a) => (a === "applicable" ? badge("b-app", "Applicable") : a === "not_applicable" ? badge("b-na", "Not applicable") : badge("b-unknown", "Unknown"));
  const alertBox = (title, msg) => `<div class="alert" role="alert"><b>${esc(title)}</b>${msg ? `<pre>${esc(msg)}</pre>` : ""}</div>`;
  const skLines = (n, w = [90, 75, 60]) => Array.from({ length: n }, (_, i) => `<div class="sk sk-line" style="width:${w[i % w.length]}%"></div>`).join("");
  const limits = () => (S.meta && S.meta.config && S.meta.config.limits) || { image_mb: 10, video_mb: 20, video_s: 60 };
  /** A glossary term: the popover is attached by CI_GLOSSARY.decorate(main) after each render. */
  const T = (key, text) => `<span class="term" data-term="${esc(key)}">${esc(text == null ? key : text)}</span>`;

  // ------------------------------------------------------------------------------------------
  // header / footer (identity and provenance)
  // ------------------------------------------------------------------------------------------
  async function loadMeta() {
    try { S.meta = await api("api/meta"); } catch (e) { S.meta = null; footer.innerHTML = `<div class="prov-grid">${alertBox("Could not load app metadata", e.message)}</div>`; return; }
    renderWho();
    renderFooter();
  }
  function renderWho() {
    const m = S.meta;
    const u = (m && m.user && (m.user.email || m.user.user_name)) || (m ? "not signed in (local)" : "…");
    if (PERSONA) { who.innerHTML = PERSONA.whoHTML(u, PERSONA.get(), !!(m && m.config && m.config.mock)); return; }
    if (!m) return;
    who.innerHTML = `${m.config.mock ? badge("b-sim", "Mock backend") : ""}<span class="chip" title="From the x-forwarded-email header"><span class="dot" style="background:#2BD4C5"></span>${esc(u)}</span>`;
  }

  // ------------------------------------------------------------------------------------------
  // personas (js/persona.js): User (default) and Engineer (the pages below, unchanged); the Architecture page for both
  // ------------------------------------------------------------------------------------------
  const PERSONA = window.CI_PERSONA || null;
  const navEl = document.getElementById("nav");
  function renderNav() {
    if (PERSONA && navEl) navEl.innerHTML = PERSONA.navHTML(PERSONA.get());
    document.body.dataset.persona = PERSONA ? PERSONA.get() : "engineer";
  }
  function switchPersona(to) {
    if (!PERSONA) return;
    const from = location.hash || "#/";
    PERSONA.set(to);
    renderNav();
    renderWho();
    const target = PERSONA.counterpart(from, to);
    if (target === from) route(); else location.hash = target;
  }
  if (PERSONA) PERSONA.bindMenus(document.querySelector(".topbar"), switchPersona);
  function renderFooter() {
    const m = S.meta;
    if (!m) return;
    const id = m.app_identity || {};
    const f = m.freshness || {};
    const c = m.config || {};
    footer.innerHTML = `<div class="prov-grid">
      <span>Runs as <b>${esc(id.display_name || "app service principal")}</b>${id.user_name ? ` <code>${esc(id.user_name)}</code>` : ""} (${esc(id.kind || "service principal")})</span>
      <span>Signed in <b>${esc((m.user && m.user.email) || "unknown")}</b></span>
      <span>Model <b>${esc(m.model)}</b> via Unity Gateway</span>
      <span>Prompt <b>${esc(m.prompt_version)}</b>${promptWhere(m.prompt)}</span>
      <span>Measure <b>${esc(m.measure_version)}</b></span>
      <span>Data <b>${esc(c.catalog)}.${esc(c.schema)}</b> · warehouse <code>${esc(c.warehouse_id)}</code></span>
      <span>Fingerprints extracted <b>${fmt.date(f.fingerprint_extracted_at)}</b></span>
      <span>Insights refreshed <b>${fmt.date(f.audience_feature_affinity)}</b></span>
      <span>Speech-to-text <b>${esc((m.warmup && m.warmup.speech && m.warmup.speech.status) || "–")}</b></span>
    </div>
    <div class="prov-note">${esc(id.kind === "user" ? "Running outside Databricks Apps: all calls run as your own identity (CLI profile)." : m.auth_note)} Creatives are real and openly licensed; campaign performance, audiences and spend are simulated, and brand names label that simulated data (no real campaign or endorsement is implied).${(m.notes || []).length ? " Metadata notes: " + esc(m.notes.join("; ")) : ""}</div>`;
  }
  function setNav(key) {
    document.querySelectorAll("[data-nav]").forEach((a) => { if (a.dataset.nav === key) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
  }

  // ------------------------------------------------------------------------------------------
  // router
  // ------------------------------------------------------------------------------------------
  function route() {
    RT += 1;
    clearTimers();
    teardownSpy();
    S.sections = {}; S.genie = null; S.run = null; S.steps = null; S.c = null; S.v = null; S.page = null; S.pending = null; S.userScrolled = false;
    S.stages = {}; S.stageStatus = {}; S.libStages = null; S.stagesRev = -1; S.stagesPending = null; S.fmSig = null;
    const h = location.hash || "#/";
    let m;
    window.scrollTo(0, 0);
    if (PERSONA) {  // a deep link to the other persona's page switches to it; "#/" is the current persona's landing
      const owner = PERSONA.of(h);
      if (owner && owner !== PERSONA.get()) { PERSONA.set(owner); renderNav(); renderWho(); }
      if ((h === "#/" || h === "#") && PERSONA.get() === "user") { history.replaceState(null, "", "#/overview"); return route(); }
    }
    const P = window.CI_PAGES || {};
    // ---- User persona (js/user_*.js), the Architecture page (js/architecture.js) and routes optional modules add ----
    if (/^#\/overview/.test(h)) { setNav("overview"); return P.overview ? P.overview(main, CI, h) : missing("Overview"); }
    if (/^#\/analyze/.test(h)) { setNav("analyze"); return P.analyze ? P.analyze(main, CI, h) : missing("Analyze a creative"); }
    if (/^#\/dashboard/.test(h)) { setNav("dashboard"); return P.dashboard ? P.dashboard(main, CI, h) : missing("Dashboard"); }
    if (/^#\/demo\/architecture/.test(h)) { setNav("architecture"); return P.architecture ? P.architecture(main, CI, h) : missing("Architecture"); }
    for (const r of (window.CI_ROUTES || [])) if (r.re.test(h)) { setNav(r.nav); return r.page(main, CI, h); }
    // ---- Engineer persona: today's pages, unchanged ("#/home" is an explicit link to its home) ----
    if ((m = h.match(/^#\/(library|tour|run)\/([^/?#]+)(?:\/([\w-]+))?/))) return pageCreative(m[1], decodeURIComponent(m[2]), m[3] || null);
    if (h.startsWith("#/runs")) { setNav("runs"); return pageRuns(); }
    if (h.startsWith("#/how")) { setNav("how"); return P.how ? P.how(main, CI, h) : pageHome(); }   // js/how.js
    if (P.home) { setNav("home"); return P.home(main, CI, h); }                                    // js/home.js
    return pageHome();
  }
  function missing(what) {
    main.innerHTML = `<div class="empty panel" style="padding:40px">${esc(what)} is not available in this build.</div>`;
  }
  window.addEventListener("hashchange", route);

  // ------------------------------------------------------------------------------------------
  // home: hero, upload, library gallery (fallback when js/home.js is not loaded)
  // ------------------------------------------------------------------------------------------
  const IMAGE_EXT = ["jpg", "jpeg", "png", "webp"];
  const VIDEO_EXT = ["mp4", "mov"];

  function pageHome() {
    setNav("home");
    const L = limits();
    const model = (S.meta && S.meta.model) || "the multimodal model";
    main.innerHTML = `
      <section class="hero" aria-labelledby="hero-h">
        <h1 id="hero-h">Watch an ad become a <em>Creative Fingerprint</em>, get checked against measurements, and meet its best audiences.</h1>
        <p class="lede">Upload an image or a short video, or pick a library creative. It is stored in a Unity Catalog volume, fingerprinted live by
          <b>${esc(model)}</b> through Unity Gateway (18 features, native video + audio), compared with <b>measured</b> references from deterministic tools,
          and scored against <b>simulated</b> audience performance.</p>
        <ol class="flow">
          <li><b>Creative asset</b><span>Unity Catalog volume · Files API</span></li>
          <li><b>Creative Fingerprint</b><span>18 features · applicability · ≈ estimates</span></li>
          <li><b>Evaluation</b><span>model vs measured, per-feature tolerance</span></li>
          <li><b>Campaign insights</b><span>segment fit on simulated data</span></li>
        </ol>
      </section>
      <section class="entry" aria-label="Start a run">
        <div>
          <label class="drop" id="drop" for="file" tabindex="0" role="button" aria-describedby="drop-limits">
            ${ICON.upload}
            <span class="big">Drop an ad here, or <u>browse</u></span>
            <span class="limits" id="drop-limits">Images JPG / PNG / WebP ≤ ${L.image_mb} MB · Videos MP4 / MOV ≤ ${L.video_s} s and ≤ ${L.video_mb} MB</span>
            <span class="progress" aria-hidden="true"><i></i></span>
            <span id="drop-status" class="note" aria-live="polite"></span>
          </label>
          <input id="file" type="file" class="sr-only" tabindex="-1"
                 accept=".jpg,.jpeg,.png,.webp,.mp4,.mov,image/jpeg,image/png,image/webp,video/mp4,video/quicktime">
          <div id="upload-error"></div>
        </div>
        <div class="panel lib-intro">
          <div class="kicker">Or</div>
          <h2>Try a library creative</h2>
          <p class="note">Openly licensed ads (public domain, CC0, CC BY) already processed by the pipeline. Open one to see the stored fingerprint,
            references, evaluation and recommendations instantly (no model call), then re-run it live.</p>
          <div class="stats" id="lib-stats"><span class="sk" style="width:120px;height:24px"></span><span class="sk" style="width:90px;height:24px"></span></div>
          <p class="note small" id="lib-story"></p>
        </div>
      </section>
      <section aria-labelledby="gal-h">
        <div class="gallery-head">
          <h2 id="gal-h">Library</h2>
          <div class="gallery-tools">
            <div class="seg" role="group" aria-label="Filter by media type">
              ${["all", "image", "video"].map((f) => `<button type="button" data-action="filter" data-filter="${f}" aria-pressed="${S.filter === f}">${f === "all" ? "All" : f === "image" ? "Images" : "Videos"}</button>`).join("")}
            </div>
            <label class="sr-only" for="q">Search the library</label>
            <input id="q" type="search" placeholder="Search title, brand, collection…" value="${esc(S.query)}">
          </div>
        </div>
        <div id="grid" class="grid" aria-live="polite" aria-busy="true">${Array.from({ length: 10 }, () => '<div class="tile"><div class="thumb sk"></div><div class="tile-body"><div class="sk sk-line" style="width:80%"></div><div class="sk sk-line" style="width:50%"></div></div></div>').join("")}</div>
      </section>`;
    bindUpload();
    $("#q").addEventListener("input", (e) => { S.query = e.target.value; renderGallery(); });
    renderLibStats();
    loadLibrary();
  }

  // The guided tours follow one video and one image: the sample library's CR-0011 and CR-0052 when they are there,
  // otherwise the first creative of that kind in the library (your own creatives), or none.
  const TOUR_DEFAULTS = { video: "CR-0011", image: "CR-0052" };
  function tourId(kind) {
    const lib = S.library || [];
    if (lib.some((c) => c.creative_id === TOUR_DEFAULTS[kind])) return TOUR_DEFAULTS[kind];
    const first = lib.find((c) => c.media_type === kind);
    return first ? first.creative_id : null;
  }
  async function ensureLibrary() {
    if (!S.library && !S.libraryError) {
      try { S.library = (await api("api/library")).items; } catch (e) { S.libraryError = e.message; }
    }
    return S.library || [];
  }

  async function loadLibrary() {
    if (!S.library) {
      try { S.library = (await api("api/library")).items; S.libraryError = null; } catch (e) { S.libraryError = e.message; }
    }
    renderGallery();
    renderLibStats();
  }

  function renderLibStats() {
    const el = $("#lib-stats");
    if (!el || !S.library) return;
    const n = S.library.length, v = S.library.filter((c) => c.media_type === "video").length;
    const cov = S.meta && S.meta.coverage;
    el.innerHTML = `<span class="chip"><b>${n}</b> creatives</span><span class="chip"><b>${n - v}</b> images</span><span class="chip"><b>${v}</b> videos</span>`
      + (cov ? `<span class="chip" title="${esc(cov.text)}"><b>${cov.n_evaluated} of 18</b> features with reference labels</span>` : "");
    // the simulated spend story is no longer shown on home: no performance numbers outside the clearly
    // simulated chapter (the app describes creatives; it does not claim results)
  }

  function tileHTML(c) {
    const dur = c.media_type === "video" && c.duration_s ? ` · ${c.duration_s.toFixed(0)} s` : "";
    return `<a class="tile" href="#/library/${encodeURIComponent(c.creative_id)}" aria-label="${esc(c.title)} (${esc(c.media_type)}${esc(dur)}), ${esc(c.license)}">
      <div class="thumb sk"><img loading="lazy" decoding="async" src="${esc(c.thumbnail_url)}" alt="">
        <span class="tag">${badge("b-neutral", c.media_type + dur)}</span></div>
      <div class="tile-body">
        <div class="tile-title">${esc(c.title)}</div>
        <div class="tile-sub">${esc(c.brand || "")}${c.product_category ? " · " + esc(pretty(c.product_category)) : ""}</div>
        <div class="tile-lic" title="${esc(c.license)} · ${esc(c.credit || c.collection || "")}">${esc(c.license)} · ${esc(c.credit || c.collection || "")}</div>
      </div></a>`;
  }

  function renderGallery() {
    const grid = $("#grid");
    if (!grid) return;
    grid.setAttribute("aria-busy", S.library || S.libraryError ? "false" : "true");
    if (S.libraryError) { grid.innerHTML = alertBox("Could not load the library from the SQL warehouse", S.libraryError); return; }
    if (!S.library) return;
    const q = S.query.trim().toLowerCase();
    const items = S.library.filter((c) => (S.filter === "all" || c.media_type === S.filter)
      && (!q || [c.title, c.brand, c.collection, c.product_category, c.creative_id, c.license].join(" ").toLowerCase().includes(q)));
    if (!items.length) {
      grid.innerHTML = `<div class="empty" style="grid-column:1/-1">No creatives match these filters. <button class="btn btn-sm" type="button" data-action="clear-filters">Clear filters</button></div>`;
      return;
    }
    grid.innerHTML = items.map(tileHTML).join("");
    grid.querySelectorAll("img").forEach((img) => {
      const ok = () => { img.classList.add("loaded"); img.parentElement.classList.remove("sk"); };
      img.addEventListener("load", ok);
      img.addEventListener("error", () => { img.parentElement.classList.remove("sk"); img.replaceWith(Object.assign(document.createElement("div"), { className: "empty", textContent: "no preview" })); });
      if (img.complete && img.naturalWidth) ok();
    });
  }

  // -- upload ---------------------------------------------------------------------------------
  function bindUpload() {
    const drop = $("#drop"), input = $("#file");
    drop.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); } });
    ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
    ["dragleave", "dragend"].forEach((ev) => drop.addEventListener(ev, () => drop.classList.remove("over")));
    drop.addEventListener("drop", (e) => { e.preventDefault(); drop.classList.remove("over"); if (e.dataTransfer.files.length) handleFile(e.dataTransfer.files[0]); });
    input.addEventListener("change", () => { if (input.files.length) handleFile(input.files[0]); input.value = ""; });
  }

  function videoDuration(file) {
    return new Promise((resolve) => {
      const v = document.createElement("video");
      const url = URL.createObjectURL(file);
      const done = (d) => { URL.revokeObjectURL(url); resolve(d); };
      v.preload = "metadata";
      v.onloadedmetadata = () => done(Number.isFinite(v.duration) ? v.duration : null);
      v.onerror = () => done(null); // e.g. HEVC .mov the browser cannot decode: the server checks it
      setTimeout(() => done(null), 5000);
      v.src = url;
    });
  }

  async function validateFile(file) {
    const L = limits();
    const ext = (file.name.split(".").pop() || "").toLowerCase();
    const isImage = IMAGE_EXT.includes(ext), isVideo = VIDEO_EXT.includes(ext);
    if (!isImage && !isVideo) return `“${file.name}” is not a supported type. Use JPG, PNG or WebP images, or MP4 / MOV videos.`;
    if (!file.size) return "The file is empty.";
    const limit = (isImage ? L.image_mb : L.video_mb) * 1024 * 1024;
    if (file.size > limit) return `${isImage ? "Image" : "Video"} is ${(file.size / 1048576).toFixed(1)} MB; the limit is ${isImage ? L.image_mb : L.video_mb} MB.`;
    if (isVideo) {
      const d = await videoDuration(file);
      if (d != null && d > L.video_s + 0.5) return `Video is ${d.toFixed(1)} s long; the limit is ${L.video_s} s.`;
    }
    return null;
  }

  function uploadFile(file, onProgress) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", "api/runs");
      xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(e.loaded / e.total); };
      xhr.onload = () => {
        let body = null;
        try { body = JSON.parse(xhr.responseText); } catch (_) { body = null; }
        if (xhr.status >= 200 && xhr.status < 300) resolve(body);
        else reject(new Error((body && (body.error || body.detail)) || `Upload failed: HTTP ${xhr.status} ${xhr.responseText.slice(0, 200)}`));
      };
      xhr.onerror = () => reject(new Error("Network error while uploading"));
      const fd = new FormData();
      fd.append("file", file, file.name);
      if (S.promptRef) fd.append("prompt", S.promptRef);
      xhr.send(fd);
    });
  }

  async function handleFile(file) {
    const drop = $("#drop"), status = $("#drop-status"), errBox = $("#upload-error");
    errBox.innerHTML = "";
    status.textContent = `Checking ${file.name}…`;
    const err = await validateFile(file);
    if (err) { status.textContent = ""; errBox.innerHTML = alertBox("Upload rejected", err); return; }
    drop.classList.add("busy");
    const bar = $(".progress > i", drop);
    try {
      const res = await uploadFile(file, (p) => { bar.style.width = Math.round(p * 100) + "%"; status.textContent = `Uploading ${file.name}: ${Math.round(p * 100)}%`; });
      status.textContent = "Upload complete: validating and starting the run…";
      location.hash = `#/run/${res.run_id}`;
    } catch (e) {
      status.textContent = "";
      errBox.innerHTML = alertBox("Upload rejected", e.message);
    } finally {
      drop.classList.remove("busy");
      if (bar) bar.style.width = "0";
    }
  }

  // ------------------------------------------------------------------------------------------
  // creative page: one layout for the library (stored), a live run and the tour
  // ------------------------------------------------------------------------------------------
  const BASE = { library: "library", run: "run", tour: "tour" };
  const hashFor = (key) => `#/${BASE[S.page.mode]}/${encodeURIComponent(S.page.id)}${key ? "/" + key : ""}`;

  function previewHTML(c, url) {
    if (!url) return '<div class="empty">No preview</div>';
    if (c.media_type === "video") {
      const poster = c.thumbnail_url ? ` poster="${esc(c.thumbnail_url)}"` : "";
      return `<video controls preload="metadata" playsinline src="${esc(url)}"${poster} aria-label="Preview of ${esc(c.title || c.file_name)}"></video>`;
    }
    return `<img src="${esc(url)}" alt="Preview of ${esc(c.title || c.file_name)}">`;
  }

  function factsHTML(c, run) {
    const rows = [];
    const add = (k, v) => { if (v != null && v !== "") rows.push(`<dt>${esc(k)}</dt><dd>${v}</dd>`); };
    add("ID", `<code>${esc(c.library_id || c.creative_id)}</code>`);
    add("Type", esc([c.media_type, c.format, c.mime_type].filter(Boolean).join(" · ")));
    if (c.width) add("Size", `${c.width}×${c.height}px · ${fmt.mb(c.size_bytes)}`);
    if (c.duration_s) add("Duration", `${c.duration_s.toFixed(1)} s`);
    if (c.media_type === "video" && c.has_audio != null) add("Audio", c.has_audio ? `yes${c.audio_codec ? " (" + esc(c.audio_codec) + ")" : ""}` : "no audio track");
    if (c.video_codec) add("Video codec", esc(c.video_codec));
    if (c.model_input) add("Model input", `transcoded: ${esc(c.model_input.reason)} → ${fmt.mb(c.model_input.size_bytes)}`);
    if (c.brand) add("Brand", esc(c.brand) + (c.product_category ? ` · ${esc(pretty(c.product_category))}` : ""));
    if (c.collection) add("Collection", esc(c.collection));
    if (c.license) add("License", c.license_url ? `<a href="${esc(c.license_url)}" target="_blank" rel="noopener">${esc(c.license)}</a>` : esc(c.license));
    if (c.credit) add("Credit", esc(c.credit));
    if (c.source_url) add("Source", `<a href="${esc(c.source_url)}" target="_blank" rel="noopener">original ↗</a>`);
    if (c.volume_path) add(run && run.kind === "upload" ? "Stored at" : "Volume", `<code>${esc(c.volume_path)}</code>`);
    if (c.model_input && c.model_input.volume_path) add("Model copy", `<code>${esc(c.model_input.volume_path)}</code>`);
    if (run && run.view && run.view.persisted) add("Result", `<code>${esc(run.view.persisted.result_json)}</code>`);
    return rows.join("");
  }

  // -- stepper (live runs) --------------------------------------------------------------------
  function stepHTML(s) {
    const time = s.status === "running" ? `<span class="st-time" data-started="${esc(s.started_at)}">…</span>`
      : s.elapsed_s != null && s.status !== "skipped" ? `<span class="st-time">${fmt.secs(s.elapsed_s)}</span>` : "";
    return `<li class="st ${esc(s.status)}">
      ${s.key === "fingerprint" ? `<span class="par">${badge("b-neutral", "parallel with measure")}</span>` : ""}
      <div class="st-head">${ICON[s.status] || ICON.pending}<span>${esc(s.title)}</span><span class="sr-only">: ${esc(s.status)}</span>${time}</div>
      <div class="st-sub">${esc(s.subtitle)}</div>
      ${s.summary ? `<div class="st-sum">${esc(s.summary)}</div>` : ""}
      ${s.error ? `<div class="st-err" role="alert">${esc(s.error)}</div>` : ""}
      ${s.notes && s.notes.length ? `<details data-key="notes-${esc(s.key)}"><summary>${s.notes.length} note${s.notes.length > 1 ? "s" : ""}</summary><ul>${s.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul></details>` : ""}
    </li>`;
  }

  function stepsHTML(run) {
    const done = run.done;
    const fr = (run.view && run.view.fingerprint_run) || {};
    const tokens = fr.total_tokens != null ? `<span>${fmt.num(fr.total_tokens)} tokens (${fmt.num(fr.prompt_tokens)} in / ${fmt.num(fr.completion_tokens)} out)</span>` : "";
    return `<div class="panel runbar">
      <div class="meta">${badge("b-live", "Live run")}<span>Run <code>${esc(run.id)}</code></span><span>started ${fmt.date(run.created_at)}</span>
        <span>${done ? `${run.status === "done" ? "finished" : "ended"} in <b>${fmt.secs(run.elapsed_s)}</b>` : `elapsed <b id="run-elapsed" data-started="${esc(run.created_at)}">…</b>`}</span>
        ${run.uploaded_by ? `<span>by ${esc(run.uploaded_by)}</span>` : ""}${tokens}
        ${run.status === "failed" ? badge("b-unknown", "Run failed: see the red step") : ""}</div>
      <ol class="stepper" aria-label="Pipeline steps">${run.steps.map(stepHTML).join("")}</ol>
      ${(run.view.errors || []).map((e) => alertBox("Run error", e)).join("")}
    </div>`;
  }

  /** Prompt picker for live runs: @production by default, or any registered version (to show how a candidate does). */
  async function loadPrompts(force) {
    if (S.prompts && !force) return S.prompts;
    try { S.prompts = await api("api/prompts"); } catch (e) { S.prompts = { versions: [], error: e.message }; }
    syncPromptPickers();
    return S.prompts;
  }
  function promptOptionsHTML() {
    const P = S.prompts || {}, d = P.default || {};
    const def = `<option value="">@${esc(P.default_alias || "production")} (${esc(d.variant || "fp-v1")}${d.version != null ? " · v" + esc(d.version) : ""})</option>`;
    const rest = (P.versions || []).filter((v) => !v.production).map((v) =>
      `<option value="${esc(String(v.version))}">${esc(v.variant)} · v${esc(v.version)}${v.n_rules != null ? ` · ${esc(v.n_rules)} clarifications` : ""}</option>`).join("");
    return def + (rest ? `<optgroup label="Not in production">${rest}</optgroup>` : "");
  }
  function promptPickerHTML() {
    const P = S.prompts || {};
    const link = P.link ? ` <a class="note small" href="${esc(P.link)}" target="_blank" rel="noopener" title="The human-loop experiment: each version's evaluation runs and the Prompts tab. A person approves a version; the prompt-iteration job then moves @production">Review prompt versions in MLflow ↗</a>` : "";
    return `<span class="prompt-pick"><label><span class="note small">Prompt</span>
      <select class="prompt-select" aria-label="Prompt version for the live run">${promptOptionsHTML()}</select></label>${link}</span>`;
  }
  function syncPromptPickers() {
    document.querySelectorAll(".prompt-pick").forEach((el) => { el.outerHTML = promptPickerHTML(); });
    document.querySelectorAll(".prompt-select").forEach((sel) => { sel.value = S.promptRef; });
  }
  document.addEventListener("change", (e) => {
    if (!e.target.classList || !e.target.classList.contains("prompt-select")) return;
    S.promptRef = e.target.value;
    document.querySelectorAll(".prompt-select").forEach((sel) => { if (sel !== e.target) sel.value = S.promptRef; });
  });

  /** In-sample: the version's rules were written from this creative's labels, so agreement here proves little. */
  const inSample = (p, cid) => !!(p && cid && (p.derived_from || []).includes(cid));
  function promptBadge(p, cid) {
    if (!p) return "";
    const label = `${p.variant}${p.version != null ? " · v" + p.version : ""}`;
    const ins = inSample(p, cid) ? " " + badge("b-sim", "in-sample", `${p.variant}'s rules were written from this creative's labels (${(p.derived_from || []).join(", ")}): agreement here shows the mechanism, not that the prompt is better. Held-out creatives are the honest test (notebook 08).`) : "";
    return (p.is_production === false
      ? badge("b-approx", `Non-production prompt: ${label}`, `@production is ${p.production_variant || "?"}${p.production_version != null ? " (v" + p.production_version + ")" : ""}; this run shows how the candidate does`)
      : badge("b-neutral", `Prompt ${label} · @production`, p.note || p.uri || "")) + ins;
  }

  /** Where a prompt version came from: " · registry v4 (@production)", or " · from code" with the reason. */
  function promptWhere(p) {
    if (!p) return "";
    if (p.uri) return ` <span class="note small" title="${esc(p.uri)}">· registry v${esc(p.version)}${p.alias ? ` (@${esc(p.alias)})` : ""}</span>`;
    return ` <span class="note small" title="${esc(p.note || "")}">· from code</span>`;
  }

  /** Run receipt: real timings from the steps, tokens from view.fingerprint_run, rows from the run view. */
  function receiptHTML(run, steps) {
    const v = run.view || {}, fr = v.fingerprint_run || {};
    const sec = (s) => (s && s.elapsed_s != null ? fmt.secs(s.elapsed_s) : "–");
    const meas = (v.measured && v.measured.rows) || [];
    const tools = [...new Set(meas.map((r) => r.tool).filter(Boolean))];
    const n = v.fingerprint ? v.fingerprint.counts : null;
    const fpRows = n ? n.applicable + n.not_applicable + n.unknown : 0;
    const total = fr.total_tokens != null ? fr.total_tokens : (fr.prompt_tokens != null && fr.completion_tokens != null ? fr.prompt_tokens + fr.completion_tokens : null);
    const p = v.persisted;
    const saved = p && p.table && p.table.status === "inserted" ? `${p.table.rows} rows in app_fingerprints` : p ? "result.json saved" : "not persisted";
    const ok = run.status === "done";
    return `<section class="panel receipt" aria-labelledby="rc-h">
      <header><div class="kicker">Run receipt</div><h2 id="rc-h">${ok ? "Finished" : "Ended"} in ${fmt.secs(run.elapsed_s)}</h2>${badge("b-live", "Real timings")}</header>
      <div class="rc-grid">
        <div class="rc-cell"><span class="rc-k">Total time</span><b>${fmt.secs(run.elapsed_s)}</b><span class="rc-s">store to persist, wall clock</span></div>
        <div class="rc-cell"><span class="rc-k">Model branch</span><b>${sec(steps.fingerprint)}</b><span class="rc-s">fingerprint step, alongside the tools</span></div>
        <div class="rc-cell"><span class="rc-k">Tool branch</span><b>${sec(steps.measure)}</b><span class="rc-s">measure step, alongside the model</span></div>
        <div class="rc-cell"><span class="rc-k">LLM calls</span><b>${fr.model ? 1 : 0}</b><span class="rc-s">${esc((S.meta && S.meta.model) || "model")} via Unity Gateway; retries are not counted</span></div>
        <div class="rc-cell"><span class="rc-k">${T("token", "Tokens")} in / out</span><b>${fmt.num(fr.prompt_tokens)} / ${fmt.num(fr.completion_tokens)}</b><span class="rc-s">${total != null ? fmt.num(total) + " in total, from the fingerprint run" : "not reported by the endpoint"}</span></div>
        <div class="rc-cell"><span class="rc-k">Prompt version</span><b>${esc(fr.prompt_version || "–")}</b><span class="rc-s">${v.prompt && v.prompt.uri ? `registry version ${esc(v.prompt.version)}${v.prompt.alias ? ` via @${esc(v.prompt.alias)}` : ""}` : esc((v.prompt && v.prompt.note) || "from code")}${v.prompt && v.prompt.is_production === false ? ` · <b>not production</b> (@production is ${esc(v.prompt.production_variant)})` : ""}${inSample(v.prompt, run.creative && (run.creative.library_id || run.creative.creative_id)) ? " · <b>in-sample</b>: its rules were written from this creative" : ""} · hash <code>${esc(fr.prompt_hash || "–")}</code></span></div>
        <div class="rc-cell"><span class="rc-k">Tools run</span><b>${tools.length}</b><span class="rc-s">${esc(tools.join(" · ") || "none")}</span></div>
        <div class="rc-cell"><span class="rc-k">Rows written</span><b>${fpRows} + ${meas.length}</b><span class="rc-s">${fpRows} fingerprint rows + ${meas.length} measured references · ${esc(saved)}</span></div>
        <div class="rc-cell rc-ok"><span class="rc-k">Fabricated</span><b>0 rows fabricated</b><span class="rc-s">every row is a model answer or a tool output; a gap stays unknown or not applicable</span></div>
        <div class="rc-cell wide"><span class="rc-k">Cost</span><b>a method, not a number</b><span class="rc-s">cost = ${T("token", "tokens")} in × your input price + tokens out × your output price, from your own Unity Gateway rate card. The app holds no price.</span></div>
      </div>
    </section>`;
  }

  function tickClocks() {
    const now = Date.now() + S.clockOffset;
    document.querySelectorAll("[data-started]").forEach((el) => {
      const t = Date.parse(el.dataset.started);
      if (!Number.isNaN(t)) el.textContent = fmt.secs(Math.max(0, (now - t) / 1000));
    });
  }

  // -- fingerprint ----------------------------------------------------------------------------
  function featCard(f, key) {
    const applicable = f.applicability === "applicable";
    const value = applicable && f.approximate ? `<span class="approx" aria-label="approximately">≈</span>${esc(f.value)}` : esc(f.value);
    const c = f.confidence;
    const conf = c != null && f.applicability !== "not_applicable"
      ? `<div class="conf">${T("confidence", "confidence")}<span class="bar" role="img" aria-label="confidence ${Math.round(c * 100)}%"><i style="width:${Math.round(c * 100)}%"></i></span><span>${Math.round(c * 100)}%</span></div>` : "";
    const evidence = f.evidence ? `<p class="evidence">${f.evidence ? esc(f.evidence) : ""}</p>`
      : !f.applies_to_media ? `<p class="note small">Not defined for this media type (taxonomy rule)</p>` : "";
    return `<article class="feat ${esc(f.applicability)}" style="--catc:var(--c-${key})">
      <div class="f-head"><span class="f-label" title="${esc(f.definition)}">${esc(f.label)}</span>
        <span class="f-badges">${appBadge(f.applicability)}${f.filled_by === "tools" ? TOOLS_FILLED() : f.filled_by === "transcript" ? FROM_TRANSCRIPT() : ""}${applicable && f.approximate && f.filled_by !== "tools" ? APPROX() : ""}</span></div>
      <div class="f-value">${value}</div>${conf}${evidence}
      ${f.measurable ? `<div class="f-foot">${MEASURED("Has measured reference")}</div>` : ""}
    </article>`;
  }

  function fingerprintSection(fp, step) {
    const head = (msg) => `<header>${subHead("fingerprint", "Creative Fingerprint · 18 feature cards")}
      <h2 id="h-fp">18 features${msg ? ` <span class="msg">— ${msg}</span>` : ""}</h2></header>`;
    const legend = `<div class="legend"><span>${badge("b-app", "Applicable")} the feature exists here</span><span>${badge("b-na", "Not applicable")} it does not (never zero, never a guess)</span>
      <span>${badge("b-unknown", "Unknown")} should exist, model could not tell</span><span>${APPROX()} model estimate of a time / share / rate</span></div>`;
    if (!fp) {
      if (step && step.status === "failed") return head("extraction failed") + alertBox("The model call failed", step.error);
      if (step && step.status === "skipped") return head() + `<div class="callout info">${esc(step.summary || "skipped")}</div>`;
      const waiting = step && step.status === "running" ? `<p class="note">${ICON.running} ${esc((S.meta && S.meta.model) || "The model")} is watching the creative… typically 25–60 s for a video.</p>` : "";
      return head() + waiting + `<div class="feat-grid">${Array.from({ length: 9 }, () => '<div class="sk sk-card"></div>').join("")}</div>`;
    }
    const n = fp.counts;
    const msg = `${n.applicable} applicable · ${n.not_applicable} not applicable · ${n.unknown} unknown · ${n.approximate} approximate estimates`;
    const meta = `<p class="note small">Model <code>${esc(fp.model)}</code> · prompt ${esc(fp.prompt_version)} · extracted ${fmt.date(fp.extracted_at)}</p>`
      + (fp.hybrid_frames ? `<div class="callout info"><b>Hybrid frames mode.</b> This model takes images only, so it saw still frames of the video plus the tools' transcript and audio measurements as text, not the soundtrack itself. ${TOOLS_FILLED()} values are the tools' measurements (not counted in the model's accuracy); ${FROM_TRANSCRIPT()} values are the model's judgement from that text.</div>` : "");
    return head(msg) + meta + legend + fp.groups.map((g) => `<div class="cat"><h3><span class="dot" style="background:var(--c-${g.key})"></span>${esc(g.category)}</h3>
      <div class="feat-grid">${g.features.map((f) => featCard(f, g.key)).join("")}</div></div>`).join("");
  }

  // -- evaluation (Compare) -------------------------------------------------------------------
  function verdictHTML(r) {
    if (r.verdict === "match") return '<span class="verdict match"><span aria-hidden="true">✓</span> Agrees</span>';
    if (r.verdict === "mismatch") return '<span class="verdict mismatch"><span aria-hidden="true">✗</span> Differs</span>';
    return '<span class="verdict not_scored">– Not scored</span>';
  }

  function bpmHTML(b) {
    if (!b) return "";
    const v = b.within === true ? "✓" : b.within === false ? "✗" : "not scored";
    return `<div class="note small">tempo: model ${b.model != null ? Math.round(b.model) + " BPM" : "none"} vs reference ${b.reference != null ? Math.round(b.reference) + " BPM" : "no clear beat"} ${esc(v)}</div>`;
  }

  function evalRows(ev) {
    return ev.rows.map((r) => `<tr>
      <td><b>${esc(r.label)}</b>${r.approximate ? `<div>${APPROX()}</div>` : ""}</td>
      <td>${esc(r.model_value)}${r.model_confidence != null ? `<div class="note small">confidence ${Math.round(r.model_confidence * 100)}%</div>` : ""}</td>
      <td>${esc(r.reference_value)} <div>${srcBadge(r.reference_source)}</div></td>
      <td class="mono">${esc(r.tolerance)}</td>
      <td>${verdictHTML(r)}<div class="note small">${esc(r.reason)}</div>${bpmHTML(r.bpm)}</td>
      <td class="note small">${r.library_metric ? esc(r.library_metric.text) : "–"}</td>
      <td><details data-key="ev-${esc(r.feature_name)}"><summary>How measured</summary>
        <p>${esc(r.reference_evidence || "–")}</p><p><b>Tool:</b> ${esc(r.reference_tool || "–")}</p></details></td></tr>`).join("");
  }

  function measuredOnlyRows(measured) {
    return measured.rows.map((r) => `<tr><td><b>${esc(r.label)}</b></td><td><div class="sk sk-line" style="width:70%"></div><span class="note small">waiting for the model</span></td>
      <td>${esc(r.value)} <div>${MEASURED()}</div></td><td class="mono">–</td><td>–</td><td>–</td>
      <td><details data-key="ms-${esc(r.feature_name)}"><summary>How measured</summary><p>${esc(r.evidence || "–")}</p><p><b>Tool:</b> ${esc(r.tool || "–")}</p></details></td></tr>`).join("");
  }

  function evalTable(body) {
    return `<div class="tbl-wrap"><table class="t"><thead><tr><th scope="col">Feature</th><th scope="col">Model</th><th scope="col">Reference</th>
      <th scope="col">Tolerance</th><th scope="col">Result</th><th scope="col">Across the library</th><th scope="col">Method</th></tr></thead><tbody>${body}</tbody></table></div>`;
  }

  function detailsKV(measured, transcript) {
    const d = (measured && measured.details) || {};
    const out = [];
    if (d.cuts) out.push(`<div><b>${d.cuts.shots} shots</b>${d.cuts.boundaries.length} boundaries (${d.cuts.boundaries.filter((b) => b.kind === "cut").length} hard cuts, ${d.cuts.boundaries.filter((b) => b.kind !== "cut").length} gradual)</div>`);
    if (d.color) out.push(`<div><b>${Math.round((d.color.warm || 0) * 100)}% warm · ${Math.round((d.color.cool || 0) * 100)}% cool</b>dark ${Math.round((d.color.dark || 0) * 100)}%, neutral ${Math.round((d.color.neutral || 0) * 100)}%, pastel ${Math.round((d.color.pastel || 0) * 100)}%</div>`);
    if (d.audio && d.audio.rms_dbfs != null) out.push(`<div><b>${d.audio.rms_dbfs.toFixed(1)} dBFS RMS</b>pulse clarity ${d.audio.pulse_clarity ?? "–"}${d.audio.bpm ? ` · ${d.audio.bpm} BPM (${esc(d.audio.tempo_method)})` : " · no clear beat"}</div>`);
    const t = d.transcript || transcript;
    if (t && (t.text || t.word_count)) out.push(`<div style="grid-column:1/-1"><b>Transcript (${t.word_count ?? "?"} words, ${t.speech_s ?? "?"} s of speech)</b>“${esc((t.text || "").slice(0, 600))}${(t.text || "").length > 600 ? "…" : ""}” <span class="note small">${esc(t.model || "")}</span></div>`);
    return out.length ? `<div class="kv">${out.join("")}</div>` : "";
  }

  const SRC_TEXT = {
    measured: "computed by deterministic tools in chapter 3",
    human: "labelled by people in an MLflow labeling session, with the same rubric the LLM gets",
    dataset: "an annotation shipped with an open dataset",
  };
  /** Reference rows by source (human, dataset, measured) and the labeling-session link when meta.links has it. */
  function sourcesHTML(ev) {
    const rows = (ev && ev.rows) || [];
    const lab = linkOf("labeling");
    if (!rows.length && !lab) return "";
    const n = {};
    rows.forEach((r) => { n[r.reference_source] = (n[r.reference_source] || 0) + 1; });
    const order = ["human", "dataset", "measured"].concat(Object.keys(n).filter((s) => !["human", "dataset", "measured"].includes(s)));
    const items = order.filter((s) => n[s]).map((s) => `<li>${srcBadge(s)}<span><b>${n[s]}</b> ${n[s] === 1 ? "feature" : "features"} · ${esc(SRC_TEXT[s] || "reference rows")}</span></li>`).join("");
    return `<div class="sources" aria-label="Reference sources">
      <div class="kicker">Reference sources</div>
      ${items ? `<ul class="src-list">${items}</ul>` : `<p class="note small">No reference rows for this creative yet.</p>`}
      ${lab ? `<p class="note small">Seven judgement features that tools cannot measure are labelled by people; the majority vote joins the comparison.</p><a class="dblink" href="${esc(lab)}" target="_blank" rel="noopener">Labeling session</a>` : ""}
    </div>`;
  }

  function evaluationSection(ev, opts) {
    const { mode, steps, measured, transcript } = opts;
    const head = (msg) => `<header>${subHead("evaluation", "Model vs measured")}<h2 id="h-ev">${msg ? esc(msg) : "Model vs reference"}</h2></header>`;
    const st = steps || {};
    const libCov = (ev && ev.library_coverage) || (S.meta && S.meta.coverage);
    const covNote = (txt) => `<div class="callout info">${esc(txt)}${libCov ? `<br><span class="note small">${esc(libCov.text)}</span>` : ""}</div>`;
    if (mode === "run" && !ev) {
      if (st.measure && st.measure.status === "failed" && st.fingerprint && st.fingerprint.status === "failed")
        return head() + alertBox("Nothing to evaluate", "Both the model call and the measurement failed (see the steps above).");
      if (st.evaluate && st.evaluate.status === "skipped") return head() + `<div class="callout info">Skipped: ${esc(st.evaluate.summary)}</div>`
        + (measured && measured.rows.length ? evalTable(measuredOnlyRows(measured)) + detailsKV(measured) : "");
      if (st.evaluate && st.evaluate.status === "failed") return head() + alertBox("Evaluation failed", st.evaluate.error);
      if (measured && measured.rows.length) {
        return head("Measured references ready — waiting for the model") + `<p class="note">${MEASURED()} computed live with deterministic tools (${esc(measured.method_version)}).</p>`
          + evalTable(measuredOnlyRows(measured)) + detailsKV(measured);
      }
      if (st.measure && st.measure.status === "failed") return head() + alertBox("Measurement failed", st.measure.error);
      return head() + `<p class="note">${st.measure && st.measure.status === "running" ? ICON.running + " " : ""}Measuring shots, colour, loudness / tempo and speech rate…</p>` + skLines(4);
    }
    if (!ev) return head() + `<div class="callout info">No evaluation available.</div>`;
    let html = head(ev.n_reference ? ev.headline : "No reference for this creative") + covNote(ev.coverage_note);
    if (ev.rows.length) html += evalTable(evalRows(ev));
    if (ev.stability) {
      const s = ev.stability;
      html += `<div class="callout info"><b>Run-to-run:</b> ${s.n_same} of ${s.n} banded feature levels match the stored fingerprint of the same model.${s.changed.length ? " Changed: " + s.changed.map((c) => `${esc(pretty(c.feature_name))} ${esc(pretty(c.stored))} → ${esc(pretty(c.live))}`).join("; ") + "." : ""}</div>`;
    }
    html += detailsKV(measured, transcript);
    return html;
  }

  // -- insights (Audience fit, simulated) -----------------------------------------------------
  function drvHTML(d, scale) {
    const v = d.effect_pct || 0;
    const w = Math.min(50, (Math.abs(v) / (scale || 1)) * 50);
    const cls = v >= 0 ? "pos" : "neg";
    const tip = `conditional effect ${fmt.pct(v)} (holding the creative's other levels fixed); marginal lift ${fmt.pct(d.lift_pct)}; z ${d.z_score != null ? d.z_score.toFixed(1) : "–"}; ${d.n_creatives} creatives`;
    return `<li class="drv" title="${esc(tip)}"><span class="name">${esc(pretty(d.feature_name))} = <b>${esc(pretty(d.level))}</b> <span class="note small">n=${esc(d.n_creatives)}</span></span>
      <span class="dbar" aria-hidden="true"><i class="${cls}" style="width:${w.toFixed(1)}%"></i></span><span class="val ${cls}">${fmt.pct(v)}</span></li>`;
  }

  function segCard(s, scale, kpiLabel) {
    const list = (xs) => (xs.length ? `<ul class="drivers">${xs.map((d) => drvHTML(d, scale)).join("")}</ul>` : '<p class="note small">none of this creative\'s levels</p>');
    return `<article class="segc"><div class="rank">#${s.rank}</div><h4>${esc(s.segment_name)}</h4>
      <div class="idx"><b>${fmt.idx(s.expected_index)}</b><span>expected ${esc(kpiLabel)} vs the same creative in the other audiences</span></div>
      <div class="drv-h">Higher ${esc(kpiLabel)} in the simulated data</div>${list(s.helps)}<div class="drv-h">Lower ${esc(kpiLabel)} in the simulated data</div>${list(s.hurts)}
      <p class="note small">Scored on ${s.n_levels} of this creative's levels${s.n_unscored ? `; ${s.n_unscored} level${s.n_unscored > 1 ? "s have" : " has"} too few creatives to score` : ""}.</p></article>`;
  }

  function suggestionHTML(s) {
    return `<div class="sugg"><div class="chg">${esc(pretty(s.feature_name))}: <span class="from">${esc(pretty(s.current))}</span> vs <span class="to">${esc(pretty(s.alternative))}</span></div>
      <p>In <b>${esc(s.segment_name)}</b> (${esc(s.kpi_label)}, simulated), <i>${esc(pretty(s.current))}</i> is associated with ${fmt.pct(s.current_effect_pct)} (n=${esc(s.current_n)}) and
      <i>${esc(pretty(s.alternative))}</i> with ${fmt.pct(s.alternative_effect_pct)} (n=${esc(s.alternative_n)}): a difference of ${fmt.pct(s.gain_pct)} relative, holding the other features fixed. An association in the simulated data, not a result about real campaigns.</p></div>`;
  }

  function insightsSection(ins, step) {
    const head = (msg) => `<header>${subHead("insights", "Audience fit · simulated campaign data")}<h2 id="h-in">Audience fit${msg ? ` <span class="msg">— ${esc(msg)}</span>` : ""}</h2>${SIMSTAMP()}</header>`;
    if (!ins) {
      if (step && step.status === "failed") return head() + alertBox("Insights failed", step.error);
      if (step && step.status === "skipped") return head() + `<div class="callout info">Skipped: ${esc(step.summary)}</div>`;
      return head() + `<p class="note">Scores audience segments from the fingerprint once it is ready (affinity table, model source).</p>` + skLines(3) + `<div class="seg-grid">${'<div class="sk sk-card"></div>'.repeat(3)}</div>`;
    }
    const kpis = ins.kpis.filter((b) => b.segments.length || b.error);
    if (!kpis.find((b) => b.kpi === S.kpi) && kpis.length) S.kpi = kpis[0].kpi;
    const active = kpis.find((b) => b.kpi === S.kpi);
    const top = ins.kpis.filter((b) => b.segments.length).map((b) => `${b.label}: ${b.segments[0].segment_name}`).join(" · ");
    const levels = ins.levels.slice().sort((a, b) => (a.status === "applicable" ? 0 : 1) - (b.status === "applicable" ? 0 : 1));
    let html = head(top ? "highest-ranked segments: " + top : "") + `<div class="callout">${esc(ins.note)}</div>`;
    html += `<h3 class="kicker" style="margin-top:12px">This creative's feature levels (numeric features banded)</h3><div class="levels">${levels.map((l) =>
      `<span class="lvl ${l.status === "applicable" ? "" : "na"}" style="--catc:var(--c-${esc(l.key)})">${esc(pretty(l.feature_name))}: <b>${esc(pretty(l.level))}</b>${l.banded && l.status === "applicable" ? ' <span class="note small">band</span>' : ""}${l.approximate && l.status === "applicable" ? ' <span aria-label="approximate">≈</span>' : ""}</span>`).join("")}</div>`;
    if (!kpis.length) return html + `<div class="callout info">No segment could be scored for this creative.</div>`;
    html += `<div class="kpi-row">${SIMSTAMP()}<div class="seg kpi-tabs" role="tablist" aria-label="KPI">${kpis.map((b) => `<button type="button" role="tab" data-action="kpi" data-kpi="${esc(b.kpi)}" aria-selected="${b.kpi === S.kpi}" title="${esc(b.definition)}">${esc(b.label)}</button>`).join("")}</div></div>`;
    if (active.error) html += alertBox(`${active.label}: could not score segments`, active.error);
    else {
      const all = active.segments.flatMap((s) => s.helps.concat(s.hurts)).map((d) => Math.abs(d.effect_pct || 0));
      const scale = Math.max(0.02, ...all);
      html += `<p class="note small">${esc(active.label)} = ${esc(active.definition)}. Top ${active.segments.length} of 8 segments, ranked by ${active.ranking_source === "table" ? "the precomputed <code>creative_segment_recommendations</code> table" : "<code>insights.segments_for_creative</code> on the affinity table"}; bars are conditional effects on a common scale (±${(scale * 100).toFixed(0)}%).</p>`;
      html += `<div class="seg-grid" role="tabpanel">${active.segments.map((s) => segCard(s, scale, active.label)).join("")}</div>`;
    }
    html += `<h3 class="kicker" style="margin-top:18px">Patterns in the simulated data</h3>`;
    html += ins.consider.length ? `<div class="consider">${ins.consider.map(suggestionHTML).join("")}</div>`
      + `<p class="note small">Drawn from this creative's levels with the most negative association in its top segments, next to the level with the best-supported alternative (≥ 5 creatives). Associations in simulated data, not causal effects, and not a recommendation to change the creative.</p>`
      : `<p class="note">No level with a negative association in the top segments has a better-supported alternative.</p>`;
    return html;
  }

  // -- stage panels (renderers reused from the previous version) ------------------------------
  const STAGE_ORDER = {
    image: ["input", "model_input", "request", "response", "fingerprint", "colour", "evaluation", "insights", "genie"],
    video: ["input", "model_input", "request", "response", "fingerprint", "shots", "audio", "colour", "timeline", "evaluation", "insights", "genie"],
  };
  const BRANCH = { input: ["Input", "br-input"], model_input: ["Model branch", "br-model"], request: ["Model branch", "br-model"],
    response: ["Model branch", "br-model"], fingerprint: ["Model branch", "br-model"], shots: ["Measure branch", "br-measure"],
    audio: ["Measure branch", "br-measure"], colour: ["Measure branch", "br-measure"], timeline: ["Join", "br-join"],
    evaluation: ["Join", "br-join"], insights: ["Join", "br-join"], genie: ["Optional", "br-input"] };
  const STAGE_STEP = { input: "store", model_input: "store", request: "fingerprint", response: "fingerprint", fingerprint: "fingerprint",
    shots: "measure", audio: "measure", colour: "measure", timeline: "evaluate", evaluation: "evaluate", insights: "insights" };

  const assetUrl = (name) => `${S.assetBase}${encodeURIComponent(name)}`;
  const hlJSON = (text) => esc(text).replace(/(&quot;(?:[^&\\]|\\.|&(?!quot;))*?&quot;)(\s*:)?|\b(true|false|null)\b|-?\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b/g,
    (m, str, colon, kw) => (str ? (colon ? `<span class="j-key">${str}</span>${colon}` : `<span class="j-str">${str}</span>`) : kw ? `<span class="j-kw">${m}</span>` : `<span class="j-num">${m}</span>`));
  const kb = (b) => (b == null ? "–" : b >= 1e6 ? (b / 1e6).toFixed(2) + " MB" : (b / 1024).toFixed(0) + " KB");

  /** Timing text for a stage header: the real step time from the run, never a rendering time. */
  function stageTiming(key) {
    const parts = [];
    const sk = STAGE_STEP[key];
    const step = S.run && sk ? S.run.steps.find((s) => s.key === sk) : null;
    if (step && step.elapsed_s != null && step.status !== "skipped") parts.push(`${step.title.toLowerCase()} step ${fmt.secs(step.elapsed_s)}`);
    else if (step && step.status === "running") parts.push(`${step.title.toLowerCase()} step <span data-started="${esc(step.started_at)}">…</span>`);
    if (!S.run && S.libStages && ["shots", "audio", "colour"].includes(key) && S.libStages.measure_seconds != null) parts.push(`measured on demand in ${fmt.secs(S.libStages.measure_seconds)}, then cached`);
    return parts.join(" · ");
  }

  /** Sub-step heading: the stage name, then the engine pill and who from STAGE_ENGINE. */
  function subHead(key, title) {
    const img = S.c && S.c.media_type === "image";
    const eng = (E.STAGE_ENGINE[key] || []).map((x) => `${E.pill(x.e)}<span class="who">${esc(img && x.whoImage || x.who)}</span>`).join(" ");
    return `<div class="sub-h-row"><h3 class="sub-title">${esc(title)}</h3><span class="sub-eng">${eng}</span></div>`;
  }
  function stHead(key, title, h2, caption) {
    const status = (S.stageStatus || {})[key];
    const icon = status === "ready" ? ICON.done : status === "failed" ? ICON.failed : status ? ICON.running : "";
    return `<header class="st-h">${subHead(key, title)}
      <span class="st-tm">${icon}${stageTiming(key)}</span>${h2 ? `<h2>${h2}</h2>` : ""}</header>${caption ? `<p class="note cap">${esc(caption)}</p>` : ""}`;
  }

  /** Common wrapper: skeleton while pending, the stage's own error if its visual failed. */
  function stageBody(key, title, render) {
    const st = (S.stages || {})[key];
    const status = (S.stageStatus || {})[key];
    if (st && st.error) return stHead(key, title, "", "") + alertBox(`This visual could not be computed`, st.error);
    if (!st) {
      const step = S.run && STAGE_STEP[key] ? S.run.steps.find((s) => s.key === STAGE_STEP[key]) : null;
      if (step && (step.status === "failed" || step.status === "skipped")) return stHead(key, title, "", "") + `<div class="callout info">${esc(step.status === "failed" ? "The step failed: " + (step.error || "") : step.summary || "skipped")}</div>`;
      if (S.libStages && S.libStages.status === "failed") return stHead(key, title, "", "") + alertBox("Stage visuals failed", S.libStages.error);
      return stHead(key, title, "", status === "running" ? "Computing…" : "Waiting for the previous stage…") + skLines(3) + '<div class="sk" style="height:90px"></div>';
    }
    return render(st);
  }

  function factGrid(pairs) {
    return `<div class="nums">${pairs.filter((p) => p[1] != null && p[1] !== "").map(([k, v, cls]) => `<div class="num ${cls || ""}">${esc(k)}<b>${v}</b></div>`).join("")}</div>`;
  }

  function inputStage() {
    return stageBody("input", "Input + probe", (s) => {
      const vid = s.media_type === "video";
      const pairs = [["Format", esc(vid ? (s.video_codec || "") + " · " + (s.mime_type || "") : (s.format || s.mime_type || ""))], ["Resolution", `${s.width}×${s.height}`], ["Size", kb(s.bytes)]];
      if (vid) pairs.push(["Duration", `${(s.duration_s || 0).toFixed(2)} s`], ["Frame rate", s.fps ? `${s.fps} fps` : "–"],
        ["Audio stream", s.has_audio ? esc(`${s.audio_codec || "?"} · ${s.sample_rate ? s.sample_rate / 1000 + " kHz" : ""} ${s.channels || ""}`) : "none"], ["Bitrate", s.bitrate_kbps ? `${s.bitrate_kbps} kb/s` : null]);
      else pairs.push(["Mode", esc(s.mode || "")]);
      return stHead("input", "Input + probe", vid ? "The video and what ffmpeg reports about it" : "The original image", s.caption) + factGrid(pairs)
        + (s.volume_path ? `<p class="note small">Stored at <code>${esc(s.volume_path)}</code>${vid ? " · play it in the panel on the left" : ""}</p>` : "");
    });
  }

  function modelInputStage() {
    return stageBody("model_input", "What the model receives", (s) => {
      if (s.before) { // image
        return stHead("model_input", "Pre-processing for the model", esc(s.outcome), s.rule) + `<div class="two">
          <div class="fig"><img src="${esc(S.mediaUrl)}" alt="Original image"><div class="cap2"><b>Original</b> ${s.before.width}×${s.before.height} · ${esc(s.before.format)} · ${kb(s.before.bytes)}</div></div>
          <div class="fig"><img src="${assetUrl("model_input")}" alt="Image sent to the model"><div class="cap2"><b>Sent to the model</b> ${s.after.width}×${s.after.height} · ${esc(s.after.mime)} · ${kb(s.after.bytes)} → ${fmt.num(s.base64_chars)} base64 chars in a data URI</div></div></div>`;
      }
      const n = s.native, f = s.frames_mode;
      const pct = Math.min(100, (n.bytes / n.limit_bytes) * 100);
      return stHead("model_input", "What the model receives", "Native video + audio — and the frames-mode alternative", n.caption)
        + `<div class="fig"><div class="cap2"><b>Native mode (Gemini): the MP4 itself</b> — ${kb(n.bytes)} → ${fmt.num(n.base64_chars)} base64 chars (${(n.base64_chars / 1e6).toFixed(2)} MB) in one <code>video_url</code> part${n.transcode ? `; transcoded first (${esc(n.transcode.reason)})` : "; already MP4 / H.264, sent as is"}</div>
          <div class="limit" role="img" aria-label="${pct.toFixed(0)}% of the inline limit"><i style="width:${pct.toFixed(1)}%"></i></div><div class="note small">${pct.toFixed(1)}% of the ${(n.limit_bytes / 1048576).toFixed(0)} MiB inline limit</div></div>
        <h3 class="kicker" style="margin:14px 0 6px">Frames mode — what an image-only model (e.g. Claude) would see instead</h3>
        <p class="note">${esc(f.caption)} ${f.n} JPEGs (long side ≤ ${f.max_side} px), ${kb(f.bytes_total)} → ${fmt.num(f.base64_total)} base64 chars; sampled in ${fmt.secs(f.seconds)}.</p>
        <div class="frames">${f.frames.map((x) => `<figure><img src="${assetUrl(x.asset)}" alt="Frame at ${x.t} s" loading="lazy"><figcaption>t=${x.t.toFixed(1)}s</figcaption></figure>`).join("")}</div>
        <p class="note small">Lost in frames mode: ${f.audio_features_unknown.map((a) => `<code>${esc(a)}</code>`).join(", ")} → unknown; ${Object.entries(f.banned_labels).map(([k, v]) => `<code>${esc(k)}</code> ≠ ${v.map(esc).join("/")}`).join("; ")}.</p>
        <details class="box" data-key="frames-prompt"><summary>Frames-mode prompt (the part that changes)</summary><pre class="code">${esc(f.prompt_creative)}</pre></details>`;
    });
  }

  // Under the hood: the request JSON and prompt, and the raw answer with its rows (rendered in the drawer only)
  function requestStage() {
    return stageBody("request", "Request", (s) => stHead("request", "Request", `${s.n_requested} of 18 features requested · prompt ${fmt.num(s.prompt_chars)} characters (${esc(s.prompt_version)})`, s.caption)
      + `<p class="note small">${esc(s.endpoint)} · parts: ${s.parts.map((p) => `<code>${esc(p)}</code>`).join(" + ")}</p>
      ${s.prompt_info ? `<p class="note small">Prompt version <b>${esc(s.prompt_info.variant)}</b>${promptWhere(s.prompt_info)} · ${s.prompt_info.rules.length ? `${s.prompt_info.rules.length} decision rules: ${s.prompt_info.rules.map((r) => `<code>${esc(r)}</code>`).join(", ")}` : "no decision rules (the taxonomy rubric as is)"}${s.prompt_info.examples ? " · worked examples" : ""} · hash <code>${esc(s.prompt_info.hash)}</code></p>` : ""}
      <pre class="code" aria-label="Request body">${hlJSON(s.body)}</pre>
      <details class="box" data-key="prompt"><summary>Full prompt (generated from taxonomy.py${s.prompt_info && s.prompt_info.rules.length ? ", plus the version's rules" : ""})</summary><pre class="code">${esc(s.prompt)}</pre></details>
      <div class="fchips" aria-label="Features">${s.features.map((f) => `<span class="fchip ${f.requested ? "req" : "auto"}" title="${esc(f.auto || (f.approximate ? "requested; approximate estimate" : "requested"))}">${f.requested ? "✓ " : ""}${esc(f.label)}${f.approximate && f.requested ? " ≈" : ""}</span>`).join("")}</div>
      <p class="note small">Struck-through features are not defined for this media type and are recorded as not_applicable without asking the model.</p>`);
  }

  function responseStage() {
    return stageBody("response", "Model response → rows", (s) => {
      const u = s.usage || {};
      const meta = s.reconstructed ? badge("b-neutral", "Reconstructed from stored rows")
        : `${badge("b-ai", "Raw model output")} <span class="note small">latency ${fmt.secs(s.latency_s)} · ${u.total_tokens != null ? fmt.num(u.total_tokens) + " tokens (" + fmt.num(u.prompt_tokens) + " in / " + fmt.num(u.completion_tokens) + " out)" : "tokens not reported"} · finish_reason ${esc(s.finish_reason || "–")}</span>`;
      const rows = s.rows.map((r) => `<tr><td><code>${esc(r.feature_name)}</code></td><td>${appBadge(r.applicability)}</td><td>${esc(r.raw_value ?? "")}</td>
        <td class="num">${r.numeric_value != null ? esc(r.numeric_value) : ""}</td><td>${esc(r.unit || "")}</td><td>${r.is_approximate ? "≈" : ""}</td>
        <td class="num">${r.confidence != null ? Math.round(r.confidence * 100) + "%" : ""}</td><td>${esc((r.evidence || "").slice(0, 140))}</td></tr>`).join("");
      return stHead("response", "Model response → rows", `${s.n_keys} keys parsed → ${s.rows.length} long-format rows`, s.caption) + `<p>${meta}</p>
        <details class="box" data-key="raw" open><summary>${s.reconstructed ? "Answer shape (rebuilt from creative_fingerprint)" : "Model answer, pretty-printed after parsing"}</summary><pre class="code">${hlJSON(s.parsed_json || s.raw)}</pre></details>
        ${!s.reconstructed ? `<details class="box" data-key="rawtext"><summary>Raw text exactly as returned (${fmt.num(s.raw.length)} characters)</summary><pre class="code">${esc(s.raw)}</pre></details>` : ""}
        <details class="box" data-key="rows"><summary>${s.rows.length} rows in the creative_fingerprint schema (taxonomy.FINGERPRINT_DDL)</summary>
          <div class="tbl-wrap"><table class="t compact"><thead><tr><th>feature_name</th><th>applicability</th><th>raw_value</th><th>numeric</th><th>unit</th><th>≈</th><th>conf.</th><th>evidence</th></tr></thead><tbody>${rows}</tbody></table></div></details>`;
    });
  }

  const pickEvenly = (arr, n) => (arr.length <= n ? arr : Array.from({ length: n }, (_, i) => arr[Math.round((i * (arr.length - 1)) / (n - 1))]));
  const tickStep = (d) => (d <= 12 ? 1 : d <= 30 ? 5 : 10);
  function axisHTML(d) {
    const st = tickStep(d), out = [];
    for (let t = 0; t <= d + 1e-6; t += st) out.push(`<span style="left:${((t / d) * 100).toFixed(2)}%">${t}s</span>`);
    return `<div class="axis" aria-hidden="true">${out.join("")}</div>`;
  }
  function svgAxis(d, y, W) {
    const st = tickStep(d), out = [];
    for (let t = 0; t <= d + 1e-6; t += st) { const x = (t / d) * W; out.push(`<line x1="${x}" x2="${x}" y1="${y - 4}" y2="${y}" stroke="#2E3F62"/><text x="${Math.min(W - 14, x + 2)}" y="${y + 14}">${t}s</text>`); }
    return out.join("");
  }
  const okMark = (ok) => (ok == null ? "" : ok ? ' <span class="verdict match">✓</span>' : ' <span class="verdict mismatch">✗</span>');
  const fnum = (v, d = 1) => (v == null ? "–" : Number(v).toFixed(d));

  function shotsStage() {
    return stageBody("shots", "Shot detection (measure-v2)", (s) => {
      const d = s.duration_s, pct = (t) => ((t / d) * 100).toFixed(2) + "%";
      const hard = s.transitions.filter((b) => b.kind === "cut").length, grad = s.transitions.length - hard;
      const strip = pickEvenly(s.strip || [], 24);
      const m = s.model;
      const agree = m && s.measured_s_per_shot != null ? Math.abs(m.s_per_shot - s.measured_s_per_shot) <= 1.5 : null;
      return stHead("shots", "Shot detection (measure-v2)", `${s.n_shots} shots → ${fnum(s.measured_s_per_shot, 2)} s per shot`, s.caption)
        + factGrid([["Measured", `${s.n_shots} shots · ${fnum(s.measured_s_per_shot, 2)} s/shot`, "measured"],
          ["Model estimate ≈", m ? `${fnum(m.s_per_shot, 2)} s/shot (≈ ${fnum(m.implied_shots)} shots)${okMark(agree)}` : "waiting for the model", "model"],
          ["Boundaries", `${hard} hard cut${hard === 1 ? "" : "s"} · ${grad} gradual`], ["Tolerance", "±1.5 s/shot"]])
        + `<div class="strip" role="img" aria-label="Filmstrip with ${s.transitions.length} detected boundaries">${strip.map((f) => `<img src="${assetUrl(f.asset)}" alt="" loading="lazy">`).join("")}
          ${s.transitions.map((b) => `<i class="bnd ${b.kind === "cut" ? "cut" : "gradual"}" style="left:${pct(b.t)}" title="${esc(b.kind)} at ${b.t} s"></i>`).join("")}</div>${axisHTML(d)}
        <p class="note small"><span class="legend-i" style="background:var(--accent)"></span>hard cut <span class="legend-i" style="background:var(--amber)"></span>gradual transition (dissolve / fade / wipe / animated) ·
          ${s.params.fps} fps, ${s.params.size.join("×")} px, min shot ${s.params.min_shot_s} s${m && m.evidence ? ` · model: “${esc(m.evidence)}”` : ""}</p>
        <div class="shots">${s.shots.map((x) => `<figure><img src="${x.asset ? assetUrl(x.asset) : ""}" alt="Shot ${x.i}" loading="lazy"><figcaption>#${x.i} ${x.start.toFixed(1)}–${x.end.toFixed(1)} s (${x.length.toFixed(1)} s)</figcaption></figure>`).join("")}</div>`;
    });
  }

  function audioStage() {
    return stageBody("audio", "Audio: loudness, tempo, speech", (s) => {
      const d = (S.stages.input && S.stages.input.duration_s) || (s.envelope.length ? s.envelope[s.envelope.length - 1][0] : 1);
      const W = 1000, top = 34, h = 150, ydb = (db) => top + (Math.min(0, Math.max(-80, db)) / -80) * h, xs = (t) => (t / d) * W;
      const p = s.profile || {};
      const me = s.measured_acoustic_energy, mo = s.model_acoustic_energy, ms = s.measured_speech_rate, mos = s.model_speech_rate;
      const jb = (r) => { try { return JSON.parse((r && r.raw_value) || "{}"); } catch (_) { return {}; } };
      const mBpm = jb(mo).bpm, eBpm = jb(me).bpm;
      const viaTools = (r) => Boolean(r && r.filled_by === "tools");  // hybrid frames mode: the fingerprint copied the tools
      let svg = `<svg class="chart" viewBox="0 0 ${W} 250" role="img" aria-label="Loudness envelope, beats and speech over time">`;
      svg += `<text x="4" y="14">beats</text><text x="4" y="${top + h + 30}">speech</text>`;
      [[-40, "−40 dBFS = energy 0"], [-24, "−24 dBFS = 0.5"], [-8, "−8 dBFS = energy 1"]].forEach(([db, lab]) => {
        svg += `<line x1="0" x2="${W}" y1="${ydb(db)}" y2="${ydb(db)}" stroke="#2E3F62" stroke-dasharray="4 4"/><text x="${W - 170}" y="${ydb(db) - 4}">${lab}</text>`; });
      if (s.envelope.length) {
        const pts = s.envelope.map(([t, db]) => `${xs(t).toFixed(1)},${ydb(db).toFixed(1)}`).join(" L");
        svg += `<path d="M0,${ydb(-80)} L${pts} L${W},${ydb(-80)} Z" fill="rgba(43,212,197,.18)" stroke="#2BD4C5" stroke-width="1.2"/>`;
      }
      if (p.rms_dbfs != null && Number.isFinite(p.rms_dbfs)) svg += `<line x1="0" x2="${W}" y1="${ydb(p.rms_dbfs)}" y2="${ydb(p.rms_dbfs)}" stroke="#FF5A47" stroke-width="1.5"/><text class="lbl" x="6" y="${ydb(p.rms_dbfs) - 5}">RMS ${p.rms_dbfs.toFixed(1)} dBFS → energy ${fnum(p.energy, 2)}</text>`;
      (s.beats || []).forEach((b) => { svg += `<line x1="${xs(b)}" x2="${xs(b)}" y1="18" y2="28" stroke="#F7B538" stroke-width="2"/>`; });
      ((s.speech && s.speech.segments) || []).forEach((g) => { svg += `<rect x="${xs(g.start)}" y="${top + h + 18}" width="${Math.max(2, xs(g.end) - xs(g.start))}" height="16" rx="3" fill="rgba(183,148,246,.55)"><title>${esc(g.start)}–${esc(g.end)} s: ${esc(g.text)}</title></rect>`; });
      svg += svgAxis(d, 232, W) + "</svg>";
      const sp = s.speech;
      return stHead("audio", "Audio: loudness, tempo, speech", s.has_audio ? `energy ${fnum(p.energy, 2)} · ${p.bpm ? fnum(p.bpm, 0) + " BPM" : "no clear beat"}${ms && ms.numeric_value ? ` · ${fnum(ms.numeric_value, 0)} words/min` : ""}` : "No audio track", s.caption)
        + factGrid([["Energy (measured)", fnum(p.energy, 2), "measured"], ["Energy ≈ (model)", viaTools(mo) ? "from the tools (frames mode)" : mo ? fnum(mo.numeric_value, 2) + okMark(me && mo.numeric_value != null ? Math.abs(mo.numeric_value - me.numeric_value) <= 0.25 : null) : "–", "model"],
          ["Tempo (measured)", p.bpm ? `${fnum(p.bpm, 1)} BPM` : "no clear beat", "measured"], ["Tempo ≈ (model)", viaTools(mo) ? "from the tools (frames mode)" : mBpm != null ? `${fnum(mBpm, 0)} BPM` + okMark(eBpm != null ? Math.abs(mBpm - eBpm) <= 10 : null) : "none", "model"],
          ["Pulse clarity", p.pulse_clarity != null ? `${fnum(p.pulse_clarity, 2)}${p.pulse_band ? " (" + esc(p.pulse_band) + " band)" : ""} · confidence ${me && me.confidence != null ? fnum(me.confidence, 2) : "–"}` : null],
          ["Speech rate (measured)", ms ? (ms.numeric_value != null ? `${fnum(ms.numeric_value, 0)} wpm` : "no speech") : "not measured", "measured"], ["Speech rate ≈ (model)", viaTools(mos) ? "from the tools (frames mode)" : mos ? (mos.numeric_value != null ? `${fnum(mos.numeric_value, 0)} wpm` : esc(mos.applicability)) + okMark(ms && mos && ms.numeric_value != null && mos.numeric_value != null ? Math.abs(ms.numeric_value - mos.numeric_value) <= 25 : null) : "–", "model"]])
        + (s.has_audio ? svg : "") + `<p class="note small"><span class="legend-i" style="background:#2BD4C5"></span>RMS loudness per 50 ms (dBFS) <span class="legend-i" style="background:#FF5A47"></span>overall RMS
          ${s.beats ? `<span class="legend-i" style="background:#F7B538"></span>${s.beats.length} beat positions (librosa)` : ""} <span class="legend-i" style="background:rgba(183,148,246,.8)"></span>speech segments (faster-whisper)</p>`
        + (sp && sp.text ? `<div class="transcript"><b>Transcript</b> (${esc(sp.language || "?")}, ${sp.word_count} words in ${fnum(sp.speech_s)} s of speech · ${esc(sp.model || "")}): “${esc(sp.text)}”</div>` : "");
    });
  }

  function shareBar(shares, colors) {
    return `<div class="sharebar" role="img" aria-label="${esc(Object.entries(shares).map(([k, v]) => `${k} ${Math.round(v * 100)}%`).join(", "))}">${Object.entries(shares).map(([k, v]) => `<i style="width:${(v * 100).toFixed(1)}%;background:${colors[k]}" title="${esc(k)} ${Math.round(v * 100)}%"></i>`).join("")}</div>
      <p class="note small">${Object.entries(shares).map(([k, v]) => `<span class="legend-i" style="background:${colors[k]}"></span>${esc(k)} ${Math.round(v * 100)}%`).join(" &nbsp; ")}</p>`;
  }

  function colourStage() {
    return stageBody("colour", "Colour tone (HSV pixel classes)", (s) => {
      const st = s.stats || {};
      const head = stHead("colour", "Colour tone (HSV pixel classes)", `measured tone: ${esc(pretty(s.label) || "–")}${st.reason ? ` — ${esc(st.reason)}` : ""}`, s.caption);
      const rules = `<details class="box" data-key="colour-rules"><summary>The rules</summary><ul>${s.rules.map((r) => `<li class="note">${esc(r)}</li>`).join("")}</ul></details>`;
      if (s.per_frame) {
        const W = 1000, H = 120, k = s.per_frame.length, bw = W / k;
        let svg = `<svg class="chart" viewBox="0 0 ${W} ${H + 24}" role="img" aria-label="Pixel class shares per sampled frame">`;
        s.per_frame.forEach((f, i) => { let y = 0; s.classes.forEach((c) => { const hh = f[c] * H; if (hh > 0) svg += `<rect x="${i * bw + 1}" y="${y}" width="${bw - 2}" height="${hh}" fill="${s.class_colors[c]}"><title>t=${f.t}s ${c} ${Math.round(f[c] * 100)}%</title></rect>`; y += hh; }); });
        svg += `<text x="4" y="${H + 16}">frame 1 (t=${s.per_frame[0].t}s)</text><text x="${W - 150}" y="${H + 16}">frame ${k} (t=${s.per_frame[k - 1].t}s)</text></svg>`;
        return head + `<div class="fig"><img src="${assetUrl("colour_strip")}" alt="Sampled frames and their pixel-class maps" style="max-height:none;width:100%"><div class="cap2"><b>Top:</b> the ${s.n_frames} frames measure sampled · <b>bottom:</b> each pixel's class</div></div>
          <h3 class="kicker" style="margin:12px 0 6px">Class shares per frame</h3>${svg}<h3 class="kicker" style="margin:12px 0 6px">Pooled over all frames → rules → tone</h3>${shareBar(s.shares, s.class_colors)}${rules}`;
      }
      return head + `<div class="two"><div class="fig"><img src="${assetUrl("colour_input")}" alt="Image as measured (96×96)"><div class="cap2"><b>What measure sees:</b> ${s.size}×${s.size} px</div></div>
        <div class="fig"><img class="classmap" src="${assetUrl("colour_map")}" alt="Pixel class map"><div class="cap2"><b>Pixel classes</b> (one per pixel)</div></div></div>
        <h3 class="kicker" style="margin:12px 0 6px">Class shares → rules → tone</h3>${shareBar(s.shares, s.class_colors)}${rules}`;
    });
  }

  function timelineStage() {
    return stageBody("timeline", "Model timeline vs measured", (s) => {
      const d = s.duration_s, W = 1000, xs = (t) => Math.max(0, Math.min(W, (t / d) * W));
      const lanes = [["hook (first 3 s)", 30], ["model events ≈", 72], ["measured shots", 114], ["measured speech", 156]];
      let svg = `<svg class="chart" viewBox="0 0 ${W} 210" role="img" aria-label="Model estimates and measured events on one time axis">`;
      lanes.forEach(([lab, y]) => { svg += `<line x1="0" x2="${W}" y1="${y + 10}" y2="${y + 10}" stroke="#16223D"/><text x="4" y="${y - 6}">${lab}</text>`; });
      const hk = s.hook;
      svg += `<rect x="0" y="30" width="${xs(hk.window[1])}" height="20" rx="3" fill="rgba(247,181,56,.35)"/><text class="lbl" x="${xs(hk.window[1]) + 6}" y="45">${esc(pretty(hk.raw) || "–")}</text>`;
      s.events.forEach((e, i) => {
        if (e.applicability !== "applicable" || e.value == null) { svg += `<text x="${260 + i * 260}" y="88">${esc(e.label)}: ${esc(pretty(e.applicability))}</text>`; return; }
        const x = xs(e.value);
        svg += `<path d="M${x},74 l7,8 l-7,8 l-7,-8 Z" fill="#B794F6"><title>${esc(e.label)} ≈ ${e.value} s (confidence ${e.confidence ?? "–"})</title></path><text class="lbl" x="${Math.min(W - 200, x + 10)}" y="${88 + i * 0}">${esc(e.label.replace(" Timestamp", ""))} ≈ ${e.value}s</text>`;
      });
      s.boundaries.forEach((b) => { svg += `<line x1="${xs(b.t)}" x2="${xs(b.t)}" y1="114" y2="134" stroke="${b.kind === "cut" ? "#FF3621" : "#F7B538"}" stroke-width="3"/>`; });
      s.speech.forEach((g) => { svg += `<rect x="${xs(g.start)}" y="156" width="${Math.max(2, xs(g.end) - xs(g.start))}" height="20" rx="3" fill="rgba(183,148,246,.55)"><title>${esc(g.text)}</title></rect>`; });
      svg += svgAxis(d, 192, W) + "</svg>";
      const shares = s.shares.map((x) => `<div class="drv" style="grid-template-columns:minmax(0,1fr) 3fr 64px"><span class="name">${esc(x.label)}</span>
        <span class="bar" style="height:10px"><i style="width:${x.value != null ? Math.min(100, x.value) : 0}%;background:var(--violet)"></i></span><span class="val">${x.applicability === "applicable" && x.value != null ? "≈" + fnum(x.value, 0) + "%" : esc(pretty(x.applicability || "–"))}</span></div>`).join("");
      const sc = s.scene_cut;
      return stHead("timeline", "Model timeline vs measured", `hook: ${esc(pretty(hk.raw) || "–")} · ${s.boundaries.length + 1} measured shots vs model ≈ ${sc.value != null ? fnum(d / sc.value) : "–"}`, s.caption)
        + svg + `<h3 class="kicker" style="margin:12px 0 6px">Shares of runtime (model estimates ≈ — no measured reference yet)</h3><div class="drivers">${shares}</div>`;
    });
  }

  const STAGE_FN = { input: inputStage, model_input: modelInputStage, request: requestStage, response: responseStage,
    shots: shotsStage, audio: audioStage, colour: colourStage, timeline: timelineStage };
  const HOOD_STAGE = new Set(["request", "response"]);   // these render only inside "Under the hood"
  function renderStages(mediaType) {
    (STAGE_ORDER[mediaType] || STAGE_ORDER.image).forEach((k) => {
      if (STAGE_FN[k]) setSection(`${HOOD_STAGE.has(k) ? "hd" : "sl"}-${k}`, STAGE_FN[k]());
    });
    tickClocks();
  }

  // -- Ask Genie about this ad --------------------------------------------------------------------------
  /** Minimal, safe Markdown (input is escaped first): headings, bold/italic/code, lists, tables, paragraphs. */
  function md(src) {
    const lines = esc(src || "").split(/\r?\n/);
    const inline = (s) => s.replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/(^|[^*\w])\*([^*\s][^*]*?)\*(?!\*)/g, "$1<em>$2</em>");
    const isTable = (l) => /^\s*\|.*\|\s*$/.test(l);
    const cells = (r) => r.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
    let html = "", i = 0;
    while (i < lines.length) {
      const l = lines[i];
      if (isTable(l)) {
        const rows = [];
        while (i < lines.length && isTable(lines[i])) rows.push(lines[i++]);
        const body = rows.filter((r) => !/^\s*\|?[\s:|-]+\|?\s*$/.test(r));
        if (body.length) html += `<div class="tbl-wrap"><table><thead><tr>${cells(body[0]).map((c) => `<th>${inline(c)}</th>`).join("")}</tr></thead><tbody>${body.slice(1).map((r) => `<tr>${cells(r).map((c) => `<td>${inline(c)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
        continue;
      }
      if (/^#{1,4}\s/.test(l)) { const n = l.match(/^#+/)[0].length; html += `<h${n + 2}>${inline(l.replace(/^#+\s*/, ""))}</h${n + 2}>`; i++; continue; }
      if (/^\s*[-*•]\s+/.test(l)) { html += "<ul>"; while (i < lines.length && /^\s*[-*•]\s+/.test(lines[i])) html += `<li>${inline(lines[i++].replace(/^\s*[-*•]\s+/, ""))}</li>`; html += "</ul>"; continue; }
      if (/^\s*\d+[.)]\s+/.test(l)) { html += "<ol>"; while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) html += `<li>${inline(lines[i++].replace(/^\s*\d+[.)]\s+/, ""))}</li>`; html += "</ol>"; continue; }
      if (!l.trim() || /^\s*(-{3,}|\*{3,})\s*$/.test(l)) { i++; continue; }
      const para = [];
      while (i < lines.length && lines[i].trim() && !/^(\s*[-*•]\s+|\s*\d+[.)]\s+|#{1,4}\s)/.test(lines[i]) && !isTable(lines[i])) para.push(lines[i++]);
      html += `<p>${inline(para.join(" "))}</p>`;
    }
    return html;
  }

  function genieSection(enabled) {
    const sp = (S.meta && S.meta.config && S.meta.config.genie_space_id) || "";
    return `<header>${subHead("genie", "Ask Genie about this ad")}<h2 id="h-pl">Ask Genie about this ad</h2>${AI()}</header>
      <p class="note">Sends this creative's banded feature levels and the app's top audiences as context in front of your question to the
        Genie space${sp ? ` <code>${esc(sp)}</code>` : ""} (curated tables, metric views and three UC functions over the demo data). Answers
        typically take 10–30 s.</p>
      <form id="genie-form">
        <label for="pq" class="kicker">Question</label>
        <textarea id="pq" name="q" rows="2" ${enabled ? "" : "disabled"}>${esc(DEFAULT_Q)}</textarea>
        <div class="row"><button class="btn btn-primary" type="submit" ${enabled ? "" : "disabled"}>Ask Genie</button>
          <span class="note small">${enabled ? "Runs as the app's service principal; read-only and recommend-only." : "Available once the fingerprint and insights are ready."}</span></div>
      </form>
      <div id="genie-out" aria-live="polite"></div>`;
  }

  function renderGenieOut() {
    updateMap();
    const out = $("#genie-out"), p = S.genie;
    if (!out) return;
    if (!p) { out.innerHTML = ""; return; }
    if (p.error && !p.job) { out.innerHTML = alertBox("Could not ask Genie", p.error); return; }
    const j = p.job;
    if (!j || j.status === "running") {
      out.innerHTML = `<div class="answer"><div class="answer-meta">${ICON.running}<span>Asking Genie…</span>
        <b data-started="${esc(p.startedIso)}">…</b></div>${skLines(4)}</div>`;
      tickClocks();
      return;
    }
    if (j.status === "error") { out.innerHTML = alertBox(`Genie did not answer (${fmt.secs(j.elapsed_s)})`, j.error); return; }
    const cols = j.columns || [], rows = (j.rows || []).slice(0, 25);
    const table = cols.length && rows.length ? `<div class="tbl-wrap"><table><thead><tr>${cols.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead>
      <tbody>${rows.map((r) => `<tr>${r.map((v) => `<td>${esc(v)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>` : "";
    out.innerHTML = `<div class="answer"><div class="answer-meta">${AI("AI-generated — verify")}<span>answered in <b>${fmt.secs(j.elapsed_s)}</b></span><span>by Genie</span></div>
      ${j.text ? `<div class="md">${md(j.text)}</div>` : '<p class="note">The answer is in the table below.</p>'}
      ${j.text && j.text_source === "app" ? '<p class="note small">Genie answered with a governed function; this summary was written by the app from its result.</p>' : ""}
      ${table}
      ${j.sql ? `<details class="tool" data-key="pl-sql"><summary>How it was produced: the SQL Genie ran</summary><pre>${esc(j.sql)}</pre></details>` : ""}
      ${j.message ? `<details class="tool" data-key="pl-prompt"><summary>Context sent to Genie</summary><pre>${esc(j.message)}</pre></details>` : ""}
      <p class="note small">AI-generated from simulated campaign data: verify before acting. Associations, not causal effects.</p></div>`;
  }

  async function askGenie(question) {
    const ctx = S.page.mode === "run" ? { run_id: S.page.id } : { creative_id: S.page.id };
    S.genie = { startedIso: new Date(Date.now() + S.clockOffset).toISOString(), job: null };
    renderGenieOut();
    const btn = $("#genie-form button");
    if (btn) btn.disabled = true;
    try {
      const { job_id } = await postJSON("api/ask", { question, ...ctx });
      const poll = async () => {
        try {
          const job = await api(`api/ask/${job_id}`);
          if (!S.genie) return;
          S.genie.job = job;
          renderGenieOut();
          if (job.status === "running") later(poll, 1500); else if (btn) btn.disabled = false;
        } catch (e) { if (S.genie) { S.genie.error = e.message; S.genie.job = null; } renderGenieOut(); if (btn) btn.disabled = false; }
      };
      poll();
    } catch (e) {
      S.genie = { error: e.message };
      renderGenieOut();
      if (btn) btn.disabled = false;
    }
  }

  // ------------------------------------------------------------------------------------------
  // chapters: one frame for every creative page (header, summary, visuals, result, drawer)
  // ------------------------------------------------------------------------------------------
  const CH_LINE = {
    asset: `ffmpeg reads the format, size, length and audio track. Nothing has been interpreted yet.`,
    read: `One request sends the whole ad, with its sound, to a ${T("llm", "multimodal LLM")} through Unity Gateway. It answers with 18 typed features, each with a ${T("confidence", "confidence")} and ${T("evidence", "evidence")}.`,
    measure: `At the same time, deterministic tools measure what can be measured from the same file without asking a model: cuts, colour, loudness, tempo and speech.`,
    compare: `The two readings meet. A feature with a ${T("reference-label", "reference")} gets a verdict; a feature without one is listed, not scored. Labels from people join here.`,
    fit: `Which audience segments go with this creative's features in the ${T("simulated", "SIMULATED")} campaign data. It shows the method on planted effects, not a result about real ads.`,
    ask: `An ${T("agent", "LLM agent")} chooses tools, the tools compute from the tables, and the answer carries their evidence and caveats. It recommends; it changes nothing.`,
  };
  const CH_LINE_IMAGE = {
    asset: `Pillow reads the format, size and colour mode of the still image. Nothing has been interpreted yet.`,
    read: `One request sends the image to a ${T("llm", "multimodal LLM")} through Unity Gateway. It answers with 18 typed features; the 6 that need time or sound are ${T("not-applicable", "not applicable")} for an image, never zero.`,
    measure: `At the same time, deterministic code measures what can be measured from the same file without asking a model: for an image, only the colour tone.`,
  };
  const CH_SLOTS = { asset: ["input"], read: ["model_input", "fingerprint"], measure: ["shots", "audio", "colour"],
    compare: ["timeline", "sources", "evaluation"], fit: ["insights"], ask: ["genie"] };
  const CH_HOOD_SLOTS = { read: ["request", "response"] };
  const VIDEO_ONLY = new Set(["shots", "audio", "timeline"]);
  const IMG_NOTE = {
    measure: "An image has no sound and no shots: shots and audio are not applicable (never zero). Only colour is measured.",
    compare: "An image has no timeline: the comparison is per feature.",
  };
  const alg = (name) => { const a = E.ALGORITHMS.find((x) => x.name === name); return a ? a.code : ""; };
  const mdl = (name) => { const m = E.MODELS.find((x) => x.name === name); return m ? m.code : ""; };
  const CODE_PTR = {
    asset: [["ffmpeg probe and transcode", "src/webapp/media.py"], ["stage visual", "src/webapp/stages.py · input_stage"]],
    read: [["model call", mdl("Gemini 4 Carbon")], ["prompt and messages", "fingerprint.build_messages"], ["parse and rows", "fingerprint.parse_response · to_rows · taxonomy.FINGERPRINT_DDL"]],
    measure: [["shot detector", alg("measure-v2 shot detector")], ["colour", alg("HSV colour classes + rules")], ["loudness and tempo", `${alg("RMS loudness")} · ${alg("Beat tracking")}`], ["speech to text", mdl("faster-whisper base")]],
    compare: [["evaluation", alg("Evaluation")], ["comparison view", "results.evaluation_view"]],
    fit: [["ridge per segment", mdl("Ridge regression per segment")], ["lift and z-scores", alg("Lift and z-scores")]],
    ask: [["Genie space", mdl("Genie")], ["ad context", "results.ask_context"]],
  };

  function legendHTML() {
    return `<div class="eng-legend" role="group" aria-label="Engine legend">${Object.keys(E.ENGINES).map((k) => `<span class="leg">${E.pill(k)}<span>${esc(E.ENGINES[k].long)}</span></span>`).join("")}</div>`;
  }

  const HOOD_LABEL = {
    asset: "probe output · code",
    read: "request · prompt · raw answer · rows · code",
    measure: "parameters · per-tool output · code",
    compare: "comparison rows · tolerances · code",
    fit: "ridge coefficients · ranking · code",
    ask: "tool calls · code",
  };
  function chapterHTML(ch, isVideo) {
    const slots = (CH_SLOTS[ch.key] || []).filter((k) => isVideo || !VIDEO_ONLY.has(k));
    const stages = ch.stages.filter((k) => isVideo || !VIDEO_ONLY.has(k));
    const items = stages.flatMap((k) => (E.STAGE_ENGINE[k] || []).filter((x) => !(S.c && S.c.media_type === "image" && x.e === "ml" && k === "audio")).map((x) => `<div class="eng-item">${E.pill(x.e)}<span class="who">${esc(S.c && S.c.media_type === "image" && x.whoImage || x.who)}</span><span class="does">${esc(S.c && S.c.media_type === "image" && x.doesImage || x.does)}</span></div>`)).join("");
    const parent = ch.parallel ? CHAPTERS.find((c) => c.key === ch.parallel) : null;
    const par = parent ? `<span class="parallel">runs in parallel with ${parent.n} · ${esc(parent.title)}</span>` : "";
    const pills = ch.engines.map((k) => E.pill(k)).join(" ");
    const hood = (CH_HOOD_SLOTS[ch.key] || []).map((k) => `<div class="slot" id="hd-${k}"></div>`).join("");
    const code = (CODE_PTR[ch.key] || []).filter((p) => p[1]);
    const codeHTML = code.length ? `<div class="code-ptr"><div class="kicker">Code pointers</div><ul>${code.map(([k, v]) => `<li>${esc(k)}: <code>${esc(v)}</code></li>`).join("")}</ul></div>` : "";
    return `<section class="panel chapter" id="ch-${ch.key}" data-ch="${ch.key}" tabindex="-1" aria-labelledby="h-ch-${ch.key}">
      <header class="chapter-h"><span class="ch-n">${ch.n === 6 ? "Optional · chapter 6" : `Chapter ${ch.n}`}</span><h2 id="h-ch-${ch.key}">${esc(ch.title)}</h2>
        <span class="ch-pills">${pills}</span>${par}</header>
      <p class="chapter-q">${esc(ch.q)}</p>
      <p class="ch-line">${(S.c && S.c.media_type === "image" && CH_LINE_IMAGE[ch.key]) || CH_LINE[ch.key]}</p>
      <div class="ch-result" id="res-${ch.key}"></div>
      ${!isVideo && IMG_NOTE[ch.key] ? `<p class="note small img-note">${esc(IMG_NOTE[ch.key])}</p>` : ""}
      ${slots.map((k) => `<div class="slot" id="sl-${k}"></div>`).join("")}
      ${items ? `<div class="eng-items" aria-label="Engines in this chapter">${items}</div>` : ""}
      <p class="writes">${ch.writes.length ? "Writes: " + ch.writes.map((w) => `<code>${esc(w)}</code>`).join(" · ") : "Writes nothing: it reads the tables and the answer is shown here."}</p>
      <div class="dblinks" id="dbl-${ch.key}"></div>
      <details class="hood" data-key="hood-${ch.key}"><summary>Under the hood: ${esc(HOOD_LABEL[ch.key])}</summary>
        <div class="hood-body">${hood}${codeHTML || '<p class="note small">No code pointers for this chapter.</p>'}</div></details>
    </section>`;
  }

  function finaleHTML(id) {
    const img = tourId("image"), vid = tourId("video");
    const offers = [
      img && { id: img, head: `${img} · an image`, body: "Colour only. 6 features are not applicable to an image, and they show as not applicable, never as zero." },
      vid && { id: vid, head: `${vid} · a video with sound`, body: "Shots, loudness, tempo and speech are measured next to the model, in parallel." },
    ].filter((o) => o && o.id !== id);
    return `<section class="panel finale" id="finale" aria-labelledby="fin-h" hidden>
      <div class="kicker">Finale</div><h2 id="fin-h">The same flow on another kind of creative</h2>
      <p class="note">You have seen one pipeline: an LLM reads the ad while tools measure it, the two readings are compared, and audience fit is scored on simulated data.</p>
      <div class="fin-cards">${offers.map((o) => `<a class="fin-card" href="#/tour/${o.id}"><b>${esc(o.head)}</b><span>${esc(o.body)}</span><span class="fin-go">Take the tour →</span></a>`).join("")}</div>
      <p class="note small">Both creatives are openly licensed and in the library. Re-running one live costs one model call.</p>
    </section>`;
  }

  function tourBarHTML(id) {
    return `<nav class="tour" aria-label="Tour of the flow">
      <p class="tour-say" id="tour-say"></p>
      <div class="tour-top">
        <span class="tour-count" id="tour-count" aria-live="polite"></span>
        <ol class="tour-steps">${CHAPTERS.map((ch) => `<li><button type="button" data-action="tour-go" data-key="${ch.key}" aria-label="Chapter ${ch.n}: ${esc(ch.title)}" title="${esc(ch.title)}">${ch.n}</button></li>`).join("")}</ol>
        <span class="note small">← → to move · 1 to 6 to jump</span>
      </div>
      <div class="tour-progress" aria-hidden="true"><i id="tour-bar"></i></div>
      <div class="tour-nav">
        <button type="button" class="btn" data-action="tour-prev" id="tour-prev" aria-keyshortcuts="ArrowLeft">← Back</button>
        <button type="button" class="btn btn-primary" data-action="tour-next" id="tour-next" aria-keyshortcuts="ArrowRight">Next →</button>
        <button type="button" class="btn" data-action="rerun" data-id="${esc(id)}">Re-run live</button>${promptPickerHTML()}
      </div>
    </nav>`;
  }

  /** Build the page skeleton once per creative; the content of each slot is filled by refresh(). */
  function mountCreative() {
    const { mode, id } = S.page, isVideo = S.c.media_type === "video";
    S.sections = {};
    if (mode !== "run") loadPrompts();  // fills the prompt picker next to "Re-run live" when it arrives
    main.innerHTML = `<div class="page cp" id="cp">
      <aside class="panel media-pane" aria-label="Creative">
        <div class="preview" id="preview"></div>
        <dl class="facts" id="facts"></dl>
        <div class="actions" id="actions"></div>
      </aside>
      <div class="cp-main">
        <div class="title-row"><h1 id="title" tabindex="-1"></h1><span id="title-badges"></span></div>
        <div class="subtitle" id="subtitle"></div>
        <div id="sl-note"></div>
        ${mode === "tour" ? tourBarHTML(id) : ""}
        <div class="fm-sticky" id="fm-sticky"><div class="fm-wrap" id="fm"></div></div>
        <div id="sl-steps"></div>
        <div id="sl-receipt"></div>
        ${legendHTML()}
        <div id="chapters">${CHAPTERS.map((ch) => chapterHTML(ch, isVideo)).join("")}${finaleHTML(id)}</div>
      </div></div>`;
    if (!S.library) {  // the finale's "other kind" offers come from the library: fill them once it is loaded
      ensureLibrary().then(() => {
        const cards = document.querySelector("#finale .fin-cards"), fresh = document.createElement("div");
        fresh.innerHTML = finaleHTML(id);
        const next = fresh.querySelector(".fin-cards");
        if (cards && next) cards.replaceWith(next);
      });
    }
  }

  // -- the flow map: status from the stored view (library) or the run's steps (live) -----------
  const FM_STATUS = { pending: "idle", queued: "queued", running: "running", done: "done", failed: "failed", skipped: "skipped" };
  const STEP_OF_CHAPTER = { asset: "store", read: "fingerprint", measure: "measure", compare: "evaluate", fit: "insights" };
  function mapState() {
    const v = S.v || {}, status = {}, timings = {};
    if (S.page.mode === "run" && S.steps) {
      Object.entries(STEP_OF_CHAPTER).forEach(([ch, sk]) => {
        const s = S.steps[sk];
        status[ch] = FM_STATUS[s.status] || "idle";
        if (s.elapsed_s != null && s.status !== "skipped") timings[ch] = fmt.secs(s.elapsed_s);
      });
    } else {
      const rows = (v.evaluation && v.evaluation.rows) || [];
      status.asset = "stored";
      status.read = v.fingerprint ? "stored" : "skipped";
      status.measure = rows.some((r) => r.reference_source === "measured") ? "stored" : "idle";
      status.compare = rows.length ? "stored" : "skipped";
      status.fit = v.insights ? "stored" : "skipped";
    }
    const pj = S.genie && S.genie.job;
    status.ask = pj ? ({ running: "running", done: "done", error: "failed" }[pj.status] || "idle") : "idle";
    status.people = rowsHuman(v) ? "stored" : "idle";
    return { status, timings };
  }
  const rowsHuman = (v) => ((v.evaluation && v.evaluation.rows) || []).some((r) => r.reference_source === "human");

  function updateMap() {
    const el = $("#fm");
    if (!el || !S.c || !window.CI_FLOWMAP || !S.page) return;
    const { status, timings } = mapState();
    const sig = JSON.stringify([status, timings, S.c.media_type]);
    if (sig !== S.fmSig) {
      S.fmSig = sig;
      window.CI_FLOWMAP.render(el, { current: S.cur, status, timings, media: S.c.media_type, size: "full", peopleSelectable: true, onSelect: jump });
    }
    markCurrent();
  }

  function markCurrent() {
    document.querySelectorAll("#fm .fm-node").forEach((g) => {
      const on = g.dataset.key === S.cur;
      g.classList.toggle("cur", on);
      if (on) g.setAttribute("aria-current", "location"); else g.removeAttribute("aria-current");
    });
  }

  function setCurrent(key, writeHash) {
    if (!S.page) return;
    S.cur = key;
    markCurrent();
    if (writeHash) { const h = hashFor(key); if (location.hash !== h) history.replaceState(null, "", h); }
  }

  function jump(key) {
    if (!S.page) return;
    const ch = key === "people" ? "compare" : key;
    if (S.page.mode === "tour") return showChapter(ch);
    const el = $("#ch-" + ch);
    if (!el) return;
    el.scrollIntoView({ behavior: reducedMotion() ? "auto" : "smooth", block: "start" });
    setCurrent(ch, true);
  }

  // -- "you are here": the chapter nearest the top of the page, below the sticky map ------------
  function topbarH() { const t = document.querySelector(".topbar"); return t ? t.offsetHeight : 64; }
  function measureBand() {
    const fm = $("#fm-sticky"), cp = $("#cp");
    if (!fm || !cp) return 0;
    fm.style.top = topbarH() + "px";
    const band = fm.offsetHeight + topbarH();
    cp.style.setProperty("--fm-h", band + "px");
    return band;
  }
  function teardownSpy() { if (S.io) { S.io.disconnect(); S.io = null; } }
  function setupSpy() {
    teardownSpy();
    if (!S.page || S.page.mode === "tour" || !("IntersectionObserver" in window)) return;
    const band = measureBand();
    S.vis = new Set();
    S.io = new IntersectionObserver((entries) => {
      entries.forEach((e) => { const k = e.target.dataset.ch; if (e.isIntersecting) S.vis.add(k); else S.vis.delete(k); });
      const first = CH_KEYS.find((k) => S.vis.has(k));
      if (first && first !== S.cur) setCurrent(first, S.userScrolled);
    }, { rootMargin: `-${band + 8}px 0px -45% 0px`, threshold: 0 });
    document.querySelectorAll("#chapters > .chapter").forEach((el) => S.io.observe(el));
  }

  // -- tour: one chapter at a time -----------------------------------------------------------------
  function showChapter(key, opts = {}) {
    if (!S.page || !CH_KEYS.includes(key)) return;
    S.cur = key;
    document.querySelectorAll("#chapters > .chapter").forEach((el) => { el.hidden = el.dataset.ch !== key; });
    const fin = $("#finale");
    if (fin) fin.hidden = key !== CH_KEYS[CH_KEYS.length - 1];
    setCurrent(key, true);
    tourUpdate();
    if (opts.scroll !== false) {
      const box = $("#chapters");
      if (box) box.scrollIntoView({ behavior: reducedMotion() ? "auto" : "smooth", block: "start" });
    }
  }

  function tourUpdate() {
    if (!S.page || S.page.mode !== "tour") return;
    const i = CH_KEYS.indexOf(S.cur), ch = CHAPTERS[i];
    const count = $("#tour-count");
    if (count) count.textContent = `Chapter ${ch.n} of ${CHAPTERS.length} · ${ch.title}`;
    const bar = $("#tour-bar");
    if (bar) bar.style.width = `${((i + 1) / CHAPTERS.length) * 100}%`;
    const say = $("#tour-say");
    if (say) say.textContent = ch.tour;
    const prev = $("#tour-prev"), next = $("#tour-next");
    if (prev) prev.disabled = i === 0;
    if (next) next.disabled = i === CH_KEYS.length - 1;
    document.querySelectorAll('[data-action="tour-go"]').forEach((b) => {
      if (b.dataset.key === S.cur) b.setAttribute("aria-current", "step"); else b.removeAttribute("aria-current");
    });
  }

  function tourKeys(e) {
    if (!S.page || S.page.mode !== "tour" || e.altKey || e.ctrlKey || e.metaKey) return;
    const t = e.target;
    if (t && (/^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) || t.isContentEditable)) return;
    const i = CH_KEYS.indexOf(S.cur);
    if (e.key === "ArrowRight" && i < CH_KEYS.length - 1) { e.preventDefault(); showChapter(CH_KEYS[i + 1]); }
    else if (e.key === "ArrowLeft" && i > 0) { e.preventDefault(); showChapter(CH_KEYS[i - 1]); }
    else if (/^[1-6]$/.test(e.key)) { e.preventDefault(); showChapter(CH_KEYS[Number(e.key) - 1]); }
  }

  // -- "Open in Databricks": only the links that meta.links provides ---------------------------
  const LINK_KEYS = { workspace: "workspace", labeling: "labeling_session", mlflow: "mlflow_experiments", genie: "genie", dashboard: "dashboard", jobs: "jobs" };
  function linkOf(kind, arg) {
    const L = S.meta && S.meta.links;
    if (!L) return null;
    if (kind === "table" || kind === "volume") {
      const v = L[kind];
      if (typeof v === "function") return v(arg) || null;
      if (v && typeof v === "object") return v[arg] || null;
      if (typeof v === "string") return v.replace("{name}", arg).replace("{path}", arg);
      return null;
    }
    const v = L[LINK_KEYS[kind]];
    return typeof v === "string" && v ? v : null;
  }
  const LINKS = {
    asset: () => [["volume", S.c.volume_path, "Volume: the creative file"]],
    read: () => [["table", "creative_fingerprint", "Table: creative_fingerprint"], ["table", "fingerprint_runs", "Table: fingerprint_runs"]],
    measure: () => [["table", "creative_reference_labels", "Table: creative_reference_labels"]],
    compare: () => [["table", "fingerprint_eval", "Table: fingerprint_eval"], ["mlflow", null, "MLflow experiments"]],
    fit: () => [["table", "audience_feature_affinity", "Table: audience_feature_affinity"], ["table", "creative_segment_recommendations", "Table: creative_segment_recommendations"], ["dashboard", null, "Dashboard"], ["genie", null, "Genie space"]],
    ask: () => [["genie", null, "Genie space"]],
  };
  function linksHTML(key) {
    if (!S.c || !S.meta || !S.meta.links) return "";
    const out = (LINKS[key] ? LINKS[key]() : []).map(([kind, arg, label]) => {
      const href = arg === null && kind !== "table" && kind !== "volume" ? linkOf(kind) : (arg ? linkOf(kind, arg) : null);
      return href ? `<a class="dblink" href="${esc(href)}" target="_blank" rel="noopener">${esc(label)}</a>` : "";
    }).filter(Boolean);
    return out.length ? `<span class="kicker">Open in Databricks</span>${out.join("")}` : "";
  }

  // ------------------------------------------------------------------------------------------
  // one refresh: header, flow map, stage visuals, chapter results, receipt, links, glossary
  // ------------------------------------------------------------------------------------------
  function headerUpdate() {
    const { mode, id } = S.page, c = S.c, run = S.run;
    const url = mode === "run" && run.kind !== "library" ? run.preview_url : c.media_url;
    setSection("preview", previewHTML(c, url));
    $("#title").textContent = c.title || c.file_name || id;
    $("#title-badges").innerHTML = mode === "run"
      ? badge("b-live", "Live run") + " " + (run.kind === "library" ? badge("b-lib", `Library ${c.library_id} re-run`) : badge("b-neutral", "Upload"))
        + " " + promptBadge((run.view || {}).prompt, c.library_id || c.creative_id)
      : mode === "tour"
        ? badge("b-neutral", "Tour") + " " + badge("b-lib", "stored result · no model call")
        : badge("b-lib", "stored result · no model call");
    $("#subtitle").innerHTML = mode === "run"
      ? `${esc(c.media_type)} · ${run.kind === "library" ? "library creative re-run live" : "uploaded"} ${run.uploaded_by ? "by " + esc(run.uploaded_by) : ""}`
      : `${esc(c.brand || "")}${c.campaign_name ? " · " + esc(c.campaign_name) : ""} · ${esc(c.collection || "")}`;
    setSection("facts", factsHTML(c, run));
    setSection("actions", actionsHTML());
  }

  function actionsHTML() {
    const { mode, id } = S.page, c = S.c, run = S.run;
    if (mode === "run") return `${run.kind === "library" ? `<a class="btn" href="#/library/${esc(c.library_id)}">Stored results</a>` : ""}<a class="btn" href="#/">New run</a>`;
    if (mode === "tour") return `<a class="btn" href="#/library/${esc(id)}">Stored results page</a>`;
    return `<button class="btn btn-primary" type="button" data-action="rerun" data-id="${esc(id)}">Re-run live</button>${promptPickerHTML()}<a class="btn" href="#/">Back to library</a>`;
  }

  function noteHTML(v) {
    const tables = ["creative_fingerprint", "creative_reference_labels", "fingerprint_eval", "creative_segment_recommendations", "audience_feature_affinity"];
    const notes = (v.notes || []).length ? `<p class="note small">${esc(v.notes.join("; "))}</p>` : "";
    return `<div class="stored-line"><span class="chip stored-chip">stored result · no model call</span>
      <span class="note small">precomputed tables; stage visuals computed from the file and cached</span>
      <details class="hood" data-key="stored-tables"><summary>Tables read</summary><div class="hood-body"><ul class="tbl-list">${tables.map((t) => `<li><code>${t}</code></li>`).join("")}</ul>${notes}</div></details></div>`;
  }

  /** The one-line result of each chapter, from the data that is on the page. */
  function resultHTML(key) {
    const v = S.v || {}, c = S.c, st = S.steps, run = S.run, img = c.media_type !== "video";
    const pj = S.genie && S.genie.job;
    switch (key) {
      case "asset": {
        const inp = (S.stages || {}).input || {};
        const dur = c.duration_s || inp.duration_s;
        const bits = [img ? "Image" : "Video", c.width ? `${c.width}×${c.height} px` : null, dur ? `${Number(dur).toFixed(1)} s` : null,
          img ? null : (inp.has_audio != null ? (inp.has_audio ? "audio track" : "no audio track") : null), c.size_bytes ? fmt.mb(c.size_bytes) : null];
        return `<b>Result:</b> ${esc(bits.filter(Boolean).join(" · "))}`;
      }
      case "read": {
        const fr = (run && run.view && run.view.fingerprint_run) || null;
        if (v.fingerprint) {
          const n = v.fingerprint.counts;
          const tok = fr && fr.total_tokens != null ? ` · ${fmt.num(fr.total_tokens)} ${T("token", "tokens")}` : "";
          return `<b>Result:</b> ${n.applicable} applicable · ${n.not_applicable} not applicable · ${n.unknown} unknown · ${n.approximate} approximate estimates${tok}`;
        }
        if (st && st.fingerprint.status === "failed") return `<b>Result:</b> the model call failed (see the step above).`;
        if (st) return `<b>Result:</b> waiting for the model…`;
        return `<b>Result:</b> no stored fingerprint for this model: re-run live.`;
      }
      case "measure": {
        if (run) {
          const m = (v.measured && v.measured.rows) || [];
          if (m.length) return `<b>Result:</b> ${m.length} measured ${m.length === 1 ? "reference" : "references"} from this run: ${esc(m.map((r) => r.label.toLowerCase()).join(", "))}.${img ? " Shots and audio do not apply to an image (not applicable, not zero)." : ""}`;
          return `<b>Result:</b> ${st && st.measure.status === "failed" ? "measurement failed" : "measuring…"}`;
        }
        return `<b>Result:</b> ${img ? "Colour only. Shots and audio do not apply to an image (not applicable, not zero)." : "Shots, audio and speech are measured from the file on demand, then cached."}`;
      }
      case "compare": {
        const ev = v.evaluation;
        if (!ev) return `<b>Result:</b> waiting for both readings.`;
        return `<b>Result:</b> ${esc(ev.headline)} · ${ev.n_reference} of ${ev.n_features} features have a reference`;
      }
      case "fit": {
        const ins = v.insights;
        if (!ins) return `<b>Result:</b> ${st && st.insights && st.insights.status === "running" ? "scoring…" : "no segment could be scored yet."}`;
        const top = ins.kpis.filter((b) => b.segments.length).map((b) => `${b.label}: ${b.segments[0].segment_name}`);
        return `<b>Result (simulated):</b> ${top.length ? esc(top.join(" · ")) : "no segment could be scored"}`;
      }
      case "ask": {
        if (!pj) return `<b>Result:</b> not asked yet. Answers take 10–30 s.`;
        if (pj.status === "running") return `<b>Result:</b> asking…`;
        return pj.status === "done" ? `<b>Result:</b> answered in ${fmt.secs(pj.elapsed_s)}; verify before acting.` : `<b>Result:</b> Genie did not answer.`;
      }
      default: return "";
    }
  }

  function decorate() { if (window.CI_GLOSSARY && typeof window.CI_GLOSSARY.decorate === "function") window.CI_GLOSSARY.decorate(main); }

  function refresh() {
    if (!S.page || !S.c) return;
    const v = S.v || {}, run = S.run, mode = S.page.mode;
    const steps = run ? Object.fromEntries(run.steps.map((s) => [s.key, s])) : null;
    S.steps = steps;
    headerUpdate();
    setSection("sl-note", mode === "run" ? "" : noteHTML(v));
    if (run) {
      setSection("sl-steps", stepsHTML(run));
      setSection("sl-receipt", run.done ? receiptHTML(run, steps) : "");
    }
    renderStages(S.c.media_type);
    setSection("sl-fingerprint", fingerprintSection(v.fingerprint, steps ? steps.fingerprint
      : (v.fingerprint ? null : { status: "skipped", summary: "No stored fingerprint for this model: use Re-run live." })));
    setSection("sl-evaluation", evaluationSection(v.evaluation, steps ? { mode: "run", steps, measured: v.measured } : { mode: "library", transcript: v.transcript }));
    setSection("sl-sources", sourcesHTML(v.evaluation));
    setSection("sl-insights", insightsSection(v.insights, steps ? steps.insights : (v.insights ? null : { status: "skipped", summary: "No insights available." })));
    setSection("sl-genie", genieSection(!!(v.insights && v.insights.levels && v.insights.levels.length)));
    renderGenieOut();
    CH_KEYS.forEach((k) => { setSection(`res-${k}`, resultHTML(k)); setSection(`dbl-${k}`, linksHTML(k)); });
    updateMap();
    tourUpdate();
    decorate();
    applyPending();
  }

  // -- library (stored) and live run: the same page, different data ----------------------------
  async function pageCreative(mode, id, chapter) {
    const rt = RT;
    setNav(mode === "run" ? "runs" : "home");
    S.page = { mode, id, chapter: CH_KEYS.includes(chapter) ? chapter : null };
    S.cur = S.page.chapter || CH_KEYS[0];
    main.innerHTML = `<div class="sk sk-line" style="width:40%"></div><div class="sk sk-line" style="width:70%"></div>`;
    if (mode === "run") return pollRun(rt, id);
    let v;
    try { v = await api(`api/library/${encodeURIComponent(id)}`); } catch (e) {
      if (rt !== RT) return;
      main.innerHTML = alertBox(e.status === 404 ? `No library creative ${id}` : "Could not load this creative", e.message) + '<p><a class="btn" href="#/">← Back to the library</a></p>';
      return;
    }
    if (rt !== RT) return;
    S.v = v; S.c = v.creative;
    S.assetBase = `api/library/${encodeURIComponent(id)}/assets/`;
    S.mediaUrl = v.creative.media_url;
    mountCreative();
    refresh();
    afterMount();
    pollStages(rt, id);
  }

  /** Once per page: deep link to a chapter (or the tour's chapter), then the scroll-spy. */
  function afterMount() {
    if (S.page.mode === "tour") { showChapter(S.cur, { scroll: false }); measureBand(); return; }
    if (S.page.chapter) startPending(S.page.chapter);
    setupSpy();
  }

  // -- pending deep-link scroll: stage visuals arrive after the mount, so re-apply until the user scrolls
  function startPending(key) {
    S.pending = key; S.userScrolled = false;
    later(() => { S.pending = null; }, 6000);
    applyPending();
    const stop = () => { if (!S.pending) return; S.pending = null; S.userScrolled = true; };
    ["wheel", "touchstart", "keydown", "mousedown"].forEach((ev) => window.addEventListener(ev, stop, { once: true, passive: true }));
  }
  function applyPending() {
    if (!S.pending) return;
    const el = $("#ch-" + S.pending);
    if (el) el.scrollIntoView({ block: "start", behavior: "auto" });
  }
  // a user scroll is the only thing that writes the hash without a click
  window.addEventListener("scroll", () => {
    if (!S.page || S.pending || S.page.mode === "tour" || !S.io) return;
    if (S.userScrolled) setCurrent(S.cur, true);
  }, { passive: true });

  async function pollStages(rt, id) {
    try {
      const st = await api(`api/library/${encodeURIComponent(id)}/stages`);
      if (rt !== RT) return;
      S.libStages = st; S.stages = st.stages || {}; S.stageStatus = st.stage_status || {};
      refresh();
      if (st.status === "computing") later(() => pollStages(rt, id), 1200);
    } catch (e) {
      if (rt !== RT) return;
      S.libStages = { status: "failed", error: e.message };
      refresh();
    }
  }

  async function pollRun(rt, id) {
    let first = true, failures = 0;
    every(tickClocks, 500);
    const tick = async () => {
      if (rt !== RT) return;
      let run;
      try { run = await api(`api/runs/${encodeURIComponent(id)}`); failures = 0; } catch (e) {
        if (rt !== RT) return;
        if (e.status === 404) { main.innerHTML = alertBox("Run not found", e.message) + '<p><a class="btn" href="#/">← Start a new run</a></p>'; return; }
        failures += 1;
        const msg = alertBox(`Lost contact with the app (attempt ${failures}); retrying…`, e.message);
        const box = $("#sl-steps");
        if (box) box.innerHTML = msg; else main.innerHTML = msg;
        later(tick, Math.min(10000, 1000 * 2 ** failures));
        return;
      }
      if (rt !== RT) return;
      S.clockOffset = Date.parse(run.server_time) - Date.now() || 0;
      S.run = run; S.v = run.view || {}; S.c = run.creative;
      if (first) {
        S.assetBase = `api/runs/${encodeURIComponent(id)}/assets/`;
        S.mediaUrl = run.kind === "library" ? run.creative.media_url : run.preview_url;
        mountCreative();
        refresh();
        afterMount();
        first = false;
      }
      S.stageStatus = run.stage_status || {};
      if (run.stages_rev !== S.stagesRev && run.stages_rev !== S.stagesPending) {
        const rev = run.stages_rev;
        S.stagesPending = rev;
        api(`api/runs/${encodeURIComponent(id)}/stages`).then((st) => {
          S.stagesPending = null;
          if (rt !== RT || rev < S.stagesRev) return;
          S.stagesRev = rev; S.stages = st.stages || {}; S.stageStatus = st.stage_status || {};
          refresh();
        }).catch(() => { S.stagesPending = null; /* retried on the next poll */ });
      }
      refresh();
      if (!run.done) later(tick, 1000);
    };
    tick();
  }

  async function pageRuns() {
    setNav("runs");
    S.page = null;
    main.innerHTML = `<h1 style="font-size:24px;margin-bottom:12px">Recent runs</h1><div id="runs">${skLines(4)}</div>`;
    try {
      const { runs } = await api("api/runs");
      $("#runs").innerHTML = runs.length ? `<div class="tbl-wrap"><table class="t runs-list"><thead><tr><th>Run</th><th>Creative</th><th>Type</th><th>Status</th><th>Started</th><th>Duration</th></tr></thead><tbody>
        ${runs.map((r) => `<tr><td><a href="#/run/${esc(r.id)}">${esc(r.id)}</a></td><td>${esc(r.title)}</td><td>${esc(r.media_type)}${r.library_id ? " · " + esc(r.library_id) : " · upload"}</td>
          <td>${ICON[r.status === "done" ? "done" : r.status === "failed" ? "failed" : "running"]} ${esc(r.status)}</td><td>${fmt.date(r.created_at)}</td><td>${fmt.secs(r.elapsed_s)}</td></tr>`).join("")}
        </tbody></table></div><p class="note small">Runs are kept in the app's memory (latest 50); each finished run is also saved as result.json in the uploads volume.</p>`
        : `<div class="empty panel">No runs yet since the app started. <a href="#/">Upload a creative or re-run a library one.</a></div>`;
    } catch (e) { $("#runs").innerHTML = alertBox("Could not list runs", e.message); }
  }

  /** Live-run stepper (kept from the previous version). */
  // ------------------------------------------------------------------------------------------
  // events (delegated) and boot
  // ------------------------------------------------------------------------------------------
  main.addEventListener("click", async (e) => {
    const el = e.target.closest("[data-action]");
    if (!el) return;
    const a = el.dataset.action;
    if (a === "filter") { S.filter = el.dataset.filter; document.querySelectorAll('[data-action="filter"]').forEach((b) => b.setAttribute("aria-pressed", String(b === el))); renderGallery(); }
    else if (a === "clear-filters") { S.filter = "all"; S.query = ""; route(); }
    else if (a === "kpi") {
      S.kpi = el.dataset.kpi;
      setSection("sl-insights", insightsSection(S.v && S.v.insights, S.steps ? S.steps.insights : null));
      const tab = $(`[data-action="kpi"][data-kpi="${S.kpi}"]`);
      if (tab) tab.focus();
    } else if (a === "tour-prev" || a === "tour-next") {
      const i = CH_KEYS.indexOf(S.cur), j = a === "tour-next" ? i + 1 : i - 1;
      if (j >= 0 && j < CH_KEYS.length) showChapter(CH_KEYS[j]);
    } else if (a === "tour-go") {
      showChapter(el.dataset.key);
    } else if (a === "rerun") {
      el.disabled = true;
      el.textContent = "Starting…";
      try {
        const r = await postJSON(`api/library/${encodeURIComponent(el.dataset.id)}/runs`, S.promptRef ? { prompt: S.promptRef } : {});
        location.hash = `#/run/${r.run_id}${S.page && S.page.mode === "tour" ? "/" + S.cur : ""}`;
      } catch (err) {
        el.disabled = false; el.textContent = "Re-run live";
        el.parentElement.insertAdjacentHTML("beforeend", alertBox("Could not start the run", err.message));
      }
    }
  });
  main.addEventListener("keydown", (e) => {
    const tab = e.target.closest('[role="tab"]');
    if (!tab || !["ArrowRight", "ArrowLeft"].includes(e.key)) return;
    const tabs = [...document.querySelectorAll('[role="tab"]')];
    const next = tabs[(tabs.indexOf(tab) + (e.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length];
    if (next) next.click();
  });
  main.addEventListener("submit", (e) => {
    if (e.target.id !== "genie-form") return;
    e.preventDefault();
    const q = $("#pq").value.trim();
    if (q.length >= 3) askGenie(q);
  });
  document.addEventListener("keydown", tourKeys);

  // shared helpers for the page modules in js/ (home.js, how.js, glossary.js read window.CI at call time)
  const CI = { S, $, esc, pretty, fmt, api, postJSON, later, every, clearTimers, setSection, badge, alertBox, ICON, skLines, limits,
    main, route, setNav, bindUpload, loadLibrary, ensureLibrary, tourId, renderGallery, renderLibStats, E, FLOWMAP: window.CI_FLOWMAP,
    loadPrompts, promptPickerHTML, md, AI, SIMSTAMP, persona: PERSONA, switchPersona };
  window.CI = CI;
  renderNav();
  renderWho();

  loadMeta().then(() => {
    if (S.page) { refresh(); return; }
    if (["#/", "#/home"].includes(location.hash || "#/")) { renderLibStats(); const lede = $(".lede b"); if (lede && S.meta) lede.textContent = S.meta.model; }
  });
  route();
})();
