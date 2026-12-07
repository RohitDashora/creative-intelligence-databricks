# Databricks notebook source
# MAGIC %md
# MAGIC # 08 · Prompt iteration: human labels → a better prompt, with MLflow
# MAGIC
# MAGIC The model's weights never change. What improves is the **prompt**: versioned decision rules, optionally worked
# MAGIC examples, plus the **model choice**. Every change is measured against the **human reference labels**
# MAGIC (`source = 'human'` in `creative_reference_labels`, imported by notebook 07).
# MAGIC
# MAGIC 1. Load the human labels and the creatives they cover.
# MAGIC 2. Show where the production prompt disagrees with people, with the model's own evidence.
# MAGIC 3. **Prompt Registry**: register the versions written in `creative_intel/prompt_variants.py` in Unity Catalog
# MAGIC    (`fingerprint_prompt`, the full prompt of each version) and load each candidate by its alias (`@fp_v3`) or
# MAGIC    version number. Versions created in the registry UI (copy a version, edit a `Clarification:` line) are
# MAGIC    evaluated the same way, with no code change.
# MAGIC 3b. **Propose a version**: the human-labelled creatives are split once into a train and a held-out share. The
# MAGIC    production prompt's disagreements on the train share go to the LLM, which drafts at most one `Clarification:`
# MAGIC    per feature (or asks to re-check a label). The draft is registered as the next version (`fp-v4`, ...).
# MAGIC 4. **Evaluation dataset**: one record per labelled creative, its reference labels as expectations
# MAGIC    (`fingerprint_eval_dataset`).
# MAGIC 5. **`mlflow.genai.evaluate`**, one MLflow run per version: the model reads **only the labelled creatives** (rows go
# MAGIC    to `fingerprint_experiments`; the production table `creative_fingerprint` is never touched). Every model call is
# MAGIC    a trace linked to its prompt version, and a scorer marks each reference label agree / disagree.
# MAGIC 6. Score each version (human labels, held-out labels, and the measured / dataset references as a regression check),
# MAGIC    log the tables to the runs and write `prompt_iteration_results`.
# MAGIC 7. Print the verdict and apply the **gate** (`creative_intel/prompt_gate.py`): a candidate passes when it fixes at
# MAGIC    least `promote_margin` more held-out human labels than it breaks, and breaks at most `max_new_regressions`. The
# MAGIC    gate recommends; it never approves. A person approves the version (tag `approval_check=Approved`), then the job's
# MAGIC    `approval_check` (16) and `promote` (17) tasks move `@production`, and `refresh` re-runs the pipeline.
# MAGIC
# MAGIC In the job this notebook runs twice: `stage=propose` (sections 1 to 3b, then it stops and hands the drafted version
# MAGIC to the next task) and `stage=evaluate` (everything except drafting). Run by hand, `stage=all` does both.
# MAGIC
# MAGIC A version's prompt is the taxonomy prompt plus one `Clarification:` line per rule (plus worked examples for
# MAGIC few-shot versions). The registry holds the full text; every load checks that the code renders it back exactly. A rule written from a creative's labels is
# MAGIC **in-sample** on that creative. The honest number is on labelled creatives that were not used to write the rules
# MAGIC (**held-out**). Compare two versions in the MLflow experiment's evaluation view, creative by creative.
# MAGIC
# MAGIC The LLM drafts the rule, people judge it, a person promotes it. This is a lightweight form of
# MAGIC `mlflow.genai.optimize_prompts` (GEPA), which rewrites the whole template and needs many more labels and calls.

# COMMAND ----------

# MAGIC %pip install -q openai==3.49.0 httpx==0.28.1 imageio-ffmpeg==0.8.1 "mlflow[databricks]==3.18.0"
# MAGIC %restart_python

# COMMAND ----------

dbutils.widgets.text("catalog", "")
dbutils.widgets.text("schema", "creative_intelligence_demo")
dbutils.widgets.text("model", "system.ai.gemini-4-carbon")
dbutils.widgets.text("variants", "production")  # code names (fp-v3), registry aliases (fp_v3, production) or numbers (4)
dbutils.widgets.text("max_workers", "16")  # concurrent model calls per version
dbutils.widgets.dropdown("video_mode", "native", ["native", "frames", "auto"])
dbutils.widgets.dropdown("include_dataset", "true", ["true", "false"])  # also the dataset-labelled creatives
dbutils.widgets.dropdown("propose", "true", ["true", "false"])  # draft a new version from @production's disagreements
dbutils.widgets.text("holdout_share", "0.4")  # share of the human-labelled creatives never shown to the proposer
dbutils.widgets.dropdown("stage", "all", ["all", "propose", "evaluate"])  # the job runs propose, then evaluate
dbutils.widgets.text("candidate", "")  # evaluate: the version the propose task registered (task value), if any
dbutils.widgets.text("promote_margin", "3")  # gate: net held-out labels fixed (run-to-run noise is 2-4 labels)
dbutils.widgets.text("max_new_regressions", "2")  # gate: held-out human labels a candidate may break
dbutils.widgets.dropdown("refresh", "true", ["true", "false"])  # after a promotion: re-run the pipeline (read by the job)
catalog = dbutils.widgets.get("catalog").strip()
schema = dbutils.widgets.get("schema").strip()
import re as _re  # catalog and schema are interpolated into SQL as quoted identifiers: plain names only
for _n, _v in (("catalog", catalog), ("schema", schema)):
    assert _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,254}", _v or ""), f"{_n} must be a plain name (letters, digits, _ or -), got {_v!r}"
