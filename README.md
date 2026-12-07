# Creative Intelligence on Databricks

> **Demo, not for production.** This is a demo and reference implementation. All campaign performance, spend,
> audiences and lifts are SIMULATED (generated with planted effects), not real-world results. It is not intended
> or supported for production use: before any production use, review its security (for example the app's
> schema-level MANAGE grant), costs, the licences of the creatives it downloads, and model availability.

**Give every ad a fingerprint: 18 facts about what it shows and says, read by a multimodal model, checked against an
answer key, and joined to campaign data so a planner can ask who it is for.**

<sub>120 real, openly licensed creatives (50 videos, 70 images): public domain, CC0 and CC BY archives, plus a vertical
social batch under the Mixkit Free License. Every creative's licence, credit and source is in
[assets/ATTRIBUTION.md](assets/ATTRIBUTION.md). **Campaign performance, audiences and spend are SIMULATED.**</sub>

## What it does

- **Reads each ad once.** A multimodal model watches and listens to the whole file through Unity AI Gateway and returns
  all 18 features with a confidence and a quote of evidence. Code validates every value before it becomes a row.
- **Checks the reading.** There is no answer key for real ads, so it builds one: tools measure what can be measured,
  people label what only people can judge, and an open dataset adds its labels. Every score says which source it used.
- **Changes the prompt, not the weights.** Human disagreements become a drafted prompt version; a gate scores it on
  held-out labels, and a person approves it before anything moves to production.
- **Answers planner questions, honestly.** SIMULATED delivery with planted effects tests the method: governed metric
  views, one recommend-only Genie space behind every Ask, and an audience-fit model on Model Serving, all in one app.

## One ad through the system

CR-0011, an 8.5-second Wonder Bread commercial from the Prelinger Archives (public domain):

What the model wrote down (4 of its 18 rows, from `creative_fingerprint`, prompt fp-v5):

