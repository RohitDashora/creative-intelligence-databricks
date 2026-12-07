# Operations: deploy, run, grant, tag, reset

> **Demo, not for production.** Everything here sets up a demo with SIMULATED campaign data. Before any production
> use, review the security choices (the app's schema-level MANAGE grant below), costs, creative licences and model
> availability.

Everything ships as code in one Declarative Automation Bundle (`databricks.yml`, `resources/`): the demo schema and
its two volumes, a setup job and a teardown job, an optional sample-creatives job, five working jobs, the app and the dashboard. What a bundle cannot
declare (tables, metric views, UC functions, the Genie space, the first model version and its serving endpoint, the
app's grants) is built by the setup job, idempotently. Always pass `--profile`; nothing here picks a profile for you.

## Prerequisites

- **The Databricks CLI** (a recent version), signed in to your workspace as a profile:
  `databricks auth login --host https://<your-workspace> --profile <profile>`.
- **Unity Catalog**: a catalog you can create a schema in (`USE CATALOG` + `CREATE SCHEMA`). The bundle creates the
  schema (`creative_intelligence_demo` by default; in the `dev` target it is prefixed `dev_<you>_`).
- **Serverless compute for jobs and notebooks** (every task runs serverless), and a **SQL warehouse** (serverless
  recommended) for the app, the dashboard, Genie and the setup job's SQL.
- **A Unity Gateway model service** that reads the creatives. The default `system.ai.gemini-4-carbon` takes the whole
  video with its sound (`video_mode=native`). Without it, use an image model such as `system.ai.claude-sonnet-5-5`
  with `video_mode=frames`: the model sees sampled frames, and the soundtrack is measured by tools (ffmpeg, beat
  tracking, speech-to-text) and given to it as text
  ([FINGERPRINT](FINGERPRINT.md#frames-mode-for-image-only-models)).
- **Model Serving** (one small CPU endpoint that scales to zero), **Genie**, **Databricks Apps**, and **MLflow**
  (experiments, the Unity Catalog model registry, the Prompt Registry, which is in Beta at the time of writing,
  2026-12).
- **For the sample creatives only: internet egress from serverless** to their original sources (archive.org,
  huggingface.co, commons.wikimedia.org, images-api.nasa.gov, mixkit.co and a few image hosts; the fetcher contacts
  only allowlisted hosts). The optional `creative_intel_sample_creatives` job downloads them; without egress it warns
  and succeeds, and you can use your own creatives instead. No media ships with the code.
- For the scripts and tests only: Python 3.12 with `requirements-dev.txt` (exact pins: the app's packages plus
  pytest, scikit-learn, xgboost, shap, pyarrow, av, PyYAML, matplotlib and mlflow):
  `python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt && .venv/bin/python -m pytest -q`.

## Configure the bundle

Two variables are required, and nothing in `databricks.yml` names a workspace:

| Variable | What | Default |
|---|---|---|
| `catalog` | the catalog that holds the demo schema | — (required) |
| `warehouse_id` | a SQL warehouse id: `databricks warehouses list --profile <profile>` | — (required) |
| `schema` | the demo schema the bundle creates | `creative_intelligence_demo` |
| `model` | the Unity Gateway model service | `system.ai.gemini-4-carbon` |
| `video_mode` | `native` (video + audio) or `frames` (image models) | `native` |
| `app_name` | the Databricks App name (30 characters at most) | `creative-intel-<you>`; `creative-intel` in `-t prod` |

Pass them on every bundle command (`--var catalog=<catalog> --var warehouse_id=<id>`), as environment variables
(`BUNDLE_VAR_catalog`, `BUNDLE_VAR_warehouse_id`), or once per target in
`.databricks/bundle/<target>/variable-overrides.json` (git-ignored):

```json
{"catalog": "<catalog>", "warehouse_id": "<warehouse-id>"}
```

Targets: `dev` (default; development mode: names carry your user name, triggers paused) and `prod` (stable names, the
app `creative-intel`). Add `-t prod` to every command to use it.

## First deploy

```bash
databricks bundle validate --profile <profile>
databricks bundle deploy   --profile <profile>                           # schema, creatives volume, jobs, app, dashboard
databricks bundle run creative_intel_sample_creatives --profile <profile>   # optional: the sample creatives
# and/or copy your own files into /Volumes/<catalog>/<schema>/creatives/ (README, "Use your own creatives")
databricks bundle run creative_intel_setup --profile <profile>           # the full build; about an hour for ~120 creatives
databricks bundle run creative_intel_app   --profile <profile>           # deploys the app's code and starts it
```

`creative_intel_sample_creatives` (optional, notebook 00a) downloads the sample library from its original sources
(`scripts/fetch_assets.py`, allowlisted hosts only), rebuilding the same excerpts with ffmpeg. It is idempotent and
best-effort: with no egress, or when an item fails, it reports the counts as warnings and succeeds.

`creative_intel_setup` runs, in order:

1. **creatives** (notebook 00): registers `creative_manifest` from what is in the `creatives` volume: sample files
   keep their row of `assets/manifest.json`; any other image or video is one of your own (described by an optional
   `creatives.csv`, otherwise neutral defaults and a stable `BYO-` id). It downloads nothing; with no creative in the
   volume it stops at once and says what to do. (When the bundle itself carries the sample media in
   `assets/creatives/`, it copies them in first.)
2. **measure_reference** and **extract_fingerprint** (01, 02): the tool measurements and the Creative Fingerprint,
   one model call per creative not yet read with the current `@production` prompt.
3. **evaluate**, **campaign_data**, **insights**, **creative_catalog** (03, 04, 05, 10): evaluation, the SIMULATED
   campaign data, the lifts and the one-row-per-creative catalog.
4. **audience fit**: only while the model has no `@champion` (a fresh workspace), it trains the first version (11) and
   runs the deployment job (evaluation → approval → deploy → score), which creates the serving endpoint
   (`audience_fit_endpoint`, by default `<app_name>-fit`); then it links the model to its deployment job and re-scores
   the library (12). Training needs at least 4 creatives; with fewer, the task says so.
5. **metric_views**: the six metric views and their base views, each checked against plain SQL.
6. **genie_space**: the three UC functions and the Genie space (`genie_title`, by default
   "Creative Intelligence (<app_name>)"); its id goes into the
   `app_runtime_config` table, which the app reads at start.
7. **grants**: the app's service principal gets SELECT on the schema, the functions, CAN_RUN on the Genie space,
   CAN_QUERY on the endpoint and the Prompt Registry privileges (`scripts/grant_app_permissions.py`).
8. **document_tables**: table and column comments on everything.

Re-run setup at any time (after adding creatives, after a redeploy, or to finish a partial run): it fingerprints only
creatives not yet read, and skips a model that already has a champion. A failed run can be repaired from the task that
failed: Jobs → the run → *Repair run*.

**Costs.** The first setup makes one model call per creative (about 120, each a short video or image) plus a few
smaller calls, runs about an hour of serverless notebooks, and creates one Model Serving endpoint (small, scales to
zero). After that the app (one small compute), the SQL warehouse while it is in use, and the endpoint while it is
awake are the running costs. Teardown removes all of it.

## Teardown

```bash
databricks bundle run creative_intel_teardown --profile <profile>   # Genie space, endpoint, model, prompt, experiments, schema contents
databricks bundle destroy --profile <profile>                       # the app, jobs, dashboard, volumes, schema
```

**Teardown drops the configured schema and everything in it** (`DROP SCHEMA … CASCADE`), including any table you
added there yourself and the creatives volume with your own files in it (keep the originals elsewhere). Point `schema` at a schema that only this demo uses; the default, `creative_intelligence_demo`,
is demo-specific. It also deletes the Genie space, serving endpoint and experiments this deployment created (and
only those: their names come from `app_name`).

## The jobs

| Job | What it runs | Parameters |
|---|---|---|
| `creative_intel_setup` | the first-time build and idempotent refresh above | `model`, `video_mode`, `prompt_alias` |
| `creative_intel_teardown` | the inverse of setup, before `bundle destroy` | — |
| `creative_intel_sample_creatives` | optional: download the sample creatives into the volume (best-effort, never fails the run) | — |
| `creative_intel_pipeline` | a full re-read: creatives, measure reference, extract fingerprint (every creative), evaluate, campaign data, insights, creative catalog, document tables | `prompt_alias` (default `production`) names the prompt version |
| `creative_intel_refresh_labels` | after labeling: import human labels → evaluate and campaign data → insights → catalog; then, optionally, the prompt-iteration job | `iterate_prompts` |
| `creative_intel_prompt_iteration` | propose → evaluation with a gate → approval_check → promote → refresh ([HUMAN_LOOP](HUMAN_LOOP.md)) | `variants` (default `production`), `propose` (`true`), `holdout_share` (`0.4`), `promote_margin` (`3`), `max_new_regressions` (`2`), `refresh` (`true`) |
| `creative_intel_audience_fit` | train the audience-fit model and register a new version, `@challenger` ([AUDIENCE_FIT](AUDIENCE_FIT.md)); a table-update trigger on `campaign_performance`, `creative_fingerprint` and `creative_feature_levels` ships paused (setup rewrites those tables) | `kpis`, `holdout_share`, `num_boost_round`, `max_depth` |
| `creative_intel_audience_fit_deployment` | the model's MLflow 3 deployment job: evaluation → approval_check → deploy → score. A run about the version that already is `@champion` passes without waiting for approval | `model_name`, `model_version` (set by MLflow), `promote_margin`, `auto_approve` |

The human loop needs people: the labeling session is created by notebook 06 (`06_create_labeling_session`, run it from
the workspace), labelers work in the MLflow Review App, then `creative_intel_refresh_labels` imports their labels.
Until then the trust pages say "not yet evaluated" for the judgement features.

Every job ends with `document_tables` (notebook 09), which re-applies the table and column comments that overwrites
drop. A failed run is repaired, not re-run: Jobs → the run → *Repair run*, or `databricks jobs repair-run --json
'{"run_id": …, "rerun_tasks": [...], "latest_repair_id": …}'`.

**MLflow experiments** (all `<experiment_prefix>-*`, by default `/Users/<you>/<app_name>-*`): `fingerprint-eval` (notebook 03, one run per
pipeline run), `human-loop` (the labeling session and the human labels, notebooks 06 and 07, and the prompt-version
evaluations of notebook 08, with the Prompts tab), `audience-fit` (training and the deployment job's evaluations).

## The app

A FastAPI Databricks App (`src/webapp`, source root `src/` so it imports `creative_intel` directly). It runs as its own
service principal. The bundle declares only what exists when it is deployed (the warehouse, the model service, the two
volumes); everything setup creates later is granted by setup's `grants` task, and the ids the app needs (the Genie
space, the audience-fit endpoint) come from the `app_runtime_config` table at start. Check every permission with
`scripts/grant_app_permissions.py --profile <profile> --catalog <catalog> --app-name <app> --verify`.

**The app's schema grant is a demo-only trade-off.** The app's service principal gets SELECT on the demo schema
and, because the MLflow Prompt Registry in Unity Catalog (Beta at the time of writing, 2026-12) has no read-only
privilege yet, MANAGE on it. That
is broad. For production, keep prompts in a schema of their own, grant the app only what it reads, and run jobs as a
minimal-permission service principal.

```bash
databricks bundle run creative_intel_app --profile <profile>
databricks apps logs <app-name> --profile <profile>
```

The app is visible to its owner and workspace admins until you share it (Apps → the app → Permissions).

**Everyone who can open the app sees every run.** The run list and its uploads, including each uploader's email, are
shared by all app users: this demo has no per-user isolation. Share the app only with people who may see each other's
uploads; a production version would scope runs and uploads per user.

Run it locally from `src/` (the app's source root). With `USE_MOCK_BACKEND=true` (the default outside Databricks Apps) it
uses a mock backend with synthetic media, which is also what the tests use; with `false` it reads the workspace through
your CLI profile:

```bash
cd src && USE_MOCK_BACKEND=true uvicorn webapp.main:app --port 8765
cd src && USE_MOCK_BACKEND=false DATABRICKS_CONFIG_PROFILE=<profile> uvicorn webapp.main:app --port 8765
```

## Tags and certification

`scripts/tag_and_certify.py` tags every demo asset and certifies the curated ones. It is idempotent and uses your CLI
profile:

```bash
.venv/bin/python scripts/tag_and_certify.py --profile <profile> --catalog <catalog> --dry-run   # what would change
.venv/bin/python scripts/tag_and_certify.py --profile <profile> --catalog <catalog>             # apply
.venv/bin/python scripts/tag_and_certify.py --profile <profile> --catalog <catalog> --verify    # ✓ / ✗ per asset
```

**Tags.** Every asset gets `ci_project`, `ci_owner` (whoever runs it), `ci_environment`, `ci_layer` and `ci_data_origin`.
- The keys use a `ci_` prefix because generic keys such as `project`, `owner`, `environment` and `layer` are governed
  tags in shared workspaces. The script refuses to write any key that is governed.
- Every table built on simulated performance carries `ci_data_origin=simulated`, and its comment says SIMULATED.
- The dashboard, Genie space and app are marked `includes_simulated`.

**Certification.** Certified means the `system.certification_status = certified` tag. It is set on:
- tables, the `creatives` volume and the Genie space's UC functions;
- the bundle's notebooks;
- the dashboard, the Genie space and the app.

The simulated tables are certified as what they are: simulated, as their tag and comment say.

Not certified, on purpose:
- the schema, because the certification tag would be inherited by every table in it;
- experiment tables, the evaluation dataset, `labeling_session_items`, `app_fingerprints` and the `uploads` volume.

Not available on the platform:
- certification for jobs, MLflow experiments, prompts and serving endpoints, which get tags only;
- job tags in the script: they live in `resources/*.job.yml` and arrive with `bundle deploy`.

**Re-run** the script after a pipeline run or a bundle deploy, then check with `--verify`:
- notebook 08 rebuilds `fingerprint_eval_dataset` and puts its tags back itself (from this script's mapping), but the
  rebuilt table is not certified (by design: it is experiment data);
- notebooks 04 and 05 rewrite table comments (05 writes "SIMULATED data (not real campaign results)." on every table
  built on the simulated performance).

## Prompts, and resets after a demo

```bash
.venv/bin/python scripts/sync_prompts.py --profile <profile> --catalog <catalog> --list          # versions and aliases
.venv/bin/python scripts/sync_prompts.py --profile <profile> --catalog <catalog> --approve <version> --reason "..."  # then repair the waiting run
.venv/bin/python scripts/sync_prompts.py --profile <profile> --catalog <catalog> --promote <variant> # put @production back on a version after a demo
```

A new workspace starts with `@production` on version 1 (fp-v1, the taxonomy prompt as is): the setup job registers it.
Later versions come from the prompt-iteration job once people have labelled, and only move `@production` after a
person approves. The numbers quoted in the README, the docs(fp-v5, the human-label
agreement, the audience-fit model's metrics) come from the reference deployment this project was built on; your own
run produces its own, and the performance numbers are SIMULATED either way.

Before a demo: `@production` is on the version you want to show, the serving endpoint `creative-intel-audience-fit` is
Ready (it scales to zero; one query wakes it).
## Tests

```bash
python -m pytest -q          # offline suite: mock backend, synthetic media, no workspace needed
```