assert catalog and schema, "Set the catalog and schema widgets / job parameters"
model = dbutils.widgets.get("model").strip()
variants_spec = dbutils.widgets.get("variants")
max_workers = int(dbutils.widgets.get("max_workers"))
video_mode = dbutils.widgets.get("video_mode")
include_dataset = dbutils.widgets.get("include_dataset") == "true"
propose = dbutils.widgets.get("propose") == "true"
holdout_share = float(dbutils.widgets.get("holdout_share") or 0)
stage = dbutils.widgets.get("stage")
candidate_ref = dbutils.widgets.get("candidate").strip()
promote_margin = int(float(dbutils.widgets.get("promote_margin") or 3))
max_new_regressions = int(float(dbutils.widgets.get("max_new_regressions") or 2))
if stage == "evaluate":
    propose = False  # the propose task drafted (or not) already
fq = f"`{catalog}`.`{schema}`"

# COMMAND ----------

import json
import logging
import os
import sys
import threading
import time
from datetime import datetime, timezone

import pandas as pd
from pyspark.sql import functions as F

os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
bundle_root = os.path.abspath(os.path.join(os.getcwd(), "..", ".."))
sys.path.insert(0, os.path.join(bundle_root, "src"))
from creative_intel import evaluate, fingerprint, gateway, taxonomy  # noqa: E402
from creative_intel import prompt_registry as pr  # noqa: E402
from creative_intel import prompt_variants as pv  # noqa: E402

logging.basicConfig(level=logging.WARNING)
T0 = time.monotonic()
variant_refs = list(dict.fromkeys([x.strip() for x in variants_spec.split(",") if x.strip()]
                                  + ([candidate_ref] if candidate_ref else [])))
assert variant_refs, "no prompt versions given (variants)"
iteration_id = datetime.now(timezone.utc).strftime("pi-%Y%m%d-%H%M%S")


def task_value(key, value):
    """Hand a value to the next tasks of the job (no-op outside a job run)."""
    try:
        dbutils.jobs.taskValues.set(key=key, value=value)
    except Exception:  # noqa: BLE001 - interactive run
        pass


# defaults, so the job's condition and later tasks resolve even when this notebook stops early
task_value("candidate_version", candidate_ref if stage == "evaluate" else "")
task_value("gate_passed", "false")
task_value("gate_reason", "not evaluated")
# The job's refresh condition reads this task value, not the job parameter: a repaired run (after the approval) must
# keep the decision made when the run started (job parameters are not what a repaired condition task resolves).
task_value("refresh", dbutils.widgets.get("refresh"))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1 · Human labels and the labelled creatives

# COMMAND ----------

labels = spark.table(f"{fq}.creative_reference_labels").toPandas()
human = labels[labels["source"] == "human"].copy()
if human.empty:
    dbutils.notebook.exit("No human labels yet (source = 'human' in creative_reference_labels). Label in the "
                          "Review App, run 07 (or the refresh job), then re-run this notebook.")
human_ids = sorted(human["creative_id"].unique())
dataset_ids = sorted(labels.loc[labels["source"] == "dataset", "creative_id"].unique()) if include_dataset else []
eval_ids = sorted(set(human_ids) | set(dataset_ids))
creatives = [r.asDict() for r in spark.table(f"{fq}.creative_manifest")
             .where(F.col("creative_id").isin(eval_ids)).orderBy("creative_id").collect()]
by_id = {c["creative_id"]: c for c in creatives}
titles = {c["creative_id"]: c.get("title") or "" for c in creatives}
refs = labels[labels["creative_id"].isin(eval_ids)]

print(f"{len(human)} human labels on {len(human_ids)} creatives: {', '.join(human_ids)}")
print(f"creatives to extract: {len(eval_ids)} ({len(human_ids)} human-labelled"
      + (f" + {len(set(dataset_ids) - set(human_ids))} dataset-labelled" if include_dataset else "") + ")")
print("reference labels on them:", refs.groupby("source").size().to_dict())
display(human.assign(label=human["raw_value"].fillna(human["applicability"]), title=human["creative_id"].map(titles))
        .pivot_table(index=["creative_id", "title"], columns="feature_name", values="label", aggfunc="first")
        .fillna("").reset_index())

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2 · Where the production prompt disagrees with people
# MAGIC
# MAGIC The model's evidence matters: a disagreement is not always a model error. If the model cites something
# MAGIC checkable (for example "orchestral music from 1.5 s"), re-check the label before you change the prompt.

# COMMAND ----------

prod_rows = (spark.table(f"{fq}.creative_fingerprint").where(F.col("model") == model)
             .where(F.col("creative_id").isin(eval_ids)).toPandas())
prod_version = prod_rows["prompt_version"].mode().iloc[0] if len(prod_rows) else pv.BASELINE
PROD = f"{prod_version}@prod"  # the production table's rows, scored as they are (no new model calls)
human_note = human[["creative_id", "feature_name", "evidence"]].rename(columns={"evidence": "human_note"})