| Feature | Value | Confidence | Evidence (the model's own words) |
|---|---|---|---|
| Opening hook | `product_reveal` | 0.95 | "Opens at 0.8s with a studio reveal of the packaged Wonder Soft Whipped bread loaf." |
| Call to action | `verbal`, at ≈ 6.4 s | 0.85 | "The call to action is delivered verbally via voiceover ('Get Wonder Soft Whipped') at 6.4s." |
| Talent | `hands_only` | 0.95 | "Only fingers holding up a slice of bread appear between 4.7s and 6.0s." |
| Looks at the camera | `not_applicable` | 0.95 | "Only fingers appear at 4.7s-6.0s with no person or character face shown." |

Then the tools measure the same ad, independently, and the two readings are compared:

| Feature | Model (≈ estimate) | Measured | Tolerance | |
|---|---|---|---|---|
| Pace | 1.7 s per shot (5 shots) | 2.13 s per shot (4 shots) | ± 1.5 s | ✓ |
| Speech rate | 190 words / min | 189 words / min (transcript) | ± 25 | ✓ |
| Colour tone | neutral | neutral (pixel classes) | exact | ✓ |
| Energy | 0.55 | 0.23 (loudness) | ± 0.25 | ✗ |

The energy miss is honest: the model judges how intense the ad *feels*, the tool measures how *loud* it is. The fix is
to say which construct each number describes, not to tune one to the other. More in [docs/TRUST.md](docs/TRUST.md).

## The system on one page

![Platform architecture: sources, ingest and govern, read and trust, decide, serve and the application, on Unity Catalog](docs/architecture/platform_architecture.svg)

Prebuilt, GitHub-safe SVGs. The same sheets, clickable, are on the app's Architecture page
(Engineer view → How it's built → Architecture). Three more views: [the data and ML pipeline](docs/architecture/data_ml_pipeline.svg),
[the business lens](docs/architecture/business_lens.svg) and [the agent and model topology](docs/architecture/agent_model_topology.svg).

## Where it stands today

> **About the numbers below:** they come from the reference run on 122 creatives. This package fetches 120 (2 are left out for licence reasons, see NOTICE), and a fresh deployment computes its own results, so expect them to differ.

From the reference deployment this project was built on; a new deployment produces its own numbers (and starts with
no human labels and prompt fp-v1).

| | Now | How to read it |
|---|---|---|
| Library | 122 creatives, 2,196 fingerprint rows | every creative fingerprinted, none failed |
| Trust | categories 67.9 % accurate · numbers within tolerance 73.2 % · "does not apply" right 99.5 % | per feature and per source in [TRUST](docs/TRUST.md); 11 of 18 features have a reference, 7 say *not yet evaluated* |
| Human loop | 109 labels on 22 creatives; `@production` = fp-v5, approved by a person | held-out agreement 52.2 % → 60.9 % on 46 labels: anecdotal, re-running moves 2–4 labels |
| Method check | 96 % of 50 feature levels point the same way as the reference; 6 of 6 planted effects recovered | SIMULATED delivery: it tests the analysis, not the ads |
| Audience fit | XGBoost v3 `@champion` on `creative-intel-audience-fit`: held-out weighted RMSE 0.145 vs 0.278 with no model | trained on SIMULATED delivery; v4 and v5 were held at the 2 % gate |

## Quickstart

Deploy it to your own Databricks workspace with the Databricks CLI (a recent version) signed in as a CLI profile. You
need a Unity Catalog catalog you can create a schema in and a SQL warehouse; the full prerequisites (serverless jobs,
a Unity Gateway model service, Model Serving, Genie, Apps) are in [docs/OPERATIONS.md](docs/OPERATIONS.md#prerequisites).
Every bundle command takes the same `--profile <profile> --var catalog=<catalog> --var warehouse_id=<warehouse-id>`
(or set them once, see OPERATIONS); they are shortened to `...` below.

```bash
databricks warehouses list --profile <profile>                 # 1. pick a SQL warehouse id
databricks bundle deploy ...                                   # 2. the schema, the creatives volume, jobs, app, dashboard
databricks bundle run creative_intel_sample_creatives ...      # 3a. optional: download the sample creatives
#   and/or 3b. copy your own creatives into /Volumes/<catalog>/<schema>/creatives/ (see "Use your own creatives")
databricks bundle run creative_intel_setup ...                 # 4. build everything from what is in the volume
databricks bundle run creative_intel_app ...                   # 5. start the app
```

`creative_intel_setup` works on whatever is in the creatives volume: it reads each creative with the multimodal
model, measures and evaluates, generates the SIMULATED campaign data and insights, trains and serves the first
audience-fit model, creates the metric views, the Genie space and its functions, and grants the app what it needs. It
downloads nothing, and with an empty volume it stops at once and says what to do. Re-run it after adding creatives:
only new creatives are sent to the model. The sample job is best-effort: without internet egress, or when a source
fails, it warns with counts and still succeeds.
No Gemini model in your workspace? Add `--var model=system.ai.claude-sonnet-5-5 --var video_mode=frames`.
Model names and package pins must exist in your workspace: Unity Gateway model services vary by cloud and region
(`databricks ai-gateway list-model-services --profile <profile>` lists yours; override with `--var model=...`), and
the notebooks install exact package versions from PyPI.
**What it costs:** one multimodal model call per creative (about 120 for the sample library) plus about an hour of
serverless notebooks on the first setup run; after that, the app's compute, the SQL warehouse while in use and one
small Model Serving endpoint (scales to zero) bill while they run. Teardown removes all of it.
Remove it all with `databricks bundle run creative_intel_teardown`, then `databricks bundle destroy`. Teardown drops the
configured schema and everything in it, **including the creatives volume and any of your own files in it**, so give
the demo a schema of its own (the default is `creative_intelligence_demo`) and keep the originals elsewhere.

### Use your own creatives

The point of the demo is to run it on your creatives. Instead of, or next to, the samples:

1. Copy JPG / PNG / WebP images and MP4 / MOV videos into the creatives volume, for example
   `databricks fs cp -r ./my_ads dbfs:/Volumes/<catalog>/<schema>/creatives/byo --profile <profile>`.
2. Optionally describe them in a `creatives.csv` at the volume root: a `file_name` column (the path relative to the
   volume, e.g. `byo/spring_promo.mp4`) and any of `creative_id, title, brand, product_category, campaign,
   description, license, source_url`. Without it, each file gets a stable id (`BYO-<NAME>-<HASH>`), its title from
   the file name, its size and duration from the file, and `unknown` brand and category.
3. Run `creative_intel_setup` again. Your creatives join the library, the fingerprint and everything downstream.

You are responsible for the rights to use your files. Campaign performance stays SIMULATED (planted effects on the
fingerprint features), whatever the creatives. Audience fit needs at least a handful of creatives to train on. For a
single creative there is no library to build: open the app and use **Analyze a creative** → upload.

Every job, parameter, grant, cost and reset: [docs/OPERATIONS.md](docs/OPERATIONS.md).

## How it works

| Read | Page | Diagram |
|---|---|---|
| The taxonomy, the one model call and what validation does | [FINGERPRINT](docs/FINGERPRINT.md) | [fingerprint](docs/architecture/concepts/fingerprint.svg) |
| Measured, human and dataset references; per-source scores; the ruler story | [TRUST](docs/TRUST.md) | [trust](docs/architecture/concepts/trust.svg) |
| Labeling session, Prompt Registry, the gate and the person who approves | [HUMAN_LOOP](docs/HUMAN_LOOP.md) | [prompt loop](docs/architecture/concepts/prompt_loop.svg) |
| XGBoost, `@challenger` / `@champion`, the MLflow 3 deployment job, Model Serving | [AUDIENCE_FIT](docs/AUDIENCE_FIT.md) | [model loop](docs/architecture/concepts/model_loop.svg) |
| SIMULATED campaigns, lifts, metric views, Genie and its functions | [DECISIONS](docs/DECISIONS.md) | [data to decisions](docs/architecture/concepts/decisions.svg) |

All docs: [docs/README.md](docs/README.md).

## Repository map

```
assets/                 manifest.json (source and licence per creative), ATTRIBUTION.md, dataset labels
src/creative_intel/     the pure modules: taxonomy, fingerprint, prompt registry and gate, measure, evaluate,
                        campaign data, insights, labeling, catalog, metric views, table docs, audience fit
src/notebooks/          00–17 and setup_*: thin notebooks that call the modules (one per job task)
src/metric_views/       the KPI layer: metric views and their base views
src/webapp/             the Databricks App (FastAPI + static front end): User and Engineer views and the Architecture page
src/genie, src/dashboards               the Genie space (and its UC functions), the AI/BI dashboard
resources/              the bundle: the schema and volumes, setup and teardown, the sample-creatives job, five jobs, the app, the dashboard
scripts/                fetch the creatives, metric views, Genie space, grants, tags, prompts
docs/                   these pages and the architecture sheets
tests/                  the pytest suite (offline: mock backend, synthetic media)
```

## Honesty rules

- The creatives are real; **every performance number is SIMULATED** from documented planted effects
  (`synthetic_truth_effects`). Results show the method; they are associations in simulated data, not real-world or
  causal findings, and recommendations are recommend-only.
- Timestamps, shares of runtime, words per minute and tempo are model **estimates**, marked ≈.
- A feature that does not exist for an ad is `not_applicable`; one the model could not read is `unknown`. Neither is
  zero, and a feature with no reference is *not yet evaluated*, never given a made-up score.
