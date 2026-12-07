# The human loop: people label, a prompt is drafted, a person approves

Some features only people can judge: is this an emotional appeal? Is that a product reveal or a logo? People label
those; their disagreements with the model become a drafted prompt version; a gate scores the draft on labels it never
saw; and **a person approves it** before the production prompt moves. The model's weights never change: the prompt
changes, one Clarification line at a time.

![How human labels become a better prompt, and where a person approves: the labeling session feeds the prompt-iteration job (propose, evaluation and gate, approval_check, promote, optional refresh); a person approves and promote moves the Prompt Registry alias](architecture/concepts/prompt_loop.svg)

## 1 · People label what tools cannot measure

- **The sample.** 20 creatives, 10 videos and 10 images, stratified by collection with a fixed seed, plus 8 of the new
  vertical social ads: 28 creatives in the MLflow labeling session `creative_fingerprint_human_labels_v1`
  ([notebook 06](../src/notebooks/06_create_labeling_session.py)).
- **The questions.** Seven, generated from the taxonomy: hook, talent, looks at the camera, setting, message appeal,
  call to action, sound design. Each creative is a trace in the Review App with its frames, transcript and the video
  with sound. **Labelers never see the model's answer**, so they are not anchored.
- **The import.** [Notebook 07](../src/notebooks/07_import_human_labels.py) turns the labels into reference rows by
  majority vote ("can't tell" is dropped before the vote) with `source = 'human'`. The job *Creative Intelligence -
  refresh with human labels* runs the import, then re-scores the evaluation and rebuilds the analysis, so the people's
  answers reach every number downstream.

So far: **109 labels on 22 creatives.** The first prompt, fp-v1, agreed with people on 56.9 % of them. The misses teach:
message appeal is subjective and needs a written rule; some audio labels were given without listening, so those labels
are re-checked instead of bending the prompt to them.

## 2 · The Prompt Registry holds every version

Every prompt version is registered in the MLflow Prompt Registry in Unity Catalog as
`<catalog>.<schema>.fingerprint_prompt`, holding the **full prompt** the model reads in its video form (all 18
features). Versions are immutable; there is an alias per version (`@fp_v1` … `@fp_v5`) and **`@production`**, which
the pipeline and the app load. `fp-v1` is the taxonomy prompt and the code's fallback; `fp-v2`, `fp-v2-fewshot` and
`fp-v3` were written by hand in [`prompt_variants.py`](../src/creative_intel/prompt_variants.py); `fp-v4` and `fp-v5`
were drafted by notebook 08. A person approved **fp-v5 (version 6)**, so it is `@production` today.