def disagreements(hits):
    d = hits[(hits["reference_source"] == "human") & ~hits["hit"]].merge(human_note, on=["creative_id", "feature_name"])
    d = d.assign(title=d["creative_id"].map(titles), confidence=d["confidence_pred"].astype(float).round(2))
    return d[["creative_id", "title", "feature_name", "truth", "pred", "confidence", "evidence_pred", "human_note"]] \
        .rename(columns={"truth": "human", "pred": "model", "evidence_pred": "model_evidence"})


if len(prod_rows):
    prod_hits = pv.attach_evidence(pv.label_hits(evaluate.compare(human, prod_rows)), prod_rows)
    print(f"production table ({prod_version}, {model}) agrees with {int(prod_hits['hit'].sum())}/{len(prod_hits)} "
          "human labels")
    display(disagreements(prod_hits))
else:
    print(f"no production fingerprint for {model}: the baseline is the fresh {pv.BASELINE} run below")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3 · Prompt Registry: register the versions, load each one by its alias
# MAGIC
# MAGIC `sync` registers every version of `prompt_variants.py` whose text is new (a changed text under an old name is
# MAGIC refused) and points its alias at it. `@production` is what the pipeline and the app load; a person moves it in the UI.

# COMMAND ----------

import mlflow  # noqa: E402

# The named experiment first: any MLflow call before set_experiment (the registry calls below) would otherwise create
# a notebook-default experiment next to the notebook.
user = spark.sql("SELECT current_user()").first()[0]
# the human-loop experiment: the labeling session (06/07), its human labels and these prompt-version runs together
dbutils.widgets.text("experiment_prefix", "")  # the bundle passes /Users/<you>/<app name>: see creative_intel/naming.py
_prefix = dbutils.widgets.get("experiment_prefix").strip().rstrip("-/")
experiment = f"{_prefix}-human-loop" if _prefix else f"/Users/{user}/creative-intelligence-human-loop"
exp = mlflow.set_experiment(experiment)

registry = pr.Registry()  # Unity Catalog registry, as this notebook's identity
prompt_name = pr.uc_name(catalog, schema)
display(pd.DataFrame(pr.sync(prompt_name, pv.VARIANTS.values(), registry)))
prompts, variants = {}, []  # version name -> ResolvedPrompt; the names in the order asked for
for ref in variant_refs:
    rp = pr.resolve(prompt_name, ref, registry)  # by code name / alias / number; checks the text renders back
    if ref in pv.VARIANTS:
        assert rp.prompt_hash == pv.get(ref).prompt_hash(), f"{rp.uri} does not render the same prompt as {ref} in code"
    if any(p.version == rp.version for p in prompts.values()):
        continue  # e.g. "production" and "fp-v1" are the same version
    name = rp.variant if rp.variant not in prompts else f"{rp.variant}@v{rp.version}"
    prompts[name] = rp
    variants.append(name)
    print(rp.describe())
production = pr.resolve(prompt_name, pr.PRODUCTION, registry)
print(f"\n@production is {production.variant} (version {production.version})")
try:  # the production table's rows: link them to the registered version of their prompt
    prompts[PROD] = pr.resolve(prompt_name, pr.alias_for(prod_version), registry)
except Exception as e:  # noqa: BLE001 - e.g. rows from a version that was never registered
    prompts[PROD] = pr.from_variant(prod_version, note=f"not in the registry: {e}") if prod_version in pv.VARIANTS \
        else pr.ResolvedPrompt(prod_version, note="not in the registry or in code")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3b · Propose a version: the LLM drafts the rule, people judge it
# MAGIC
# MAGIC The human-labelled creatives are split once, by a hash of their id: a **train** share whose disagreements with
# MAGIC `@production` are shown to the model, and a **held-out** share it never sees. One text-only call drafts at most one
# MAGIC `Clarification:` line per feature that disagrees, or declines and asks to re-check the label. The result is
# MAGIC registered as the next version (`fp-v4`, ...) and evaluated below against `@production`. Nothing here moves
# MAGIC `@production`.

# COMMAND ----------

from creative_intel import prompt_proposer as pp  # noqa: E402

client = gateway.openai_client()  # runtime identity of the notebook / job
train_ids, split_held_out = pp.split(human_ids, holdout_share)
proposal = proposal_md = proposed_name = None
print(f"split of the {len(human_ids)} human-labelled creatives: train {', '.join(train_ids) or 'none'}; "
      f"held-out {', '.join(split_held_out) or 'none'}")
