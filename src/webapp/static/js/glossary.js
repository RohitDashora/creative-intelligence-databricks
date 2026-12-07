/* Creative Intelligence · the glossary. Short, plain-language definitions, consistent with the docs.

   window.CI_GLOSSARY = {
     terms,            // {key: {label, cat, def}}, cat = ai | st | mt | eng
     decorate(root),   // makes every <span class="term" data-term="key"> focusable; hover and focus show a popover;
                       // Escape closes it. Idempotent: safe to call again after every render.
     panel(el),        // renders a searchable glossary list, grouped by category, into el
   }                                                                                                              */
"use strict";
(() => {
  const CATS = { ai: "AI and models", st: "Statistics and measurement", mt: "Martech and media", eng: "Data engineering" };
  const ORDER = ["ai", "st", "mt", "eng"];
  const T = (label, cat, def) => ({ label, cat, def });

  const terms = {
    // ---- martech (mt)
    ctr: T("CTR (click-through rate)", "mt", "Clicks ÷ impressions: the share of people who see an ad and click it."),
    vcr: T("VCR (video completion rate)", "mt", "Completes ÷ starts: the share of video plays watched to the end."),
    cvr: T("CVR (conversion rate)", "mt", "Conversions ÷ clicks: the share of clicks that become a desired action, such as a purchase or sign-up."),
    cpa: T("CPA (cost per acquisition)", "mt", "Spend ÷ conversions. Lower is better."),
    roas: T("ROAS (return on ad spend)", "mt", "Revenue ÷ spend."),
    cpm: T("CPM (cost per thousand impressions)", "mt", "Spend ÷ impressions × 1,000."),
    impression: T("Impression", "mt", "One time an ad is shown."),
    placement: T("Placement", "mt", "Where in a channel the ad appears: feed, story, instream (before or within a video) or banner."),
    ctv: T("CTV (connected TV)", "mt", "Streaming apps on a TV. Usually unskippable."),
    "audience-segment": T("Audience segment", "mt", "A group of people targeted together, for example “Gen Z Urban Trendsetters”."),
    hook: T("Hook (first 3 seconds)", "mt", "The device that grabs attention before people scroll or skip: product reveal, face, bold text, a question, motion or a logo."),
    cta: T("CTA (call to action)", "mt", "What to do next: a button, URL, promo code, QR code, or a spoken line such as “Get Wonder today”."),
    "message-appeal": T("Message appeal", "mt", "Why you should care: value or price, functional benefit, emotion, social proof, urgency, or aspirational lifestyle."),
    "brand-mention": T("First brand mention", "mt", "When the brand is first seen or heard. Late branding risks people leaving before they know who the ad is for."),
    voiceover: T("Voiceover (VO) and music bed", "mt", "An off-screen narrator, and the background music under it."),

    // ---- model and data (ai)
    token: T("Token", "ai", "The unit a model reads and writes. Text becomes word pieces, images become patches, and video becomes frames over time plus audio. Cost and latency scale with tokens in and out."),
    prompt: T("Prompt", "ai", "The instructions sent with the media. Version 1 is generated from the taxonomy: role, creative context, rules, one block per feature, and the output contract. Later versions add Clarification lines."),
    rubric: T("Rubric", "ai", "The decision rules for one feature, for example which device dominates the first 3 seconds. The model's prompt and the human labelers use the same rubric."),
    "prompt-registry": T("Prompt registry", "ai", "Where prompt versions are stored and governed (the MLflow Prompt Registry, in Unity Catalog). Each version holds the full prompt the model reads, and a registered version never changes, so a result can always be traced to the exact text that produced it. Here fp-v1 is the taxonomy prompt and later versions add Clarification lines; images and still frames get the same clarifications."),
    alias: T("Alias (@production)", "ai", "A named pointer to one prompt version, like a git tag that can move. The pipeline and the app load @production; promoting a version means a person approves it and the prompt-iteration job moves the alias (its gate only recommends), and rolling back means moving it back."),
    "structured-output": T("Structured output", "ai", "Machine-readable JSON with fixed keys and allowed values, instead of prose, so the answer can be validated and written to a table."),
    multimodal: T("Multimodal model", "ai", "A model that takes more than one kind of input (text, images, video frames, audio) in one request and reasons across them."),
    llm: T("LLM (large language model)", "ai", "A large foundation model, pre-trained on huge amounts of text, images, audio and video, and steered by a prompt rather than retrained. Probabilistic: the same request can answer differently."),
    hallucination: T("Hallucination", "ai", "A fluent, confident answer that the input does not support. That is why we ask for evidence and evaluate before trusting an answer."),
    confidence: T("Confidence (self-reported)", "ai", "The model's own 0 to 1 estimate. Useful for ranking and review, but not a calibrated probability until it is checked against labels."),
    evidence: T("Evidence (grounding)", "ai", "A short quote or timestamp from the creative that supports the answer. It makes a disagreement debuggable."),
    applicability: T("Applicability", "ai", "Whether a feature exists in this creative at all. A creative with no speech has no speech rate."),
    "not-applicable": T("Not applicable", "ai", "The feature does not exist for this kind of creative, for example audio features for a still image. Shown as its own state, never as zero."),
    unknown: T("Unknown", "ai", "The model or the tools could not determine the value. Shown as its own state, never as zero or as a guess."),
    approximate: T("≈ Approximate", "ai", "A model's estimate of a timestamp, share, rate or tempo. It is not a measurement."),
    taxonomy: T("Taxonomy", "ai", "The fixed list of features, their allowed values and their definitions. The prompt is generated from it, so the two cannot drift apart."),
    "long-format": T("Long format (vs wide)", "st", "Long has one row per creative and feature, which keeps the schema stable and makes evaluation a join. Wide has one column per feature, which models and charts want; it is derived from long."),

    // ---- evaluation (st)
    "reference-label": T("Reference label", "st", "Our best stand-in for the true answer. It records where it came from: measured by tools, labelled by people, or taken from a dataset."),
    "ground-truth": T("Ground truth", "st", "The true answer. Real creatives do not come with it, which is why we use reference labels."),
    tolerance: T("Tolerance", "st", "How close a numeric answer must be to count as right, for example ±1.5 s per shot or ±25 words per minute."),
    accuracy: T("Accuracy", "st", "The share of labels where the model matches the reference exactly. Used for categories and yes/no features."),
    mae: T("MAE (mean absolute error)", "st", "The average size of the miss for numeric features, in the feature's own unit."),
    "precision-recall": T("Precision, recall and F1", "st", "Precision: of the boundaries we found, how many are real. Recall: of the real boundaries, how many we found. F1 is their harmonic mean."),

    // ---- analysis (st)
    lift: T("Lift", "st", "Observed ÷ expected, against the channel and placement baseline. Above 1 is better than its fair baseline, below 1 is worse."),
    baseline: T("Baseline (expected value)", "st", "What a creative would get if it performed like the average in the same channel and placement. Lift is measured against it."),
    ridge: T("Ridge regression", "st", "Linear regression with a penalty that shrinks coefficients. It is stable when features are correlated, and it estimates each level's effect while holding the others fixed."),
    xgboost: T("XGBoost (gradient boosting)", "st", "Many small decision trees, each correcting the last. It captures interactions that a marginal lift misses. Here it is a cross-check, not the recommender."),
    shap: T("SHAP", "st", "Splits a model's prediction into a fair contribution from each feature. The mean of the absolute SHAP values is the importance."),
    "z-score": T("z-score", "st", "How many standard errors a lift sits from 1.0. A z-score smaller than 2 in size is weak evidence."),
    simulated: T("Simulated", "st", "Generated by code, not observed. Here campaign performance, audiences and spend are simulated from effects written down in advance."),
    "planted-effect": T("Planted effect", "st", "An effect written into the simulated data in advance. Because we know the answer, the analysis can be checked: does it find what was planted?"),
    "association-causation": T("Association vs causation", "st", "Our lifts show what goes together in observational data, not what causes what. Proving cause needs a randomised test such as an A/B test or a holdout."),

    // ---- agents (ai)
    agent: T("Agent", "ai", "An LLM that decides which tools to call (SQL functions, Genie) and composes its answer from their results."),
    "tool-calling": T("Tool calling", "ai", "The model asks the application to run a named function with arguments, then reads the result."),
    "text-to-sql": T("Text-to-SQL", "ai", "Turning a question in plain language into SQL over governed tables. Genie does this here."),
    guardrail: T("Guardrail", "ai", "A rule that limits what an agent may do. Here the agent is recommend-only and never changes a campaign."),

    // ---- tools and platform
    "speech-to-text": T("Speech-to-text (ASR)", "ai", "Turns speech audio into words with timestamps. Here it is faster-whisper, on CPU."),
    vad: T("Voice activity detection (VAD)", "ai", "Finds the parts of the audio that contain speech."),
    rms: T("RMS loudness", "st", "The root-mean-square level of the waveform, in dBFS, mapped to a 0 to 1 energy. It is a different construct from perceived intensity."),
    "beat-tracking": T("Beat tracking", "st", "Estimates tempo in beats per minute from the onset strength. Reported only when the pulse is clear."),
    hsv: T("HSV colour classes", "st", "Each pixel is sorted by hue, saturation and value into classes such as dark, neutral, pastel, warm or cool. Fixed rules then give a colour tone."),
    "shot-boundary": T("Shot boundary", "st", "A cut or a gradual transition between shots, found by comparing frame signatures. Seconds per shot follow from the boundaries."),
    "unity-gateway": T("Unity Gateway", "eng", "Databricks' gateway in front of model endpoints. The app calls the model through it with an OpenAI-compatible client."),
    "service-principal": T("Service principal", "eng", "The app's own Databricks identity. Warehouse queries, volume reads and writes, and model calls run as it; the signed-in user comes from the request header."),
  };

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  // ------------------------------------------------------------------ popover (one shared element)
  let pop = null, cur = null, bound = false, seq = 0;

  function ensurePop() {
    if (!pop) {
      pop = document.createElement("div");
      pop.id = "gl-pop";
      pop.className = "gl-pop";
      pop.setAttribute("role", "tooltip");
      pop.hidden = true;
    }
    return pop;
  }

  // position: fixed, below the term unless there is no room, then above; clamped to the viewport
  function place(span) {
    const r = span.getBoundingClientRect();
    pop.style.left = "0px"; pop.style.top = "0px";
    const w = pop.offsetWidth, h = pop.offsetHeight;
    const vw = document.documentElement.clientWidth, vh = window.innerHeight;
    let top = r.bottom + 8;
    if (top + h > vh - 8 && r.top - h - 8 > 0) top = r.top - h - 8;
    const left = Math.min(Math.max(8, r.left), vw - w - 8);
    pop.style.top = top + "px";
    pop.style.left = left + "px";
  }

  function show(span) {
    const t = terms[span.dataset.term];
    if (!t || span === cur) return;
    const p = ensurePop();
    p.innerHTML = `<div class="gl-pop-cat">${esc(CATS[t.cat] || "")}</div><div class="gl-pop-term">${esc(t.label)}</div><p>${esc(t.def)}</p>`;
    // inside an open <dialog> (top layer) the popover must live inside the dialog, or it would sit beneath it
    const host = span.closest("dialog") || document.body;
    if (p.parentNode !== host) host.appendChild(p);
    p.hidden = false;
    cur = span;
    span.setAttribute("aria-describedby", "gl-pop");
    place(span);
  }

  function hide() {
    if (cur) cur.removeAttribute("aria-describedby");
    cur = null;
    if (pop) pop.hidden = true;
  }

  const termOf = (node) => (node && node.closest ? node.closest(".term[data-term]") : null);

  function bindOnce() {
    if (bound) return;
    bound = true;
    document.addEventListener("mouseover", (e) => { const s = termOf(e.target); if (s) show(s); });
    document.addEventListener("mouseout", (e) => { const s = termOf(e.target); if (s && s === cur && !s.contains(e.relatedTarget)) hide(); });
    document.addEventListener("focusin", (e) => { const s = termOf(e.target); if (s) show(s); });
    document.addEventListener("focusout", (e) => { if (termOf(e.target)) hide(); });
    document.addEventListener("keydown", (e) => {
      // Escape closes the popover first; a second Escape then closes any dialog around it
      if (e.key === "Escape" && cur) { e.preventDefault(); hide(); }
    });
    window.addEventListener("scroll", () => { if (cur) place(cur); }, { passive: true });
    window.addEventListener("resize", () => { if (cur) place(cur); });
  }

  // ------------------------------------------------------------------ decorate (idempotent)
  function decorate(root) {
    bindOnce();
    (root || document).querySelectorAll(".term[data-term]").forEach((s) => {
      if (s.dataset.glossary === "on") return;
      s.dataset.glossary = "on";
      s.setAttribute("tabindex", "0");
    });
  }

  // ------------------------------------------------------------------ panel (searchable list)
  function panel(el) {
    if (!el) return;
    const uid = "gl" + (++seq);
    el.innerHTML = `<div class="gl-panel">
      <div class="gl-tools"><label class="sr-only" for="${uid}-q">Search the glossary</label>
        <input id="${uid}-q" type="search" placeholder="Search terms or definitions" autocomplete="off"></div>
      <p class="gl-count" aria-live="polite"></p>
      <div class="gl-groups"></div>
    </div>`;
    const input = el.querySelector("input"), groups = el.querySelector(".gl-groups"), count = el.querySelector(".gl-count");
    const keys = Object.keys(terms);

    const draw = () => {
      const q = input.value.trim().toLowerCase();
      const hit = keys.filter((k) => {
        const t = terms[k];
        return !q || (t.label + " " + t.def + " " + k).toLowerCase().includes(q);
      });
      count.textContent = q ? `${hit.length} of ${keys.length} terms` : `${keys.length} terms`;
      if (!hit.length) { groups.innerHTML = `<p class="gl-empty">No term matches “${esc(input.value.trim())}”.</p>`; return; }
      groups.innerHTML = ORDER.map((cat) => {
        const items = hit.filter((k) => terms[k].cat === cat);
        if (!items.length) return "";
        return `<section class="gl-group" aria-label="${esc(CATS[cat])}"><h3>${esc(CATS[cat])}</h3><dl class="gl-list">${items.map((k) =>
          `<div class="gl-item"><dt>${esc(terms[k].label)}</dt><dd>${esc(terms[k].def)}</dd></div>`).join("")}</dl></section>`;
      }).join("");
    };
    input.addEventListener("input", draw);
    draw();
  }

  window.CI_GLOSSARY = { terms, decorate, panel };
})();
