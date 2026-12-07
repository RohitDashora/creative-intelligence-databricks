# Trust: evaluation without an answer key

A fluent answer can still be wrong. Real ads come with no answer key, so this project builds one from three places,
records where every reference label came from, and scores the fingerprint **per feature, per media type and per
source, never blended into one number**.

![Where each reference label comes from and how the fingerprint is scored against it: measured, human and dataset labels meet the model's rows in the MLflow evaluation, which writes per-source scores and a coverage table](architecture/concepts/trust.svg)

## Three places a reference comes from

| Source | Features | How | Notebook |
|---|---|---|---|
| **measured** | pace (`scene_cut_velocity`), `dominant_color_tone`, `speech_rate`, `acoustic_energy` and tempo | tools: shot boundaries from frame differences (hard cuts at 30 fps, dissolves, fades and wipes at 10 fps), HSV pixel shares, a faster-whisper transcript, RMS loudness and librosa beat tracking | [01](../src/notebooks/01_measure_reference.py) |
| **human** | `hook_style`, `talent_presence`, `direct_camera_engagement`, `context_setting`, `core_message_appeal`, `cta_mechanism`, `audio_architecture` | people in an MLflow labeling session; they see the frames, the transcript and the video with sound, never the model's answer; majority vote per feature, "can't tell" dropped | [06](../src/notebooks/06_create_labeling_session.py), [07](../src/notebooks/07_import_human_labels.py) |
| **dataset** | `core_message_appeal` (images) | the brief archetypes shipped with the Contra Labs Ad Creative Design Dataset | [01](../src/notebooks/01_measure_reference.py) |

All of them land in `creative_reference_labels` (one row per label, with its source and the tool, version or session
that produced it). Measured rows say how the value was measured, key numbers included.

## How a score is computed

[`03_evaluate.py`](../src/notebooks/03_evaluate.py) joins the reference labels with `creative_fingerprint` and logs one
run per pipeline run to the MLflow experiment `creative-intelligence-fingerprint-eval`:

- **Applicability:** do the model and the reference agree that the feature exists for the ad?
- **Categories and yes/no:** accuracy, when both say the feature applies.
- **Numbers:** mean absolute error and the share within a feature's tolerance: 1.5 s for timings and pace, 15 points
  for shares, 25 words per minute, 0.2 for scores, 0.25 for energy, and a separate tempo check (within 10 BPM).
- **Coverage:** a feature with no reference label at all is reported as **not yet evaluated**
  (`fingerprint_eval_coverage`), never given a score.
- **Provenance rule:** a value the audio tools filled in frames mode (`creative_fingerprint.filled_by = 'tools'`:
  energy, tempo, speech rate for an image-only model) is **left out** of the model's accuracy, because it would agree
  with the measured reference by construction. Values the model judged from the tools' transcript
  (`filled_by = 'transcript'`) are scored as the model's, and `fingerprint_quality_metrics` can split them out with its
  `Filled By` dimension ([FINGERPRINT](FINGERPRINT.md#frames-mode-for-image-only-models)).

The results are in `fingerprint_eval`, and the metric view `fingerprint_quality_metrics` serves them to Genie, the
dashboard and the app with `Reference Source` always kept as a dimension.

## Where it stands today

In the reference run (122 creatives): **categories 67.9 % accurate, numbers within tolerance 73.2 %, and "does not apply" right
99.5 % of the time.** 11 of 18 features have a reference (4 measured, 7 human, 1 dataset); the other 7
(`visual_complexity`, `first_brand_mention`, `brand_exposure_share`, `hero_product_presence`, `brand_prominence`,
`on_screen_text_presence`, `cta_timing`) say *not yet evaluated*.

| Source | Feature | Media | Score | Labels |
|---|---|---|---|---|
| measured | pace | video | 69.2 % within tolerance | 52 |
| measured | speech rate | video | 73.7 % within tolerance | 38 |
| measured | energy | video | 76.9 % within tolerance | 52 |
| measured | colour tone | video / image | 71.2 % / 68.6 % accurate | 52 / 70 |
| human | talent | video / image | 90.9 % / 90.0 % | 11 / 10 |
| human | setting | video / image | 100 % / 80.0 % | 7 / 10 |
| human | looks at the camera | video / image | 71.4 % / 100 % | 7 / 4 |
| human | hook | video | 55.6 % | 9 |
| human | call to action | video / image | 44.4 % / 100 % | 9 / 5 |
| human | sound design | video | 50.0 % | 10 |
| human | message appeal | video / image | 12.5 % / 44.4 % | 8 / 9 |
| dataset | message appeal | image | 59.1 % | 22 |

Read it per row. A tempo within 10 BPM is not the same kind of number as a hook label, and nine human labels on one
feature are weak evidence: message appeal is the clearest case where people and the model read the ad differently, and
it is what the [human loop](HUMAN_LOOP.md) works on.

## One ad, checked

CR-0011 (Wonder Bread, public domain). The model's reading against the tools:

| Feature | Model | Measured | Within tolerance? |
|---|---|---|---|
| Pace | ≈ 1.7 s per shot ("five distinct shots") | 2.13 s per shot: 4 shots, three gradual transitions at 3.7, 5.3 and 6.2 s | ✓ (± 1.5 s) |
| Speech rate | ≈ 190 words / min | 189 words / min from the transcript | ✓ (± 25) |
| Colour tone | neutral | neutral | ✓ |
| Energy | 0.55 | 0.23 | ✗ (± 0.25) |
| Tempo | not given (no music) | 113 BPM from a weak pulse (confidence 0.5) | nothing to compare |

The energy miss is the useful one: the model judges how intense the ad *feels*, the tool measures how *loud* the signal
is. Those are two constructs. The fix is to say which one each number describes, not to tune one to match the other.

## The ruler can be wrong too

The worst number in the first build was scene cuts: 62 %. Who was wrong? **The ruler.** The first detector used ffmpeg's
scene score and counted hard cuts only, so it under-counted real ads two to six times. A better detector (hard cuts plus
gradual transitions, thresholds calibrated on frame strips of 11 videos checked by hand, kept exact on synthetic cuts,
crossfades, wipes, pans and zooms) took the **same model, on the same ads**, to 84.6 % on the 39 videos of that build.
Only the ruler changed; its precision trade-off moved from 0.93 to 0.88.

Since then the library gained 13 fast-cut vertical social videos, and on all 52 videos of the reference run the same check is 69.2 %: 30 of
the original 39 and 6 of the 13 new ones. Those ads are the next thing to look at, model or ruler. Rulers are versioned,
and every number says which one it used.

## What this does not prove

- 109 human labels on 22 creatives are enough to show the loop works, not to rank prompts with confidence: one label is
  about 1 point.
- The measured features are measured on our files with our tools; a different encode or tool version can move them.
- Agreement with a reference is not a business outcome. Campaign effects in this repo are SIMULATED ([DECISIONS](DECISIONS.md)).