if propose and len(prod_rows):
    if prod_version != production.variant:
        print(f"note: the production table was extracted with {prod_version} and @production is {production.variant}: "
              f"the disagreements are {prod_version}'s; the draft builds on {production.variant}'s clarifications")
    notes = {(r.creative_id, r.feature_name): r.evidence for r in human.itertuples()
             if isinstance(r.evidence, str) and r.evidence.strip()}
    cases = pp.disagreements(prod_hits, train_ids, notes)
    if not cases:
        print("no disagreements with the human labels on the train creatives: nothing to propose")
    else:
        proposal, proposal_raw, proposal_usage = pp.propose(client, model, production, cases)
        print(f"proposer call: {proposal_usage}")
        if not proposal:  # never report "no change" for an answer that could not be read
            print(f"PROPOSER ANSWER NOT READABLE (finish_reason={proposal_usage.get('finish_reason')}); first 600 "
                  f"characters:\n{(proposal_raw or '')[:600]}")
        changed = [k for k, v in proposal.items() if v.get("clarification")]
        existing = [(x.tags or {}).get("variant") for x in registry.versions(prompt_name)] + list(pv.VARIANTS)
        candidate = pp.next_variant(existing)
        proposal_md = pp.describe(proposal, cases, production, candidate, train_ids, split_held_out)
        print(proposal_md)
        if not proposal:
            proposal_md += f"\n\nThe proposer's answer could not be read:\n\n{(proposal_raw or '')[:4000]}"
            print("no new version: the proposer's answer could not be read (see above)")
        elif not changed:
            print("the proposer changed no clarification (it asks to re-check the labels above): no new version")
        else:
            ver, proposed_name, action = pp.register(
                prompt_name, candidate, pp.merged(production.rubric_overrides, proposal), registry,
                parent=production.variant, derived_from=train_ids,
                summary=f"proposed by notebook 08 from {production.variant}'s disagreements on {len(train_ids)} "
                        f"creatives ({', '.join(changed)})")
            print(f"{action}: {proposed_name} is version {ver} (alias @{pr.alias_for(proposed_name)})")
            rp = pr.resolve(prompt_name, str(ver), registry)
            if not any(p.version == rp.version for n, p in prompts.items() if n != PROD):
                prompts[rp.variant] = rp
                variants.append(rp.variant)
            proposed_name = rp.variant
elif propose:
    print(f"no production rows for {model}: nothing to propose from")

if stage == "propose":
    ver_out = str(prompts[proposed_name].version) if proposed_name and prompts[proposed_name].version else ""
    task_value("candidate_version", ver_out)
    msg = (f"proposed {proposed_name} (version {ver_out}) for evaluation" if ver_out
           else "nothing proposed: the evaluation task compares the given variants only")
    print(msg)
    if proposal_md:  # the evaluation task runs in a separate notebook run: keep the proposal on a run of its own
        with mlflow.start_run(run_name=f"propose-{iteration_id}") as prun:
            mlflow.set_tags({"iteration_id": iteration_id, "kind": "proposal", "proposed_by": "notebook 08",
                             "candidate": proposed_name or "none"})
            mlflow.log_text(proposal_md, "proposal.md")
        if ver_out:
            registry.set_version_tags(prompt_name, int(ver_out), {"proposal_run_id": prun.info.run_id})
    dbutils.notebook.exit(json.dumps({"stage": "propose", "candidate_version": ver_out, "candidate": proposed_name,
                                      "train": train_ids, "held_out": split_held_out, "message": msg}))

