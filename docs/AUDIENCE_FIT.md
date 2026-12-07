# Audience fit: train, gate, deploy, serve

Which audiences fit a creative is ranked by one XGBoost model trained on the **SIMULATED** campaign data. It is classic
machine learning with the full MLflow 3 lifecycle: every new version is evaluated against the one in production, gated,
approved (by the job when it clearly wins, by a person otherwise), deployed to Model Serving and used to re-score the
library.

![How a new audience-fit model version gets from training to the serving endpoint: training registers @challenger; the MLflow 3 deployment job evaluates, checks approval, deploys @champion to Model Serving and scores the library; the app reads the scores and calls the endpoint](architecture/concepts/model_loop.svg)

## What it learns

- **One model for CTR, CVR and VCR** (the KPI is an input): the log lift over the channel × placement baseline, from
  the creative's fingerprint levels, the audience and the placement. Rows are weighted by volume.
- **Held out by creative.** The creatives it is scored on are held out of training by a fixed hash, so a score reflects
  ads the model has not seen.
- It describes associations in simulated data. It does not forecast results.

## Training (job *audience-fit training*, notebook 11)

[`11_train_audience_fit.py`](../src/notebooks/11_train_audience_fit.py) logs a run to the `creative-intelligence-audience-fit`
experiment: the parameters, held-out metrics (weighted RMSE, the gate's metric; R²; segment-ranking agreement), a SHAP
summary, the Delta table versions it read, and the model with its signature. It registers a new version of
`<catalog>.<schema>.audience_fit_model` and points **`@challenger`** at it. The job has a table-update trigger on
`campaign_performance`, `creative_fingerprint` and `creative_feature_levels`: new creatives or new campaigns call for a
new version (the trigger is paused in development deploys).

## The deployment job (MLflow 3)

`creative_intel_audience_fit_deployment` is linked to the model (`deployment_job_id`) and starts on every new version
with the job parameters `model_name` and `model_version`:

1. **evaluation** ([notebook 13](../src/notebooks/13_evaluate_audience_fit.py)): `mlflow.models.evaluate` of the new
   version and of `@champion` on the same held-out creatives. The metrics go on each model version and `gate.json`
   records the decision. If the new version improves the weighted RMSE by at least `promote_margin` (2 %) and
   `auto_approve` is on, it tags the version `approval_check = Approved` itself.
2. **approval_check** ([notebook 14](../src/notebooks/14_approval_check.py)): an approval task. Without the tag it
   fails and waits; a person reviews the metrics on the model version page and clicks **Approve**, which tags the
   version and resumes the run.
3. **deploy** ([notebook 15](../src/notebooks/15_deploy_audience_fit.py)): moves **`@champion`** to the version,
   creates or updates the serving endpoint `creative-intel-audience-fit` (small, scale to zero) and sends one smoke
   request.
4. **score** ([notebook 12](../src/notebooks/12_score_audience_fit.py)): writes `audience_fit_scores` (every library
   creative × audience × KPI) from `@champion`.
5. **document_tables**: re-applies the table and column comments.

## Where it stands today

| Version | Held-out weighted RMSE | vs `@champion` | Gate | Status |
|---|---|---|---|---|
| v3 | 0.145 (no-model baseline 0.278) | 17.5 % better than v2 | passed (≥ 2 %), approved by the job | **`@champion`**, served |
| v4 | — | 0.0 % better than v3 | below the margin | waiting for a person |
| v5 | — | 0.7 % better than v3 | below the margin | waiting for a person |

v3 on 25 held-out creatives: R² 0.73, segment-rank correlation 0.79, and the top audience lands in the model's top
three for 75 % of them. v4 and v5 were trained automatically when new data landed; neither cleared the margin, so the
gate kept v3 and the endpoint did not move. That is the gate doing its job. All of it is trained and scored on
SIMULATED delivery: it shows the method, not a real-world accuracy.

## In the app

- **Library creatives** read `audience_fit_scores` ("Ranked by model @champion v3").
- **An uploaded creative** is scored on the endpoint (timeout `CI_AUDIENCE_FIT_TIMEOUT_S`, default 25 s). If the
  endpoint is asleep or unavailable, the statistics-based fit is used and the page says which.
- The metric view `audience_fit_metrics` serves the same predictions to Genie and the dashboard.

## Caveats

- MLflow 3 deployment jobs are in Public Preview.
- In this demo the job approves its own version when the gate passes and runs as the deploying user. In production,
  restrict who may set the approval tag with a governed tag policy and run the job as a minimal-permission service
  principal.
- On a brand-new workspace the app's `audience-fit-endpoint` resource needs the endpoint to exist: run the pipeline and
  the training job first (the deployment job creates the endpoint), then deploy the app ([OPERATIONS](OPERATIONS.md)).
