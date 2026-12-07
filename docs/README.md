# Documentation

Start with the [project README](../README.md). These pages go one level deeper, one idea each, in the order the
system runs.

| Page | The question it answers |
|---|---|
| [FINGERPRINT](FINGERPRINT.md) | What are the 18 features, how does one model call read them, and what does validation do? |
| [TRUST](TRUST.md) | Where does each reference label come from, and how good is the fingerprint, per feature and per source? |
| [HUMAN_LOOP](HUMAN_LOOP.md) | How do people's labels become a better prompt, and who approves it? |
| [AUDIENCE_FIT](AUDIENCE_FIT.md) | How is the audience-fit model trained, gated, approved, deployed and served? |
| [DECISIONS](DECISIONS.md) | How do SIMULATED campaigns, lifts, metric views and Genie answer a planner's questions? |
| [OPERATIONS](OPERATIONS.md) | How do I deploy it, run the jobs, grant the app, tag and certify, and reset after a demo? |
| [CONTRACTS](CONTRACTS.md) | What are the table and column contracts between the modules? |

## What runs where

| Step | Databricks capability | Output |
|---|---|---|
| Govern the assets | Unity Catalog volume and tables | `creatives` volume, `creative_manifest`, `creative_catalog` (one row per creative: metadata, layout such as vertical 9:16, the 18 features side by side) |
| Fingerprint | Unity AI Gateway model services (`system.ai.gemini-4-carbon`: native video and audio; frame sampling for image-only models) | `creative_fingerprint` (18 features, applicability, confidence, evidence, approximate flags) |
| Reference labels | ffmpeg, audio analysis and speech-to-text on serverless; an MLflow labeling session | `creative_reference_labels` |
| Evaluate | MLflow | `fingerprint_eval`, experiment `creative-intelligence-fingerprint-eval` |
| Simulate campaigns | Delta tables | `campaigns`, `audience_segments`, `campaign_performance`: two quarters (Q3 and Q4 2026), all SIMULATED |
| Insights | Notebook analytics (XGBoost and SHAP) | `feature_lift`, `feature_importance`, `audience_feature_affinity`, `creative_segment_recommendations` |
| KPI layer | Unity Catalog metric views (`src/metric_views/`) | six metric views, every KPI and lift defined once and checked against plain SQL |
| Audience-fit model | MLflow (experiment, Unity Catalog model registry, MLflow 3 deployment job), Model Serving | `audience_fit_model` (`@champion` / `@challenger`), endpoint `creative-intel-audience-fit`, `audience_fit_scores` |
| Human labels and prompts | MLflow labeling session (Review App), MLflow Prompt Registry, `mlflow.genai.evaluate` | `source='human'` reference labels, `fingerprint_prompt@production`, `prompt_iteration_results` |
| Show it | Databricks App, AI/BI dashboard, Genie space | the app (User and Engineer personas, Demo pages), the 3-page dashboard, the "Creative Intelligence" Genie space |
| Ask | Genie space and UC functions | every Ask panel; Analyze adds the ad's profile; functions for an audience's features and a creative's segments |
| Orchestrate | Lakeflow Jobs on serverless, Declarative Automation Bundles | setup and teardown, the optional sample-creatives download, plus five jobs: pipeline, refresh with human labels, prompt iteration, audience-fit training, audience-fit deployment |

## The diagrams

Each sheet is a prebuilt, GitHub-safe SVG diagram.

| Sheet | For |
|---|---|
| [Platform architecture](architecture/platform_architecture.svg) | technical buyers and architects |
| [Data and ML pipeline](architecture/data_ml_pipeline.svg) | data engineers and ML teams |
| [Business lens](architecture/business_lens.svg) | media planners and account leads |
| [Agent and model topology](architecture/agent_model_topology.svg) | platform architects and AI teams |
| [The Creative Fingerprint](architecture/concepts/fingerprint.svg) | [FINGERPRINT](FINGERPRINT.md) |
| [Trust](architecture/concepts/trust.svg) | [TRUST](TRUST.md) |
| [The human loop](architecture/concepts/prompt_loop.svg) | [HUMAN_LOOP](HUMAN_LOOP.md) |
| [The model loop](architecture/concepts/model_loop.svg) | [AUDIENCE_FIT](AUDIENCE_FIT.md) |
| [From data to decisions](architecture/concepts/decisions.svg) | [DECISIONS](DECISIONS.md) |

The first four are also the app's interactive Architecture page (annotated copies in `src/webapp/static/arch/`).

![The data and ML pipeline, lane by lane: fingerprint, trust, decide and the model, each with its job and notebooks](architecture/data_ml_pipeline.svg)