in_sample = set().union(*(set(prompts[n].derived_from) for n in variants))
held_out_ids = [c for c in human_ids if c not in in_sample]
print(f"evaluating: {', '.join(variants)}; held-out (no evaluated version was written from them): "
      f"{', '.join(held_out_ids) or 'none yet'}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 4 · The evaluation dataset (MLflow, in Unity Catalog)
# MAGIC
# MAGIC One record per labelled creative. `inputs` identify the creative (the file is read by the predict function, so no
# MAGIC media goes into a record or a trace); `expectations` are its reference labels, keyed `human.hook_style`,
# MAGIC `dataset.core_message_appeal`, `measured.shot_count`, ...; the `held_out` tag marks human-labelled creatives that no
# MAGIC rule was written from. It is rebuilt from the current labels on every run.

# COMMAND ----------

exp = mlflow.set_experiment(experiment)  # set at the top of the notebook; again here in case a cell above changed it
records = pv.eval_records(refs, creatives, held_out_ids)
dataset_table = f"{catalog}.{schema}.fingerprint_eval_dataset"


def build_dataset():
    from mlflow.genai import datasets as gds

    try:
        gds.delete_dataset(name=dataset_table)  # labels change between iterations: rebuild, do not merge stale ones
    except Exception:  # noqa: BLE001 - it does not exist yet
        pass
    ds = gds.create_dataset(name=dataset_table, experiment_id=exp.experiment_id)
    try:
        ds.merge_records(records)
    except Exception:  # noqa: BLE001 - a registry that does not take record tags: keep inputs + expectations
        ds.merge_records([{k: r[k] for k in ("inputs", "expectations")} for r in records])
    return ds


def tag_dataset():
    """The rebuilt table loses its tags: put back the ones scripts/tag_and_certify.py declares for it."""
    sys.path.insert(0, os.path.join(bundle_root, "scripts"))
    import tag_and_certify as tagging  # stdlib only

    tags = tagging.tags_for(tagging.TABLES["fingerprint_eval_dataset"], owner=user)
    spark.sql(f"ALTER TABLE {dataset_table} SET TAGS ({', '.join(f'{k!r} = {v!r}' for k, v in tags.items())})")
    return len(tags)


try:
    eval_data = build_dataset()
    dataset_note = f"{dataset_table}: {len(records)} records"
    try:
        dataset_note += f", {tag_dataset()} tags"
    except Exception as e:  # noqa: BLE001 - tags are metadata: never block the iteration
        print(f"dataset tags not applied ({type(e).__name__}: {str(e)[:160]}); run scripts/tag_and_certify.py")
except Exception as e:  # noqa: BLE001 - the evaluation still runs, on the same records in memory
    eval_data = records
    dataset_note = f"not stored in Unity Catalog ({type(e).__name__}: {str(e)[:200]}); {len(records)} records in memory"
print("evaluation dataset:", dataset_note)
print("labels per source:", {s: sum(k.startswith(s + ".") for r in records for k in r["expectations"])
                             for s in sorted(refs["source"].unique())})

# COMMAND ----------

# MAGIC %md
# MAGIC ## 5 · One `mlflow.genai.evaluate` run per version (every model call traced, linked to its prompt version)

# COMMAND ----------

from mlflow.entities import Feedback, SpanType  # noqa: E402
from mlflow.genai.scorers import scorer  # noqa: E402

# Never trace the raw model request: it carries the media (a base64 video). An explicitly disabled autolog is left
# alone by evaluate; the predict function writes its own span with the prompt text and no media.
mlflow.openai.autolog(disable=True)
os.environ["MLFLOW_GENAI_EVAL_MAX_WORKERS"] = str(max_workers)
os.environ["MLFLOW_GENAI_EVAL_SKIP_TRACE_VALIDATION"] = "true"  # no extra trial call: predict is traced already

cache = {}
for c in creatives:  # read each file once and share the bytes between versions
    with open(c["volume_path"], "rb") as fh:
        cache[c["creative_id"]] = fh.read()


def load_bytes(creative):
    return cache[creative["creative_id"]]


extracted_at = datetime.now(timezone.utc)
collected, lock = {}, threading.Lock()  # version -> creative_id -> (rows, run): the same rows the scorer saw


@scorer
def agreement(inputs, outputs, expectations):
    """One Feedback per reference label: does the model agree with it? (the rule behind prompt_iteration_results)"""
    return [Feedback(name=i["name"], value=i["value"], rationale=i["rationale"])
            for i in pv.feedback_items(inputs, outputs, expectations)]


def make_predict(rp, key):
    collected.setdefault(key, {})

    @mlflow.trace(name=f"fingerprint {rp.variant}", span_type=SpanType.CHAIN)
    def predict(creative_id, media_type, title=""):
        mlflow.genai.load_prompt(rp.uri)  # cached; inside the trace, this links the prompt version to it
        c = by_id[creative_id]
        with mlflow.start_span(name="model call (Unity Gateway)", span_type=SpanType.LLM) as span:
            span.set_inputs({"model": model, "creative_id": creative_id, "title": title, "media_type": media_type,
                             "media": f"{c.get('mime_type')}, {len(cache[creative_id]):,} bytes (not logged)",
                             "prompt_version": rp.variant, "prompt_uri": rp.uri, "prompt_hash": rp.prompt_hash,
                             "prompt": rp.prompt(media_type, c.get("duration_s"))})
            rows, run = fingerprint.extract_one(client, model, c, load_bytes=load_bytes, retries=3,
                                                video_mode=video_mode, extracted_at=extracted_at, **rp.extract_kwargs())
            out = pv.predict_outputs(rows, run)
            span.set_outputs({"status": run["status"], "error": run["error"], "labels": out["labels"]})
            span.set_attributes({k: run[k] for k in ("latency_s", "video_mode", "prompt_tokens", "completion_tokens",
                                                     "total_tokens") if run.get(k) is not None})
        with lock:
            collected[key][creative_id] = (rows, run)
        return out

    return predict


def run_name(name):
    return f"{name} | {model.split('.')[-1]} | {iteration_id}"


run_ids, eval_status, wall = {}, {}, {}
if len(prod_rows):  # the production table: the same scorer on stored rows, no model call
    table_out = pv.table_outputs(prod_rows)
    missing = pv.predict_outputs([], {"status": "failed", "error": "not in the production table"})
    prod_data = [{**r, "outputs": table_out.get(r["inputs"]["creative_id"], missing)} for r in records]
    with mlflow.start_run(run_name=run_name(PROD)) as run:
        run_ids[PROD] = run.info.run_id
        try:
            mlflow.genai.evaluate(data=prod_data, scorers=[agreement])
            eval_status[PROD] = "ok (stored rows, no model call)"
        except Exception as e:  # noqa: BLE001 - the tables below do not depend on it
            eval_status[PROD] = f"failed: {type(e).__name__}: {str(e)[:200]}"

for name in variants:
    rp = prompts[name]
    t = time.monotonic()
    with mlflow.start_run(run_name=run_name(name)) as run:
        run_ids[name] = run.info.run_id
        try:
            mlflow.genai.evaluate(data=eval_data, predict_fn=make_predict(rp, name), scorers=[agreement])
            eval_status[name] = "ok"
        except Exception as e:  # noqa: BLE001 - finish the extraction below so the iteration still has its rows
            eval_status[name] = f"evaluate failed: {type(e).__name__}: {str(e)[:200]}"
    todo = [c for c in creatives if c["creative_id"] not in collected.get(name, {})]
    if todo:  # anything evaluate did not reach (or a failed evaluate): extract without traces, same prompt
        rows, runs = fingerprint.extract_batch(client, model, todo, load_bytes, max_workers=max_workers, retries=3,
                                               video_mode=video_mode, extracted_at=extracted_at, **rp.extract_kwargs())
        by_c = {c["creative_id"]: ([r for r in rows if r["creative_id"] == c["creative_id"]], run)
                for c, run in zip(todo, runs)}
        collected.setdefault(name, {}).update(by_c)
        eval_status[name] += f"; {len(todo)} creatives extracted outside evaluate (no traces)"
    wall[name] = round(time.monotonic() - t, 1)
    print(f"{name}: {eval_status[name]} ({wall[name]} s)")

# rows and run records per version, in creative order (what the tables below and fingerprint_experiments use)
extracted = {}
for name in variants:
    got_by = collected[name]
    got = [got_by[c["creative_id"]] for c in creatives if c["creative_id"] in got_by]
    extracted[name] = ([r for rows, _ in got for r in rows], [run for _, run in got], wall[name])
ops = {}
for name, (rows, runs, secs) in extracted.items():
    r = pd.DataFrame(runs)
    ok = int((r["status"] == "ok").sum())
    ops[name] = {"creatives_ok": ok, "creatives_failed": len(r) - ok, "wall_s": secs,
                 "latency_s_mean": float(r["latency_s"].mean()),
                 "prompt_tokens_mean": float(r["prompt_tokens"].dropna().mean()) if r["prompt_tokens"].notna().any() else None,
                 "total_tokens_sum": float(r["total_tokens"].dropna().sum()) if r["total_tokens"].notna().any() else None}
    print(f"  {name}: {ok}/{len(r)} ok" + ("" if ok == len(r) else
          f"; failed: {r.loc[r['status'] != 'ok', ['creative_id', 'error']].to_dict('records')}"))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 6 · Score each version: human labels, and measured / dataset references as a regression check

# COMMAND ----------


def score(name, model_rows):
    hits = pv.attach_evidence(pv.label_hits(evaluate.compare(refs, model_rows)), model_rows)
    parts = [pv.variant_metrics(hits, name)]
    if held_out_ids:
        parts.append(pv.variant_metrics(hits[hits["reference_source"] == "human"], name, "held_out", held_out_ids))
    return hits, pd.concat(parts, ignore_index=True)


hits_by, metric_parts, rows_by = {}, [], {}
if len(prod_rows):
    hits_by[PROD], m = score(PROD, prod_rows)
    metric_parts.append(m)
for name, (rows, runs, secs) in extracted.items():
    rows_by[name] = pd.DataFrame(rows, columns=list(taxonomy.FINGERPRINT_COLUMNS))
    if rows_by[name].empty:
        print(f"{name}: no rows (every creative failed), not scored")
        continue
    hits_by[name], m = score(name, rows_by[name])
    metric_parts.append(m)
assert hits_by, "nothing to score"
prod_name = next((n for n in variants if prompts[n].version is not None and prompts[n].version == production.version
                  and n in hits_by), None)
baseline = prod_name or (pv.BASELINE if pv.BASELINE in hits_by else (PROD if PROD in hits_by else next(iter(hits_by))))
results = pv.with_deltas(pd.concat(metric_parts, ignore_index=True), baseline)
order = [n for n in [PROD] + variants if n in hits_by]

view = results[(results["metric"] == "agreement")]
table = view.pivot_table(index=["scope", "reference_source", "feature"], columns="variant", values="value").reindex(columns=order)
table.insert(0, "n", view.groupby(["scope", "reference_source", "feature"])["n"].max())
print(f"agreement with each reference (share of labels), baseline = {baseline}")
display(table.round(3).reset_index())

# COMMAND ----------

# MAGIC %md
# MAGIC ## 7 · Log the tables to each version's run, check the traces, write `prompt_iteration_results`

# COMMAND ----------

from mlflow import MlflowClient  # noqa: E402

mlc = MlflowClient()
for name in order:
    rp, hits = prompts[name], hits_by[name]
    code_v = pv.VARIANTS.get(rp.variant)
    res = results[results["variant"] == name]
    with mlflow.start_run(run_id=run_ids[name]):
        mlflow.set_tags({"iteration_id": iteration_id, "variant": name, "baseline": baseline,
                         "kind": "production_table" if name == PROD else "experiment", "prompt_uri": rp.uri or "none",
                         "prompt_source": rp.source, "evaluation_dataset": dataset_note[:250]})
        params = {"model": model, "variant": name, "prompt_version": rp.variant, "prompt_hash": rp.prompt_hash,
                  "prompt_uri": rp.uri or "none", "prompt_registry_version": rp.version or "none",
                  "parent": (code_v.parent if code_v else "registry") or "none", "video_mode": video_mode,
                  "n_creatives": len(eval_ids), "human_creatives": ",".join(human_ids),
                  "held_out": ",".join(held_out_ids) or "none",
                  "derived_from": ",".join(rp.derived_from) or "none",
                  "overrides": ",".join(rp.rubric_overrides) or "none",
                  "n_exemplars": len(code_v.exemplars) if code_v else int(bool(rp.exemplars)),
                  "iteration_id": iteration_id, "eval_status": eval_status.get(name, "n/a")[:250]}
        params.update({f"override.{k}": text[:500] for k, text in rp.rubric_overrides.items()})
        mlflow.log_params(params)
        if rp.uri:
            try:  # shows the run on the prompt version's page (and the version on the run)
                mlc.link_prompt_version_to_run(run_ids[name], rp.uri)
            except Exception as e:  # noqa: BLE001
                print(f"{name}: could not link {rp.uri} to the run: {type(e).__name__}: {e}"[:200])
        metrics = {}
        for r in res.itertuples():
            prefix = "" if r.scope == "all" else f"{r.scope}."
            key = f"{prefix}{r.reference_source}.{r.metric}" + ("" if r.feature == pv.ALL else f".{r.feature}")
            if pd.notna(r.value):
                metrics[key] = float(r.value)
            if r.feature == pv.ALL and name != baseline and pd.notna(r.delta_vs_baseline):
                metrics[f"delta.{prefix}{r.reference_source}.{r.metric}"] = float(r.delta_vs_baseline)
        metrics.update({k: float(x) for k, x in ops.get(name, {}).items() if x is not None})
        mlflow.log_metrics(metrics)
        mlflow.log_text(pv.describe(code_v) if code_v else rp.describe(), "variant.md")
        if proposal_md and (name == proposed_name or (proposed_name is None and name == baseline)):
            mlflow.log_text(proposal_md, "proposal.md")
            mlflow.set_tag("proposed_by", "notebook 08")
        mlflow.log_text(rp.prompt("image"), "prompt_image.txt")
        mlflow.log_text(rp.prompt("video"), "prompt_video.txt")
        mlflow.log_text(rp.diff(pr.from_variant(pv.BASELINE)) or f"(identical to {pv.BASELINE})", "prompt_diff_video.txt")
        mlflow.log_table(hits.astype(str), "label_comparison.json")
        mlflow.log_table(evaluate.summarize(hits), "eval_summary.json")
        mlflow.log_table(res.astype({"n": int}), "metrics.json")
        if name != baseline:
            mlflow.log_table(pv.flips(hits_by[baseline], hits).astype(str), "flips_vs_baseline.json")

# The traces must never carry the media: check every span of this iteration's runs.
media_spans, n_traces = 0, 0
for name, rid in run_ids.items():
    try:
        tr = mlflow.search_traces(run_id=rid, return_type="list")
    except Exception as e:  # noqa: BLE001
        print(f"{name}: traces not searched ({type(e).__name__})")
        continue
    n_traces += len(tr)
    media_spans += sum(("data:video" in str(s.inputs) or "data:image" in str(s.inputs) or ";base64," in str(s.inputs))
                       for t in tr for s in t.data.spans)
print(f"{n_traces} traces in this iteration's runs; spans carrying media: {media_spans}")
assert media_spans == 0, "a trace carries media: check that OpenAI autolog is disabled"

# COMMAND ----------


def to_spark(pdf, ddl):
    pdf = pdf.astype(object).where(pdf.notna(), None)
    return spark.createDataFrame(pdf, schema=ddl) if len(pdf) else spark.createDataFrame([], ddl)


def append(pdf, name, ddl, comment):
    table = f"{fq}.{name}"
    spark.sql(f"CREATE TABLE IF NOT EXISTS {table} ({ddl}) COMMENT '{comment}'")
    to_spark(pdf, ddl).write.mode("append").option("mergeSchema", "true").saveAsTable(table)


TAG = ", variant STRING, iteration_id STRING, run_id STRING"
exp_rows = pd.concat([rows_by[n].assign(variant=n, iteration_id=iteration_id, run_id=run_ids.get(n))
                      for n in rows_by if len(rows_by[n])], ignore_index=True)
exp_runs = pd.concat([pd.DataFrame(extracted[n][1], columns=list(fingerprint.RUN_COLUMNS))
                      .assign(variant=n, iteration_id=iteration_id, run_id=run_ids.get(n)) for n in extracted],
                     ignore_index=True)
evaluated_at = datetime.now(timezone.utc)
out = results.assign(iteration_id=iteration_id, model=model, evaluated_at=evaluated_at,
                     prompt_hash=results["variant"].map(lambda n: prompts[n].prompt_hash),
                     prompt_uri=results["variant"].map(lambda n: prompts[n].uri),
                     mlflow_run_id=results["variant"].map(run_ids))
RESULTS_DDL = ("iteration_id STRING, variant STRING, baseline_variant STRING, model STRING, prompt_hash STRING, "
               "reference_source STRING, scope STRING, feature STRING, metric STRING, value DOUBLE, n BIGINT, "
               "delta_vs_baseline DOUBLE, mlflow_run_id STRING, evaluated_at TIMESTAMP, prompt_uri STRING")
append(exp_rows, "fingerprint_experiments", taxonomy.FINGERPRINT_DDL + TAG,
       "Prompt-version experiments: fingerprint rows for the labelled creatives only (production is creative_fingerprint)")
append(exp_runs, "fingerprint_experiment_runs", fingerprint.RUN_DDL + TAG,
       "One row per creative x prompt version extraction attempt (latency, tokens, errors, prompt hash)")
append(out[[c.split(" ")[0] for c in RESULTS_DDL.split(", ")]], "prompt_iteration_results", RESULTS_DDL,
       "Prompt version vs reference labels: per feature metrics and delta vs the baseline version, per iteration")
print(f"wrote {len(exp_rows)} rows to fingerprint_experiments, {len(out)} to prompt_iteration_results "
      f"(iteration {iteration_id})")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 8 · Verdict and gate. The gate recommends; a person approves; the job then promotes

# COMMAND ----------

lines = []
for name in variants:
    if name == baseline or name not in hits_by:
        continue
    fl = pv.flips(hits_by[baseline], hits_by[name])
    lines.append(pv.verdict(results, fl, baseline=baseline, candidate=name, n_creatives=len(human_ids),
                            n_held_out=len(held_out_ids)))
    sure = hits_by[name]
    sure = sure[(sure["reference_source"] == "human") & ~sure["hit"] & (sure["confidence_pred"].astype(float) >= 0.9)]
    if len(sure):
        lines.append("  re-check these labels (model still disagrees with confidence >= 0.9; the reference can be "
                     "wrong): " + ", ".join(f"{r.creative_id} {r.feature_name} (human {r.truth}, model {r.pred}: "
                                            f"{str(r.evidence_pred)[:90]})" for r in sure.itertuples()))
if PROD in hits_by and pv.BASELINE in hits_by and baseline != PROD and prod_version == pv.BASELINE:
    noise = pv.flips(hits_by[PROD], hits_by[pv.BASELINE])
    noise = noise[noise["reference_source"] == "human"]
    lines.append(f"run-to-run noise: re-running {pv.BASELINE} changed {int(noise['pred_changed'].sum())} of {len(noise)} "
                 f"human-labelled predictions vs the production table (same prompt, same model).")
verdict_text = "\n".join(lines) or "Only @production was evaluated: nothing was proposed (see 3b) and no candidate given."
print(verdict_text)

# The gate: recommends a candidate for approval; it never approves (a person does, see prompt_gate.py).
from creative_intel import prompt_gate as pg  # noqa: E402

gates = []
for name in variants:
    rp = prompts[name]
    if name == baseline or name not in hits_by or rp.version is None or rp.version == production.version:
        continue
    g = pg.evaluate_gate(results, pv.flips(hits_by[baseline], hits_by[name]), baseline=baseline, candidate=name,
                         version=int(rp.version), held_out_ids=held_out_ids, margin_labels=promote_margin,
                         max_regressions=max_new_regressions)
    gates.append(g)
    registry.set_version_tags(prompt_name, int(rp.version), pg.gate_tags(g, run_ids.get(name), iteration_id))
    with mlflow.start_run(run_id=run_ids[name]):
        mlflow.log_dict(g.to_dict(), "gate.json")
        mlflow.set_tag("gate_passed", str(g.passed).lower())
    print(("GATE PASSED  " if g.passed else "gate not passed  ") + g.reason)
chosen = pg.choose(gates)
gate_summary = (chosen.reason if chosen else
                "NOTHING TO APPROVE: " + ("; ".join(g.reason for g in gates) if gates else
                                          "no candidate version was evaluated against @production"))
task_value("gate_passed", "true" if chosen else "false")
task_value("candidate_version", str(chosen.version) if chosen else "")
task_value("gate_reason", gate_summary[:900])
print(f"""
{gate_summary}

NEXT (a person decides; @production is {production.variant}, version {production.version}):
  1. Prompts tab ({prompt_name}): Compare @production with {chosen.candidate if chosen else 'the candidate'}: only
     Clarification lines differ. Evaluations: this iteration's runs side by side, creative by creative; weigh the
     held-out numbers above the in-sample ones; re-check labels the model disputes with evidence.
  2. Approve: .venv/bin/python scripts/sync_prompts.py --profile PROFILE --catalog {catalog} --approve {chosen.version if chosen else 'VERSION'} --reason "..."
     then repair this job run: approval_check passes, promote moves @production, refresh re-runs the pipeline.
  3. After a demo, reset with: .venv/bin/python scripts/sync_prompts.py --profile PROFILE --catalog {catalog} --promote fp-v1
Elapsed: {time.monotonic() - T0:.0f} s. MLflow: {experiment}. Registry: {prompt_name}. Dataset: {dataset_note}.""")

# COMMAND ----------

display(spark.table(f"{fq}.prompt_iteration_results")
        .where(f"iteration_id = '{iteration_id}' AND feature = 'ALL' AND metric IN ('agreement', 'accuracy', 'within_tolerance')")
        .orderBy("scope", "reference_source", "metric", "variant"))

# COMMAND ----------

head = results[(results["feature"] == pv.ALL) & (results["metric"] == "agreement")]
dbutils.notebook.exit(json.dumps({
    "iteration_id": iteration_id, "model": model, "baseline": baseline, "human_creatives": human_ids,
    "held_out": held_out_ids, "run_ids": run_ids, "ops": ops, "eval_status": eval_status,
    "prompts": {n: prompts[n].to_dict() for n in order}, "production": production.to_dict(),
    "proposal": {"version": proposed_name, "train": train_ids, "held_out": split_held_out, "features": proposal},
    "dataset": dataset_note, "traces": n_traces, "media_spans": media_spans,
    "agreement": [{k: (None if pd.isna(x) else x) for k, x in r.items()}
                  for r in head[["variant", "scope", "reference_source", "value", "n", "delta_vs_baseline"]].to_dict("records")],
    "verdict": verdict_text, "gate": [g.to_dict() for g in gates], "gate_passed": bool(chosen),
    "candidate_version": chosen.version if chosen else None, "elapsed_s": round(time.monotonic() - T0),
}, default=str))
