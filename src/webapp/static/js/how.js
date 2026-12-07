/* js/how.js · "How it's built" (#/how, sub-anchors #/how/<section>). The app explains its own architecture:
   the models, algorithms and frameworks come from the registry the flow uses (window.CI_ENGINES, engines.js);
   the live facts come from /api/meta (identity, links, config, freshness, coverage) and /api/selfcheck.
   Registered as window.CI_PAGES.how(main, CI, hash). Helpers come from window.CI (app.js). */
"use strict";
window.CI_PAGES = window.CI_PAGES || {};
(() => {
  const SECTIONS = [
    ["system", "The system on one page"],
    ["models", "Every model we use"],
    ["algorithms", "Algorithms that look like models"],
    ["frameworks", "Python frameworks and libraries"],
    ["run", "A live run, step by step"],
    ["pipeline", "Pipeline vs app"],
    ["code", "Code map"],
    ["data", "Data the app reads and writes"],
    ["identity", "Identity and permissions"],
    ["config", "Configuration"],
    ["deploy", "Deploy and adapt"],
    ["api", "API reference"],
    ["limits", "Limits and honest gaps"],
  ];

  // The six build blocks of the pipeline: each ends in a table with a test.
  const BLOCKS = [
    { n: 1, name: "Assets", what: "Files in a volume, each with its license", table: "creative_manifest", tests: ["test_assets_manifest.py"] },
    { n: 2, name: "Fingerprint", what: "18 rows per ad from one model call", table: "creative_fingerprint", tests: ["test_fingerprint.py"] },
    { n: 3, name: "Evaluate", what: "References first, then scores per feature", table: "creative_reference_labels, fingerprint_eval", tests: ["test_reference.py", "test_evaluate.py"] },
    { n: 4, name: "Human loop", what: "People label; 08 drafts, registers, scores and gates prompt versions; a person approves; the job moves @production", table: "prompt_iteration_results", tests: ["test_labeling.py", "test_prompt_variants.py", "test_prompt_registry.py"] },
    { n: 5, name: "Analyse", what: "Lifts and importance on the simulated data; an XGBoost audience-fit model, trained, gated and served", table: "feature_lift, audience_feature_affinity, audience_fit_scores", tests: ["test_insights.py", "test_campaign_data.py", "test_audience_fit.py"] },
    { n: 6, name: "Serve", what: "Metric views define every KPI once; the dashboard, Genie, the app and the model endpoint read them", table: "metric views, creative_catalog", tests: ["test_metric_views.py", "test_creative_catalog.py", "test_webapp.py"] },
  ];

  // The app's own tables. Written by is the pipeline notebook that creates the table (src/notebooks).
  const TABLES = [
    ["creative_manifest", "read", "00 Setup", "The library list: titles, licences, volume paths"],
    ["creative_fingerprint", "read (model = CI_MODEL)", "02 Extract", "The stored fingerprint of a library creative"],
    ["creative_reference_labels", "read", "01 Measure (measured), 07 Import (human)", "Reference values that the fingerprint is compared with"],
    ["creative_transcripts", "read", "01 Measure", "Speech transcript of a video creative"],
    ["fingerprint_eval", "read (model = CI_MODEL)", "03 Evaluate", "Accuracy per feature and reference source"],
    ["fingerprint_eval_coverage", "read (model = CI_MODEL)", "03 Evaluate", "Which features have any reference label"],
    ["audience_feature_affinity", "read (model source)", "05 Insights", "Audience lift per feature level; the ridge result (conditional index)"],
    ["audience_segments", "read", "04 Campaign data (SIMULATED)", "The synthetic audience segments"],
    ["creative_segment_recommendations", "read (model source)", "05 Insights", "Top segments per creative and KPI, from the statistics (the fallback when the model is unavailable)"],
    ["creative_feature_levels", "read", "05 Insights", "Each creative's fingerprint as one level per feature (for the traits × audiences row)"],
    ["feature_lift", "read", "05 Insights", "Feature lifts with their z-scores (evidence dots)"],
    ["audience_fit_scores", "read", "12 Score (deployment job)", "The audience-fit model's ranking of every library creative × audience × KPI (@champion)"],
    ["campaign_kpis", "read (metric view)", "scripts/create_metric_views.py", "Overview KPI band, quarter comparison and Dashboard performance (SIMULATED)"],
    ["feature_performance_metrics", "read (metric view)", "scripts/create_metric_views.py", "Creative choices, What works and the traits × audiences lenses (SIMULATED)"],
    ["creative_performance_metrics", "read (metric view)", "scripts/create_metric_views.py", "Creatives that need attention: each creative against its expected KPI (SIMULATED)"],
    ["creative_library_metrics", "read (metric view)", "scripts/create_metric_views.py", "The library line on the Overview (counts by media type, orientation, labels)"],
    ["fingerprint_quality_metrics", "read (metric view)", "scripts/create_metric_views.py", "Fingerprint accuracy by feature, reference source and media type"],
    ["campaign_story", "read", "04 Campaign data (SIMULATED)", "The headline of the simulated spend story"],
    ["app_fingerprints", "write (INSERT)", "scripts/grant_app_permissions.py creates it", "Rows of each live run, one per feature, with run_id and uploaded_by"],
  ];

  // The app resources declared in resources/creative_intel.app.yml (valueFrom and uc_securable grants).
  const RESOURCES = [
    ["sql-warehouse", "CAN_USE", "Run the SQL that reads the demo tables and inserts app_fingerprints"],
    ["model-service", "EXECUTE on the model service", "Call the fingerprint model through Unity Gateway"],
    ["genie-space", "CAN_RUN", "Every Ask panel (Overview, Analyze); Genie runs its SQL as the caller, which is the app"],
    ["genie-fn-top-features, genie-fn-segments", "EXECUTE", "Two of the Genie space's SQL functions (creative_profile: grant script)"],
    ["creatives-volume", "READ VOLUME", "Read library media"],
    ["uploads-volume", "READ + WRITE VOLUME", "Uploads, model inputs, result.json and the thumbnail cache"],
    ["audience-fit-endpoint", "CAN_QUERY", "Score an uploaded creative on the audience-fit model (@champion) served at creative-intel-audience-fit"],
    ["SELECT on the demo schema", "one schema-level grant, by grant_app_permissions.py", "Read the tables and metric views in the Data section (an app may declare at most 20 resources, so tables are not resources)"],
    ["fingerprint_prompt (Prompt Registry)", "EXECUTE + CREATE FUNCTION + MANAGE on the demo schema, granted by grant_app_permissions.py", "Load @production (or a picked version) for live runs, and list the versions for the picker. The registry (Beta) has no read-only privilege yet; MANAGE is broad, so a production setup would keep prompts in a schema of their own."],
  ];

  const ROUTES = [
    ["GET", "/", "The app (single page)."],
    ["GET", "/api/health", "Liveness, the backend in use, warm-up state and the non-secret config."],
    ["GET", "/api/meta", "Identity, the signed-in user, links, freshness, coverage, config, notes."],
    ["GET", "/api/selfcheck", "Read-only checks of each declared resource as the app's identity. Shown in Identity."],
    ["GET", "/api/library", "The library creatives (manifest cards)."],
    ["GET", "/api/library/{id}", "Stored fingerprint, references, evaluation and insights for one creative."],
    ["GET", "/api/library/{id}/thumbnail", "JPEG thumbnail (cached in the uploads volume)."],
    ["GET", "/api/library/{id}/media", "The original file, with HTTP Range for video seeking."],
    ["GET", "/api/library/{id}/stages", "Stage visuals for a library creative, computed on demand and cached. Poll."],
    ["GET", "/api/library/{id}/assets/{name}", "Stage images: sampled frames, filmstrip, colour class maps."],
    ["GET", "/api/filters", "User pages: the brands, channels, audiences, formats and quarters to filter by."],
    ["GET", "/api/kpis", "Overview: the KPI band from campaign_kpis, with the previous-quarter comparison. SIMULATED."],
    ["GET", "/api/library-stats", "Overview: the library line from creative_library_metrics."],
    ["GET", "/api/overview/choices", "Overview: creative choices ranked by lift vs the same channel and placement, for one KPI. SIMULATED."],
    ["GET", "/api/overview/attention", "Overview: creatives furthest below and above their expected KPI (optional ?level= for a clicked choice). SIMULATED."],
    ["GET", "/api/overview/audiences", "Overview: per audience, the trait it responds to most and the model's best-fit creative. SIMULATED."],
    ["GET", "/api/dashboard/{tab}", "Dashboard: performance, features or affinity (with ?kpi=, ?lens= and the filters). SIMULATED."],
    ["POST", "/api/ask", "Ask the Genie space a question (optional conversation_id to follow up; creative_id or run_id puts that ad's profile in front of the question). Returns 202 and a job id."],
    ["GET", "/api/ask/{job_id}", "The Genie answer: text, the SQL it ran, the result rows, follow-up questions, and the message sent with context."],
    ["GET", "/api/prompts", "The prompt versions a live run can use: the default (@production) and every registered version, plus the link to the experiment's Prompts tab."],
    ["POST", "/api/library/{id}/runs", "Re-run the live pipeline on a library creative. Optional JSON {\"prompt\": alias, version name or number}; default @production. Returns 202 and the run URL."],
    ["POST", "/api/runs", "Upload an image or video (multipart file, optional form field prompt) and start a live run. Returns 202."],
    ["GET", "/api/runs", "The runs in memory, newest first."],
    ["GET", "/api/runs/{id}", "One run: steps, status, view. Poll every second."],
    ["GET", "/api/runs/{id}/media", "The uploaded file, or the transcoded model input."],
    ["GET", "/api/runs/{id}/stages", "Stage visuals for a run, with stage status and a revision counter."],
    ["GET", "/api/runs/{id}/assets/{name}", "Stage images for a run."],
  ];

  const ENV_ROWS = [
    // [variable, meta.config key or static value, set by, what it does]
    ["USE_MOCK_BACKEND", "mock", "src/app.yaml", "false runs against the workspace. true runs offline on generated data (the default when unset)."],
    ["DATABRICKS_WAREHOUSE_ID", "warehouse_id", "resource sql-warehouse", "The SQL warehouse for table reads and the app_fingerprints insert."],
    ["CI_MODEL", "model", "resource model-service (bundle variable model)", "The Unity Gateway model service for the fingerprint. Stored rows are keyed by it."],
    ["CI_CREATIVES_VOLUME", "creatives_volume", "resource creatives-volume", "The library volume (catalog.schema.volume). Also sets the catalog and schema when the uploads volume is unset."],
    ["CI_UPLOADS_VOLUME", "uploads_volume", "resource uploads-volume", "The uploads volume: originals, model inputs, result.json, thumbnails. Sets the catalog and schema."],
    ["CI_PROMPT_ALIAS", "prompt.alias", "default production", "The Prompt Registry alias whose version live runs use by default (the picker can choose another for one run). Moving the alias changes live runs within 5 minutes, without a redeploy."],
    ["CI_PROMPT_NAME", "prompt.name", "default <catalog>.<schema>.fingerprint_prompt", "The registry prompt that holds the full prompt versions. Derived from the catalog and schema when unset."],
    ["CI_VIDEO_MODE", "video_mode", "src/app.yaml (value native)", "native sends the MP4 with its audio in one request. frames sends 8 stills (for image-only models), with the tools' transcript and audio measurements as text in hybrid frames mode."],
    ["CI_AUDIO_FACTS", "audio_facts", "default true (not in app.yaml)", "Frames mode only: measure the soundtrack with the tools first and give the model the transcript as text (energy, tempo and speech rate are the tools' values). false records the sound features as unknown."],
    ["CI_WHISPER_MODEL", "whisper_model", "src/app.yaml (value base)", "The faster-whisper model size for speech rate. Shown as null when speech is disabled."],
    ["CI_MAX_CONCURRENT_RUNS", null, "src/app.yaml (value 2)", "How many live runs execute at once. The next one waits in the queue and says so."],
    ["HF_HOME", null, "src/app.yaml (value /tmp/hf)", "Hugging Face cache, so the faster-whisper model is downloaded once per app start."],
    ["HF_HUB_DISABLE_TELEMETRY", null, "src/app.yaml (value 1)", "Turns off Hugging Face telemetry."],
    ["OMP_NUM_THREADS", null, "src/app.yaml (value 2)", "Keeps numpy and CTranslate2 thread pools within the 2 vCPUs of the app."],
    ["NUMBA_CACHE_DIR", null, "src/app.yaml (value /tmp/numba)", "Numba's JIT cache, used by librosa for beat tracking."],
    ["CI_WORK_DIR", null, "default /tmp/creative-intel (not in app.yaml)", "Local scratch for uploads in progress, run files and the library cache."],
    ["CI_ENABLE_SPEECH", null, "default true (not in app.yaml)", "false skips the whisper warm-up and the speech-rate measure, with a note."],
    ["CI_ENABLE_LIBROSA", null, "default true (not in app.yaml)", "Read into the settings, but no code path reads it, so changing it has no effect."],
    ["CI_AUDIENCE_FIT_ENDPOINT", null, "src/app.yaml (resource audience-fit-endpoint)", "The Model Serving endpoint of the audience-fit model (@champion). Uploads are ranked on it; unset or unavailable, the app ranks with the statistics and says so."],
    ["CI_AUDIENCE_FIT_TIMEOUT_S", null, "default 25", "How long an upload waits for the endpoint (it scales to zero, so the first call can be slow) before falling back to the statistics."],
    ["CI_GENIE_SPACE_ID", "links.genie", "optional, commented in src/app.yaml", "When set, meta.links.genie opens the Genie space."],
    ["CI_DASHBOARD_ID", "links.dashboard", "optional, commented in src/app.yaml", "When set, meta.links.dashboard opens the Lakeview dashboard."],
    ["CI_LABELING_URL", "links.labeling_session", "optional, commented in src/app.yaml", "The labeling session link. Unset, the app reads session_url from labeling_session_items if it can; otherwise the link is null."],
    ["DATABRICKS_CONFIG_PROFILE", null, "your shell (local runs only)", "The Databricks CLI profile the SDK uses outside Databricks Apps. Apps inject the service principal instead."],
  ];

  const NOTEBOOKS = [
    ["00", "Setup: creatives into Unity Catalog", "creative_manifest"],
    ["01", "Reference labels: measured, not modelled", "creative_reference_labels, creative_transcripts"],
    ["02", "Extract: the Creative Fingerprint", "creative_fingerprint, fingerprint_runs"],
    ["03", "Evaluate: how good is the fingerprint", "fingerprint_eval, fingerprint_eval_coverage"],
    ["04", "Campaign data: simulated performance", "campaign_performance, audience_segments, campaign_story (SIMULATED)"],
    ["05", "Insights: which features work, for whom", "audience_feature_affinity, creative_segment_recommendations, feature_lift"],
    ["06", "Human reference labels: create the labeling session", "labeling session (MLflow Review App)"],
    ["07", "Human reference labels: import", "creative_reference_labels (source = human)"],
    ["08", "Prompt iteration: human labels to a better prompt", "prompt_iteration_results, fingerprint_experiments, MLflow evaluation runs (fingerprint_eval_dataset)"],
    ["09", "Document tables: the table and column comments", "comments on every table and view (last task of every job)"],
    ["10", "Creative catalog: one row per creative", "creative_catalog (metadata, layout, the 18 features side by side) and the table keys"],
    ["11", "Train the audience-fit model", "an MLflow run; a new version of audience_fit_model, @challenger"],
    ["12", "Score with @champion", "audience_fit_scores (SIMULATED)"],
    ["13", "Evaluate: challenger vs @champion", "metrics on the model version, gate.json, the approval tag when the gate passes"],
    ["14", "Approval check", "waits for the approval_check tag (a person's Approve)"],
    ["15", "Deploy", "@champion, the serving endpoint creative-intel-audience-fit, a smoke request"],
    ["16", "Prompt approval check", "waits for approval_check = Approved on the prompt version (a person, sync_prompts.py --approve)"],
    ["17", "Promote the prompt", "@production on the approved version (tags who approved it and when)"],
  ];

  const esc = (s) => window.CI.esc(s);
  const code = (s) => `<code>${esc(s)}</code>`;
  const pill = (k, extra) => window.CI_ENGINES.pill(k, extra);
  const fmtDate = (iso) => (iso ? window.CI.fmt.date(iso) : "not recorded");
  const slug = (s) => String(s).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");

  // ------------------------------------------------------------------------------------------ sections
  function head(id, n, title, lead) {
    return `<header class="how-h">
      <div class="how-kicker">${n}</div>
      <h2 id="h-${id}">${esc(title)}</h2>
      ${lead ? `<p class="how-lead">${lead}</p>` : ""}
    </header>`;
  }

  function sysSection() {
    const E = window.CI_ENGINES;
    const engines = Object.entries(E.ENGINES).map(([k, e]) => `<li class="eng-card">
        <div>${pill(k)}</div><h4>${esc(e.long)}</h4><p>${esc(e.what)}</p><p class="muted">${esc(e.trait)}</p></li>`).join("");
    const people = `<li class="eng-card eng-card-people"><div><span class="eng eng-people">People · offline</span></div>
        <h4>${esc(E.PEOPLE.title)}</h4><p>${esc(E.PEOPLE.what)}</p><p class="muted">Feeds Compare. Tools: ${esc(E.PEOPLE.tools)}.</p></li>`;
    const blocks = BLOCKS.map((b) => `<li class="block-card">
        <span class="block-n">${b.n}</span><h4>${esc(b.name)}</h4><p>${esc(b.what)}</p>
        <p class="block-table">Ends in ${code(b.table)}</p>
        <p class="muted">Done when ${b.tests.map((t) => code(t)).join(" and ")} pass.</p></li>`).join("");
    return `<section class="how-sec" id="sec-system" aria-labelledby="h-system">
      ${head("system", 1, "The system on one page", `One ad goes in. An LLM reads it while tools measure it, at the same time.
        The two readings are compared, and people add the judgements that tools cannot measure. The fingerprint is then
        joined to <span class="sim-word">simulated</span> performance to show audience fit, and Genie answers questions about
        the ad from the same governed tables.`)}
      <div class="how-flow" id="how-flow"></div>
      <p class="how-caption">Each node opens its chapter for one creative of the library. Colours are the engine kinds in the legend below.</p>
      <h3>Engine legend</h3>
      <ul class="eng-grid" aria-label="Engine kinds">${engines}${people}</ul>
      <h3>Six blocks, each ends in a table</h3>
      <p class="how-lead">The order the data moves in. Each block ends in a table that the next one
        reads, and has a test that says it is done. The live app is the last block (serve) and the live path for one
        creative.</p>
      <ol class="block-grid" aria-label="Build blocks">${blocks}</ol>
    </section>`;
  }

  function modelsSection() {
    const E = window.CI_ENGINES;
    const cards = E.MODELS.map((m) => `<article class="model-card" id="model-${slug(m.name)}">
        <header class="model-h">${pill(m.kind)}<h4>${esc(m.name)}</h4><div class="model-id">${code(m.id)}</div></header>
        <p class="model-used">${esc(m.used)}</p>
        <dl class="kv">
          <dt>Where it runs</dt><dd>${esc(m.where)}</dd>
          <dt>When it runs</dt><dd>${esc(m.when)}</dd>
          <dt>Why this one</dt><dd>${esc(m.why)}</dd>
          <dt>Code</dt><dd>${code(m.code)}</dd>
        </dl></article>`).join("");
    return `<section class="how-sec" id="sec-models" aria-labelledby="h-models">
      ${head("models", 2, "Every model we use", `Four kinds of engine (see the legend). An LLM reads and writes text,
        an ML model is trained for one task, an agent picks tools, and deterministic code gives the same answer every time.
        The chip on each card is its kind; the glossary explains the words.`)}
      <div class="model-grid">${cards}</div>
      <h3 id="algorithms-h">Algorithms that look like models</h3>
      <p class="how-lead">${pill("code")} These are fixed algorithms. They have no weights and no training data, so the same input always gives the same output.</p>
      <div class="table-wrap"><table class="how-table">
        <thead><tr><th scope="col">Algorithm</th><th scope="col">Library</th><th scope="col">What it does here</th><th scope="col">Code</th></tr></thead>
        <tbody>${E.ALGORITHMS.map((a) => `<tr><th scope="row">${esc(a.name)}</th><td>${esc(a.lib)}</td><td>${esc(a.used)}</td><td>${code(a.code)}</td></tr>`).join("")}</tbody>
      </table></div>
    </section>`;
  }

  function frameworksSection() {
    const groups = [["app", "In the app", "Imported by the running app (src/app.yaml, src/requirements.txt)."],
      ["both", "Both", "Used by the app and by the batch jobs."],
      ["pipeline", "Batch jobs only", "Only the notebooks and tests use these."]];
    const F = window.CI_ENGINES.FRAMEWORKS;
    const body = groups.map(([layer, title, note]) => {
      const items = F.filter((f) => f.layer === layer).map((f) => `<li class="fw-card">
          <h4>${esc(f.name)}</h4><p>${esc(f.role)}</p><p class="muted"><b>Why:</b> ${esc(f.why)}</p></li>`).join("");
      return `<div class="fw-group"><h3>${esc(title)}</h3><p class="muted">${esc(note)}</p><ul class="fw-grid">${items}</ul></div>`;
    }).join("");
    return `<section class="how-sec" id="sec-frameworks" aria-labelledby="h-frameworks">
      ${head("frameworks", 3, "Python frameworks and libraries", `Grouped by where they run. The app needs only what its
        routes call; the pipeline adds the training and evaluation stack. Pure Python, no build step for the page.`)}
      ${body}
    </section>`;
  }

  // The sequence diagram: browser, FastAPI, the uploads volume, the model, the in-process tools, the SQL warehouse.
  function runSVG() {
    const P = [
      { k: "b", x: 100, t: "Browser", s: "the signed-in user" },
      { k: "a", x: 300, t: "FastAPI", s: "uvicorn, 1 worker" },
      { k: "v", x: 500, t: "Uploads volume", s: "Files API" },
      { k: "g", x: 700, t: "Unity Gateway", s: "Gemini 4 Carbon" },
      { k: "m", x: 900, t: "Measure tools", s: "in process" },
      { k: "q", x: 1100, t: "SQL warehouse", s: "Delta tables" },
    ];
    const X = Object.fromEntries(P.map((p) => [p.k, p.x]));
    const life = P.map((p) => `<line class="sq-life" x1="${p.x}" y1="76" x2="${p.x}" y2="612"/>`).join("");
    const heads = P.map((p) => `<g class="sq-head"><rect x="${p.x - 84}" y="18" width="168" height="56" rx="10"/>
        <text x="${p.x}" y="42" text-anchor="middle" class="sq-t">${esc(p.t)}</text>
        <text x="${p.x}" y="60" text-anchor="middle" class="sq-s">${esc(p.s)}</text></g>`).join("");
    // arrow from a to b at y; label above (or below when dy > 0); dashed = response
    const msg = (a, b, y, label, o = {}) => {
      const x1 = X[a], x2 = X[b], dir = x2 > x1 ? 1 : -1;
      const tx = (x1 + x2) / 2, ly = y + (o.below ? 15 : -7);
      return `<g class="sq-msg${o.resp ? " resp" : ""}${o.cls ? " " + o.cls : ""}">
        <line x1="${x1 + dir * 4}" y1="${y}" x2="${x2 - dir * 4}" y2="${y}" marker-end="url(#how-arr)"/>
        <text x="${tx}" y="${ly}" text-anchor="middle">${esc(label)}</text></g>`;
    };
    const frame = `<g class="sq-par"><rect x="246" y="200" width="708" height="172" rx="10"/>
        <text x="262" y="216">3 · runs in parallel: asyncio.to_thread</text></g>`;
    const msgs = [
      msg("b", "a", 112, "1 · POST /api/runs (the file)"),
      msg("a", "b", 136, "202 Accepted, run id, then poll", { resp: true, below: true }),
      msg("a", "v", 180, "2 · store the original"),
      msg("a", "g", 240, "3a · fingerprint: one request", { cls: "llm" }),
      msg("g", "a", 266, "18 features, as JSON", { resp: true, below: true }),
      msg("a", "m", 310, "3b · shots, colour, audio, speech", { cls: "ml" }),
      msg("m", "a", 334, "measured rows", { resp: true, below: true }),
      msg("a", "q", 392, "4 · evaluate: stored eval + coverage"),
      msg("q", "a", 410, "rows; compared in process with the model rows", { resp: true, below: true, cls: "sq-quiet" }),
      msg("a", "q", 446, "5 · insights: affinity + segments"),
      msg("q", "a", 464, "ridge result per level (no training)", { resp: true, below: true, cls: "sq-quiet" }),
      msg("a", "v", 504, "6a · result.json"),
      msg("a", "q", 530, "6b · INSERT app_fingerprints"),
      msg("b", "a", 568, "poll GET /api/runs/{id}"),
      msg("b", "a", 594, "GET /api/runs/{id}/stages"),
    ].join("");
    return `<svg class="seq" viewBox="0 0 1200 620" role="img" aria-labelledby="seq-t seq-d">
      <title id="seq-t">Sequence of a live run</title>
      <desc id="seq-d">The browser posts the file to FastAPI. FastAPI stores the original in the uploads volume, runs the
        fingerprint through Unity Gateway and the measure tools in parallel, evaluates and scores insights from SQL tables,
        then persists result.json and inserts the rows into app_fingerprints. The browser polls the run meanwhile.</desc>
      <defs><marker id="how-arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
        <path d="M0,0 L10,5 L0,10 z"/></marker></defs>
      ${life}${frame}${heads}${msgs}
    </svg>`;
  }

  function runSection() {
    const steps = [
      ["POST /api/runs", "accepts the file (streamed to a temp file), checks the type and size, probes it with ffmpeg and returns 202 with the run id. The work runs in the background.", "main.create_run"],
      ["Store", "the original goes to the uploads volume through the Files API. A video that is not MP4 with H.264 is transcoded for the model first, and the model input is saved next to it.", "Pipeline._store"],
      ["Fingerprint and measure, in parallel", "3a: one request to the model with the MP4 (native) or 8 stills (frames), and the prompt version that @production points to (loaded at start-up, cached 5 minutes). 3b: shot detector, colour, loudness and beat, and speech-to-text, in worker threads. Stage visuals for the input and the request are built alongside.", "Pipeline._fingerprint, _measure"],
      ["Evaluate", "this run's model rows are compared with the measured rows in process, and with the stored evaluation tables from the warehouse for the library summary.", "Pipeline._evaluate, evaluate.compare"],
      ["Insights", "the audience-fit model ranks the audiences for this creative: one request to its serving endpoint (@champion), with the statistics tables as the fallback when the endpoint is asleep or unavailable. The reasons ('because') come from the audience affinity table. The app trains nothing.", "Pipeline._insights, results.insights_view"],
      ["Persist", "result.json goes to the uploads volume. The fingerprint rows are appended to app_fingerprints when the table and grant exist. A skipped insert is a note on the run, not a failure.", "Pipeline._persist"],
    ];
    const list = steps.map(([t, d, c], i) => `<li><span class="step-n">${i + 1}</span><div><b>${esc(t)}</b> ${esc(d)}
        <div class="step-code">${code(c)}</div></div></li>`).join("");
    return `<section class="how-sec" id="sec-run" aria-labelledby="h-run">
      ${head("run", 4, "A live run, step by step", `What happens between the upload and the finished result. Steps 3a and 3b
        run at the same time in worker threads, so the status poll keeps answering while the model call is in flight.`)}
      <div class="seq-wrap">${runSVG()}</div>
      <p class="how-caption">Solid arrows are calls, dashed arrows are responses. The browser polls the run while it works; the
        registry is in memory, and at most <b>2</b> runs execute at once (<code>CI_MAX_CONCURRENT_RUNS</code>).</p>
      <ol class="step-list">${list}</ol>
    </section>`;
  }

  function pipelineSection(meta) {
    const rows = [
      ["Scope", "All creatives in the library, read from creative_manifest.", "One creative per run: an upload, or a library creative re-run live."],
      ["Where it runs", "Serverless jobs (resources/*.job.yml).", "One Databricks App container, uvicorn with one worker."],
      ["Prompt version", "Notebook 02 registers any new code version in the Prompt Registry, then loads the one its prompt_alias parameter names (default production). Notebook 08 drafts a new version from the label disagreements, registers it, and loads each candidate by alias, name or version number, including versions created in the registry UI. Neither moves @production.", "Loads the version CI_PROMPT_ALIAS names (default production), cached 5 minutes; the prompt picker can run one creative on another version. If the registry cannot be read, it uses the code's fp-v1 and says so."],
      ["Fingerprint", "Notebook 02 extracts many creatives in parallel (the default is 8 workers, with retries). Writes creative_fingerprint and fingerprint_runs (with prompt_version and prompt_hash).", "One request per run, with retries. The rows are shown and appended to app_fingerprints."],
      ["Measurement", "Notebook 01 writes creative_reference_labels (source measured) and creative_transcripts.", "measure_creative runs in process for the one file. It is shown, and never written to the reference tables."],
      ["Evaluation", "Notebook 03 writes fingerprint_eval and fingerprint_eval_coverage, and logs MLflow tables.", "Compares this run's rows with the measured rows. The library summary comes from the stored tables."],
      ["Audience insights", "Notebook 05 trains the ridge regressions and XGBoost with SHAP, and writes audience_feature_affinity, creative_segment_recommendations, feature_lift and feature_importance.", "Reads them, and the metric views over them. Trains nothing."],
      ["Audience-fit model", "Notebook 11 trains one XGBoost model (all KPIs, held out by creative) and registers it in Unity Catalog as @challenger. Each new version starts the deployment job: 13 evaluates it against @champion, 14 waits for approval unless the gate approved it, 15 moves @champion and the serving endpoint, 12 re-scores audience_fit_scores.", "Library creatives read audience_fit_scores. Uploads call the serving endpoint (@champion); if it is asleep or unavailable, the statistics rank them, and the page says which."],
      ["Performance data", "Notebook 04 generates SIMULATED campaign data in two quarters (Q3 and Q4 2026; Q4 adds four audiences): campaign_performance, campaigns, audience_segments, campaign_story.", "Reads it through the metric views. Every performance number carries the SIMULATED label."],
      ["Creative catalog", "Notebook 10 writes creative_catalog: one row per creative with its metadata, layout (orientation, aspect ratio, platform fit) and the 18 features side by side, keyed to creative_fingerprint.", "Genie reads it for creative questions; the app reads the library line from its metric view."],
      ["Human labels", "Notebook 06 creates the labeling session (MLflow Review App); 07 imports the labels by majority vote; 08 evaluates prompt versions against them with mlflow.genai.evaluate.", "Shows the human rows in Compare when they exist. It does not write labels."],
      ["What it writes", "Delta tables in the demo schema.", "The uploads volume (original, model input, result.json, thumbnails) and app_fingerprints."],
    ];
    const L = (meta && meta.links) || {};
    const ext = (url) => ` <a href="${esc(url)}" target="_blank" rel="noopener" class="ext">Open in Databricks</a>`;
    const JOBS = [
      ["creative_intel_pipeline", "Creative Intelligence - multimodal fingerprint pipeline", "The full run: 00 setup, then 01 and 02, then 03 and 04, then 05 insights, 10 creative catalog and 09 document tables. 02 uses the prompt version its prompt_alias parameter names (default production)."],
      ["creative_intel_refresh_labels", "Creative Intelligence - refresh with human labels", "After labeling: 07 imports, then 03 evaluate, 04 campaign data, 05 insights, 10 creative catalog and 09 document tables again."],
      ["creative_intel_prompt_iteration", "Creative Intelligence - prompt iteration vs human labels", "The shape of a deployment job, for a prompt. propose (08): the LLM drafts Clarification lines from @production's disagreements on the train share of the human-labelled creatives (holdout_share, default 0.4) and the draft is registered as the next version. evaluation (08): mlflow.genai.evaluate once per version on the labelled creatives, every call a trace linked to its version, scores in prompt_iteration_results, and the gate (net held-out labels fixed ≥ promote_margin, default 3; broken ≤ max_new_regressions, default 2). The gate recommends, it never approves: nothing past it ends the run with 'nothing to approve'. approval_check (16) waits until a person approves the version (sync_prompts.py --approve, then repair the run); promote (17) moves @production; refresh re-runs the pipeline. Starts by hand or after the refresh-labels job."],
      ["creative_intel_audience_fit", "Creative Intelligence - audience-fit training", "11: trains the XGBoost audience-fit model on the SIMULATED campaign data, logs the run to the audience-fit experiment (metrics, SHAP, the table versions it read), links the deployment job to the registered model, and registers a new version as @challenger. A table-update trigger on campaign_performance, creative_fingerprint and creative_feature_levels starts it when new creatives or campaigns land (paused in development deploys)."],
      ["creative_intel_audience_fit_deployment", "Creative Intelligence - audience-fit deployment", "The model's MLflow 3 deployment job: it starts on every new model version with model_name and model_version. 13 evaluation (challenger vs @champion on the same held-out creatives; approves when the challenger is better by promote_margin, 2 %, and auto_approve is on) → 14 approval_check (otherwise waits until a person clicks Approve on the model version page) → 15 deploy (@champion and the serving endpoint) → 12 score → 09 document tables."],
    ];
    return `<section class="how-sec" id="sec-pipeline" aria-labelledby="h-pipeline">
      ${head("pipeline", 5, "Pipeline vs app", `The same code runs in two places. The batch pipeline computes everything for
        the library and trains the models. The app computes one creative, live, with the models already trained.`)}
      <div class="table-wrap"><table class="how-table pv">
        <thead><tr><th scope="col">Aspect</th><th scope="col">Pipeline (batch jobs)</th><th scope="col">App (live, one creative)</th></tr></thead>
        <tbody>${rows.map(([a, p, q]) => `<tr><th scope="row">${esc(a)}</th><td>${esc(p)}</td><td>${esc(q)}</td></tr>`).join("")}</tbody>
      </table></div>
      <h3>The jobs</h3>
      <div class="table-wrap"><table class="how-table">
        <thead><tr><th scope="col">Bundle job</th><th scope="col">What it runs</th></tr></thead>
        <tbody>${JOBS.map(([k, n, d]) => { const u = (L.jobs_by || {})[k.replace(/^creative_intel_/, "")] || (k === "creative_intel_pipeline" ? L.jobs : null);
          return `<tr><th scope="row">${code(k)}<div class="muted small">${esc(n)}</div>${u ? ext(u) : ""}</th><td>${esc(d)}</td></tr>`; }).join("")}</tbody>
      </table></div>
      <h3>MLflow: experiments, the prompt and the model</h3>
      <div class="table-wrap"><table class="how-table">
        <thead><tr><th scope="col">Where</th><th scope="col">What is logged there</th></tr></thead>
        <tbody>${MLFLOW_ROWS.map(([k, n, d]) => { const u = k.includes(".") ? k.split(".").reduce((o, x) => (o || {})[x], L) : L[k];
          return `<tr><th scope="row">${code(n)}${u ? ext(u) : '<div class="muted small">link not available</div>'}</th><td>${esc(d)}</td></tr>`; }).join("")}</tbody>
      </table></div>
    </section>`;
  }

  // the four experiments, the registered model and its endpoint (meta.links.experiments_by, model, serving)
  const MLFLOW_ROWS = [
    ["experiments_by.fingerprint_eval", "creative-intelligence-fingerprint-eval", "Notebook 03: the fingerprint scored per feature against measured, human and dataset references, one run per pipeline run."],
    ["experiments_by.human_loop", "creative-intelligence-human-loop", "The human loop in one place. Notebooks 06 and 07: the labeling session (Review App) and the human labels. Notebook 08: one mlflow.genai.evaluate run per prompt version against those labels. The Prompts tab holds fingerprint_prompt and @production."],
    ["experiments_by.audience_fit", "creative-intelligence-audience-fit", "Notebook 11: XGBoost training runs on SIMULATED campaign data, held out by creative (metrics, SHAP summary, the Delta versions read). Notebook 13: the deployment job's evaluation runs, challenger vs @champion, with gate.json."],
    ["model", "audience_fit_model (Unity Catalog)", "The registered audience-fit model; @champion is what scoring and serving use, @challenger the latest candidate. Its Overview tab shows the linked deployment job and its activity log."],
    ["jobs_by.audience_fit_deployment", "Deployment job (MLflow 3)", "Runs on every new model version: evaluation (challenger vs @champion on held-out creatives) → approval_check (auto-approved when the gate passes, otherwise a person clicks Approve on the model version page) → deploy (@champion + serving endpoint) → score."],
    ["serving", "creative-intel-audience-fit (Model Serving)", "Serves @champion, scale-to-zero; the app calls it for uploaded creatives."],
  ];

  function codeSection() {
    const inApp = new Set(["taxonomy", "fingerprint", "gateway", "measure", "evaluate", "insights", "prompt_registry", "prompt_variants", "audience_fit", "campaign_data"]);
    const pkg = [
      ["taxonomy.py", "The 18 features: one contract for the prompt, the rows and the tests."],
      ["fingerprint.py", "The model call: build the messages, send, parse the answer, write the rows."],
      ["gateway.py", "An OpenAI-compatible client for Unity Gateway; the SDK signs each request."],
      ["measure.py", "The four measured features: shot detector, colour, loudness and beat, speech rate."],
      ["evaluate.py", "Model against reference per feature, with a tolerance by output type."],
      ["insights.py", "Lifts, the ridge results, XGBoost with SHAP, segment scoring (and the Genie functions of the same names)."],
      ["reference.py", "Reference labels: where each value comes from (measured, human, dataset)."],
      ["campaign_data.py", "The SIMULATED campaign generator, with planted effects, in two quarters. The app reads its placement rules."],
      ["audience_fit.py", "The audience-fit model's training rows, features, held-out split, metrics and the champion/challenger gate."],
      ["audience_fit_model.py", "The registered model: a self-contained MLflow pyfunc around the XGBoost booster."],
      ["catalog.py", "The creative_catalog statement: one row per creative, the 18 features side by side."],
      ["metric_views.py", "The metric-view definitions and their parity checks against plain SQL (scripts/create_metric_views.py)."],
      ["table_docs.py", "Every table and column comment, applied by notebook 09 at the end of every job."],
      ["labeling.py", "Human label schemas and the majority-vote import (notebooks 06 and 07)."],
      ["prompt_variants.py", "The first prompt versions as code (fp-v1 to fp-v3) and the scoring for notebook 08. New versions can be made in the registry UI instead."],
      ["prompt_registry.py", "Prompt versions in the MLflow Prompt Registry: the full prompt per version, the render-back check, sync, resolve by alias or number, list, and promote (used only by sync_prompts.py to reset after a demo)."],
    ];
    const web = [
      ["main.py", "The routes. The entry point: uvicorn webapp.main:app."],
      ["user_api.py", "User pages: KPI and dashboard queries on the metric views (parameterized), the Genie ask jobs and their summaries."],
      ["insight_views.py", "Overview panels: creative choices, creatives that need attention, who responds to what."],
      ["service.py", "Warm-up, the live run pipeline, library views, thumbnails."],
      ["backend.py", "RealBackend: the warehouse, the Files API, the model client, Genie, links, probes."],
      ["mock_backend.py", "The same methods, offline, for development and tests."],
      ["stages.py", "Visual data for each stage: what the model gets, what it answers, what the tools measure."],
      ["results.py", "Shapes pipeline output for the page: fingerprint, evaluation, insights, the ad context for Genie."],
      ["media.py", "Upload checks, probing, transcoding, thumbnails."],
      ["runs.py", "The in-memory registry of runs, and the step definitions."],
      ["settings.py", "Environment to settings: names, limits, the optional links."],
      ["selfcheck.py", "GET /api/selfcheck: read-only checks as the app's identity, time-boxed."],
    ];
    const nb = NOTEBOOKS.map(([n, t]) => `<li>${code(n + " " + t.split(":")[0])} ${esc(t.split(": ").slice(1).join(": "))}</li>`).join("");
    const li = (rows, withFlag) => rows.map(([f, d]) => `<li><div>${code(f)}${withFlag && inApp.has(f.replace(".py", "")) ? ` <span class="tag">imported by the app</span>` : ""}</div><p>${esc(d)}</p></li>`).join("");
    return `<section class="how-sec" id="sec-code" aria-labelledby="h-code">
      ${head("code", 6, "Code map", `Where each part lives. The app imports ten modules from the pipeline package (tagged).
        The rest of the package runs only in the batch jobs and in the tests.`)}
      <div class="code-grid">
        <div><h3>src/creative_intel/ · the pipeline package</h3><ul class="code-list">${li(pkg, true)}</ul></div>
        <div><h3>src/webapp/ · the app</h3><ul class="code-list">${li(web, false)}</ul></div>
      </div>
      <div class="code-grid">
        <div><h3>src/webapp/static/ · the interface</h3><ul class="code-list">
          <li><div>${code("index.html")}</div><p>The shell and the load order of the scripts.</p></li>
          <li><div>${code("app.js")}</div><p>The router, creative pages, the Ask Genie panel, and the helpers that page modules share as window.CI.</p></li>
          <li><div>${code("js/engines.js")}</div><p>The registry: engine kinds, chapters, the models, algorithms and frameworks on this page.</p></li>
          <li><div>${code("js/flowmap.js")}</div><p>The flow map: one SVG, used on home, on creative pages and here.</p></li>
          <li><div>${code("js/home.js, js/how.js, js/glossary.js")}</div><p>Engineer page modules. Each lives in its own file.</p></li>
          <li><div>${code("js/persona.js, js/user_overview.js, js/user_analyze.js, js/user_dashboard.js, js/charts.js")}</div><p>The User persona (the default): the switch in the email chip, the three pages and their SVG charts.</p></li>
          <li><div>${code("js/archmap.js, js/architecture.js")}</div><p>The Architecture page: four interactive views of the system, built from the SVG sheets in static/arch.</p></li>
          ${((window.CI_CODEMAP_EXTRA) || []).map(([f, d]) => `<li><div>${code(f)}</div><p>${esc(d)}</p></li>`).join("")}
          <li><div>${code("css/shared.css")}</div><p>Tokens and components shared by every page. Per-page styles sit beside it.</p></li>
        </ul></div>
        <div><h3>Everything else</h3><ul class="code-list">
          <li><div>${code("src/app.yaml")}</div><p>The app's command and runtime environment. Resource values come from valueFrom.</p></li>
          <li><div>${code("src/notebooks/00–17")}</div><ol class="nb-list">${nb}</ol></li>
          <li><div>${code("resources/*.yml")}</div><p>The app, its resources, the uploads volume, the five jobs and the dashboard.</p></li>
          <li><div>${code("src/metric_views/")}</div><p>The metric views and their base views, as SQL with YAML (applied by scripts/create_metric_views.py, which checks each against plain SQL).</p></li>
          <li><div>${code("databricks.yml")}</div><p>Bundle variables and the dev and prod targets.</p></li>
          <li><div>${code("scripts/")}</div><p>grant_app_permissions.py (grants and --verify), sync_prompts.py (register prompt versions, list them, --approve a version with a reason, --promote fp-v5 to reset @production after a demo), create_genie_space.py, create_metric_views.py, document_tables.py, tag_and_certify.py, fetch_assets.py.</p></li>
          <li><div>${code("src/genie/")}</div><p>The Genie space as data: its tables, instructions, example SQL and SQL functions.</p></li>
          <li><div>${code("tests/")}</div><p>The pytest suite. It runs offline with the mock backend and synthetic media.</p></li>
        </ul></div>
      </div>
    </section>`;
  }

  function dataSection(meta) {
    const L = (meta && meta.links) || {};
    const tablesLink = (t) => (L.tables && L.tables[t]) ? ` <a href="${esc(L.tables[t])}" target="_blank" rel="noopener" class="ext">Open in Databricks</a>` : "";
    const fresh = (meta && meta.freshness) || {};
    const tableRows = TABLES.map(([t, rw, by, use]) => `<tr><th scope="row">${code(t)}${tablesLink(t)}</th>
        <td>${esc(rw)}</td><td>${esc(by)}</td><td>${esc(use)}</td></tr>`).join("");
    const vol = (name, path, rw, by, use) => `<tr><th scope="row">${esc(name)} ${code(path)}${
      L.volumes && L.volumes[name] ? ` <a href="${esc(L.volumes[name])}" target="_blank" rel="noopener" class="ext">Open in Databricks</a>` : ""}</th>
      <td>${esc(rw)}</td><td>${esc(by)}</td><td>${esc(use)}</td></tr>`;
    const freshRows = ["creative_manifest", "creative_fingerprint", "creative_reference_labels", "fingerprint_eval",
      "audience_feature_affinity", "creative_segment_recommendations", "campaign_performance"].map((t) =>
      `<li>${code(t)} last changed <b>${esc(fmtDate(fresh[t]))}</b></li>`).join("");
    return `<section class="how-sec" id="sec-data" aria-labelledby="h-data">
      ${head("data", 7, "Data the app reads and writes", `The app runs as its service principal. It reads the demo tables
        through the SQL warehouse and writes only to the uploads volume and to app_fingerprints. Table names come from the
        catalog and schema of the bundle, so they link to Catalog Explorer when the workspace is known.`)}
      <div class="table-wrap"><table class="how-table">
        <thead><tr><th scope="col">Table</th><th scope="col">Access</th><th scope="col">Written by</th><th scope="col">Used for</th></tr></thead>
        <tbody>${tableRows}</tbody>
      </table></div>
      <h3>Volumes</h3>
      <div class="table-wrap"><table class="how-table">
        <thead><tr><th scope="col">Volume</th><th scope="col">Access</th><th scope="col">Written by</th><th scope="col">Used for</th></tr></thead>
        <tbody>
          ${vol("creatives", "creatives/", "read", "00 Setup", "Library media, read when a library creative is shown or re-run")}
          ${vol("uploads", "uploads/<run>/", "read and write", "The app, per live run", "Original file, model_input.mp4, result.json and _cache/thumbnails")}
        </tbody>
      </table></div>
      ${promptBlock(meta)}
      <h3>Freshness</h3>
      <p class="how-lead">From information_schema, the last time each table changed (live):</p>
      <ul class="fresh-list">${freshRows}</ul>
      <p class="muted small">Creatives are real: openly licensed or free-licence stock, the licence recorded per creative. Campaign performance, audiences and spend are SIMULATED.</p>
    </section>`;
  }

  // The prompt version the app uses (meta.prompt), and what the registry holds.
  function promptBlock(meta) {
    const P = (meta && meta.prompt) || {};
    const L = (meta && meta.links) || {};
    const fromRegistry = P.source === "registry";
    const rules = Array.isArray(P.rules) && P.rules.length ? P.rules.map((r) => code(r)).join(" ") : "none";
    const link = L.prompt ? ` <a href="${esc(L.prompt)}" target="_blank" rel="noopener" class="ext">Open in Databricks</a>` : "";
    return `<h3>Prompt Registry</h3>
      <p class="how-lead">Why it is here: the prompt is what the human-in-the-loop evaluation improves. The MLflow
        <span class="term" data-term="prompt-registry">Prompt Registry</span> (in Unity Catalog) holds every version as the
        <b>full prompt</b> the model reads, registered in its video form (all 18 features). Version 1, fp-v1, is the taxonomy
        prompt, and the code keeps it as the fallback. Later versions add <code>Clarification:</code> lines under a feature's
        rubric, or worked examples. A registered version never changes; an <span class="term" data-term="alias">alias</span> is a
        pointer to one version, and <code>@production</code> is the one the pipeline and this app load.</p>
      <ul class="bullets">
        <li><b>One version, every form.</b> The code builds the image form (12 features, "visible", shares of the canvas) and the
          still-frames form (15 features, no audio) from the same clarifications, so image and video cannot drift apart. A
          clarification on a video-only feature does not appear in an image prompt.</li>
        <li><b>What a version can change:</b> the Clarification lines and the Worked examples section. Definitions, rubrics,
          allowed labels and the output format are the data contract in <code>taxonomy.py</code>: the parser, the tables and the
          dashboard depend on them.</li>
        <li><b>Checked on every load.</b> The code renders the version from its clarifications and compares it with the
          registered text. If they differ (the taxonomy changed, or the text was edited elsewhere), the pipeline stops with the
          difference and this app falls back to fp-v1 with a note. Nothing is applied silently.</li>
        <li><b>Notebook 08 drafts the next version.</b> It holds out a fixed share of the human-labelled creatives
          (<code>holdout_share</code>, default 0.4, chosen by creative id), sends <code>@production</code>'s disagreements on the
          rest to the LLM with each feature's rubric and allowed labels, and gets back at most one Clarification line per feature,
          or none when the human label looks wrong. It registers the result as the next version (<code>fp-v4</code> first, tagged
          <code>proposed-by-08</code> with the creatives it came from) and scores it against <code>@production</code> in the same
          run. The LLM drafts the rule; people judge it on the held-out labels.</li>
        <li><b>A person approves; the job moves @production.</b> The prompt-iteration job's gate only recommends a version
          (at least 3 more held-out labels fixed than broken, at most 2 broken). Read the runs side by side and the held-out
          numbers, compare the versions in the experiment's Prompts tab (only Clarification lines differ), approve with
          <code>sync_prompts.py --approve &lt;version&gt; --reason "…"</code> and repair the run: promote moves the alias and
          refresh re-runs the pipeline. A version can also be written by hand: copy one in the registry UI, add a Clarification line, tag it
          (<code>variant</code>, <code>derived_from</code>) and run 08 with its alias or number. Rows record the version in
          <code>prompt_version</code>.</li>
        <li><b>Try a candidate here.</b> The Prompt picker next to "Re-run live" (and on the upload box) runs one creative on any
          registered version; the run is marked <b>Non-production prompt</b> in its header, request and receipt.</li>
      </ul>
      <div class="table-wrap"><table class="how-table">
        <thead><tr><th scope="col">Prompt</th><th scope="col">Access</th><th scope="col">This app uses</th><th scope="col">Clarifications in it</th></tr></thead>
        <tbody><tr><th scope="row">${code(P.name || "<catalog>.<schema>.fingerprint_prompt")}${link}</th>
          <td>EXECUTE + CREATE FUNCTION + MANAGE on the schema (no read-only privilege yet)</td>
          <td>${P.variant ? `<b>${esc(P.variant)}</b>` : "not reported"}${fromRegistry && P.version != null ? `, version ${esc(P.version)}` : ""}${
            P.alias ? ` via ${code("@" + P.alias)}` : ""}${P.hash ? `<div class="muted small">prompt hash ${code(P.hash)}</div>` : ""}</td>
          <td>${rules}${P.examples ? " · worked examples" : ""}</td></tr></tbody>
      </table></div>
      ${P.source === "code" ? `<p class="muted small"><b>Registry not used:</b> ${esc(P.note || "the app could not read the registry")}. Live runs use the code's version, and their rows say so.</p>` : ""}
      ${P.drift ? `<p class="muted small"><b>Mismatch:</b> this version renders differently from the text it was registered with (the taxonomy changed). Register a new version.</p>` : ""}
      <p class="muted small">Stored library results keep the prompt version their rows were extracted with. After <code>@production</code> moves, live runs and stored results can differ until the pipeline job runs again.</p>`;
  }

  function identitySection(meta) {
    const id = (meta && meta.app_identity) || {};
    const user = (meta && meta.user) || {};
    const res = RESOURCES.map(([r, p, d]) => `<tr><th scope="row">${code(r)}</th><td>${esc(p)}</td><td>${esc(d)}</td></tr>`).join("");
    return `<section class="how-sec" id="sec-identity" aria-labelledby="h-identity">
      ${head("identity", 8, "Identity and permissions", `Two identities are involved. The app's service principal makes every
        workspace call. The signed-in user is shown in the header; it is not used to call the workspace.`)}
      <div class="id-grid">
        <div class="id-card"><h4>App service principal</h4>
          <dl class="kv"><dt>Name</dt><dd>${esc(id.display_name || "not reported")}</dd>
          <dt>ID</dt><dd>${code(id.user_name || "not reported")}</dd>
          <dt>Kind</dt><dd>${esc(id.kind || "not reported")}</dd></dl>
          <p class="muted small">The warehouse, the volumes, the model and Genie all see this identity.</p></div>
        <div class="id-card"><h4>Signed-in user</h4>
          <dl class="kv"><dt>Email</dt><dd>${esc(user.email || "not sent by the proxy")}</dd></dl>
          <p class="muted small">From the x-forwarded-email header, for display. Sign-in is done by the Databricks Apps proxy.</p></div>
      </div>
      <h3>Declared resources</h3>
      <p class="how-lead">The app's resources in <code>resources/creative_intel.app.yml</code>. Each one is granted on deploy; the
        grant script adds the rest.</p>
      <div class="table-wrap"><table class="how-table">
        <thead><tr><th scope="col">Resource</th><th scope="col">Permission</th><th scope="col">What it lets the app do</th></tr></thead>
        <tbody>${res}</tbody>
      </table></div>
      <h3>Live self-check</h3>
      <p class="how-lead">Read only. Each row runs as the app's identity: a <code>SELECT 1</code> on the warehouse and on every table,
        a listing of each volume, the Genie space's metadata, the prompt alias lookup, and the warm-up state. Nothing is written, and no model
        completion is sent. The model grant is checked by the grant script instead.</p>
      <div class="check-bar">
        <button type="button" class="how-btn" id="how-check-run">Run again</button>
        <span id="how-check-sum" class="muted" aria-live="polite">Running…</span>
      </div>
      <div class="table-wrap"><table class="how-table check-table">
        <thead><tr><th scope="col">Check</th><th scope="col">Resource</th><th scope="col">Result</th><th scope="col">Detail</th><th scope="col">Time</th></tr></thead>
        <tbody id="how-check-table"><tr><td colspan="5" class="muted">Running the checks…</td></tr></tbody>
      </table></div>
      <p class="muted small">To verify every grant from your machine, run:</p>
      <pre class="cmd">.venv/bin/python scripts/grant_app_permissions.py --profile &lt;profile&gt; --catalog &lt;catalog&gt; --app-name &lt;app&gt; --verify</pre>
      <p class="muted small">It checks the warehouse, the endpoint, the Genie space, the volumes, the tables, the functions, the
        model service and the prompt, and exits non-zero when one is missing.</p>
    </section>`;
  }

  function configSection(meta) {
    const c = (meta && meta.config) || {};
    const L = (meta && meta.links) || {};
    const now = (key) => {
      if (key === "mock") return c.mock == null ? "not reported" : c.mock ? "mock (offline)" : "workspace";
      if (key === "links.genie") return L.genie ? "linked" : "not set";
      if (key === "links.dashboard") return L.dashboard ? "linked" : "not set";
      if (key === "links.labeling_session") return L.labeling_session ? "linked" : "not set";
      if (key && key.startsWith("prompt.")) {
        const k = key.slice("prompt.".length), P = (meta && meta.prompt) || {};
        const v = P[k] != null && P[k] !== "" ? P[k] : c["prompt_" + k];  // meta.prompt first, then meta.config
        return v == null || v === "" ? "not reported" : String(v);
      }
      if (key && key.startsWith("links.")) return "";
      const v = c[key];
      return v == null || v === "" ? "not set" : String(v);
    };
    const rows = window.CI_ENGINES ? ENV_ROWS.map(([v, k, by, what]) => `<tr>
        <th scope="row">${code(v)}</th>
        <td>${k ? code(now(k)) : `<span class="muted">static</span>`}</td>
        <td>${esc(by)}</td><td>${esc(what)}</td></tr>`).join("") : "";
    return `<section class="how-sec" id="sec-config" aria-labelledby="h-config">
      ${head("config", 9, "Configuration", `Every setting comes from the environment. In the deployed app most values come
        from the bundle through <code>valueFrom</code>, so nothing workspace-specific is hardcoded. The "Now" column is this
        instance's value.`)}
      <div class="table-wrap"><table class="how-table cfg">
        <thead><tr><th scope="col">Variable</th><th scope="col">Now</th><th scope="col">Set by</th><th scope="col">What it does</th></tr></thead>
        <tbody>${rows}</tbody>
      </table></div>
      <h3>Swap the model, the prompt version or the video mode</h3>
      <ul class="bullets">
        <li><b>Another prompt version:</b> move the alias, not the code, in the experiment's Prompts tab
          (<code>scripts/sync_prompts.py --promote fp-v5</code> only resets it after a demo: fp-v5, version 6, is the approved production prompt). Live runs use
          it within 5 minutes; the stored library results change when the pipeline job runs again. To try a version for one run,
          use the Prompt picker next to "Re-run live"; no redeploy.</li>
        <li><b>Another model service:</b> change the bundle variable <code>model</code> in databricks.yml to a Unity Gateway model
          service that accepts video, redeploy, and grant it with the grant script. The model-service resource follows the variable.</li>
        <li><b>An image-only model:</b> set <code>CI_VIDEO_MODE</code> to <code>frames</code> in src/app.yaml. The app then sends
          8 stills, measures the soundtrack with its tools first, and gives the model the transcript and the measurements as
          text: energy, tempo and speech rate are marked "measured by tools" (not the model's reading, not counted in its
          accuracy), and the sound design is the model's judgement from the transcript.</li>
        <li><b>Local:</b> the same variables work from the shell. Set <code>USE_MOCK_BACKEND=true</code> to skip the workspace.</li>
      </ul>
    </section>`;
  }

  function deploySection() {
    return `<section class="how-sec" id="sec-deploy" aria-labelledby="h-deploy">
      ${head("deploy", 10, "Deploy and adapt", `The bundle deploys the pipeline and the app. The targets are in databricks.yml:
        <b>dev</b> (development mode, your name in the app name) and <b>prod</b> (the stable app name <code>creative-intel</code>).`)}
      <h3>Deploy</h3>
      <pre class="cmd">databricks bundle validate -t dev --profile &lt;profile&gt;
databricks bundle deploy -t dev --profile &lt;profile&gt;
databricks bundle run creative_intel_pipeline -t dev --profile &lt;profile&gt;     # once: creates the tables
databricks bundle run creative_intel_app -t dev --profile &lt;profile&gt;          # deploys and starts the app
.venv/bin/python scripts/grant_app_permissions.py --profile &lt;profile&gt; --catalog &lt;catalog&gt; --app-name &lt;app&gt; --genie-run
.venv/bin/python scripts/grant_app_permissions.py --profile &lt;profile&gt; --catalog &lt;catalog&gt; --app-name &lt;app&gt; --verify</pre>
      <p class="muted small">Use <code>-t prod</code> for the stable app. The Genie space (and its SQL functions) is created once with
        scripts/create_genie_space.py (see the README).</p>
      <h3>Run it locally with the mock backend</h3>
      <pre class="cmd">cd src && USE_MOCK_BACKEND=true ../.venv/bin/python -m uvicorn webapp.main:app --port 8000
# then open http://127.0.0.1:8000    ·    tests: .venv/bin/python -m pytest -q tests</pre>
      <p class="muted small">The mock returns canned measurements and fingerprints built with the real parser, with no workspace calls.</p>
      <h3>Point the app at another catalog</h3>
      <ol class="bullets numbered">
        <li>Change the <code>catalog</code> variable in databricks.yml (or pass <code>--var catalog=&lt;catalog&gt;</code>).</li>
        <li>Run the pipeline job once, so the tables exist in that catalog.</li>
        <li>Deploy, then run the grant script with the same <code>--catalog</code>.</li>
      </ol>
      <p class="muted small">The app resources and the table names derive from the catalog and schema variables, so src/app.yaml does not change.</p>
      <h3>Add a feature</h3>
      <p>Features are declared once, in <code>src/creative_intel/taxonomy.py</code>. The model prompt is built from that list
        (fingerprint.py reads taxonomy.FEATURES), and the rows and tests use it too. The module asserts that there are 18, so a new
        feature is a deliberate change: update that assert and the tests with it, then run the pipeline again (02, 03, 05).</p>
      <h3>Replace the simulated performance</h3>
      <p>Notebook 04 generates <code>campaign_performance</code>, <code>audience_segments</code> and <code>campaign_story</code> from
        <code>campaign_data.py</code>. To use delivery data, write a table with the columns notebook 05 reads (the keys in
        <code>insights.PERFORMANCE_KEYS</code> and the measures <code>impressions</code>, <code>clicks</code>, <code>conversions</code>,
        <code>spend</code> and <code>revenue</code>), point 05 at it, and run 05. The app and Genie read the same tables, so
        nothing else changes. Label the data as real in the UI copy, and remove the SIMULATED stamps only when it is.</p>
    </section>`;
  }

  function apiSection() {
    return `<section class="how-sec" id="sec-api" aria-labelledby="h-api">
      ${head("api", 11, "API reference", `The JSON API, in the order a client uses it. FastAPI generates the interactive reference
        from the code, with the schemas and a try-it form.`)}
      <p><a class="how-btn link" href="docs" target="_blank" rel="noopener">Open the FastAPI reference (/docs)</a>
        <a class="how-btn link ghost" href="openapi.json" target="_blank" rel="noopener">openapi.json</a></p>
      <div class="table-wrap"><table class="how-table api-table">
        <thead><tr><th scope="col">Method</th><th scope="col">Path</th><th scope="col">What it does</th></tr></thead>
        <tbody>${ROUTES.map(([m, p, d]) => `<tr><td><span class="verb verb-${m.toLowerCase()}">${m}</span></td><th scope="row">${code(p)}</th><td>${esc(d)}</td></tr>`).join("")}</tbody>
      </table></div>
    </section>`;
  }

  function limitsSection(meta) {
    const cov = (meta && meta.coverage && meta.coverage.text) || "The reference coverage is not reported yet.";
    const story = (meta && meta.campaign_story && meta.campaign_story.headline) || null;
    return `<section class="how-sec" id="sec-limits" aria-labelledby="h-limits">
      ${head("limits", 12, "Limits and honest gaps", `What this demo does not show, and where the app is simpler than a
        production system.`)}
      <ul class="bullets limits">
        <li><b>Performance is SIMULATED.</b> Campaign data, audiences and spend come from documented planted effects. The lifts are
          associations, not causal effects.${story ? ` Live headline: <i>${esc(story)}</i>` : ""}</li>
        <li><b>Reference coverage:</b> ${esc(cov)} The features without a reference are listed, not scored. Tools measure four
          features (scene cuts, colour tone, acoustic energy, speech rate); people label seven judgement features; the live
          count also includes dataset annotations.</li>
        <li><b>Model answers vary.</b> The same creative can get a different fingerprint on a re-run. The stability panel of a library
          creative lists the levels that changed.</li>
        <li><b>The run registry is in memory.</b> A restart clears the run list. Each finished run's result.json stays in the uploads
          volume, but this app does not reload it.</li>
        <li><b>One worker, two runs at a time</b> (<code>CI_MAX_CONCURRENT_RUNS</code>). A third run waits in the queue, and says so.</li>
        <li><b>Uploads:</b> images up to 10 MB (jpg, png, webp); videos up to 20 MB and 60 s (mp4, mov). A video that needs transcoding
          and comes out above 20 MB is refused, because the model accepts only that size inline.</li>
        <li><b>Speech rate waits for the model.</b> After a restart the faster-whisper model is loaded first; a run waits up to 45 s for it.
          If it is still not ready, the run says that speech rate was not measured.</li>
        <li><b>Genie answers in 10–30 s, up to 90 s.</b> On Analyze the app puts the ad's profile in front of the question, so an upload
          that is not in the tables still gets an answer about itself. Answers are recommend-only and describe patterns in the simulated data.</li>
        <li><b>Inline video is capped at 20 MB</b> and the library is a sample of openly licensed creatives. Results describe those
          creatives, not your campaigns.</li>
        <li><b>The audience-fit model is trained on simulated data.</b> Its held-out numbers say how well it recovers the planted
          effects, not how it would do on your campaigns. Its endpoint scales to zero, so the first upload after a quiet spell can
          wait for it; the app then ranks with the statistics and says so.</li>
        <li><b>The model approves itself in this demo.</b> The deployment job (MLflow 3, Public Preview) sets the approval tag
          itself when a new version beats @champion by the margin. In production a governed tag policy restricts who may approve,
          and the job runs as a minimal service principal.</li>
        <li><b>The Prompt Registry is in Beta.</b> It has no read-only privilege yet, so the app identity holds MANAGE on the demo
          schema to read prompts. If the app cannot read it, live runs use the code's fp-v1 and the prompt chip says so. Promotion
          moves an alias, only after a person approves (sync_prompts.py --approve, then the job's promote step); notebook 08 only
          drafts and scores versions, and the stored results change only when the pipeline runs again.</li>
        <li><b>The proposer is in-sample by construction.</b> Its draft fits the creatives it was written from; only the held-out
          labels test it. In the latest iteration that is 46 human labels on 9 held-out creatives: fp-v5 fixed 4 and broke none (52.2 to
          60.9 %), past the gate's margin of 3, and a person approved it. Re-running the same prompt moves 2 to 4 labels, so keep
          labelling: the next decision needs more than 46.</li>
        <li><b>A version can change only its Clarification lines and worked examples.</b> Other edits are refused by the
          render-back check; changing a rubric or a label is a taxonomy change in code.</li>
        <li><b>Automatic prompt optimisation is not used yet.</b> mlflow.genai.optimize_prompts rewrites the whole prompt and needs more
          labels and model calls than the human labels we have (109 on 22 creatives); notebook 08's proposer only edits Clarification lines.</li>
        <li><b>app_fingerprints is optional.</b> If the table or its grant is missing, the run still writes result.json and records a note.</li>
      </ul>
    </section>`;
  }

  // ------------------------------------------------------------------------------------------ page
  function chips(meta) {
    const w = (meta && meta.warmup) || {};
    const sp = w.speech ? w.speech.status : "not reported";
    const tp = w.tempo ? w.tempo.status : "not reported";
    return `<div class="how-chips">
      <span class="chip">Model <b>${esc((meta && meta.model) || "not reported")}</b></span>
      ${promptChip(meta)}
      <span class="chip">Measure <b>${esc((meta && meta.measure_version) || "–")}</b></span>
      <span class="chip">Features <b>${esc((meta && meta.n_features) || "–")}</b></span>
      <span class="chip">Speech-to-text <b>${esc(sp)}</b></span>
      <span class="chip">Tempo <b>${esc(tp)}</b></span>
    </div>`;
  }

  function promptChip(meta) {
    const P = (meta && meta.prompt) || {};
    const name = P.variant || (meta && meta.prompt_version) || "–";
    let where = "";
    if (P.source === "registry") where = `${P.version != null ? ` · v${esc(P.version)}` : ""}${P.alias ? ` · @${esc(P.alias)}` : ""}`;
    else if (P.source === "code") where = " · code fallback";
    const title = P.source === "code" ? P.note || "the registry could not be read" : P.uri || "";
    return `<span class="chip"${title ? ` title="${esc(title)}"` : ""}>Prompt <b>${esc(name)}</b>${where}${P.drift ? " · drift" : ""}</span>`;
  }

  function toc() {
    return `<nav class="how-toc" aria-label="On this page">
      <p class="toc-title">On this page</p>
      <ol>${SECTIONS.map(([id, t], i) => `<li><a href="#/how${i ? "/" + id : ""}" data-sec="${id}">${esc(t)}</a></li>`).join("")}</ol>
    </nav>`;
  }

  function skeleton() {
    return `<div class="sk sk-line" style="width:40%"></div><div class="sk sk-line" style="width:70%"></div>
      <div class="sk sk-line" style="width:55%"></div>`;
  }

  function draw(main, CI, meta) {
    const body = [sysSection(), modelsSection(), frameworksSection(), runSection(), pipelineSection(meta), codeSection(),
      dataSection(meta), identitySection(meta), configSection(meta), deploySection(), apiSection(), limitsSection(meta)].join("");
    main.innerHTML = `<div class="how-layout" id="how-root">
      ${toc()}
      <article class="how-body">
        <header class="how-hero">
          <p class="how-eyebrow">How it's built</p>
          <h1>How this app is built</h1>
          <p class="how-lead big">The app explains itself. The models, frameworks, tables and permissions below come from the code and
            from the registry the app runs on (static/js/engines.js). The values marked by the chips and the tables are from this
            running instance.</p>
          <p class="how-lead"><a class="btn btn-sm" href="#/demo/architecture/platform">See the interactive architecture →</a></p>
          ${chips(meta)}
        </header>
        ${body}
      </article>
    </div>`;
    wireFlow(main, CI);
    wireCheck(main, CI);
    spy(main);
    if (window.CI_GLOSSARY) window.CI_GLOSSARY.decorate(main);
  }

  function wireFlow(main, CI) {
    const el = main.querySelector("#how-flow");
    if (!el || !CI.FLOWMAP) return;
    const draw = () => {
      const id = CI.tourId ? (CI.tourId("video") || CI.tourId("image")) : null;
      CI.FLOWMAP.render(el, id ? { status: {}, href: (k) => `#/library/${id}/${k}`, size: "full" } : { status: {}, size: "full" });
    };
    if (CI.ensureLibrary) CI.ensureLibrary().then(draw); else draw();
  }

  // The self-check table: ticks, crosses, skips. Re-runs on demand; a stale response never overwrites a newer one.
  let checkSeq = 0;
  function wireCheck(main, CI) {
    const btn = main.querySelector("#how-check-run");
    const run = () => {
      const mine = ++checkSeq;
      const sum = main.querySelector("#how-check-sum");
      const tbody = main.querySelector("#how-check-table");
      if (!tbody) return;
      if (sum) sum.textContent = "Running…";
      CI.api("api/selfcheck").then((r) => {
        if (mine !== checkSeq || !main.querySelector("#how-check-table")) return;
        renderCheck(main, r);
      }).catch((e) => {
        if (mine !== checkSeq || !main.querySelector("#how-check-table")) return;
        tbody.innerHTML = `<tr><td colspan="5">${CI.alertBox("The self-check could not run", e.message)}</td></tr>`;
        if (sum) sum.textContent = "Not run";
      });
    };
    if (btn) btn.addEventListener("click", run);
    run();
  }

  const ICON_FOR = { ok: "done", failed: "failed", skipped: "skipped" };
  function renderCheck(main, r) {
    const CI = window.CI;
    const tbody = main.querySelector("#how-check-table");
    const sum = main.querySelector("#how-check-sum");
    tbody.innerHTML = (r.checks || []).map((c) => `<tr class="chk chk-${c.status}">
        <th scope="row"><span class="chk-ico" aria-hidden="true">${CI.ICON[ICON_FOR[c.status]] || ""}</span>
          <span class="sr-only">${esc(c.status)}: </span>${esc(c.label)}</th>
        <td>${c.resource ? code(c.resource) : `<span class="muted">n/a</span>`}</td>
        <td><span class="badge ${c.status === "ok" ? "b-app" : c.status === "failed" ? "b-fail" : "b-na"}">${esc(c.status)}</span></td>
        <td class="chk-detail">${esc(c.detail || "")}</td>
        <td class="num">${c.ms ? esc(c.ms) + " ms" : "–"}</td></tr>`).join("");
    const cnt = r.counts || {};
    if (sum) sum.innerHTML = `<b>${esc(cnt.ok || 0)}</b> ok · <b>${esc(cnt.failed || 0)}</b> failed · <b>${esc(cnt.skipped || 0)}</b> skipped
      · ${esc(((r.elapsed_ms || 0) / 1000).toFixed(1))} s · overall <b>${esc(r.status)}</b>`;
  }

  // Sub-anchors: the section headings are the destinations; the table of contents follows the scroll.
  function jump(sec) {
    const root = document.getElementById("how-root");
    if (!root) return;
    const target = sec === "system" ? null : document.getElementById("sec-" + sec);
    if (target) target.scrollIntoView({ block: "start" }); else window.scrollTo(0, 0);
    setCurrent(sec);
  }
  function setCurrent(sec) {
    document.querySelectorAll(".how-toc a").forEach((a) => {
      if (a.dataset.sec === sec) a.setAttribute("aria-current", "location"); else a.removeAttribute("aria-current");
    });
  }
  function spy(main) {
    if (!("IntersectionObserver" in window)) return;
    const io = new IntersectionObserver((entries) => {
      if (!main.querySelector("#how-root")) { io.disconnect(); return; }
      const hit = entries.filter((e) => e.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top)[0];
      if (hit) {
        const id = hit.target.id.replace("sec-", "");
        setCurrent(id);
        if (history.replaceState && location.hash.startsWith("#/how")) {
          const want = id === "system" ? "#/how" : `#/how/${id}`;
          if (location.hash !== want) history.replaceState(null, "", want);
        }
      }
    }, { rootMargin: "-70px 0px -65% 0px" });
    main.querySelectorAll(".how-sec").forEach((s) => io.observe(s));
  }

  window.CI_PAGES.how = (main, CI, hash) => {
    const want = ((hash || "").match(/^#\/how\/([\w-]+)/) || [])[1] || "system";
    if (main.querySelector("#how-root")) { jump(want); return; }
    document.title = "How it's built · Creative Intelligence";
    main.innerHTML = skeleton();
    const ready = CI.S.meta ? Promise.resolve(CI.S.meta) : CI.api("api/meta").then((m) => { CI.S.meta = m; return m; });
    ready.then((meta) => {
      if (!main.isConnected || !location.hash.startsWith("#/how")) return;
      draw(main, CI, meta);
      jump(want);
    }).catch((e) => {
      if (!main.isConnected) return;
      main.innerHTML = CI.alertBox("Could not load the app metadata", e.message);
    });
  };
})();
