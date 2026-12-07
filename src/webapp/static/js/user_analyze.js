/* Creative Intelligence · User persona · Analyze a creative (#/analyze, #/analyze/library/<id>, #/analyze/run/<run_id>).
   Registers window.CI_PAGES.analyze(main, CI, hash). Reuses the engineer APIs, shown without the wiring:
   upload POST /api/runs (poll GET /api/runs/{id}), library GET /api/library(/{id}), re-analyze POST
   /api/library/{id}/runs or /api/runs/{id}/rerun (then #/analyze/run/<new>?vs=library:<id> | run:<old>), and Genie
   (POST /api/ask with creative_id or run_id: the app puts this ad's profile in front of the question) in the ask side
   panel. The result page is a split workspace: the ad stays in the left rail; on the
   right, At a glance -> What's in it -> Who it's for (SIMULATED) -> What to change (SIMULATED). The summary is written
   here from the fingerprint (no extra model call). */
"use strict";
window.CI_PAGES = window.CI_PAGES || {};
(() => {
  const U = () => window.CI_USER;
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const pretty = (s) => (s == null ? "" : String(s).replace(/_/g, " "));

  // friendly names: the 18 features in five groups (the order of fingerprint.groups)
  const GROUPS = { visual: "Opening & visuals", brand: "Brand", talent: "People", msg: "Message & CTA", audio: "Sound" };
  const LABEL = {
    hook_style: "Opening hook", scene_cut_velocity: "Pace", visual_complexity: "Visual complexity", dominant_color_tone: "Colour tone",
    first_brand_mention: "First brand moment", brand_exposure_share: "Brand on screen", hero_product_presence: "Product on screen",
    brand_prominence: "Brand prominence", talent_presence: "People", direct_camera_engagement: "Looks at the camera",
    context_setting: "Setting", core_message_appeal: "Main appeal", on_screen_text_presence: "On-screen text", cta_timing: "Call to action timing",
    cta_mechanism: "Call to action", audio_architecture: "Sound design", speech_rate: "Speech pace", acoustic_energy: "Energy and tempo",
  };
  const label = (f) => LABEL[f.name || f.feature_name] || f.label || pretty(f.name || f.feature_name);
  const LOW_CONF = 0.6;
  const STEP = {
    store: () => "Receiving your ad",
    fingerprint: (v) => (v ? "Watching and listening to your ad" : "Looking at your image"),
    measure: (v) => (v ? "Measuring shots, colour and sound" : "Measuring colour"),
    evaluate: () => "Double-checking the reading",
    insights: () => "Matching audiences",
  };
  const SUGGEST = ["Which audiences fit this ad best, and why?", "How could this ad work better for Gen Z Urban Trendsetters?",
    "What are the weak spots of this creative?"];
  const threads = {}, convs = {};  // Genie thread and conversation id per creative / run (kept while the app is open)
  let libFilter = "all", libQuery = "", libAll = false;

  // ------------------------------------------------------------------------------------ the summary (from the fingerprint)
  function features(view) {
    const out = {};
    ((view.fingerprint && view.fingerprint.groups) || []).forEach((g) => (g.features || []).forEach((f) => { out[f.name] = { ...f, group: g.key }; }));
    return out;
  }
  const ok = (f) => f && f.applicability === "applicable" && f.value != null && !/^(unknown|not applicable)$/i.test(String(f.value));
  const v = (f) => pretty(f.value).toLowerCase();
  const a = (w) => (/^([aeiou]|8|11-|18-)/i.test(w) ? "an " : "a ") + w;  // "an outdoor urban setting", "an 8-second video"
  const lvl = (x) => ({ true: "yes", false: "no" }[String(x).toLowerCase()] || pretty(x));
  function summary(c, F) {
    const video = c.media_type === "video";
    const s = [];
    const dur = video && c.duration_s ? `${Math.round(c.duration_s)}-second ` : "";
    const shape = /square/.test(c.format || "") ? "square " : /vertical|story/.test(c.format || "") ? "vertical " : /banner/.test(c.format || "") ? "banner " : "";
    const noun = a(`${video ? dur + "video" : shape + "image"} ad`);
    s.push(`${noun.charAt(0).toUpperCase() + noun.slice(1)}${c.brand ? ` for ${c.brand}` : ""}${c.product_category ? ` (${pretty(c.product_category)})` : ""}.`);
    if (ok(F.hook_style)) s.push(v(F.hook_style) === "none" ? "It has no distinct opening hook." : video ? `It opens with ${a(v(F.hook_style))}.` : `The eye goes first to the ${v(F.hook_style)}.`);
    const look = [];
    if (ok(F.dominant_color_tone)) look.push(`a ${v(F.dominant_color_tone)} palette`);
    if (F.visual_complexity && F.visual_complexity.numeric_value != null && F.visual_complexity.applicability === "applicable") {
      const x = F.visual_complexity.numeric_value;
      look.push(x < 0.35 ? "a simple composition" : x < 0.65 ? "a moderately busy frame" : "a busy, detailed frame");
    }
    if (look.length) s.push(`The look: ${look.join(" and ")}.`);
    if (ok(F.talent_presence)) {
      const t = v(F.talent_presence);
      const where = ok(F.context_setting) ? ` in ${a(v(F.context_setting))} setting` : "";
      s.push(t === "none" ? `No people appear${where ? `; it is set${where}` : ""}.` : `It features ${/^(a|an|one|two|several|multiple)\b/.test(t) ? t : a(t)}${where}.`);
    } else if (ok(F.context_setting)) s.push(`It is set in ${a(v(F.context_setting))} setting.`);
    if (ok(F.core_message_appeal)) s.push(`The main appeal is ${v(F.core_message_appeal)}.`);
    if (video && ok(F.first_brand_mention)) s.push(`The brand first appears ${v(F.first_brand_mention)}.`);
    if (ok(F.cta_mechanism)) {
      const cta = v(F.cta_mechanism);
      s.push(cta === "none" ? "There is no explicit call to action." : `It asks the viewer to act with ${a(cta)}${video && ok(F.cta_timing) ? ` ${v(F.cta_timing)}` : ""}.`);
    }
    if (video && ok(F.audio_architecture)) s.push(`On the soundtrack: ${v(F.audio_architecture)}.`);
    return s.join(" ");
  }

  // short form for At a glance: what the ad is, then one sentence on how it opens, its appeal and its ask (2 max)
  function glance(c, F) {
    const video = c.media_type === "video";
    const first = summary(c, F).split(/(?<=\.)\s+/)[0] || "";
    const parts = [];
    if (ok(F.hook_style)) parts.push(v(F.hook_style) === "none" ? "has no distinct opening hook" : video ? `opens with ${a(v(F.hook_style))}` : `leads the eye to the ${v(F.hook_style)}`);
    if (ok(F.core_message_appeal)) parts.push(`makes ${a(v(F.core_message_appeal))} appeal`);
    if (ok(F.cta_mechanism)) parts.push(v(F.cta_mechanism) === "none" ? "has no explicit call to action" : `asks the viewer to act with ${a(v(F.cta_mechanism))}`);
    const join = parts.length > 1 ? `${parts.slice(0, -1).join(", ")} and ${parts[parts.length - 1]}` : parts[0];
    return [first, join ? `It ${join}.` : ""].filter(Boolean).join(" ");
  }

  // ------------------------------------------------------------------------------------ the result page
  // A split workspace for a media planner: the ad stays in view in the left rail; on the right, in reading order,
  // what the ad is -> what is in it (the 18 features with the model's evidence) -> who it is for -> what to change.
  const SIGNATURE = [["hook_style", "Hook"], ["core_message_appeal", "Appeal"], ["talent_presence", "People"], ["cta_mechanism", "Call to action"], ["audio_architecture", "Sound"]];
  const STORY = new Set(["category", "boolean"]);
  const TIMED = new Set(["first_brand_mention", "cta_timing"]);                       // a moment on the ad's runtime
  const BAND_NOUN = { scene_cut_velocity: "pace", speech_rate: "speech", acoustic_energy: "energy", visual_complexity: "complexity",
    on_screen_text_presence: "text", brand_prominence: "prominence" };
  const BAND_ORDER = { scene_cut_velocity: ["fast", "medium", "slow"], speech_rate: ["slow", "conversational", "fast"] };  // no natural 0-100 scale
  const REF = { measured: "tools", human: "people", dataset: "the dataset" };
  const bandOf = (view, name) => { const l = ((view.insights && view.insights.levels) || []).find((x) => x.feature_name === name && x.banded); return l && !/^(unknown|not_applicable)$/.test(l.level) ? l.level : null; };
  const checkOf = (view, name) => ((view.evaluation && view.evaluation.rows) || []).find((r) => r.feature_name === name);
  const shown = (f) => (f ? (f.applicability === "applicable" ? pretty(f.value) : pretty(f.applicability)) : "missing");

  /** Which features a re-read changed: name -> {was}, compared on applicability + value. */
  function diffFeatures(before, after) {
    const A = features(before), B = features(after), changed = {};
    const names = new Set([...Object.keys(A), ...Object.keys(B)]);
    names.forEach((k) => {
      const x = A[k], y = B[k];
      if (`${x && x.applicability}|${x && x.value}` !== `${y && y.applicability}|${y && y.value}`) changed[k] = { was: shown(x) };
    });
    return { changed, n: names.size };
  }

  const hybridOf = (view) => Boolean(view && view.fingerprint && view.fingerprint.hybrid_frames);
  function marks(f, view) {
    const out = [];
    const ck = checkOf(view, f.name);
    if (ck && ck.verdict === "match") out.push(`<span class="ua-mk ok" title="${esc(`Checked against ${REF[ck.reference_source] || ck.reference_source}: ${ck.reference_value}`)}">✓ checked</span>`);
    else if (ck && ck.verdict === "mismatch") out.push(`<span class="ua-mk diff" title="${esc(`${REF[ck.reference_source] || ck.reference_source} read it as ${ck.reference_value}`)}">≠ ${esc(REF[ck.reference_source] || "the reference")} differ${ck.reference_source === "dataset" ? "s" : ""}: ${esc(pretty(ck.reference_value))}</span>`);
    if (f.filled_by === "tools") {  // hybrid frames mode: the tools' measurement, not the model's reading
      out.push('<span class="ua-mk tools" title="Measured from the soundtrack by deterministic tools (ffmpeg, loudness and beat detection, speech-to-text): not read by the model, and not counted in the model\'s accuracy">⚙ measured by tools</span>');
      return out.join("");
    }
    if (f.filled_by === "transcript") out.push('<span class="ua-mk" title="The model judged this from the tools\' transcript and audio measurements: it saw still frames, not the video\'s sound">✎ from the transcript</span>');
    if (f.approximate) out.push('<span class="ua-mk" title="An estimate from the model, not a measurement">≈ estimate</span>');
    if (f.confidence != null && f.confidence < LOW_CONF) out.push(`<span class="ua-mk low" title="The model's confidence: ${esc(Number(f.confidence).toFixed(2))}">◔ less sure</span>`);
    return out.join("");
  }
  const valueHTML = (f, diff) => {
    const d = diff && diff[f.name];
    return `${d ? `<s class="ua-was" title="The saved reading">${esc(d.was)}</s><span class="ua-arrow" aria-label="now">→</span>` : ""}${esc(pretty(f.value))}`;
  };
  const evidenceHTML = (f) => (f.evidence ? `<button type="button" class="ua-ev" data-u="ev" aria-expanded="false" title="${f.filled_by === "tools" ? "How the tools measured it" : "The model's evidence"} (click to show it all)"><span>“${esc(f.evidence)}”</span></button>` : "");

  function storyTile(f, view, diff) {
    return `<li class="ua-tile ua-g-${esc(f.group)}${diff && diff[f.name] ? " ua-changed" : ""}">
      <span class="ua-tile-h"><span class="ua-tile-l">${esc(label(f))}</span><span class="ua-grp">${esc(GROUPS[f.group] || "")}</span></span>
      <b class="ua-tile-v">${valueHTML(f, diff)}</b>
      <span class="ua-marks">${marks(f, view)}</span>${evidenceHTML(f)}</li>`;
  }
  function meterHTML(f, c, view) {
    const x = Number(f.numeric_value);
    if (f.numeric_value == null || Number.isNaN(x)) return '<span class="ua-meter none" aria-hidden="true"></span>';
    if (TIMED.has(f.name)) {
      const dur = Number(c.duration_s) || 0;
      if (!dur) return '<span class="ua-meter none" aria-hidden="true"></span>';
      const p = Math.max(0, Math.min(100, (x / dur) * 100));
      return `<button type="button" class="ua-track" data-u="seek" data-t="${esc(x)}" aria-label="Jump to ${esc(x.toFixed(1))} s in the video" title="Jump to this moment">
        <span class="ua-track-l">0 s</span><i style="left:${p.toFixed(1)}%"></i><span class="ua-track-r">${esc(Math.round(dur))} s</span></button>`;
    }
    if (BAND_ORDER[f.name]) {
      const band = bandOf(view, f.name);
      return `<span class="ua-bands" aria-hidden="true">${BAND_ORDER[f.name].map((b) => `<span class="${b === band ? "on" : ""}">${esc(b)}</span>`).join("")}</span>`;
    }
    const share = f.output_type === "percent" ? x / 100 : x;  // percent: share of runtime / canvas; score and energy: 0-1
    return `<span class="ua-meter" aria-hidden="true"><i style="width:${(Math.max(0, Math.min(1, share)) * 100).toFixed(0)}%"></i></span>`;
  }
  function numRow(f, c, view, diff) {
    const band = bandOf(view, f.name);
    return `<li class="ua-num ua-g-${esc(f.group)}${diff && diff[f.name] ? " ua-changed" : ""}">
      <span class="ua-num-l">${esc(label(f))}${f.unit ? `<small>${esc(f.unit)}</small>` : ""}</span>
      ${meterHTML(f, c, view)}
      <span class="ua-num-v"><b>${valueHTML(f, diff)}</b>${band && !BAND_ORDER[f.name] ? `<span class="ua-band" title="The band the audience statistics use">${esc(pretty(band))}${BAND_NOUN[f.name] ? " " + BAND_NOUN[f.name] : ""}</span>` : ""}</span>
      <span class="ua-marks">${marks(f, view)}</span>${evidenceHTML(f)}</li>`;
  }
  function insideHTML(c, view, diff) {
    const all = Object.values(features(view));
    if (!all.length) return '<div class="empty">No creative profile for this ad yet.</div>';
    const on = all.filter((f) => f.applicability === "applicable");
    const off = all.filter((f) => f.applicability !== "applicable");
    const story = on.filter((f) => STORY.has(f.output_type)), nums = on.filter((f) => !STORY.has(f.output_type));
    return `${story.length ? `<h3 class="ua-sub">The story</h3><ul class="ua-story">${story.map((f) => storyTile(f, view, diff)).join("")}</ul>` : ""}
      ${nums.length ? `<h3 class="ua-sub">The numbers</h3><ul class="ua-nums">${nums.map((f) => numRow(f, c, view, diff)).join("")}</ul>` : ""}
      ${off.length ? `<p class="note small ua-off">Doesn't apply to this ad: ${off.map((f) => `${esc(label(f))}${diff && diff[f.name] ? ` <span class="ua-was-n">(was ${esc(diff[f.name].was)})</span>` : ""}`).join(", ")}.</p>` : ""}
      <p class="note small ua-legend">${hybridOf(view) ? "Read by an AI model from still frames of the ad plus the tools' transcript and audio measurements: it did not hear the sound. ⚙ measured by tools (not the model's reading) · ✎ judged from the transcript · " : "Read by a multimodal AI model from the ad itself (pictures and sound). "}✓ agrees with tools or people · ≠ they read it differently · ≈ an estimate · ◔ the model is less sure. Select a quote to read all of it.</p>`;
  }
  function trustHTML(view, engineer) {
    const ev = view.evaluation || {};
    const link = engineer ? ` <a href="${esc(engineer)}">See the checks →</a>` : "";
    if (ev.n_reference) return `<p class="ua-trust"><span class="ua-trust-i" aria-hidden="true">✓</span> ${esc(ev.n_agree)} of ${esc(ev.n_reference)} ${ev.n_reference === 1 ? "reading we could check agrees" : "readings we could check agree"} with tools or people.${link}</p>`;
    return `<p class="ua-trust none">None of this ad's readings could be checked against tools or people yet: they are the model's estimates.${link}</p>`;
  }

  // "because" / "held back by": a trait of this ad in plain words
  function trait(h) {
    const n = h.feature_name, lv = String(h.level);
    if (n === "direct_camera_engagement") return lv === "true" ? "someone looking at the camera" : "no one looking at the camera";
    if (BAND_NOUN[n]) return `${pretty(lv)} ${BAND_NOUN[n]}`;
    if (/^(none|none_detected)$/.test(lv)) return `lack of ${n === "talent_presence" ? "people" : (LABEL[n] || h.label || pretty(n)).toLowerCase()}`;
    return `${(LABEL[n] || h.label || pretty(n)).toLowerCase()} (${lvl(lv)})`;
  }
  function fitHTML(view, kpi) {
    const ins = view.insights || {};
    const kpis = (ins.kpis || []).filter((k) => (k.segments || []).length);
    if (!kpis.length) return `<div class="empty">No audience fit for this ad${ins.error ? `: ${esc(ins.error)}` : ""}.</div>`;
    const cur = kpis.find((k) => k.kpi === kpi) || kpis[0];
    const segs = cur.segments.slice(0, 5);
    const idx = segs.map((s) => Number(s.expected_index) || 1);
    const lo = Math.min(0.9, ...idx) - 0.02, hi = Math.max(1.1, ...idx) + 0.02;
    const x = (val) => ((val - lo) / (hi - lo)) * 100;
    const name = cur.label || cur.kpi.toUpperCase();
    const tabs = `<div class="seg" role="tablist" aria-label="Which KPI">${kpis.map((k) => `<button type="button" role="tab" aria-selected="${k === cur}" data-u="fit-kpi" data-kpi="${esc(k.kpi)}" title="${esc(k.definition || "")}">${esc(k.label || k.kpi.toUpperCase())}</button>`).join("")}</div>`;
    const row = (s, i) => {
      const val = idx[i], up = val >= 1;
      const helps = (s.helps || []).slice(0, 2).map(trait), hurts = (s.hurts || []).slice(0, 1).map(trait);
      return `<li class="ua-fit">
        <span class="ua-fit-r">${esc(s.rank)}</span>
        <b class="ua-fit-n">${esc(s.segment_name)}</b>
        <span class="ua-fit-t" role="img" aria-label="${esc(`Expected ${name} index ×${val.toFixed(2)} against the average audience`)}"><span class="ua-avg" style="left:${x(1).toFixed(1)}%"></span>
          <i class="${up ? "up" : "down"}" style="left:${Math.min(x(1), x(val)).toFixed(1)}%;width:${Math.max(0.6, Math.abs(x(val) - x(1))).toFixed(1)}%"></i></span>
        <b class="ua-fit-v">${esc(window.CI_CHARTS.fmt(val, "index"))}</b>
        ${helps.length || hurts.length ? `<span class="ua-fit-why">${helps.length ? `because of its ${esc(helps.join(" and "))}` : ""}${helps.length && hurts.length ? "; " : ""}${hurts.length ? `held back by its ${esc(hurts.join(" and "))}` : ""}</span>` : ""}</li>`;
    };
    return `<div class="u-fit-head">${tabs}</div>
      <ol class="ua-fits">${segs.map(row).join("")}</ol>
      <div class="ua-axis" aria-hidden="true"><span></span><span></span><span class="ua-axis-t"><span>×${lo.toFixed(2)}</span><span class="ua-axis-avg" style="left:${x(1).toFixed(1)}%">average audience ×1.00</span><span>×${hi.toFixed(2)}</span></span><span></span></div>
      <p class="note small">Expected ${esc(name)} index against the other audiences. ${esc(ins.note || "Simulated performance: associations in planted data, not causal claims.")}</p>
      ${ins.fit_source ? `<p class="note small u-fit-src" title="${esc(cur.ranking_source === "model" ? "Ranked by the audience-fit model (XGBoost) registered in Unity Catalog; the reasons come from the statistics table." : "Ranked from the statistics of the simulated campaign data (the model is not available for this view).")}">Ranked by ${esc(ins.fit_source)}</p>` : ""}`;
  }
  function changeHTML(view) {
    const ideas = ((view.insights && view.insights.consider) || []).slice(0, 3);
    if (!ideas.length) return '<div class="empty small">Nothing stands out to change: none of this ad\'s traits sits clearly below an alternative in the simulated data.</div>';
    const one = (s) => {
      const k = s.kpi_label || String(s.kpi || "").toUpperCase(), lower = String(s.kpi).toLowerCase() === "cpa";
      const gain = `${(Math.abs(Number(s.gain_pct) || 0) * 100).toFixed(1)}%`;
      const weak = Number(s.alternative_n) < 5;
      const feat = (LABEL[s.feature_name] || s.label || "").toLowerCase();
      return `<li class="ua-idea"><span class="ua-idea-k">${esc(k)} · ${esc(s.segment_name)}</span>
        <p>For <b>${esc(s.segment_name)}</b>, this ad's ${esc(feat)} is <b>${esc(lvl(s.current))}</b>.
        In the simulated data, ads whose ${esc(feat)} is <b>${esc(lvl(s.alternative))}</b> show a <b>${gain} ${lower ? "lower" : "higher"} ${esc(k)}</b> (${esc(s.alternative_n)} ads)${weak ? ' <span class="ua-weak">weak evidence</span>' : ""}.</p></li>`;
    };
    return `<ol class="ua-ideas">${ideas.map(one).join("")}</ol>
      <p class="note small">Ideas to test, recommend-only: nothing is changed. Associations in simulated data, not causes.</p>`;
  }

  function preview(c, url) {
    if (!url) return '<div class="empty">No preview</div>';
    return c.media_type === "video"
      ? `<video controls preload="metadata" playsinline src="${esc(url)}"${c.thumbnail_url ? ` poster="${esc(c.thumbnail_url)}"` : ""} aria-label="Preview of ${esc(c.title || c.file_name || "the ad")}"></video>`
      : `<img src="${esc(url)}" alt="Preview of ${esc(c.title || c.file_name || "the ad")}">`;
  }
  function shape(c) {
    const w = Number(c.width), h = Number(c.height);
    if (!w || !h) return null;
    const r = w / h;
    const named = [["9:16", 9 / 16], ["4:5", 0.8], ["1:1", 1], ["4:3", 4 / 3], ["1.91:1", 1.91], ["16:9", 16 / 9], ["2:1", 2]].find(([, q]) => Math.abs(r - q) / q < 0.04);
    return `${r < 0.9 ? "vertical" : r > 1.1 ? "landscape" : "square"} · ${named ? named[0] : `${w}×${h}`}`;
  }
  function factsHTML(c) {
    const rows = [
      c.media_type === "video" && c.duration_s ? ["Length", `${Number(c.duration_s).toFixed(0)} s video${c.has_audio === false ? ", no sound" : ""}`] : ["Format", c.media_type || ""],
      shape(c) ? ["Shape", shape(c)] : null,
      c.platform_fit ? ["Fits", pretty(c.platform_fit)] : null,
      c.license ? ["Licence", c.license] : null,
      c.collection || c.credit ? ["Source", c.collection || c.credit] : null,
    ].filter(Boolean);
    return `<dl class="ua-facts">${rows.map(([k, val]) => `<div><dt>${esc(k)}</dt><dd>${k === "Licence" && c.license_url ? `<a href="${esc(c.license_url)}" target="_blank" rel="noopener">${esc(val)}</a>` : esc(val)}</dd></div>`).join("")}</dl>`;
  }
  function headHTML(c, kicker) {
    const dur = c.media_type === "video" && c.duration_s ? `${Number(c.duration_s).toFixed(0)} s` : "";
    return `<header class="u-head ua-head"><div><a class="u-back" href="#/analyze">← Analyze another creative</a>
      ${kicker ? `<div class="kicker">${esc(kicker)}</div>` : ""}<h1 id="u-run-title">${esc(c.title || c.file_name || "Your creative")}</h1>
      <p class="note">${[c.brand, pretty(c.product_category), c.media_type, dur].filter(Boolean).map(esc).join(" · ")}</p></div></header>`;
  }
  function diffBanner(d, vs) {
    if (!vs) return "";
    const lib = vs.kind === "library";
    const back = lib ? `#/analyze/library/${encodeURIComponent(vs.id)}` : `#/analyze/run/${encodeURIComponent(vs.id)}`;
    const note = `The AI model can read an ad slightly differently each time; the ${lib ? "saved library profile" : "earlier reading"} isn't changed.`;
    if (!d) return `<div class="ua-diff" role="status"><b>Re-read just now.</b> <span class="note small">The ${lib ? "saved" : "earlier"} reading could not be loaded to compare. ${esc(note)}</span></div>`;
    const k = Object.keys(d.changed).length;
    return `<div class="ua-diff${k ? "" : " same"}" role="status"><b>Re-read just now: ${k ? `${k} of ${d.n} features differ from the ${lib ? "saved" : "earlier"} reading` : `the same reading on all ${d.n} features`}.</b>
      <span class="note small">${esc(note)}${k ? " Changed values are marked old → new below." : ""} <a href="${esc(back)}">Back to the ${lib ? "saved profile" : "earlier reading"}</a></span></div>`;
  }

  /** The result page. ``rerun`` = {url, vs}: where Re-analyze posts and what the new run compares with. */
  function renderResult(main, CI, { c, view, url, ctx, engineer, rerun, vs, diff }) {
    const F = features(view), key = ctx.run_id || ctx.creative_id;
    const thread = threads[key] = threads[key] || [];
    const changed = diff ? diff.changed : null;
    document.body.classList.remove("ask-open");
    main.innerHTML = `<div class="u-page ua">
      ${headHTML(c)}
      <div class="ua-layout">
        <aside class="ua-rail" aria-label="The creative">
          <div class="panel ua-media">${preview(c, url)}</div>
          ${factsHTML(c)}
          <div class="ua-actions">
            <button type="button" class="btn btn-primary" data-u="ask-open" aria-controls="ask-panel">Ask about this ad ✦</button>
            <button type="button" class="btn" data-u="rerun" aria-expanded="false" aria-controls="ua-rerun">↻ Re-analyze</button>
            <div class="ua-confirm" id="ua-rerun" hidden>
              <p>Runs the AI model on this ad again (one model call, about 30 s). The saved profile isn't changed.</p>
              <div class="ua-confirm-b"><button type="button" class="btn btn-primary btn-sm" data-u="rerun-go">Re-analyze</button><button type="button" class="btn btn-sm" data-u="rerun-cancel">Cancel</button></div>
              <div id="ua-rerun-err" aria-live="polite"></div>
            </div>
            ${U().seeHow(engineer, "See how this was produced")}
          </div>
        </aside>
        <div class="ua-main">
          ${diffBanner(diff, vs)}
          <section class="panel u-sec ua-glance" aria-labelledby="ua-glance-h"><div class="u-sec-h"><h2 id="ua-glance-h">At a glance</h2>
              <span class="ua-ai" title="Written from a model's reading of the ad: verify before acting">AI-generated · verify</span></div>
            <p class="ua-summary">${esc(glance(c, F)) || "The model did not return enough features to describe this ad."}</p>
            <ul class="ua-sig">${SIGNATURE.filter(([k]) => ok(F[k])).map(([k, l]) => `<li class="ua-g-${esc(F[k].group)}${changed && changed[k] ? " ua-changed" : ""}"><span>${esc(l)}</span><b>${valueHTML(F[k], changed)}</b></li>`).join("")}</ul>
            ${trustHTML(view, engineer)}</section>
          <section class="panel u-sec" aria-labelledby="ua-in-h"><div class="u-sec-h"><h2 id="ua-in-h">What's in it</h2><span class="note small">18 features in five groups</span></div>
            ${insideHTML(c, view, changed)}</section>
          <section class="panel u-sec" aria-labelledby="ua-fit-h"><div class="u-sec-h"><h2 id="ua-fit-h">Who it's for</h2>${U().SIM()}</div>
            <p class="note small">The audiences whose simulated campaign results go best with ads that share this one's traits.</p>
            <div id="u-fit">${fitHTML(view)}</div>
            <details class="ua-more" id="ua-traits"><summary>See every trait × audience</summary>${traitsSection()}</details></section>
          <section class="panel u-sec" aria-labelledby="ua-ch-h"><div class="u-sec-h"><h2 id="ua-ch-h">What to change</h2>${U().SIM()}</div>
            ${changeHTML(view)}</section>
        </div>
      </div>
      ${U().askPanelHTML({ kicker: "Ask about this ad ✦", id: "an-ask", title: "Ask about this creative", placeholder: "e.g. How could this ad work better for Gen Z?", suggestions: SUGGEST,
        sub: "Genie answers with this ad's profile in hand and the simulated campaign data. It recommends; it changes nothing." })}
    </div>`;
    const page = main.querySelector(".ua");
    page.addEventListener("click", async (e) => {
      const b = e.target.closest("[data-u]");
      if (!b) return;
      const act = b.dataset.u;
      if (act === "fit-kpi") {
        document.getElementById("u-fit").innerHTML = fitHTML(view, b.dataset.kpi);
        const t = main.querySelector(`[data-u="fit-kpi"][data-kpi="${b.dataset.kpi}"]`);
        if (t) t.focus();
      } else if (act === "ev") {
        b.setAttribute("aria-expanded", String(b.getAttribute("aria-expanded") !== "true"));
      } else if (act === "seek") {
        const vid = page.querySelector(".ua-media video");
        if (vid) { vid.currentTime = Number(b.dataset.t) || 0; vid.focus(); }
      } else if (act === "ask-open") U().openAskPanel(true, "an-ask");
      else if (act === "ask-close") U().openAskPanel(false, "an-ask");
      else if (act === "rerun" || act === "rerun-cancel") {
        const box = document.getElementById("ua-rerun"), btn = page.querySelector('[data-u="rerun"]');
        const open = act === "rerun" ? box.hidden : false;
        box.hidden = !open; btn.setAttribute("aria-expanded", String(open));
        (open ? box.querySelector('[data-u="rerun-go"]') : btn).focus();
      } else if (act === "rerun-go") {
        const err = document.getElementById("ua-rerun-err");
        b.disabled = true; err.innerHTML = '<span class="note small">Starting…</span>';
        try {
          const r = await CI.postJSON(rerun.url, {});
          location.hash = `#/analyze/run/${encodeURIComponent(r.run_id)}?vs=${encodeURIComponent(rerun.vs)}`;
        } catch (x) { b.disabled = false; err.innerHTML = U().errBox("Could not re-analyze", x.message); }
      }
    });
    page.addEventListener("keydown", (e) => {
      if (U().trapAskPanel(e, "an-ask")) return;
      if (e.key === "Escape") { const box = document.getElementById("ua-rerun"); if (box && !box.hidden) { box.hidden = true; const btn = page.querySelector('[data-u="rerun"]'); btn.setAttribute("aria-expanded", "false"); btn.focus(); } }
    });
    bindTraits(main, CI, view, c);
    U().bindAsk(CI, { id: "an-ask", thread, engine: "Genie is working (about 10–30 s)",
      send: (question) => CI.postJSON("api/ask", { question, ...ctx, ...(convs[key] ? { conversation_id: convs[key] } : {}) }),
      poll: async (id) => { const j = await CI.api(`api/ask/${encodeURIComponent(id)}`); if (j && j.conversation_id) convs[key] = j.conversation_id; return j; },
      onReset: () => { delete convs[key]; } });
  }

  // ------------------------------------------------------------------------------------ traits x audiences
  // "Every trait x audience" (behind a disclosure): for each of THIS creative's levels, its lift vs each audience's
  // own baseline (feature_performance_metrics, lens lift_audience), over the library's ads that share the trait.
  const TRAIT_KPIS = [["ctr", "CTR"], ["cvr", "CVR"], ["vcr", "VCR"], ["cpa", "CPA"], ["roas", "ROAS"]];
  const traitState = { kpi: "ctr" };
  function traitsSection() {
    return `<div class="ua-traits"><p class="note small">For each trait of this ad: how ads with the same trait do with each audience, against that audience's own average on the same channels and placements.</p>
      <div id="u-traits">${U().skel(4)}</div></div>`;
  }
  function traitsHTML(d, kpis) {
    const segs = d.segments || [];
    const levels = (d.groups || []).flatMap((g) => g.features.flatMap((f) => f.levels));  // in the five groups' order
    const seg = `<div class="seg" role="tablist" aria-label="KPI">${kpis.map(([k, l]) => `<button type="button" role="tab" aria-selected="${k === traitState.kpi}" data-u="trait-kpi" data-kpi="${k}">${l}</button>`).join("")}</div>`;
    if (!segs.length || !levels.length) return seg + '<div class="empty small">Not enough library ads share these traits yet.</div>';
    const cells = new Map((d.cells || []).map((x) => [`${x.key}|${x.segment}`, x]));
    const cell = (lv, sname) => {
      const x = cells.get(`${lv.key}|${sname}`);
      if (!x || x.value == null) return `<td class="hm-na">·</td>`;
      const al = Math.round(10 + Math.min(1, Math.abs(x.value) / 40) * 55), good = x.good == null ? x.value >= 0 : x.good;
      return `<td class="${x.weak ? "hm-weak" : ""}" style="background:color-mix(in srgb, var(--${good ? "teal" : "coral"}) ${al}%, var(--panel))" title="${esc(lv.label)} × ${esc(sname)}: ${esc(window.CI_CHARTS.fmt(x.value, "pp"))} · ${esc(x.n_creatives)} ads${x.weak ? " · weak evidence" : ""}">${esc(window.CI_CHARTS.fmt(x.value, "pp"))}</td>`;
    };
    return seg + `<div class="hm-wrap" role="region" aria-label="This creative's traits by audience (simulated)" tabindex="0"><table class="hm hm-matrix hm-compact">
      <thead><tr><th scope="col"><span class="sr-only">Trait</span></th>${segs.map((x) => `<th scope="col"><span>${esc(x)}</span></th>`).join("")}</tr></thead>
      <tbody>${levels.map((lv) => `<tr><th scope="row">${esc(lv.label)}</th>${segs.map((x) => cell(lv, x)).join("")}</tr>`).join("")}</tbody></table></div>
      <p class="note small">Teal: the trait goes with a better ${esc(d.kpi_name)} with that audience${d.lower_is_better ? " (for CPA, lower is better)" : ""}; coral: worse. Faded: fewer than ${esc(d.min_creatives || 5)} ads. Simulated data: associations, not causes.</p>`;
  }
  /** Loads when the disclosure first opens (the matrix is a query of its own). */
  function bindTraits(main, CI, view, c) {
    const el = document.getElementById("u-traits"), box = document.getElementById("ua-traits");
    if (!el || !box) return;
    const keys = ((view.insights && view.insights.levels) || []).filter((x) => x.status === "applicable" && x.level != null
      && !/^(unknown|not_applicable|none_detected)$/.test(String(x.level))).map((x) => `${x.feature_name}=${x.level}`);
    const kpis = TRAIT_KPIS.filter(([k]) => k !== "vcr" || c.media_type === "video");
    if (!kpis.some(([k]) => k === traitState.kpi)) traitState.kpi = "ctr";
    if (!keys.length) { el.innerHTML = '<div class="empty small">The fingerprint has no applicable traits to compare.</div>'; return; }
    const load = async () => {
      el.setAttribute("aria-busy", "true");
      try {
        const d = await CI.api(`api/dashboard/affinity?lens=lift_audience&kpi=${encodeURIComponent(traitState.kpi)}&levels=${encodeURIComponent(keys.join(","))}`);
        if (document.body.contains(el)) el.innerHTML = traitsHTML(d, kpis);
      } catch (e) { if (document.body.contains(el)) el.innerHTML = U().errBox("Could not load the traits by audience", e.message); }
      finally { el.setAttribute("aria-busy", "false"); }
    };
    el.addEventListener("click", (e) => {
      const b = e.target.closest('[data-u="trait-kpi"]');
      if (!b) return;
      e.stopPropagation();
      traitState.kpi = b.dataset.kpi;
      load().then(() => { const t = el.querySelector(`[data-u="trait-kpi"][data-kpi="${traitState.kpi}"]`); if (t) t.focus(); });
    });
    let loaded = false;
    box.addEventListener("toggle", () => { if (box.open && !loaded) { loaded = true; load(); } });
  }

  // ------------------------------------------------------------------------------------ start page
  const IMAGE = ["jpg", "jpeg", "png", "webp"], VIDEO = ["mp4", "mov"];
  function tile(c) {
    return `<a class="u-lib-tile" href="#/analyze/library/${encodeURIComponent(c.creative_id)}" aria-label="${esc(c.title)} (${esc(c.media_type)})">
      <span class="u-lib-thumb"><img src="${esc(c.thumbnail_url)}" alt="" loading="lazy" decoding="async"></span>
      <span class="u-lib-t"><b>${esc(c.title)}</b><small>${esc(c.brand || "")}${c.media_type ? " · " + esc(c.media_type) : ""}</small></span></a>`;
  }
  function drawLibrary(CI) {
    const el = document.getElementById("u-lib");
    if (!el) return;
    const S = CI.S;
    if (S.libraryError) { el.innerHTML = U().errBox("Could not load the library", S.libraryError); return; }
    if (!S.library) return;
    const q = libQuery.trim().toLowerCase();
    const items = S.library.filter((c) => (libFilter === "all" || c.media_type === libFilter)
      && (!q || [c.title, c.brand, c.creative_id, c.product_category].join(" ").toLowerCase().includes(q)));
    if (!items.length) { el.innerHTML = '<div class="empty">No creatives match. Try another search.</div>'; return; }
    const shown = libAll ? items : items.slice(0, 12);
    el.innerHTML = `<div class="u-lib-grid">${shown.map(tile).join("")}</div>${items.length > shown.length ? `<button type="button" class="btn btn-sm" data-u="lib-all">Show all ${items.length}</button>` : ""}`;
  }
  async function validate(file, CI) {
    const L = CI.limits(), ext = (file.name.split(".").pop() || "").toLowerCase();
    const isImg = IMAGE.includes(ext), isVid = VIDEO.includes(ext);
    if (!isImg && !isVid) return `“${file.name}” is not a supported file. Use a JPG, PNG or WebP image, or an MP4 / MOV video.`;
    if (!file.size) return "The file is empty.";
    if (file.size > (isImg ? L.image_mb : L.video_mb) * 1048576) return `The file is ${(file.size / 1048576).toFixed(1)} MB; the limit is ${isImg ? L.image_mb : L.video_mb} MB.`;
    return null;
  }
  function upload(file, onProgress) {
    return new Promise((resolve, reject) => {
      const x = new XMLHttpRequest();
      x.open("POST", "api/runs");
      x.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(e.loaded / e.total); };
      x.onload = () => { let b = null; try { b = JSON.parse(x.responseText); } catch (_) { b = null; } if (x.status >= 200 && x.status < 300) resolve(b); else reject(new Error((b && (b.error || b.detail)) || `Upload failed (HTTP ${x.status})`)); };
      x.onerror = () => reject(new Error("Network error while uploading"));
      const fd = new FormData(); fd.append("file", file, file.name); x.send(fd);
    });
  }
  function renderStart(main, CI) {
    const L = CI.limits();
    main.innerHTML = `<div class="u-page">
      <header class="u-head"><div><div class="kicker">Analyze a creative</div><h1>What is this ad, and who is it for?</h1>
        <p class="note">Upload an image or a short video, or pick one from the library. In about 20–30 seconds you get a plain-language profile and the audiences it fits.</p></div>
        <div class="u-head-r">${U().seeHow("#/home")}</div></header>
      <section class="u-start">
        <div class="panel u-upload">
          <label class="drop u-drop" id="u-drop" for="u-file" tabindex="0" role="button" aria-describedby="u-limits">
            <span class="big">Drop an image or video here, or <u>browse</u></span>
            <span class="limits" id="u-limits">Images JPG / PNG / WebP up to ${esc(L.image_mb)} MB · Videos MP4 / MOV up to ${esc(L.video_s)} s and ${esc(L.video_mb)} MB</span>
            <span class="progress" aria-hidden="true"><i></i></span>
            <span class="note" id="u-drop-status" aria-live="polite"></span>
          </label>
          <input id="u-file" type="file" class="sr-only" tabindex="-1" accept=".jpg,.jpeg,.png,.webp,.mp4,.mov,image/jpeg,image/png,image/webp,video/mp4,video/quicktime">
          <div id="u-upload-error"></div>
          <p class="note small">Only upload creatives you are allowed to use. Files are kept in your organisation's governed storage.</p>
        </div>
        <div class="panel u-libpanel"><div class="u-sec-h"><h2>Or pick one from the library</h2>
          <div class="u-lib-tools"><div class="seg" role="group" aria-label="Format">${[["all", "All"], ["image", "Images"], ["video", "Videos"]].map(([k, l]) => `<button type="button" data-u="lib-filter" data-f="${k}" aria-pressed="${libFilter === k}">${l}</button>`).join("")}</div>
          <label class="sr-only" for="u-lib-q">Search the library</label><input id="u-lib-q" type="search" placeholder="Search title or brand…" value="${esc(libQuery)}"></div></div>
          <div id="u-lib" aria-live="polite"><div class="u-lib-grid">${Array.from({ length: 8 }, () => '<span class="u-lib-tile"><span class="u-lib-thumb sk"></span><span class="u-lib-t"><span class="sk sk-line" style="width:70%"></span></span></span>').join("")}</div></div>
        </div>
      </section></div>`;
    const drop = document.getElementById("u-drop"), input = document.getElementById("u-file");
    const status = document.getElementById("u-drop-status"), err = document.getElementById("u-upload-error");
    async function handle(file) {
      err.innerHTML = "";
      const bad = await validate(file, CI);
      if (bad) { err.innerHTML = U().errBox("That file can't be used", bad); return; }
      drop.classList.add("busy");
      const bar = drop.querySelector(".progress > i");
      try {
        const r = await upload(file, (p) => { bar.style.width = Math.round(p * 100) + "%"; status.textContent = `Uploading ${file.name}: ${Math.round(p * 100)}%`; });
        status.textContent = "Uploaded. Starting the analysis…";
        location.hash = `#/analyze/run/${encodeURIComponent(r.run_id)}`;
      } catch (e) { status.textContent = ""; err.innerHTML = U().errBox("Upload failed", e.message); } finally { drop.classList.remove("busy"); if (bar) bar.style.width = "0"; }
    }
    drop.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); } });
    ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
    ["dragleave", "dragend"].forEach((ev) => drop.addEventListener(ev, () => drop.classList.remove("over")));
    drop.addEventListener("drop", (e) => { e.preventDefault(); drop.classList.remove("over"); if (e.dataTransfer.files.length) handle(e.dataTransfer.files[0]); });
    input.addEventListener("change", () => { if (input.files.length) handle(input.files[0]); input.value = ""; });
    document.getElementById("u-lib-q").addEventListener("input", (e) => { libQuery = e.target.value; drawLibrary(CI); });
    main.querySelector(".u-page").addEventListener("click", (e) => {
      const b = e.target.closest("[data-u]");
      if (!b) return;
      if (b.dataset.u === "lib-filter") { libFilter = b.dataset.f; main.querySelectorAll('[data-u="lib-filter"]').forEach((x) => x.setAttribute("aria-pressed", String(x === b))); drawLibrary(CI); }
      else if (b.dataset.u === "lib-all") { libAll = true; drawLibrary(CI); }
    });
    (async () => {
      if (!CI.S.library && !CI.S.libraryError) { try { CI.S.library = (await CI.api("api/library")).items; } catch (e) { CI.S.libraryError = e.message; } }
      drawLibrary(CI);
    })();
  }

  // ------------------------------------------------------------------------------------ library / run
  const skeletonHTML = (kicker, note) => `<div class="u-page ua"><header class="u-head ua-head"><div><a class="u-back" href="#/analyze">← Analyze another creative</a>
      ${kicker ? `<div class="kicker">${esc(kicker)}</div>` : ""}<h1 id="u-run-title">${note ? "Your creative" : '<span class="sk sk-line" style="display:block;width:340px"></span>'}</h1>${note ? `<p class="note">${esc(note)}</p>` : ""}</div></header>
    <div class="ua-layout"><aside class="ua-rail"><div class="panel ua-media sk" id="u-run-media" style="min-height:220px"></div></aside>
      <div class="ua-main"><section class="panel u-sec" id="u-run-progress">${U().skel(5)}</section></div></div></div>`;

  async function renderLibrary(main, CI, id) {
    const at = location.hash;
    main.innerHTML = skeletonHTML();
    try {
      const view = await CI.api(`api/library/${encodeURIComponent(id)}`);
      if (location.hash !== at) return;
      const c = view.creative || {};
      renderResult(main, CI, { c, view, url: c.media_url, ctx: { creative_id: id }, engineer: `#/library/${encodeURIComponent(id)}`,
        rerun: { url: `api/library/${encodeURIComponent(id)}/runs`, vs: `library:${id}` } });
    } catch (e) {
      main.innerHTML = `<div class="u-page">${U().errBox(e.status === 404 ? `There is no library creative ${id}` : "Could not load this creative", e.message)}<p><a class="btn" href="#/analyze">← Back</a></p></div>`;
    }
  }
  function progressHTML(run) {
    const video = run.creative && run.creative.media_type === "video";
    const steps = (run.steps || []).filter((s) => STEP[s.key] && s.status !== "skipped");
    return `<ol class="u-steps">${steps.map((s) => `<li class="u-step st-${esc(s.status)}">${window.CI.ICON[s.status] || window.CI.ICON.pending}<span>${esc(STEP[s.key](video))}</span></li>`).join("")}</ol>`;
  }
  /** ?vs=library:<id> | run:<run_id> on a re-analyze run: the reading it is compared with. */
  function parseVs(hash) {
    const m = String(hash || "").match(/[?&]vs=([^&#]+)/);
    if (!m) return null;
    const [kind, ...rest] = decodeURIComponent(m[1]).split(":");
    const id = rest.join(":");
    return (kind === "library" || kind === "run") && id ? { kind, id } : null;
  }
  async function baselineDiff(CI, vs, view) {
    try {
      const before = vs.kind === "library" ? await CI.api(`api/library/${encodeURIComponent(vs.id)}`) : (await CI.api(`api/runs/${encodeURIComponent(vs.id)}`)).view;
      return before && before.fingerprint ? diffFeatures(before, view) : null;
    } catch (_) { return null; }
  }
  async function renderRun(main, CI, id) {
    const at = location.hash, vs = parseVs(at);
    main.innerHTML = skeletonHTML(vs ? "Re-analyzing" : "Analyzing", "This takes about 20–30 seconds. You can stay on this page.");
    let shownMedia = false;
    const poll = async () => {
      if (location.hash !== at) return;
      let run;
      try { run = await CI.api(`api/runs/${encodeURIComponent(id)}`); } catch (e) {
        main.innerHTML = `<div class="u-page">${U().errBox(e.status === 404 ? "This analysis is no longer available" : "Could not load the analysis", e.status === 404 ? "Runs are kept while the app is running. Start a new one." : e.message)}<p><a class="btn" href="#/analyze">← Analyze a creative</a></p></div>`;
        return;
      }
      if (location.hash !== at) return;
      const c = run.creative || {};
      if (run.status === "done" && run.view && run.view.fingerprint) {
        const diff = vs ? await baselineDiff(CI, vs, run.view) : null;
        if (location.hash !== at) return;
        const lib = run.kind === "library";
        renderResult(main, CI, { c, view: run.view, url: run.preview_url, ctx: { run_id: id }, engineer: `#/run/${encodeURIComponent(id)}`, vs, diff,
          rerun: { url: `api/runs/${encodeURIComponent(id)}/rerun`, vs: lib ? `library:${c.creative_id}` : `run:${id}` } });
        return;
      }
      const t = document.getElementById("u-run-title");
      if (t) t.textContent = c.title || c.file_name || "Your creative";
      if (!shownMedia && run.preview_url) { const m = document.getElementById("u-run-media"); if (m) { m.classList.remove("sk"); m.innerHTML = preview(c, run.preview_url); shownMedia = true; } }
      const p = document.getElementById("u-run-progress");
      if (run.status === "failed") {
        const why = (run.steps || []).map((s) => s.error).filter(Boolean)[0];
        if (p) p.innerHTML = progressHTML(run) + U().errBox("We couldn't analyze this creative", why || "Something went wrong. Try again, or try another file.") + '<p><a class="btn" href="#/analyze">Try another creative</a></p>';
        return;
      }
      if (p) p.innerHTML = `<div class="kicker">Working on it</div>${progressHTML(run)}`;
      CI.later(poll, 1500);
    };
    poll();
  }

  window.CI_PAGES.analyze = (main, CI, hash) => {
    const h = hash || location.hash || "";
    let m;
    if ((m = h.match(/^#\/analyze\/library\/([^/?#]+)/))) return renderLibrary(main, CI, decodeURIComponent(m[1]));
    if ((m = h.match(/^#\/analyze\/run\/([^/?#]+)/))) return renderRun(main, CI, decodeURIComponent(m[1]));
    return renderStart(main, CI);
  };
  window.CI_PAGES.analyze.summary = summary;  // for tests
  window.CI_PAGES.analyze.glance = glance;
  window.CI_PAGES.analyze.diffFeatures = diffFeatures;
  window.CI_PAGES.analyze.parseVs = parseVs;
  window.CI_PAGES.analyze.LABEL = LABEL;      // friendly feature names, shared with the dashboard
})();