- **One version, every form.** Images and still frames get the same version's clarifications: the code builds the image
  form (12 features) and the frames form (15 without sound, or 16 in hybrid frames mode, where the sound design is
  judged from the tools' transcript), so image and video cannot drift apart.
- **What a version can change:** the Clarification lines and the Worked examples section, nothing else. Definitions,
  rubrics, labels and the output format are the data contract in `taxonomy.py`. Every load renders the version back
  from its clarifications and compares it with the registered text; a mismatch stops the pipeline (the app falls back
  to `fp-v1` with a note). Nothing is applied silently.
- **Versions can be written by hand** in the registry UI: copy a version, add a Clarification line, tag it (`variant`,
  `derived_from`), and evaluate it with the prompt-iteration job (`variants=production,<alias or number>`).

## 3 · The prompt-iteration job

The job has the shape of an MLflow 3 deployment job (those support Unity Catalog models only, so this one is a regular
Lakeflow job; the audience-fit model uses a real one, see [AUDIENCE_FIT](AUDIENCE_FIT.md)):

1. **propose** ([notebook 08](../src/notebooks/08_prompt_iteration.py)): holds out a fixed share of the
   human-labelled creatives (`holdout_share`, default 0.4, chosen by creative id), sends `@production`'s disagreements
   on the rest to the LLM (one text-only call through Unity AI Gateway) with each feature's rubric and allowed labels,
   and gets back at most one Clarification line per feature, or "re-check the label" when the human label looks wrong.
   It registers the draft as the next version (tags `source=proposed-by-08`, `parent`, `derived_from`) and logs
   `proposal.md` with its reasons. It never moves production.
2. **evaluation**: `mlflow.genai.evaluate` of `@production` and the draft on the labelled creatives: one MLflow run
   per version in the human-loop experiment, every model call a trace linked to its prompt version, every reference
   label scored true or false (`prompt_iteration_results` holds the same numbers). Then the **gate**: net held-out
   human labels fixed ≥ `promote_margin` (default 3, the low end of the run-to-run noise) and broken ≤
   `max_new_regressions` (default 2). **The gate recommends; it never approves.** Nothing past the gate: the run ends
   with "nothing to approve".
3. **approval_check** ([notebook 16](../src/notebooks/16_prompt_approval_check.py)): passes only when the version
   carries `approval_check = Approved`. Until then it fails on purpose and waits; retries are off.
4. **promote** ([notebook 17](../src/notebooks/17_promote_prompt.py)): moves `@production` and records who approved it,
   when and why.
5. **refresh** (optional, `refresh=true`): re-runs the pipeline with `prompt_alias=production`, so the stored library,
   the dashboard and Genie use the new prompt. The decision is read from the run's own evaluation task, so a run
   repaired after the approval keeps the choice it started with.

A person approves with one command and a reason, then repairs the waiting run (Jobs → the run → *Repair run*):

```bash
.venv/bin/python scripts/sync_prompts.py --profile <profile> --catalog <catalog> --approve <version> --reason "..."
```

## 4 · Did it improve, or did we fit the examples?

The proposer is in-sample by construction: its draft fits the creatives it was written from. Only the held-out labels
test it. In the latest iteration (`pi-20261125-230510`), fp-v5 was drafted from the disagreements on 13 creatives and
tested on the 9 it never saw:

| | fp-v1 | fp-v5 |
|---|---|---|
| Held-out human labels (46 on 9 creatives) | 52.2 % | 60.9 %: 4 fixed, 0 broken |
| All human labels (109 on 22 creatives) | 56.9 % | 70.6 % |
| Measured references (76 on the same creatives) | 71.1 % | 76.3 % |
| Dataset labels (22) | 59.1 % | 68.2 % |

It passed the gate, a person reviewed the disagreements and approved it with a reason, and the job's promote step
moved `@production` to version 6. Treat it as **the loop working, not proof**: one held-out label is about 2 points,
and re-running the same prompt moves 2 to 4 labels. The stored library, re-read with fp-v5, scores 56.5 % on the same
held-out labels; a fresh run scored 60.9 %. That is why the noise is reported next to every gain. More labels make the
next decision firmer.

This is a light, explainable form of MLflow's `optimize_prompts` (GEPA), which is not used here: it rewrites the whole
prompt and needs far more labels and model calls than a demo has.

## In the app

The prompt picker next to "Re-run live" (Engineer view) runs one creative on any registered version; the run is marked
"Non-production prompt", and "in-sample" when the version was written from that creative's own labels. "Review prompt
versions in MLflow" opens the human-loop experiment (evaluation runs and the Prompts tab). After `@production` moves,
live runs follow within about 5 minutes (`CI_PROMPT_ALIAS`), while the stored results change only when the pipeline
runs again. Rows always carry the version name in `prompt_version`.

## Commands

```bash
.venv/bin/python scripts/sync_prompts.py --profile <profile> --catalog <catalog>                 # register new code versions
.venv/bin/python scripts/sync_prompts.py --profile <profile> --catalog <catalog> --list          # versions and aliases
databricks bundle run creative_intel_prompt_iteration --profile <profile>                        # draft fp-vN, score it vs @production
.venv/bin/python scripts/sync_prompts.py --profile <profile> --catalog <catalog> --approve 6 --reason "..."  # approve a gated version, then repair the run
.venv/bin/python scripts/sync_prompts.py --profile <profile> --catalog <catalog> --promote fp-v5 # reset @production after a demo
```

## Caveats

- The MLflow Prompt Registry in Unity Catalog is in Beta and has no read-only privilege yet: the app's service
  principal reads prompts with EXECUTE, CREATE FUNCTION and MANAGE on the demo schema. MANAGE is broad and a demo-only trade-off;
  a production setup keeps prompts in a schema of their own and grants the app only what it reads. If the app cannot read the registry, live runs use the code's
  `fp-v1` and say so.
- In production, restrict who may set the approval tag (a governed tag policy) and run the job as a minimal-permission
  service principal.
