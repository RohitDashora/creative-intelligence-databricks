/* Creative Intelligence · the interactive architecture (the Architecture page, js/architecture.js; #/demo/architecture[/<tab>[/<node>]]).
   Registers window.CI_ARCH = { mount(el, CI, hash), NODES, EDGES, LANES, TABS, LOOPS, WALK, JOBS_INFO } and, under node,
   module.exports with the same data (tests/test_archmap.py checks it; optional modules may read the lanes).

   The pictures are four generated, layout-checked SVG sheets (docs/architecture),
   prebuilt, one per audience. The build annotates each card with data-node="<id>" and each route
   with data-from / data-to, so this file only adds behaviour: tabs, click → the card and its connected routes light
   up and the side panel says what it is, why it matters to the customer, how it is built (code, notebook, job) and
   where to show it (an app route or a Databricks link from meta.links); zoom; card grids per section; two loops step
   by step; "Walk me through it" across the tabs (← / → keys); search; keyboard navigation. Every fact here comes
   from the code; performance is SIMULATED. */
"use strict";
(() => {
  const W = typeof window === "undefined" ? null : window;

  // ------------------------------------------------------------------------------------------ lanes
  const LANES = [
    { id: "sources", name: "Sources", color: "var(--muted)", sub: "the ads, the uploads, the people, the delivery",
      what: "Where everything starts: the ad files in a Unity Catalog volume, the files people upload in the app, the people who label judgement features, and the campaign delivery, which is SIMULATED in this demo.",
      why: "Nothing leaves your account: creatives, labels and delivery data are governed objects from the first step.",
      show: [["The creatives volume", "volumes.creatives"], ["Analyze a creative", "#/analyze"]] },
    { id: "read", name: "Read", color: "var(--accent)", sub: "a multimodal LLM fingerprints each ad",
      what: "One file defines the 18 features. The prompt is generated from it, one model call through Unity Gateway reads the whole ad (video with its sound, or an image), and the answer is validated before it becomes 18 rows with confidence and evidence. 'Does not apply' and 'unknown' are answers, not zeros.",
      why: "Creative stops being files and becomes data you can join and query. Changing what you track is a change to one file, not a retraining project, and the model is a setting.",
      show: [["Analyze a creative (User)", "#/analyze/library/CR-0011"], ["The guided tour (Engineer)", "#/tour/CR-0011"]] },
    { id: "trust", name: "Trust", color: "var(--teal)", sub: "tools and people check the model",
      what: "Where a feature can be measured, code measures it and checks the model. Where it cannot, people label a sample in an MLflow labeling session. MLflow scores the model per feature and per source of truth. A job drafts better prompt versions from the disagreements and gates them on held-out labels; a person approves one, and the job moves @production and refreshes the library.",
      why: "You know, per feature, when to trust the fingerprint, and you have a governed way to improve it without retraining a model and without letting an automated job change production.",
      show: [["Fingerprint evaluation in MLflow", "experiments_by.fingerprint_eval"], ["Labeling session", "labeling_session"], ["Compare chapter (Engineer)", "#/tour/CR-0011"]] },
    { id: "decide", name: "Decide", color: "var(--amber)", sub: "performance joins the fingerprint",
      what: "Performance (simulated here, your delivery data later) joins the fingerprint on creative id. Each ad is compared with its own channel and placement; evidence counts creatives, not impressions. Metric views define every KPI and lift once, so the app, Genie and SQL agree. An XGBoost model, trained in MLflow and registered in Unity Catalog, ranks the audiences for each creative. Genie answers questions in plain words; a recommend-only agent calls read-only tools.",
      why: "Planners ask 'what works for this audience?' in plain words and get an answer with its evidence and its query, on the same definitions every screen uses.",
      show: [["Overview + ask panel (User)", "#/overview"], ["Dashboard (User)", "#/dashboard"], ["Genie space", "genie"]] },
    { id: "ship", name: "Ship", color: "var(--violet)", sub: "one bundle, several ways to use it",
      what: "Everything is code: one Declarative Automation Bundle deploys five Lakeflow jobs, the dashboard and this app. Every new model version starts its deployment job, which moves @champion and the serving endpoint after a gate. The app runs the same modules as the jobs, under its own identity, and calls the endpoint for uploads.",
      why: "A reference implementation your team can copy, deploy and change: no hidden setup, the same pattern in dev and prod, and models that go live through a gate you can see.",
      show: [["Pipeline job", "jobs_by.pipeline"], ["Serving endpoint", "serving"], ["How it's built (Engineer)", "#/how"]] },
    { id: "govern", name: "Govern", color: "var(--blue)", sub: "Unity Catalog, underneath everything",
      what: "Every file, table, metric view, prompt, registered model, function, dashboard and app is a Unity Catalog object with an owner, a description, tags, lineage and grants. The licence of every ad is a column, not a folder name.",
      why: "'Who may use this ad' and 'who can see this table' are queries. The simulated tables say SIMULATED in their tags and comments.",
      show: [["Catalog Explorer: creative_manifest", "tables.creative_manifest"], ["The registered model", "model"]] },
  ];
  const LANE = Object.fromEntries(LANES.map((l) => [l.id, l]));

  // ------------------------------------------------------------------------------------------ engines (js/engines.js kinds + people + storage)
  const ENGINE_KINDS = {
    llm: { label: "LLM", color: "var(--accent)", what: "a generative model steered by a prompt; validated and evaluated" },
    agent: { label: "LLM agent", color: "var(--violet)", what: "an LLM that calls tools; the numbers come from the tools" },
    ml: { label: "ML model", color: "var(--blue)", what: "a model trained for one narrow task" },
    code: { label: "Code", color: "var(--teal)", what: "deterministic algorithms, rules and SQL" },
    person: { label: "People", color: "var(--lime)", what: "judgement and approval by a person" },
    storage: { label: "Governed data", color: "var(--dim)", what: "a Unity Catalog object: volume, table, registry" },
  };

  // ------------------------------------------------------------------------------------------ jobs
  const JOBS_INFO = {
    pipeline: { name: "Creative Intelligence - multimodal fingerprint pipeline", link: "jobs_by.pipeline",
      tasks: "setup → measure_reference ‖ extract_fingerprint → evaluate ‖ campaign_data → insights → creative_catalog → document_tables" },
    refresh_labels: { name: "Creative Intelligence - refresh with human labels", link: "jobs_by.refresh_labels",
      tasks: "import_human_labels → evaluate ‖ campaign_data → insights → creative_catalog → document_tables; then starts the prompt-iteration job" },
    prompt_iteration: { name: "Creative Intelligence - prompt iteration vs human labels", link: "jobs_by.prompt_iteration",
      tasks: "propose → evaluation → gate → approval_check (a person) → promote → refresh (re-runs the pipeline); document_tables" },
    audience_fit: { name: "Creative Intelligence - audience-fit training", link: "jobs_by.audience_fit",
      tasks: "train (registers a new version as @challenger). Trigger: table update on campaign_performance, creative_fingerprint, creative_feature_levels (paused in dev)" },
    audience_fit_deployment: { name: "Creative Intelligence - audience-fit deployment", link: "jobs_by.audience_fit_deployment",
      tasks: "MLflow 3 deployment job, runs on every new model version: evaluation → approval_check → deploy → score → document_tables" },
    app: { name: "The app (live, one creative at a time)", link: null,
      tasks: "not a job: the app runs the same modules for each upload or library re-run, as its own service principal" },
  };
  const ALL_JOBS = ["pipeline", "refresh_labels", "prompt_iteration", "audience_fit", "audience_fit_deployment"];

  // ------------------------------------------------------------------------------------------ nodes
  const NODES = [
    // Sources
    { id: "creatives", lane: "sources", row: 0, label: "Creatives volume", sub: "real ads · open or free-licence", engine: "storage",
      jobs: ["pipeline"], code: "assets/manifest.json · scripts/fetch_assets.py", notebook: "00_setup",
      what: "The ad files, images and short videos with sound, in the Unity Catalog volume 'creatives'. Notebook 00 registers each one in creative_manifest with its licence, source and credit as columns: real ads from public archives and openly licensed collections, plus free-licence stock clips for modern vertical formats.",
      why: "Your creative library stays in your account, governed like any table: who may use an ad is a query, not a spreadsheet.",
      show: [["The creatives volume", "volumes.creatives"], ["creative_manifest", "tables.creative_manifest"]] },
    { id: "uploads", lane: "sources", row: 2, label: "Uploads volume", sub: "files people upload in the app", engine: "storage", live: true,
      jobs: ["app"], code: "src/webapp/service.py · media.py",
      what: "A file uploaded on Analyze a creative lands in the Unity Catalog volume 'uploads', written by the app's service principal, and runs through the same code as the pipeline.",
      why: "A planner can try a new ad in seconds, on governed storage, without a data engineer.",
      show: [["Analyze a creative (upload)", "#/analyze"], ["The uploads volume", "volumes.uploads"]] },
    { id: "labelers", lane: "sources", row: 5, label: "People who label", sub: "MLflow Review App", engine: "person",
      jobs: ["refresh_labels"],
      what: "Team members label the judgement features (hook, message appeal, talent, call to action…) of a sample of creatives. They see the frames, the transcript and the video with sound, never the model's answer, so they are not anchored.",
      why: "Judgement features have no measuring tool. People are the reference, and their labels are data with an owner and a timestamp.",
      show: [["Labeling session", "labeling_session"]] },
    { id: "campaign_sim", lane: "sources", row: 7, label: "Campaign simulation", sub: "SIMULATED delivery, two quarters", engine: "code",
      jobs: ["pipeline", "refresh_labels"], code: "src/creative_intel/campaign_data.py", notebook: "04_campaign_data",
      what: "Generates campaigns, audience segments and daily delivery for every creative, channel, placement and audience from documented planted effects on the reference labels (synthetic_truth_effects): two waves, 2026-Q3 and 2026-Q4, 12 audiences.",
      why: "So the analysis can be checked: we know which effects are there because we planted them. On your data this box is your delivery feed at the same grain.",
      show: [["Dashboard: Performance (SIMULATED)", "#/dashboard/performance"]] },
    // Read
    { id: "taxonomy", lane: "read", row: 0, label: "Taxonomy", sub: "taxonomy.py · 18 features", engine: "code", live: true,
      jobs: ["pipeline", "app"], code: "src/creative_intel/taxonomy.py",
      what: "One file defines the 18 features (hook style, scene-cut velocity, brand timing and prominence, talent, camera engagement, setting, message appeal, on-screen text, call to action, audio, speech rate, energy, tempo…), their labels, rubrics and output types. The prompt, the table schema, the evaluation and the tests are generated from it.",
      why: "Changing what you track is a change to one file, not a retraining project.",
      show: [["Creative profile (User)", "#/analyze/library/CR-0011"], ["How it's built", "#/how"]] },
    { id: "prompt", lane: "read", row: 1, label: "Prompt Registry", sub: "fingerprint_prompt @production", engine: "storage", live: true,
      jobs: ["pipeline", "prompt_iteration", "app"], code: "src/creative_intel/prompt_registry.py · prompt_variants.py", notebook: "02_extract_fingerprint",
      what: "The full prompt, rendered from the taxonomy, is versioned in the MLflow Prompt Registry in Unity Catalog. The pipeline and the app load the version the alias @production points to; later versions add Clarification lines. Every load checks that the code renders the registered text back exactly.",
      why: "The prompt is what the human loop improves: versioned, reviewable, and promoted only after a person approves.",
      show: [["Prompts tab (human-loop experiment)", "experiments_by.human_loop"]] },
    { id: "llm", lane: "read", row: 2, label: "Multimodal LLM", sub: "Gemini via Unity Gateway", engine: "llm", live: true,
      jobs: ["pipeline", "app"], code: "src/creative_intel/gateway.py · fingerprint.py", notebook: "02_extract_fingerprint",
      what: "One chat-completions call through Unity Gateway to system.ai.gemini-4-carbon reads the whole ad: the MP4 with its sound natively, or the image. Image-only models get 8 frames instead.",
      why: "One governed model call per ad, with usage and limits on the gateway. The model is a setting, not a rebuild.",
      show: [["A request and its answer (tour)", "#/tour/CR-0011"]] },
    { id: "validate", lane: "read", row: 3, label: "Validate", sub: "never fabricate a row", engine: "code", live: true,
      jobs: ["pipeline", "app"], code: "src/creative_intel/fingerprint.py (parse_response, to_rows)",
      what: "The answer is repaired for JSON syntax only, then validated for meaning: allowed labels, applicability, units. A feature that does not apply is 'not_applicable', never a zero, and nothing is invented to fill a gap.",
      why: "Bad model output never becomes a confident-looking row.",
      show: [["Raw answer → rows (tour)", "#/tour/CR-0011"]] },
    { id: "fingerprint", lane: "read", row: 4, label: "creative_fingerprint", sub: "18 rows per creative", engine: "storage",
      jobs: ["pipeline"], code: "taxonomy.FINGERPRINT_DDL", notebook: "02_extract_fingerprint",
      what: "One row per creative and feature: value, applicability, confidence, evidence (timestamps, quoted text), an approximate flag, the prompt version and its hash. Live uploads write the same rows to app_fingerprints.",
      why: "Creative becomes rows you can join to delivery, audiences and anything else in the lakehouse.",
      show: [["creative_fingerprint", "tables.creative_fingerprint"]] },
    { id: "catalog", lane: "read", row: 5, label: "creative_catalog", sub: "one row per creative", engine: "storage",
      jobs: ["pipeline", "refresh_labels"], code: "src/creative_intel/catalog.py", notebook: "10_creative_catalog",
      what: "Metadata, layout (orientation, aspect ratio such as 9:16, platform fit), sound flags, the 18 features side by side with confidence, the transcript and the reference-label counts. Joins creative_fingerprint on creative_id through declared keys.",
      why: "'Vertical videos with someone talking to camera' becomes one filter, for Genie and for people.",
      show: [["Library at a glance (Overview)", "#/overview"]] },
    // Trust
    { id: "measure", lane: "trust", row: 0, label: "Measure", sub: "shots · loudness · tempo · colour", engine: "code", live: true,
      jobs: ["pipeline", "app"], code: "src/creative_intel/measure.py", notebook: "01_measure_reference",
      what: "Code measures what can be measured: shot boundaries from frame signatures (hard cuts and gradual transitions), RMS loudness and librosa beat tracking for energy and tempo, HSV pixel classes for the colour tone.",
      why: "Where a ruler exists, the model is checked against it, not trusted.",
      show: [["Shots and audio chapters (tour)", "#/tour/CR-0011"]] },
    { id: "whisper", lane: "trust", row: 1, label: "Speech to text", sub: "faster-whisper (base, CPU)", engine: "ml", live: true,
      jobs: ["pipeline", "app"], code: "src/creative_intel/measure.py", notebook: "01_measure_reference",
      what: "faster-whisper transcribes the speech with word timestamps. The transcript gives the measured speech rate and lands in creative_transcripts.",
      why: "The words of an ad become searchable text, and the model's speech-rate estimate gets a measured reference.",
      show: [["creative_transcripts", "tables.creative_transcripts"]] },
    { id: "references", lane: "trust", row: 2, label: "Reference labels", sub: "measured · dataset · human", engine: "storage",
      jobs: ["pipeline", "refresh_labels"], code: "src/creative_intel/reference.py", notebook: "01_measure_reference · 07_import_human_labels",
      what: "creative_reference_labels holds every reference in the fingerprint's own row shape, with its source: measured by tools, shipped with an open dataset, or labelled by people.",
      why: "Every accuracy number says what it was measured against; the sources are never blended.",
      show: [["creative_reference_labels", "tables.creative_reference_labels"]] },
    { id: "evaluate", lane: "trust", row: 3, label: "Evaluate", sub: "MLflow, per feature", engine: "code", live: true,
      jobs: ["pipeline", "refresh_labels"], code: "src/creative_intel/evaluate.py", notebook: "03_evaluate",
      what: "Scores the fingerprint per feature against each reference source: accuracy for categories, MAE and within-tolerance for numbers, applicability agreement. Logged to the fingerprint-eval experiment and fingerprint_eval; a feature without a reference is 'not yet evaluated'. The app applies the same rules to a live run.",
      why: "You know, per feature, when to trust the fingerprint.",
      show: [["Fingerprint evaluation (MLflow)", "experiments_by.fingerprint_eval"], ["Compare chapter (tour)", "#/tour/CR-0011"]] },
    { id: "labeling", lane: "trust", row: 5, label: "Labeling session", sub: "human-loop experiment", engine: "person",
      jobs: ["refresh_labels"], code: "src/creative_intel/labeling.py", notebook: "06_create_labeling_session · 07_import_human_labels",
      what: "Notebook 06 samples creatives with a fixed seed and creates an MLflow labeling session with questions generated from the taxonomy. Notebook 07 imports the answers as source=human references; the refresh-labels job then re-evaluates.",
      why: "Human judgement enters the system as governed data, next to the evaluation runs that use it.",
      show: [["Labeling session", "labeling_session"], ["Human-loop experiment", "experiments_by.human_loop"]] },
    { id: "prompt_job", lane: "trust", row: 6, label: "Prompt iteration job", sub: "propose → evaluate → gate", engine: "llm",
      jobs: ["prompt_iteration"], code: "src/creative_intel/prompt_proposer.py · prompt_gate.py", notebook: "08_prompt_iteration",
      what: "Holds out a share of the human-labelled creatives, has the LLM draft Clarification lines from @production's disagreements on the rest, registers the draft as the next version, and runs mlflow.genai.evaluate per version on the held-out labels. The gate recommends; it never approves.",
      why: "Improving the prompt is a measured, repeatable job, not prompt tinkering.",
      show: [["Human-loop experiment", "experiments_by.human_loop"], ["Prompt-iteration job", "jobs_by.prompt_iteration"]] },
    { id: "approver", lane: "trust", row: 7, label: "A person approves", sub: "approval_check → promote", engine: "person",
      jobs: ["prompt_iteration"], code: "scripts/sync_prompts.py --approve", notebook: "16_prompt_approval_check · 17_promote_prompt",
      what: "approval_check waits until a person sets approval_check=Approved on the prompt version, with a reason. promote then moves @production and records who and when, and the job re-runs the pipeline so the stored results use the new prompt.",
      why: "No automated job changes production on its own.",
      show: [["Prompt-iteration job", "jobs_by.prompt_iteration"]] },
    // Decide
    { id: "campaign_perf", lane: "decide", row: 0, label: "campaign_performance", sub: "SIMULATED, day × creative × audience", engine: "storage",
      jobs: ["pipeline", "refresh_labels"], notebook: "04_campaign_data",
      what: "Daily delivery for every creative, channel, placement and audience: impressions, clicks, video starts and completes, conversions, spend, revenue, and the wave (2026-Q3 or 2026-Q4). SIMULATED from planted effects.",
      why: "The grain of your own delivery feed, so the same joins and metrics run on real data.",
      show: [["Dashboard: Performance (SIMULATED)", "#/dashboard/performance"]] },
    { id: "delta_tables", lane: "decide", row: 0, label: "Delta tables", sub: "fingerprint, catalog, delivery", engine: "storage",
      jobs: ["pipeline", "refresh_labels"], code: "taxonomy.FINGERPRINT_DDL · catalog.py · campaign_data.py", notebook: "02 · 04 · 10",
      what: "The governed Delta tables the rest of the system reads: creative_fingerprint (18 rows per creative), creative_catalog (one row per creative), campaign_performance (SIMULATED delivery) and the insight tables. Every table and column carries a comment.",
      why: "One copy of the data, in open Delta format, for the app, Genie, SQL and the models.",
      show: [["creative_fingerprint", "tables.creative_fingerprint"], ["campaign_kpis", "tables.campaign_kpis"]] },
    { id: "insights", lane: "decide", row: 1, label: "Insights", sub: "fair-baseline lifts · XGBoost + SHAP", engine: "ml",
      jobs: ["pipeline", "refresh_labels"], code: "src/creative_intel/insights.py", notebook: "05_insights",
      what: "Feature lifts against each ad's own channel × placement baseline, with z-scores counted in creatives; audience × feature affinity; feature importance from gradient boosting (XGBoost) with SHAP; segment recommendations. All on SIMULATED performance.",
      why: "Associations a planner can act on, with the evidence behind each one and no outcome claims.",
      show: [["What works (Dashboard)", "#/dashboard/features"], ["feature_lift", "tables.feature_lift"]] },
    { id: "metric_views", lane: "decide", row: 2, label: "Metric views", sub: "6 governed KPI definitions", engine: "code", live: false,
      jobs: ["app"], code: "src/metric_views/ · scripts/create_metric_views.py",
      what: "campaign_kpis, creative_performance_metrics, feature_performance_metrics, creative_library_metrics, fingerprint_quality_metrics and audience_fit_metrics, on three base views: every KPI and lift defined once as a ratio of sums, CTV left out of click KPIs, each checked against plain SQL. The comparison that depends on the selection, an audience against all others, stays a governed function.",
      why: "The app, Genie and SQL cannot disagree on what CTR means.",
      show: [["Overview (User)", "#/overview"], ["campaign_kpis", "tables.campaign_kpis"]] },
    { id: "functions", lane: "decide", row: 3, label: "UC functions", sub: "profile · segments · top features", engine: "code",
      jobs: ["app"], code: "src/genie/functions.sql · scripts/create_genie_space.py",
      what: "Three governed SQL functions: creative_profile (what one creative is about), segments_for_creative (which audiences fit it) and top_features_for_segment (what goes with an audience, including the index against other audiences).",
      why: "Trusted answers to a planner's core questions, the same in Genie, the app and SQL.",
      show: [["Genie space", "genie"]] },
    { id: "genie", lane: "decide", row: 4, label: "Genie space", sub: "questions in plain words", engine: "agent",
      jobs: ["app"], code: "src/genie/space.json · scripts/create_genie_space.py",
      what: "Curated tables (creative_catalog first), the metric views, the three functions and the creatives volume, with instructions and example SQL. Every Ask panel in the app goes here: the Overview as is, Analyze with the ad's profile in front of the question. Every answer shows its query.",
      why: "Planners ask in their own words and can always see how the answer was computed. Recommend-only: it cannot change a campaign.",
      show: [["Ask anything (Overview)", "#/overview"], ["Ask about this ad (Analyze)", "#/analyze/library/CR-0005"], ["Genie space", "genie"]] },
    { id: "fit_train", lane: "decide", row: 6, label: "Audience-fit training", sub: "XGBoost, held out by creative", engine: "ml",
      jobs: ["audience_fit"], code: "src/creative_intel/audience_fit.py · audience_fit_model.py", notebook: "11_train_audience_fit",
      what: "One XGBoost model, with the KPI as an input, predicts the log lift over the channel × placement baseline from the creative's features, the audience and the placement, weighted by volume. Creatives are held out by a fixed hash. Logged to the audience-fit experiment with SHAP, inputs and a signature. Trained on SIMULATED delivery.",
      why: "New creatives and campaigns retrain the model automatically; you see what it learned and how well it does on unseen creatives.",
      show: [["Training runs", "experiments_by.audience_fit"], ["Training job", "jobs_by.audience_fit"]] },
    { id: "model_reg", lane: "decide", row: 7, label: "audience_fit_model", sub: "Unity Catalog · @challenger / @champion", engine: "storage",
      jobs: ["audience_fit", "audience_fit_deployment"],
      what: "Every training run registers a new version as @challenger. The model is linked to its deployment job, which runs for each new version; its page shows the aliases and the job's activity log.",
      why: "Which model is live, and why, is visible on one governed page.",
      show: [["The registered model", "model"]] },
    { id: "deploy_job", lane: "decide", row: 8, label: "Deployment job", sub: "MLflow 3: evaluate → approve → deploy", engine: "code",
      jobs: ["audience_fit_deployment"], code: "src/creative_intel/audience_fit.py (gate)", notebook: "13 · 14 · 15 · 12",
      what: "Runs on every new model version: mlflow.models.evaluate of the challenger and @champion on the same held-out creatives; the gate (2% better weighted RMSE) approves automatically in this demo, otherwise a person clicks Approve on the model version page; deploy moves @champion and the serving endpoint; score rewrites audience_fit_scores.",
      why: "Models go live through a gate you can see, with an activity log on the model page. In production, a tag policy decides who may approve.",
      show: [["Deployment job", "jobs_by.audience_fit_deployment"], ["The registered model", "model"]] },
    { id: "fit_scores", lane: "decide", row: 9, label: "audience_fit_scores", sub: "@champion's ranking per creative", engine: "storage",
      jobs: ["audience_fit_deployment"], notebook: "12_score_audience_fit",
      what: "@champion's predicted KPI and lift for every library creative, audience and KPI, with the model version. Trained on SIMULATED data.",
      why: "The library's audience fit comes from the governed champion, not from a notebook someone ran once.",
      show: [["Audience fit (Analyze)", "#/analyze/library/CR-0011"], ["audience_fit_scores", "tables.audience_fit_scores"]] },
    // Ship
    { id: "dashboard", lane: "ship", row: 1, label: "AI/BI dashboard", sub: "fingerprint · evaluation · audiences", engine: "code",
      jobs: [], code: "src/dashboards/creative_intelligence.lvdash.json",
      what: "A three-page AI/BI dashboard deployed by the bundle: the fingerprint across the library, the evaluation per feature and source, and audience × creative (SIMULATED).",
      why: "The same tables in the BI tool your analysts already use.",
      show: [["AI/BI dashboard", "dashboard"]] },
    { id: "app_user", lane: "ship", row: 3, label: "App · User view", sub: "Overview · Analyze · Dashboard", engine: "code", live: true,
      jobs: ["app"], code: "src/webapp/static/js/user_*.js · user_api.py · insight_views.py",
      what: "The planner's view: KPIs compared with the previous quarter, ranked creative choices, creatives that need attention, an Ask panel answered by Genie, and Analyze a creative with its profile, audience fit and Ask Genie about this ad. Performance is SIMULATED.",
      why: "What a planner, an account lead or a creative strategist would use, with no plumbing on screen.",
      show: [["Overview", "#/overview"], ["Analyze a creative", "#/analyze"], ["Dashboard", "#/dashboard"]] },
    { id: "app_eng", lane: "ship", row: 4, label: "App · Engineer view", sub: "every stage · How it's built", engine: "code", live: true,
      jobs: ["app"], code: "src/webapp/static/app.js · service.py · stages.py",
      what: "The same run with every stage open: what the model receives, the request and prompt, the raw answer and the rows, shots, audio and colour, the comparison with the measurements, the audience fit and the SQL Genie ran with the ad's context.",
      why: "Engineers see exactly how a result was made, and which engine made each part.",
      show: [["Guided tour", "#/tour/CR-0011"], ["How it's built", "#/how"]] },
    { id: "serving", lane: "ship", row: 8, label: "Model Serving", sub: "creative-intel-audience-fit · @champion", engine: "ml", live: true,
      jobs: ["audience_fit_deployment", "app"],
      what: "A serving endpoint for @champion, scale-to-zero. The app calls it for uploaded creatives, and falls back to the statistics-based fit if it is cold or unavailable.",
      why: "A new ad gets the same governed model as the library, in about a second once warm.",
      show: [["Serving endpoint", "serving"]] },
    { id: "bundle", lane: "ship", row: 9, label: "Bundle + 5 jobs", sub: "dev and prod from one repo", engine: "code",
      jobs: ALL_JOBS, code: "databricks.yml · resources/*.yml",
      what: "One Declarative Automation Bundle deploys the five Lakeflow jobs, the dashboard, the uploads volume and this app, with dev and prod targets.",
      why: "Copy the repo, deploy it, change it: no hidden setup.",
      show: [["Pipeline job", "jobs_by.pipeline"], ["How it's built", "#/how"]] },
    // Govern band
    { id: "uc", lane: "govern", row: 0, label: "Unity Catalog", sub: "tables · volumes · functions · views", engine: "storage",
      jobs: [], what: "Every table, volume, function, metric view, prompt and model lives in one catalog and schema, with owners, lineage and declared keys between the creative tables.",
      why: "One place to answer what exists, who owns it and where it came from.",
      show: [["Catalog Explorer: creative_manifest", "tables.creative_manifest"]] },
    { id: "docs_tags", lane: "govern", row: 1, label: "Comments, tags, certification", sub: "every column documented", engine: "code",
      jobs: ALL_JOBS, code: "src/creative_intel/table_docs.py · scripts/tag_and_certify.py", notebook: "09_document_tables",
      what: "Every table and column carries a comment, re-applied by the last task of every job. ci_ tags and certification mark the curated assets, and the simulated tables say SIMULATED in their tags and comments.",
      why: "People and Genie read the same descriptions; nothing simulated can pass for real.",
      show: [["campaign_performance (comments)", "tables.campaign_kpis"]] },
    { id: "grants", lane: "govern", row: 2, label: "Identities and grants", sub: "the app's service principal", engine: "code",
      jobs: ["app"], code: "scripts/grant_app_permissions.py · resources/creative_intel.app.yml",
      what: "The app runs as its own service principal: SELECT on the demo schema, writes to the uploads volume and app_fingerprints, EXECUTE on the model service, CAN_QUERY on the endpoints and CAN_RUN on the Genie space.",
      why: "The app can do exactly what it was granted, and every call is attributable.",
      show: [["Identity and permissions (How it's built)", "#/how"]] },
    { id: "registries", lane: "govern", row: 3, label: "Registries", sub: "Prompt Registry · model registry", engine: "storage",
      jobs: ["prompt_iteration", "audience_fit", "audience_fit_deployment"],
      what: "Prompts and models are Unity Catalog objects with versions and aliases: @production for the prompt, @challenger and @champion for the model. Aliases move; versions never change.",
      why: "Rollback is moving one alias back.",
      show: [["The registered model", "model"], ["Prompts tab", "experiments_by.human_loop"]] },
    { id: "experiments", lane: "govern", row: 4, label: "MLflow experiments", sub: "fingerprint-eval · human-loop · audience-fit", engine: "storage",
      jobs: ["pipeline", "refresh_labels", "prompt_iteration", "audience_fit", "audience_fit_deployment"],
      what: "Three experiments, one per application: fingerprint-eval (per-run evaluation), human-loop (labeling session, human labels, prompt-version evaluations, the Prompts tab) and audience-fit (training and gate runs). Each carries a description and tags naming its job and notebooks.",
      why: "Every model call, label and evaluation is traceable to a run.",
      show: [["fingerprint-eval", "experiments_by.fingerprint_eval"], ["human-loop", "experiments_by.human_loop"], ["audience-fit", "experiments_by.audience_fit"]] },
  ];
  const NODE = Object.fromEntries(NODES.map((n) => [n.id, n]));

  // ------------------------------------------------------------------------------------------ edges
  // kind: data (rows flow), control (starts, loads or gates), loop (closes a loop back into production)
  const E = (from, to, label, kind = "data", live = false) => ({ from, to, label, kind, live });
  const EDGES = [
    E("creatives", "llm", "video + sound, or the image"), E("creatives", "measure", "frames and audio"),
    E("creatives", "whisper", "audio"), E("creatives", "catalog", "metadata and licence"),
    E("uploads", "llm", "the same single call", "data", true), E("uploads", "measure", "in parallel", "data", true),
    E("uploads", "whisper", "in parallel", "data", true),
    E("taxonomy", "prompt", "rendered into the prompt"), E("prompt", "llm", "@production", "control", true),
    E("llm", "validate", "JSON answer", "data", true), E("validate", "fingerprint", "18 rows"),
    E("fingerprint", "catalog", "features side by side"), E("fingerprint", "evaluate", "the model's reading"),
    E("measure", "references", "measured values"), E("whisper", "references", "speech rate"),
    E("labelers", "labeling", "labels"), E("labeling", "references", "source = human"),
    E("references", "evaluate", "reference labels"), E("references", "campaign_sim", "planted effects"),
    E("references", "prompt_job", "held-out human labels"), E("fingerprint", "prompt_job", "disagreements"),
    E("prompt_job", "prompt", "registers the next version"), E("prompt_job", "approver", "gate verdict", "control"),
    E("approver", "prompt", "moves @production", "loop"),
    E("campaign_sim", "campaign_perf", "delivery rows"),
    E("llm", "delta_tables", "the fingerprint"), E("campaign_sim", "delta_tables", "delivery"),
    E("delta_tables", "metric_views", "tables"), E("delta_tables", "insights", "tables"), E("delta_tables", "fit_train", "training rows"),
    E("campaign_perf", "insights", "delivery"), E("fingerprint", "insights", "feature levels"),
    E("campaign_perf", "metric_views", "KPIs"), E("fingerprint", "metric_views", "feature levels"),
    E("catalog", "metric_views", "library mix"), E("evaluate", "metric_views", "quality"),
    E("insights", "functions", "lifts and affinity"), E("catalog", "functions", "the profile"),
    E("campaign_perf", "fit_train", "training rows"), E("fingerprint", "fit_train", "features"),
    E("fit_train", "model_reg", "new version @challenger"), E("model_reg", "deploy_job", "each new version", "control"),
    E("deploy_job", "model_reg", "moves @champion", "loop"), E("deploy_job", "serving", "serves @champion", "control"),
    E("deploy_job", "fit_scores", "re-scores the library"), E("fit_scores", "metric_views", "model fit"),
    E("metric_views", "genie", "governed KPIs"), E("functions", "genie", "trusted functions"), E("catalog", "genie", "creative questions"),
    E("metric_views", "app_user", "KPIs, choices, attention"), E("genie", "app_user", "Ask anything · Ask about this ad"),
    E("serving", "app_user", "uploads' audience fit", "data", true),
    E("fit_scores", "app_user", "library audience fit"),
    E("validate", "app_eng", "every stage", "data", true), E("measure", "app_eng", "shots, audio, colour", "data", true),
    E("whisper", "app_eng", "transcript", "data", true), E("evaluate", "app_eng", "model vs measured"),
    E("insights", "dashboard", "lifts"), E("evaluate", "dashboard", "evaluation"), E("fingerprint", "dashboard", "fingerprint"),
  ];

  // ------------------------------------------------------------------------------------------ tabs (one gated sheet each)
  // cards: card key on the sheet → node id, when they differ (the business lens names questions and answers)
  const TABS = [
    { id: "platform", title: "Platform architecture", audience: "for technical buyers and architects", file: "platform_architecture",
      intro: "Lanes from the ad sources to the application, with Unity Catalog underneath everything. Click any card.",
      cards: {},
      sections: [["Data sources", ["creatives", "uploads", "campaign_sim"]], ["Read and trust", ["llm", "measure", "evaluate", "labeling", "prompt_job"]],
        ["Decide and serve", ["delta_tables", "metric_views", "insights", "fit_train", "deploy_job", "functions", "genie", "serving"]],
        ["Application", ["app_user", "dashboard", "bundle"]], ["Govern", ["uc", "registries", "docs_tags", "grants", "experiments"]]] },
    { id: "pipeline", title: "Data and ML pipeline", audience: "for data engineers and ML teams", file: "data_ml_pipeline",
      intro: "What the jobs do, lane by lane: fingerprint, trust, decide, model. Each lane names its job and notebooks.",
      cards: {},
      sections: [["Data sources", ["creatives", "labeling", "campaign_sim"]], ["Pipeline", ["llm", "fingerprint", "catalog", "measure", "references", "evaluate", "campaign_perf", "metric_views", "insights"]],
        ["Models and jobs", ["fit_train", "model_reg", "deploy_job", "serving", "fit_scores"]]] },
    { id: "business", title: "Business lens", audience: "for media planners and account leads", file: "business_lens",
      intro: "Six questions a planner asks, and the part of the app that answers each one. Performance in this demo is SIMULATED.",
      cards: { q_doing: "app_user", a_overview: "app_user", q_about: "fingerprint", a_analyze: "fingerprint", q_fit: "serving", a_fit: "serving",
        q_works: "insights", a_dashboard: "insights", q_ask: "genie", a_genie: "genie", q_trust: "evaluate", a_trust: "evaluate" },
      sections: [["What answers the planner", ["a_overview", "a_analyze", "a_fit", "a_dashboard", "a_genie", "a_trust"]]] },
    { id: "topology", title: "Agent and model topology", audience: "for platform architects and AI teams", file: "agent_model_topology",
      intro: "Genie and its trusted functions, the prompt's approval loop and the model's deployment loop, with the app's calls into each.",
      cards: {},
      sections: [["Ask", ["genie", "functions", "metric_views"]], ["Prompt loop", ["prompt_job", "approver", "prompt", "llm"]],
        ["Model loop", ["fit_train", "model_reg", "deploy_job", "serving"]], ["Application", ["app_user"]]] },
  ];
  const TAB = Object.fromEntries(TABS.map((t) => [t.id, t]));
  const nodeOf = (tab, key) => (TAB[tab].cards[key] || key);

  // ------------------------------------------------------------------------------------------ loops and the walk ([tab, card key, text])
  const LOOPS = [
    { id: "prompt", label: "Prompt loop", title: "People improve the prompt",
      steps: [["pipeline", "labeling", "People label judgement features of a sample of creatives in the Review App; notebook 07 imports them as source = human."],
        ["pipeline", "references", "The human labels join the measured and dataset references; the refresh-labels job re-evaluates and starts the prompt-iteration job."],
        ["topology", "prompt_job", "The job drafts a prompt version from @production's disagreements on some creatives and evaluates it on the held-out rest. The gate recommends; it never approves."],
        ["topology", "approver", "A person reviews the runs and approves the version; promote moves @production and records who and when."],
        ["topology", "prompt", "The pipeline and the app load the new @production (the app within about 5 minutes)."],
        ["topology", "llm", "The next fingerprints are read with the improved prompt; the job re-runs the pipeline for the library."],
        ["pipeline", "evaluate", "The evaluation shows whether agreement with people improved, per feature."]] },
    { id: "model", label: "Model loop", title: "New data retrains the audience-fit model",
      steps: [["pipeline", "campaign_perf", "New campaigns and creatives land (SIMULATED in this demo); new delivery rows trigger the training job (a table-update trigger; paused in dev)."],
        ["topology", "fit_train", "XGBoost retrains, holding creatives out; MLflow logs the metrics, SHAP and the inputs."],
        ["topology", "model_reg", "A new version is registered as @challenger; the model's deployment job starts by itself."],
        ["topology", "deploy_job", "Evaluation against @champion on the same held-out creatives; the gate, then approval."],
        ["topology", "serving", "@champion moves to the new version and the endpoint serves it."],
        ["pipeline", "fit_scores", "The library is re-scored by the new champion."],
        ["topology", "app_user", "Analyze shows 'Ranked by model @champion v…' for library and uploaded creatives."]] },
  ];
  const WALK = [
    { tab: "business", title: "What a planner gets", nodes: ["a_overview", "a_analyze", "a_fit", "a_dashboard", "a_genie", "a_trust"],
      text: "Six questions a planner asks, each answered by one part of the app: results against last quarter, what an ad is about, which audiences fit it, which choices go with results, questions in plain words, and how far to trust it. Performance is SIMULATED in this demo." },
    { tab: "pipeline", title: "Read: one model call per ad", nodes: ["creatives", "llm", "fingerprint", "catalog"],
      text: "Real ads sit in a Unity Catalog volume with their licence as a column. One file defines 18 features; a multimodal model reads each ad in one call through Unity Gateway, and the answer is validated into 18 rows and a one-row-per-creative catalog." },
    { tab: "pipeline", title: "Trust: rulers where they exist", nodes: ["measure", "references", "evaluate", "labeling"],
      text: "Code measures shots, loudness, tempo and colour; faster-whisper transcribes speech; people label judgement features. MLflow scores the model per feature against each kind of reference." },
    { tab: "topology", title: "Trust: people approve the prompt", nodes: ["prompt_job", "approver", "prompt", "llm"],
      text: "A job drafts a better prompt from the disagreements and gates it on held-out labels; a person approves, and only then does @production move." },
    { tab: "pipeline", title: "Decide: performance joins the fingerprint (SIMULATED)", nodes: ["campaign_sim", "campaign_perf", "metric_views", "insights"],
      text: "Simulated delivery joins the fingerprint on creative id. Metric views define every KPI once; lifts compare each ad with its own channel and placement." },
    { tab: "topology", title: "Decide: a model that ranks audiences", nodes: ["fit_train", "model_reg", "deploy_job", "serving"],
      text: "XGBoost learns audience fit, held out by creative. Each new version starts an MLflow 3 deployment job: evaluate against @champion, approve, deploy to Model Serving, re-score the library." },
    { tab: "topology", title: "Ask in plain words", nodes: ["app_user", "genie", "functions", "metric_views"],
      text: "Every Ask panel goes to Genie, over curated tables, the metric views and three trusted functions, and shows its query. On Analyze the app puts the ad's profile in front of the question, so even a new upload gets an answer about itself." },
    { tab: "platform", title: "Ship and govern", nodes: ["app_user", "dashboard", "bundle", "uc", "registries", "docs_tags", "grants", "experiments"],
      text: "One bundle deploys five jobs, the dashboard and this app. Unity Catalog governs every object; every column is documented, curated assets are certified, and the app runs as its own identity." },
  ];

  // ------------------------------------------------------------------------------------------ helpers
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const reduceMotion = () => W && W.matchMedia && W.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const cache = {};
  async function loadSheet(file) {
    if (!cache[file]) {
      cache[file] = Promise.all([fetch(`static/arch/${file}.svg`).then((r) => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.text(); }),
        fetch(`static/arch/${file}.json`).then((r) => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); })])
        .then(([svg, side]) => ({ svg, side }));
    }
    return cache[file];
  }

  // ------------------------------------------------------------------------------------------ mount
  function mount(root, CI, hash) {
    const links = () => (CI && CI.S && CI.S.meta && CI.S.meta.links) || {};
    const linkFor = (key) => key.split(".").reduce((o, k) => (o && typeof o === "object" ? o[k] : null), links()) || null;
    const showLink = ([label, target]) => target.startsWith("#/")
      ? `<a class="btn btn-sm" href="${esc(target)}">${esc(label)} →</a>`
      : (linkFor(target) ? `<a class="btn btn-sm" href="${esc(linkFor(target))}" target="_blank" rel="noopener">${esc(label)} ↗</a>`
        : `<span class="am-nolink">${esc(label)} (in Databricks; link not configured here)</span>`);
    const jobLine = (keys) => keys.length ? keys.map((k) => { const j = JOBS_INFO[k]; const u = j.link && linkFor(j.link);
      return u ? `<a href="${esc(u)}" target="_blank" rel="noopener">${esc(j.name)} ↗</a>` : esc(j.name); }).join("<br>") : "deployed by the bundle";
    const pill = (n) => { const k = ENGINE_KINDS[n.engine]; return `<span class="am-pill" style="--ec:${k.color}">${esc(k.label)}</span>`; };
    const S = { tab: "platform", sheet: null, sel: null, zoom: 1, walk: null, loop: null, step: 0 };

    root.innerHTML = `<div class="am">
      <div class="am-tabs" role="tablist" aria-label="Architecture views">${TABS.map((t) => `<button type="button" role="tab" class="am-tab" data-tab="${t.id}" aria-selected="false" aria-controls="am-sheet">
        <b>${esc(t.title)}</b><span>${esc(t.audience)}</span></button>`).join("")}</div>
      <div class="am-bar" role="toolbar" aria-label="Architecture tools">
        <p class="am-intro note"></p>
        <div class="am-tools">${LOOPS.map((l) => `<button type="button" class="btn btn-sm am-loop-btn" data-loop="${l.id}" aria-pressed="false">↺ ${esc(l.label)}</button>`).join("")}
          <button type="button" class="btn btn-sm btn-primary" data-walk="0">Walk me through it</button>
          <label class="am-search"><span class="sr-only">Find a part on this view</span><input type="search" placeholder="Find on this view…" aria-label="Find a part on this view"></label></div>
      </div>
      <div class="am-grid">
        <div class="am-sheetwrap">
          <div class="am-sheet" id="am-sheet" role="tabpanel" aria-live="polite"><div class="sk sk-line" style="width:60%"></div></div>
          <div class="am-zoom" role="group" aria-label="Zoom"><button type="button" class="btn btn-sm" data-zoom="1" aria-label="Zoom in">+</button>
            <button type="button" class="btn btn-sm" data-zoom="-1" aria-label="Zoom out">−</button><button type="button" class="btn btn-sm" data-zoom="0">Fit</button></div>
        </div>
        <aside class="panel am-panel" aria-live="polite" tabindex="-1"></aside>
      </div>
      <div class="am-sections"></div>
      <p class="note small">Generated from code as static SVGs, the same ones as in the README. Click a card, or use Tab and the arrow keys; Esc clears. Performance numbers anywhere in this system are SIMULATED today, from planted effects; the creatives are real, openly licensed or free-licence stock.</p>
    </div>`;
    const am = root.querySelector(".am"), sheet = am.querySelector(".am-sheet"), panel = am.querySelector(".am-panel"), sections = am.querySelector(".am-sections");
    const svg = () => sheet.querySelector("svg");
    const cardsOf = (key) => Array.from(sheet.querySelectorAll(`[data-node="${CSS.escape(key)}"]`));
    const cardRect = (key) => sheet.querySelector(`rect[data-k="card"][data-node="${CSS.escape(key)}"]`);

    function setHash(node) {
      const h = `#/demo/architecture/${S.tab}${node ? "/" + node : ""}`;
      if (W && location.hash !== h) history.replaceState(null, "", h);
    }
    function clearMarks() {
      const s = svg(); if (!s) return;
      s.classList.remove("am-focus");
      s.querySelectorAll(".am-on, .am-near, .am-flow, .am-match").forEach((el) => el.classList.remove("am-on", "am-near", "am-flow", "am-match"));
      s.querySelectorAll('rect[data-k="card"]').forEach((r) => r.setAttribute("aria-pressed", "false"));
      sections.querySelectorAll(".am-gcard").forEach((c) => c.classList.remove("is-on"));
    }
    function light(keys, { routes = "touching", flow = false } = {}) {
      const s = svg(); if (!s) return;
      clearMarks(); s.classList.add("am-focus");
      const set = new Set(keys), near = new Set();
      s.querySelectorAll('path[data-k="route"]').forEach((p) => {
        const f = p.dataset.from, t = p.dataset.to;
        const on = routes === "between" ? set.has(f) && set.has(t) : set.has(f) || set.has(t);
        if (on) { p.classList.add("am-on"); if (flow) p.classList.add("am-flow"); if (routes === "touching") { near.add(f); near.add(t); } }
      });
      near.forEach((k) => cardsOf(k).forEach((el) => el.classList.add("am-near")));
      set.forEach((k) => { cardsOf(k).forEach((el) => el.classList.add("am-on")); const r = cardRect(k); if (r) r.setAttribute("aria-pressed", "true"); });
      sections.querySelectorAll(".am-gcard").forEach((c) => c.classList.toggle("is-on", set.has(c.dataset.key)));
    }

    function nodePanel(key, head) {
      const id = nodeOf(S.tab, key), n = NODE[id]; if (!n) return;
      const side = S.sheet && S.sheet.side, here = (side && side.cards[key] && side.cards[key].title) || n.label;
      const ins = EDGES.filter((e) => e.to === id), outs = EDGES.filter((e) => e.from === id);
      const onSheet = new Set(Object.keys((side && side.cards) || {}).map((k) => nodeOf(S.tab, k)));
      const jump = (nid) => onSheet.has(nid) ? `<button type="button" class="am-jump" data-jump="${esc(Object.keys(side.cards).find((k) => nodeOf(S.tab, k) === nid))}">${esc(NODE[nid].label)}</button>` : `<span>${esc(NODE[nid].label)}</span>`;
      panel.style.setProperty("--lc", LANE[n.lane].color);
      panel.innerHTML = `${head || ""}<div class="am-p-k">${esc(LANE[n.lane].name)} ${pill(n)}</div>
        <h2>${esc(here)}</h2><p class="am-p-sub">${esc(here !== n.label ? n.label + " · " : "")}${esc(n.sub)}</p>
        <div class="am-p-sec"><div class="am-p-h">What it is</div><p>${esc(n.what)}</p></div>
        <div class="am-p-sec"><div class="am-p-h">Why it matters to the customer</div><p>${esc(n.why)}</p></div>
        <div class="am-p-sec"><div class="am-p-h">How it's built</div><dl class="am-dl">
          ${n.code ? `<dt>Code</dt><dd><code>${esc(n.code)}</code></dd>` : ""}${n.notebook ? `<dt>Notebook</dt><dd><code>${esc(n.notebook)}</code></dd>` : ""}
          <dt>Runs in</dt><dd>${jobLine(n.jobs)}</dd></dl></div>
        <div class="am-p-sec"><div class="am-p-h">Where to show it</div><div class="am-show">${n.show.map(showLink).join("")}</div></div>
        ${ins.length || outs.length ? `<div class="am-p-sec am-io">${ins.length ? `<div><div class="am-p-h">Fed by</div><ul>${ins.map((e) => `<li>${jump(e.from)} <span>${esc(e.label)}</span></li>`).join("")}</ul></div>` : ""}${outs.length ? `<div><div class="am-p-h">Feeds</div><ul>${outs.map((e) => `<li>${jump(e.to)} <span>${esc(e.label)}</span></li>`).join("")}</ul></div>` : ""}</div>` : ""}`;
    }
    function select(key, opts = {}) {
      if (!S.sheet || !S.sheet.side.cards[key]) return;
      S.sel = key; light([key]); nodePanel(key, opts.head);
      if (!opts.keepHash) setHash(key);
    }
    function intro() {
      S.sel = null; clearMarks();
      const t = TAB[S.tab];
      panel.style.setProperty("--lc", "var(--teal)");
      panel.innerHTML = `<div class="am-p-k">${esc(t.audience)}</div><h2>${esc(t.title)}</h2><p>${esc(t.intro)}</p>
        <div class="am-p-sec"><div class="am-p-h">Try</div><div class="am-chips">${LOOPS.map((l) => `<button type="button" class="chip" data-loop="${l.id}">↺ ${esc(l.label)}</button>`).join("")}<button type="button" class="chip" data-walk="0">Walk me through it</button></div></div>
        <div class="am-p-sec"><div class="am-p-h">Other views</div><div class="am-chips">${TABS.filter((x) => x.id !== S.tab).map((x) => `<button type="button" class="chip" data-tab="${x.id}">${esc(x.title)}</button>`).join("")}</div></div>`;
      setHash(null);
    }

    function renderSections() {
      const t = TAB[S.tab], side = S.sheet.side;
      sections.innerHTML = t.sections.map(([title, keys]) => `<section class="am-sec"><h3>${esc(title)}</h3><div class="am-gcards">${keys.filter((k) => side.cards[k]).map((k) => {
        const n = NODE[nodeOf(S.tab, k)], c = side.cards[k];
        return `<button type="button" class="am-gcard" data-key="${esc(k)}">${c.icon ? `<svg class="am-gicon" viewBox="0 0 42 42" aria-hidden="true"><use href="#${esc(c.icon)}" width="42" height="42"/></svg>` : ""}
          <span><b>${esc(c.title)}</b><span>${esc(n ? n.sub : "")}</span></span></button>`;
      }).join("")}</div></section>`).join("");
    }
    function applyZoom() {
      const s = svg(); if (!s) return;
      s.style.width = `${Math.round(S.zoom * 100)}%`;
      s.style.maxWidth = S.zoom > 1 ? "none" : "100%";
    }
    function wireSheet() {
      const s = svg(); if (!s) return;
      s.removeAttribute("width"); s.removeAttribute("height"); s.classList.add("am-svg");
      s.querySelectorAll('rect[data-k="card"]').forEach((r) => {
        const key = r.dataset.node, n = NODE[nodeOf(S.tab, key)], c = S.sheet.side.cards[key];
        r.setAttribute("tabindex", "0"); r.setAttribute("role", "button"); r.setAttribute("aria-pressed", "false");
        r.setAttribute("aria-label", `${c ? c.title : key}${n ? ": " + n.sub : ""}`);
      });
      applyZoom();
    }
    async function showTab(id, then) {
      if (!TAB[id]) id = "platform";
      S.tab = id;
      am.querySelectorAll(".am-tab").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === id)));
      am.querySelector(".am-intro").textContent = TAB[id].intro;
      try {
        S.sheet = await loadSheet(TAB[id].file);
      } catch (e) {
        sheet.innerHTML = `<div class="alert">Could not load this view (${esc(e.message)}). The diagram files may be missing from static/arch.</div>`;
        return;
      }
      if (S.tab !== id) return;  // a later click won
      sheet.innerHTML = S.sheet.svg;
      wireSheet(); renderSections();
      if (then) then(); else intro();
    }

    // ---- loops and the walk (they switch tabs as they go)
    function loopStep(i) {
      const L = LOOPS.find((x) => x.id === S.loop); if (!L) return;
      S.step = (i + L.steps.length) % L.steps.length;
      const [tab, key, text] = L.steps[S.step];
      const draw = () => {
        const here = L.steps.filter(([t]) => t === S.tab).map(([, k]) => k);
        light(here, { routes: "between", flow: !reduceMotion() });
        cardsOf(key).forEach((el) => el.classList.add("am-near"));
        const r = cardRect(key); if (r) r.classList.add("am-on");
        panel.style.setProperty("--lc", "var(--teal)");
        panel.innerHTML = `<div class="am-p-k">↺ ${esc(L.label)} · step ${S.step + 1} of ${L.steps.length}</div><h2>${esc(L.title)}</h2>
          <p class="am-p-step"><b>${esc((S.sheet.side.cards[key] || {}).title || NODE[nodeOf(tab, key)].label)}.</b> ${esc(text)}</p>
          <div class="am-nav"><button type="button" class="btn btn-sm" data-step="-1">← Back</button><button type="button" class="btn btn-sm btn-primary" data-step="1">Next →</button>
            <button type="button" class="btn btn-sm am-jump" data-jump="${esc(key)}">Details</button><button type="button" class="btn btn-sm" data-close>Done</button></div>`;
        am.querySelectorAll(".am-loop-btn").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.loop === S.loop)));
      };
      if (tab !== S.tab) showTab(tab, draw); else draw();
    }
    function walkStep(i) {
      S.walk = Math.max(0, Math.min(WALK.length - 1, i));
      const w = WALK[S.walk];
      const draw = () => {
        light(w.nodes, { routes: "between" });
        panel.style.setProperty("--lc", "var(--teal)");
        panel.innerHTML = `<div class="am-p-k">Walk me through it · ${S.walk + 1} of ${WALK.length} · ${esc(TAB[w.tab].title)}</div><h2>${esc(w.title)}</h2><p>${esc(w.text)}</p>
          <div class="am-chips">${w.nodes.map((k) => `<button type="button" class="chip am-jump" data-jump="${esc(k)}">${esc((S.sheet.side.cards[k] || {}).title || k)}</button>`).join("")}</div>
          <div class="am-progress" aria-hidden="true">${WALK.map((_, k) => `<i class="${k === S.walk ? "on" : k < S.walk ? "done" : ""}"></i>`).join("")}</div>
          <div class="am-nav"><button type="button" class="btn btn-sm" data-walkstep="-1" ${S.walk === 0 ? "disabled" : ""}>← Back</button>
            <button type="button" class="btn btn-sm btn-primary" data-walkstep="1" ${S.walk === WALK.length - 1 ? "disabled" : ""}>Next →</button><button type="button" class="btn btn-sm" data-close>Done</button></div>`;
      };
      if (w.tab !== S.tab) showTab(w.tab, draw); else draw();
    }
    const stopModes = () => { S.loop = null; S.walk = null; am.querySelectorAll(".am-loop-btn").forEach((b) => b.setAttribute("aria-pressed", "false")); };

    // ---- search and keyboard
    function search(q) {
      const term = q.trim().toLowerCase();
      if (!term) { if (S.sel) select(S.sel, { keepHash: true }); else intro(); return []; }
      const hits = Object.entries(S.sheet.side.cards).filter(([k, c]) => {
        const n = NODE[nodeOf(S.tab, k)] || {};
        return [k, c.title, n.label, n.sub, n.what, n.code, n.notebook].join(" ").toLowerCase().includes(term);
      }).map(([k]) => k);
      light(hits, { routes: "between" });
      hits.forEach((k) => cardsOf(k).forEach((el) => el.classList.add("am-match")));
      return hits;
    }
    function neighbour(key, dir) {
      const a = cardRect(key); if (!a) return null;
      const ax = +a.getAttribute("x"), ay = +a.getAttribute("y");
      let best = null, bestD = Infinity;
      sheet.querySelectorAll('rect[data-k="card"]').forEach((r) => {
        if (r === a) return;
        const dx = +r.getAttribute("x") - ax, dy = +r.getAttribute("y") - ay;
        const ok = dir === "ArrowRight" ? dx > 5 : dir === "ArrowLeft" ? dx < -5 : dir === "ArrowDown" ? dy > 5 : dy < -5;
        if (!ok) return;
        const along = dir === "ArrowRight" || dir === "ArrowLeft" ? Math.abs(dx) + 3 * Math.abs(dy) : Math.abs(dy) + 3 * Math.abs(dx);
        if (along < bestD) { bestD = along; best = r; }
      });
      return best;
    }

    am.addEventListener("click", (e) => {
      const t = e.target;
      const tab = t.closest("[data-tab]"), zoom = t.closest("[data-zoom]"), gcard = t.closest(".am-gcard"), jump = t.closest("[data-jump]");
      if (tab) { stopModes(); showTab(tab.dataset.tab); return; }
      if (zoom) { const z = Number(zoom.dataset.zoom); S.zoom = z === 0 ? 1 : Math.max(0.6, Math.min(2.5, S.zoom + z * 0.25)); applyZoom(); return; }
      if (t.closest("[data-loop]")) { const id = t.closest("[data-loop]").dataset.loop; S.walk = null; if (S.loop === id) { stopModes(); intro(); } else { S.loop = id; loopStep(0); } return; }
      if (t.closest("[data-step]")) { loopStep(S.step + Number(t.closest("[data-step]").dataset.step)); return; }
      if (t.closest("[data-walk]")) { stopModes(); walkStep(0); return; }
      if (t.closest("[data-walkstep]")) { walkStep(S.walk + Number(t.closest("[data-walkstep]").dataset.walkstep)); return; }
      if (t.closest("[data-close]")) { stopModes(); intro(); return; }
      if (jump) { stopModes(); select(jump.dataset.jump); const r = cardRect(jump.dataset.jump); if (r) r.focus({ preventScroll: true }); return; }
      if (gcard) { stopModes(); select(gcard.dataset.key); sheet.scrollIntoView({ block: "nearest", behavior: reduceMotion() ? "auto" : "smooth" }); return; }
      const el = t.closest && t.closest("[data-node]");
      if (el && sheet.contains(el)) { stopModes(); if (S.sel === el.dataset.node) intro(); else select(el.dataset.node); }
    });
    am.addEventListener("keydown", (e) => {
      if (e.target.matches("input")) {
        if (e.key === "Enter") { const h = search(e.target.value); if (h[0]) { select(h[0]); const r = cardRect(h[0]); if (r) r.focus(); } }
        if (e.key === "Escape") { e.target.value = ""; search(""); }
        return;
      }
      if (e.key === "Escape") { stopModes(); intro(); return; }
      const onCard = e.target.matches && e.target.matches('rect[data-k="card"]');
      if ((S.walk !== null || S.loop) && (e.key === "ArrowRight" || e.key === "ArrowLeft") && !onCard) {
        e.preventDefault(); const d = e.key === "ArrowRight" ? 1 : -1;
        if (S.walk !== null) walkStep(S.walk + d); else loopStep(S.step + d); return;
      }
      if (onCard && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); stopModes(); select(e.target.dataset.node); return; }
      if (onCard && e.key.startsWith("Arrow")) { const nx = neighbour(e.target.dataset.node, e.key); if (nx) { e.preventDefault(); nx.focus(); } }
    });
    am.querySelector(".am-search input").addEventListener("input", (e) => search(e.target.value));
    if (reduceMotion()) am.classList.add("am-still");

    // ---- initial state: #/demo/architecture/<tab>/<card>, or the old #/demo/architecture/<node or lane>
    const parts = String(hash || "").replace(/^#\/demo\/architecture\/?/, "").split("/").filter(Boolean);
    let tab = parts[0], key = parts[1];
    if (tab === "walk") { walkStep(Math.max(0, (Number(key) || 1) - 1)); return; }   // #/demo/architecture/walk/<n>
    if (tab && !TAB[tab]) {   // an old deep link: a node or a lane
      key = tab; tab = TABS.find((t) => (t.sections.some(([, ks]) => ks.includes(key))) )?.id || "platform";
      if (LANE[key]) key = null;
    }
    showTab(tab || "platform", key ? () => select(key) : null);
  }

  const api = { mount, NODES, EDGES, LANES, TABS, LOOPS, WALK, JOBS_INFO, ENGINE_KINDS };
  if (W) W.CI_ARCH = api;
  if (typeof module === "object" && module.exports) module.exports = api;
})();
