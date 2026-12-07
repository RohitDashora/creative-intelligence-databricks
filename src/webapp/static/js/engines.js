/* Creative Intelligence · the single source of truth for "what runs where": the engine kinds, the chapters of the
   flow, which engine runs each stage, and the inventory of every model and framework the system uses.
   Every page (home, creative chapters, tour, How it's built) reads this file, so a label means the same thing
   everywhere. Facts are taken from the repo code (src/creative_intel/*.py, src/webapp/*.py, notebooks, bundle). */
"use strict";
(() => {
  /* ------------------------------------------------------------------ engine kinds (badges + legend) */
  const ENGINES = {
    llm: {
      short: "LLM", label: "LLM", long: "Generative LLM", cls: "eng-llm",
      what: "A large foundation model, steered by a prompt. It reads pixels, frames and sound, and writes text (here, JSON).",
      trait: "Probabilistic: the same request can answer differently, and a fluent answer can be wrong. Its output is validated and evaluated.",
    },
    agent: {
      short: "LLM agent", label: "LLM agent", long: "LLM agent with tools", cls: "eng-agent",
      what: "An LLM that decides which tools to call (SQL functions, Genie) and writes the answer from what they return.",
      trait: "The numbers come from the tools, not from the model's memory. Recommend-only.",
    },
    ml: {
      short: "ML model", label: "ML model", long: "Specialised ML model", cls: "eng-ml",
      what: "A model trained for one narrow task: speech-to-text, or a regression fitted on data. Not generative.",
      trait: "Repeatable for the same input. It is only as good as its training data, and here the regression's data is simulated.",
    },
    code: {
      short: "Code", label: "Deterministic code", long: "Algorithms, rules and SQL", cls: "eng-code",
      what: "Fixed algorithms: signal processing (ffmpeg, numpy, librosa), rules, comparisons and SQL.",
      trait: "Same input, same output, every time. Cheap, fast and testable, but only for what can be measured.",
    },
  };

  /* ------------------------------------------------------------------ chapters (the flow map and the page) */
  // stages = the existing stage renderers in app.js; step = the live-run step key in runs.py STEP_DEFS
  const CHAPTERS = [
    { key: "asset", n: 1, map: "ffmpeg · UC volume", title: "The asset", short: "Asset", q: "What file are we analysing, and where does it live?",
      engines: ["code"], stages: ["input"], step: "store",
      tools: "ffmpeg probe · Unity Catalog volume",
      writes: ["UC volume: creatives/ (library) or uploads/ (your files)"],
      tour: "Start with the raw file. ffmpeg reports what it is; nothing has been interpreted yet." },
    { key: "read", n: 2, map: "Gemini 4 Carbon · Unity Gateway", title: "The LLM reads it", short: "LLM reads", q: "What does a multimodal LLM say is in the ad?",
      engines: ["llm"], stages: ["model_input", "request", "response", "fingerprint"], step: "fingerprint", parallel: "measure",
      tools: "Gemini 4 Carbon via Unity Gateway",
      writes: ["pipeline: creative_fingerprint (18 rows per creative) + fingerprint_runs (tokens, latency)", "live run: app_fingerprints + result.json in the uploads volume"],
      tour: "One request: the whole ad (for a video, with its sound), plus a prompt generated from the taxonomy. Back come 18 typed fields, each with a confidence and evidence." },
    { key: "measure", n: 3, map: "shots · audio · speech · colour", title: "Tools measure it", short: "Tools measure", q: "What can be measured directly, without asking a model?",
      engines: ["code", "ml"], stages: ["shots", "audio", "colour"], step: "measure", parallel: "read",
      tools: "shot detector · HSV rules · RMS · librosa · faster-whisper",
      writes: ["pipeline: creative_reference_labels (source = measured) + creative_transcripts", "live run: kept in result.json (not written to the reference table)"],
      tour: "At the same time, deterministic tools measure four features from the same file, plus one ML model for speech. These become the reference the LLM is checked against." },
    { key: "compare", n: 4, map: "evaluate.py · tolerances", title: "Compare", short: "Compare", q: "Where does the LLM agree with the references, and where not?",
      engines: ["code"], stages: ["timeline", "evaluation"], step: "evaluate", people: true,
      tools: "evaluate.py · per-feature tolerance",
      writes: ["pipeline: fingerprint_eval + an MLflow run", "live run: computed in the app, kept in result.json"],
      tour: "The two readings meet. Each feature with a reference gets a verdict; features without one are listed, not scored. Human labels join here when people have labelled the creative." },
    { key: "fit", n: 5, map: "ridge (batch job) · SQL", title: "Audience fit", short: "Audience fit", q: "In the simulated campaign data, which audiences go with this fingerprint?",
      engines: ["ml", "code"], stages: ["insights"], step: "insights", simulated: true,
      tools: "ridge regression per segment (trained in the batch job) · SQL",
      writes: ["reads audience_feature_affinity, creative_segment_recommendations"],
      tour: "Performance is simulated, with effects we planted. This shows the method that would run on your delivery data, not a result about real ads." },
    { key: "ask", n: 6, map: "Genie", title: "Ask Genie about this ad", short: "Ask", q: "How does Genie answer a question about this ad from these tables?",
      engines: ["agent"], stages: ["genie"], step: null, optional: true,
      tools: "Genie space · metric views · 3 UC SQL functions",
      writes: [],
      tour: "The app puts this ad's profile in front of the question; Genie writes governed SQL or calls a function, and the answer carries the evidence and its caveats." },
  ];
  // the people step (offline, feeds Compare)
  const PEOPLE = { key: "people", title: "People label", short: "People label", tools: "MLflow labeling session (Review App)",
    writes: ["creative_reference_labels (source = human)"],
    what: "Seven judgement features that tools cannot measure are labelled by people with the same rubric the LLM gets, then imported by majority vote." };

  /* ------------------------------------------------------------------ engine per stage (chapter badges list all) */
  const STAGE_ENGINE = {
    input: [{ e: "code", who: "ffmpeg (imageio-ffmpeg)", does: "probes the file: codec, size, duration, audio stream",
             whoImage: "Pillow", doesImage: "reads the image: format, size, colour mode" }],
    model_input: [{ e: "code", who: "ffmpeg · Pillow", does: "prepares the media: the MP4 as is, or 8 frames for image-only models" }],
    request: [{ e: "llm", who: "system.ai.gemini-4-carbon", does: "one chat-completions request through Unity Gateway" }],
    response: [{ e: "code", who: "fingerprint.parse_response · to_rows", does: "repairs JSON syntax, validates meaning, writes 18 rows" }],
    fingerprint: [{ e: "llm", who: "system.ai.gemini-4-carbon", does: "the 18 features, with confidence and evidence" }],
    shots: [{ e: "code", who: "measure-v2 shot detector (numpy)", does: "frame signatures → hard cuts and gradual transitions" }],
    audio: [{ e: "code", who: "RMS loudness · librosa beat tracking", does: "energy and tempo from the waveform" },
            { e: "ml", who: "faster-whisper base (int8, CPU)", does: "speech-to-text with word timestamps → speech rate" }],
    colour: [{ e: "code", who: "HSV pixel classes + fixed rules", does: "dominant colour tone" }],
    timeline: [{ e: "code", who: "results.py", does: "the model's estimates and the measurements on one time axis" }],
    evaluation: [{ e: "code", who: "evaluate.py logic (results.evaluation_view)", does: "verdict per feature within a tolerance" }],
    insights: [{ e: "ml", who: "ridge regression per segment (scikit-learn, α = 2)", does: "trained in job 05_insights; the app applies its coefficients" },
               { e: "code", who: "insights.segments_for_creative · SQL", does: "ranks segments for this fingerprint" }],
    genie: [{ e: "agent", who: "Genie (Databricks, text-to-SQL)", does: "reads the ad's profile and the question, writes SQL or calls a function, then the answer" },
            { e: "code", who: "UC functions creative_profile, segments_for_creative, top_features_for_segment · metric views", does: "SQL that computes the evidence" }],
  };

  /* ------------------------------------------------------------------ every model the system uses */
  // kind: llm | agent | ml | code ; where: where it executes ; when: pipeline job / app live / both / not default
  const MODELS = [
    { name: "Gemini 4 Carbon", id: "system.ai.gemini-4-carbon", kind: "llm", where: "Databricks model service, called through Unity Gateway",
      used: "Reads each creative (native MP4 with audio, or an image) and returns the 18-feature fingerprint as JSON. The prompt is the version @production points to in the MLflow Prompt Registry: the taxonomy prompt (fp-v1) plus that version's Clarification lines, built for the creative's form (video, image or still frames). The code's fp-v1 is the fallback. In notebook 08 the same model also drafts a new version: one text-only call turns @production's disagreements with the human labels into Clarification lines, which people then judge.",
      when: "Pipeline job (02_extract_fingerprint), the prompt-iteration job (08: one text-only call drafts a version, then one MLflow run per prompt version) and every live run in this app", why: "Accepts a native MP4 with its audio track in one request (image-only models reject video parts with a 400), so all 18 features, including the audio ones, come from one call.",
      code: "src/creative_intel/fingerprint.py · gateway.py · prompt_registry.py" },
    { name: "Image-only LLMs (e.g. Claude)", id: "any system.ai image model", kind: "llm", where: "Unity Gateway",
      used: "Frames mode: 8 stills with timestamps instead of the video. In hybrid frames mode (the default) the tools measure the soundtrack first: energy, tempo and speech rate are their values (filled_by tools, left out of the model's accuracy), and the transcript goes to the model as text so it judges the sound design and a spoken call to action (filled_by transcript).",
      when: "Optional: job parameter video_mode=frames, model=<service> (audio_facts=true)", why: "Lets you swap models; the model still never hears the sound, and fine timing drops to about d/8 s resolution.",
      code: "fingerprint.build_messages (frames branch) · fingerprint.audio_facts · measure.py" },
    { name: "faster-whisper base", id: "Systran/faster-whisper-base · int8 · CPU", kind: "ml", where: "Inside the app container and the 01_measure_reference job (serverless CPU)",
      used: "Speech-to-text with word timestamps and voice activity detection; words ÷ speaking minutes = measured speech rate.",
      when: "Pipeline job and live runs (warmed up when the app starts)", why: "A Whisper model re-implemented on CTranslate2: fast enough on 2 CPUs, no GPU needed.",
      code: "measure.transcribe" },
    { name: "Ridge regression per segment", id: "sklearn.linear_model.Ridge(alpha=2)", kind: "ml", where: "Trained in the 05_insights job (serverless); the app reads its coefficients from Delta",
      used: "Estimates each feature level's effect within an audience, holding the creative's other levels fixed; powers audience fit for any fingerprint.",
      when: "Batch job; applied live in this app", why: "Stable with correlated features; marginal lifts double count. Trained on SIMULATED performance here.",
      code: "insights.segment_recommendations · segments_for_creative" },
    { name: "XGBoost + SHAP", id: "xgboost.XGBRegressor(200 trees, depth 2) · shap.TreeExplainer", kind: "ml", where: "05_insights job (serverless)",
      used: "Feature importance across all features at once: which features explain the KPIs, with SHAP as the fair share of credit. Falls back to scikit-learn HistGradientBoosting if xgboost is missing, and to permutation importance if SHAP is.",
      when: "Batch job only (the dashboard and Genie read the table)", why: "Captures interactions marginal lifts miss; a cross-check, not the recommender.",
      code: "insights.feature_importance" },
    { name: "XGBoost audience-fit model", id: "Unity Catalog model audience_fit_model (@champion) · xgboost.train (400 rounds, depth 4)", kind: "ml",
      where: "Trained in the audience-fit training job (serverless); served by the Model Serving endpoint creative-intel-audience-fit (scale-to-zero)",
      used: "Ranks the audiences for a creative: one model for CTR, CVR and VCR (the KPI is an input) predicts the log lift over the channel × placement baseline from the creative's fingerprint levels, the audience and the placement. Creatives it is scored on are held out of training. Each new version goes through the model's MLflow 3 deployment job (evaluation against @champion, approval, deploy) before it serves.",
      when: "Training job on new creatives or campaigns; batch scores for the library (audience_fit_scores); live on the endpoint for every upload in this app", why: "Learns interactions between creative traits and audiences in one model, and goes live through a gate you can see. Trained on SIMULATED performance here.",
      code: "src/creative_intel/audience_fit.py · audience_fit_model.py · notebooks 11–15" },
    { name: "Genie", id: "Genie space \"Creative Intelligence\"", kind: "agent", where: "Databricks Genie (managed)",
      used: "Text-to-SQL over curated tables (creative_catalog first), six metric views and three governed functions (creative_profile, segments_for_creative, top_features_for_segment), with instructions, joins and example SQL. Every Ask panel in the app calls it: the Overview as is, Analyze with the ad's profile in front of the question.",
      when: "Every Ask panel in this app, and directly in Genie", why: "One governed place for data questions; the three functions make the most common ones exact, recommend-only.",
      code: "src/genie/ · scripts/create_genie_space.py" },
  ];
  // deterministic algorithms that are often mistaken for models
  const ALGORITHMS = [
    { name: "measure-v2 shot detector", lib: "numpy", used: "Cuts and gradual transitions from 96×54 frame signatures; seconds per shot.", code: "measure.detect_cuts" },
    { name: "HSV colour classes + rules", lib: "numpy · Pillow", used: "Shares of dark / neutral / pastel / warm / cool pixels, then fixed rules → colour tone.", code: "measure.color_tone" },
    { name: "RMS loudness", lib: "numpy", used: "Signal level in dBFS mapped to 0–1 energy (a different construct from perceived intensity).", code: "measure.acoustic_profile" },
    { name: "Beat tracking", lib: "librosa (onset strength + beat_track)", used: "Tempo in BPM, reported only with clear pulse clarity.", code: "measure.acoustic_profile" },
    { name: "Evaluation", lib: "pandas", used: "Model vs reference per feature, with a tolerance by output type.", code: "evaluate.compare · summarize · headline" },
    { name: "Lift and z-scores", lib: "pandas · numpy", used: "Observed ÷ expected against the channel × placement baseline; creative-clustered z.", code: "insights.feature_lift" },
    { name: "Metric views", lib: "Unity Catalog (YAML in SQL)", used: "Every KPI and lift defined once as a ratio of sums (campaign_kpis, feature_performance_metrics, creative_performance_metrics, creative_library_metrics, fingerprint_quality_metrics, audience_fit_metrics), each checked against plain SQL; the app, Genie and SQL read the same numbers.", code: "src/metric_views/ · metric_views.py" },
    { name: "Champion / challenger gate", lib: "pandas", used: "Held-out weighted RMSE of the new version vs @champion on the same creatives; approve when it improves by the margin (2 %).", code: "audience_fit.decide · notebook 13" },
  ];

  /* ------------------------------------------------------------------ Python frameworks and libraries */
  // layer: app | pipeline | both ; from src/requirements.txt, notebook %pip lines and imports
  const FRAMEWORKS = [
    { name: "FastAPI", layer: "app", role: "The app's web API: routes, JSON, uploads; OpenAPI docs at /docs.", why: "Async, typed, small; the default Python framework for Databricks Apps." },
    { name: "uvicorn", layer: "app", role: "ASGI server that runs FastAPI in the app container (1 worker).", why: "Standard FastAPI server; one worker keeps the in-memory run registry consistent." },
    { name: "asyncio.to_thread", layer: "app", role: "Runs blocking work (SDK, SQL, model calls, ffmpeg, whisper) off the event loop.", why: "Status polls stay responsive while a run is in flight." },
    { name: "pydantic · starlette · python-multipart", layer: "app", role: "Request models, static files with range requests (video seeking), multipart uploads.", why: "Come with FastAPI." },
    { name: "databricks-sdk", layer: "both", role: "Authentication (Config.authenticate on every request), Files API for volumes, workspace calls.", why: "No tokens in code: the job or app identity signs each call." },
    { name: "databricks-sql-connector", layer: "app", role: "Queries the Delta tables through the SQL warehouse.", why: "The app reads pipeline results; it does not need Spark." },
    { name: "openai + httpx", layer: "both", role: "OpenAI-compatible client pointed at Unity Gateway; an httpx auth hook adds SDK headers per request.", why: "Any OpenAI-compatible model service works; the module makes no other network calls." },
    { name: "imageio-ffmpeg", layer: "both", role: "A bundled ffmpeg binary: probe, transcode, frame extraction, audio decode.", why: "No system ffmpeg needed on serverless or in the app." },
    { name: "Pillow", layer: "both", role: "Image decode, resize and encode; frame strips.", why: "Keeps images within the model's 1568 px / 4 MB limits." },
    { name: "numpy", layer: "both", role: "Shot detector, colour classes, loudness, arrays everywhere.", why: "Fast and dependency-light." },
    { name: "pandas", layer: "both", role: "Long-format rows, evaluation, insights, results views.", why: "Tables at this size fit on one machine; Spark is the scale-out option." },
    { name: "librosa", layer: "both", role: "Onset strength and beat tracking for tempo.", why: "The standard audio-analysis library." },
    { name: "faster-whisper (CTranslate2)", layer: "both", role: "Runs the Whisper speech model on CPU in int8.", why: "No GPU at this size." },
    { name: "scikit-learn", layer: "pipeline", role: "Ridge regression; permutation importance; HistGradientBoosting as the XGBoost fallback.", why: "Simple, well-understood estimators." },
    { name: "XGBoost · SHAP", layer: "pipeline", role: "Gradient-boosted trees and their explanations: feature importance (notebook 05) and the audience-fit model (notebook 11, with a SHAP summary logged to its run).", why: "Interactions plus a fair per-feature attribution." },
    { name: "MLflow", layer: "pipeline", role: "Evaluation runs and tables, the labeling session (Review App, label schemas), the Prompt Registry (prompt versions and aliases in Unity Catalog), and mlflow.genai.evaluate for prompt iteration: one run per version, every model call a trace linked to its version. A person moves @production in the MLflow UI. (optimize_prompts, GEPA, is not used: it rewrites the whole prompt and needs far more labels.) For the audience-fit model: training runs with the Delta versions read, the Unity Catalog model registry with @challenger and @champion, mlflow.models.evaluate, and an MLflow 3 deployment job linked to the model (evaluation → approval → deploy).", why: "Evaluation, prompts, models and human feedback live next to the data, governed." },
    { name: "Model Serving", layer: "both", role: "The endpoint creative-intel-audience-fit serves the @champion version (small, scale-to-zero); the deployment job updates it, and the app calls it for every upload.", why: "A governed REST endpoint for the model, so the app needs no ML libraries to rank uploads." },
    { name: "mlflow-skinny", layer: "app", role: "Loads the prompt version that @production points to, or the one the Prompt picker chose (mlflow.genai.load_prompt), cached for 5 minutes, and lists the versions for the picker. Falls back to the code's fp-v1, and says so, if the registry cannot be read.", why: "The MLflow client without the server and UI dependencies; the app only reads the registry." },
    { name: "pytest", layer: "both", role: "The pytest suite (pipeline modules and the app) with a fake model client and synthetic media; no workspace needed.", why: "Every module is testable offline." },
    { name: "Vanilla JS + SVG", layer: "app", role: "This interface: no build step, no external assets.", why: "Forkable as is; works offline in the workspace." },
  ];

  /* ------------------------------------------------------------------ helpers */
  const pill = (key, extra) => {
    const e = ENGINES[key]; if (!e) return "";
    return `<span class="eng ${e.cls}" title="${e.long}: ${e.trait.replace(/"/g, "&quot;")}">${e.label}${extra ? ` · ${extra}` : ""}</span>`;
  };
  const chapterOf = (stage) => CHAPTERS.find((c) => c.stages.includes(stage)) || null;

  window.CI_ENGINES = { ENGINES, CHAPTERS, PEOPLE, STAGE_ENGINE, MODELS, ALGORITHMS, FRAMEWORKS, pill, chapterOf };
})();
