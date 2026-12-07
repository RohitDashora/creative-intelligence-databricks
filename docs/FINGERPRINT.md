# The Creative Fingerprint

Every ad gets the same 18 facts, as rows: what it opens with, how fast it cuts, when the brand appears, who is on
screen, what it promises, how it asks you to act, what it sounds like. One multimodal model call reads them; code checks
every value before it becomes a row.

![How one ad becomes 18 checked feature rows: the file, the taxonomy and the prompt go into one Unity AI Gateway call; the raw answer is validated and stored](architecture/concepts/fingerprint.svg)

## The taxonomy is the contract

The 18 features are defined once, in [`src/creative_intel/taxonomy.py`](../src/creative_intel/taxonomy.py): name,
definition, output type, allowed labels and unit. The prompt, the parser, the tables, the dashboard and Genie all read
them from there, so nothing retypes a feature.

| Group | Feature | Type | In a planner's words |
|---|---|---|---|
| Visual and pacing | `hook_style` | label | what grabs attention in the first 3 seconds: product reveal, a face, bold text, a question, motion, the logo, none |
| | `scene_cut_velocity` | seconds per shot | how fast it cuts (video) |
| | `visual_complexity` | score 0–1 | how busy the frame is |
| | `dominant_color_tone` | label | warm, cool, neutral, dark and moody, vibrant multicolour, pastel |
| Brand and product | `first_brand_mention` | seconds | when the brand first appears (video) |
| | `brand_exposure_share` | % of runtime or canvas | how long or how much the brand is on screen |
| | `hero_product_presence` | % of runtime or canvas | how much the product itself is shown |
| | `brand_prominence` | score 0–1 | how hard the brand is to miss |
| Talent | `talent_presence` | label | none, one person, several people, hands only, an illustrated character |
| | `direct_camera_engagement` | yes / no | does someone look into the lens |
| | `context_setting` | label | plain studio, home, outdoor urban or nature, workplace, store, abstract graphic |
| Messaging and copy | `core_message_appeal` | label | value or price, functional benefit, emotional, social proof, urgency, aspirational lifestyle |
| | `on_screen_text_presence` | % of runtime or canvas | how much text is on screen |
| | `cta_timing` | seconds | when it asks you to act (video) |
| | `cta_mechanism` | label | button, URL, promo code, QR code, swipe up, verbal, none |
| Audio and voice | `audio_architecture` | label | silent, music only, voiceover with music, voiceover only, dialogue, sound effects (video) |
| | `speech_rate` | words per minute | how fast people talk (video) |
| | `acoustic_energy` | energy 0–1 and tempo in BPM | how intense it sounds, and its beat (video) |

## Absent, unknown and zero are three different answers

- **`not_applicable`**: the feature does not exist for this ad. An image has no speech rate; an ad with nobody in it
  cannot look at the camera. Numbers are `NULL` then, never `0`.
- **`unknown`**: the feature applies but the model gave no usable value (missing, unparseable, a label that is not
  allowed). The invalid answer is kept in `evidence`, so you can see what came back.
- **A value**, with a `confidence` and an `evidence` quote. Timestamps, shares of runtime, words per minute and tempo
  are model estimates and carry `is_approximate = true` (≈ in the app).

## One call per ad, generated prompt

- **Decision: one foundation-model call per creative.** Eighteen calls would cost eighteen times the video tokens and
  read the ad eighteen times; one call keeps the answers consistent. The cost is that a bad answer costs the whole
  creative, so the code repairs what it can and retries what is transient (exponential backoff), never fabricating a
  row.
- **The prompt is generated from the taxonomy,** not hand-written. Its decision rules come from the MLflow Prompt
  Registry: the version the `production` alias points to (`<catalog>.<schema>.fingerprint_prompt@production`, today
  fp-v5), and every row records it in `prompt_version`. How versions are drafted, gated and approved:
  [HUMAN_LOOP](HUMAN_LOOP.md).
- **What the model sees.** Videos go natively, pictures **and** sound, to Gemini (`system.ai.gemini-4-carbon`) through
  Unity AI Gateway, inline up to 20 MB. A model that only takes images (for example Claude) gets 8 sampled frames
  instead (`video_mode = frames`): see "Frames mode for image-only models" below. Images get the image form of the same
  prompt (12 features; shares are of the canvas).
- **No tokens in code.** The Databricks SDK finds the identity (the job's, the app's or your CLI profile) and the
  OpenAI-compatible client calls the gateway with it.

## Model output is untrusted input

`fingerprint.to_rows` turns a parsed answer into exactly 18 rows:

- a feature not defined for the media type becomes `not_applicable`, whatever the model said;
- the model saying `applicable: false` becomes `not_applicable`;
- missing, null, unparseable or invalid values become `unknown` (the invalid label kept in `evidence`);
- in frames mode without audio facts, audio features and labels that need sound become `unknown`; in hybrid frames
  mode, the tool-measured ones are the tools' values (`filled_by = tools`, next section);
- numbers are clamped to their valid range, and timestamps to the ad's duration (the evidence says "clamped from …").

## Frames mode for image-only models

An image-only model cannot hear the video, so it is not asked to guess the sound. In **hybrid frames mode** (the
default for frames: `audio_facts` in notebook 02, `CI_AUDIO_FACTS` in the app) the same deterministic tools as the
measured reference ([`measure.py`](../src/creative_intel/measure.py): ffmpeg audio decode, RMS loudness and beat
detection, faster-whisper) measure the soundtrack first, and the result is used in two ways:

| Feature | Filled by (`filled_by`) | How |
|---|---|---|
| `acoustic_energy` (energy and tempo), `speech_rate` | `tools` | copied from the measurement; `is_approximate` false |
| `audio_architecture`, a spoken call to action (`cta_mechanism = verbal`) | `transcript` | judged by the model from the transcript and the measurements, given as text in an "Audio, measured by tools" section of the prompt, next to the frames |
| every other feature | `model` | read from the frames, as before |

Every model-fingerprint row carries `filled_by` (`creative_fingerprint`, `app_fingerprints`): `model`, `transcript` or
`tools`. The native-video and image prompts are unchanged byte for byte, so the registered prompt versions keep their
hashes; only the frames prompt gains the audio section. With `audio_facts = false`, or when the tools fail, frames mode
falls back to recording the sound features as `unknown`, never guessed. The app shows tool values as "measured by
tools" and transcript judgements as "from the transcript", and says the model saw frames, not the sound.

## Two ads, as the model read them

**A video:** CR-0011, the Wonder Bread commercial (8.5 s, public domain), all 18 rows as stored with fp-v5.

| Feature | Value | Conf. | Evidence |
|---|---|---|---|
| hook_style | product_reveal | 0.95 | Opens at 0.8s with a studio reveal of the packaged Wonder Soft Whipped bread loaf. |
| scene_cut_velocity | ≈ 1.7 s per shot | 0.80 | Five distinct shots across the 8.5s runtime (wide loaf, close loaf, batter, slice, end loaf). |
| visual_complexity | 0.25 | 0.85 | Single central subject per shot against a plain studio backdrop, adding one headline at 6.8s. |
| dominant_color_tone | neutral | 0.95 | Black-and-white commercial dominated by light grey backgrounds and white bread/batter. |
| first_brand_mention | ≈ 0.8 s | 0.90 | The 'WONDER' brand name is visible on the bread wrapper as soon as it fades in at 0.8s. |
| brand_exposure_share | ≈ 59 % of runtime | 0.85 | 'WONDER' on the loaf wrapper is visible from 0.8s to 3.3s and 6.0s to 8.5s. |
| hero_product_presence | ≈ 74 % of runtime | 0.85 | The packaged loaf (0.8-3.3s, 6.0-8.5s) and bread slice (4.7-6.0s) occupy ~6.3s of the 8.5s ad. |
| brand_prominence | 0.70 | 0.85 | Large 'WONDER' lettering and polka-dot packaging fill the center of the frame in opening and closing shots. |
| talent_presence | hands_only | 0.95 | Only fingers holding up a slice of bread appear between 4.7s and 6.0s. |
| direct_camera_engagement | not_applicable | 0.95 | Only fingers appear at 4.7s-6.0s with no person or character face shown. |
| context_setting | studio_plain | 0.95 | All product and demonstration shots are filmed against a plain, seamless studio backdrop. |
| core_message_appeal | functional_benefit | 0.95 | Focuses on product texture ('made from batter, not dough, it has no holes') and nutrition. |
| on_screen_text_presence | ≈ 20 % of runtime | 0.80 | Superimposed text 'HELPS BUILD STRONG BODIES 12 WAYS' appears from 6.8s to 8.5s. |
| cta_timing | ≈ 6.4 s | 0.85 | Narrator says 'Get Wonder Soft Whipped' starting at approximately 6.4s. |
| cta_mechanism | verbal | 0.85 | The call to action is delivered verbally via voiceover ('Get Wonder Soft Whipped') at 6.4s. |
| audio_architecture | voiceover_only | 0.95 | A male announcer speaks throughout from 1.8s to 7.8s with no music or sound effects. |
| speech_rate | ≈ 190 wpm | 0.80 | 19 spoken words delivered briskly between 1.8s and 7.8s (~6.0 seconds of speech). |
| acoustic_energy | ≈ 0.55, tempo not given | 0.85 | Clear, upbeat announcer projection at moderate-loud energy with no background music. |

**An image:** CR-0052, a square social ad from the Contra Labs Ad Creative Design Dataset (CC BY 4.0). Six features
do not exist for a still (pace, brand timing, call-to-action timing and the three sound features): they are
`not_applicable`, not zero.

| Feature | Value | Evidence |
|---|---|---|
| hook_style | bold_text | Large blue uppercase headline 'GENTLE PROTECTION FOR BEACH DAYS' dominates the upper-left canvas. |
| talent_presence | single_person | One woman appears on the right side applying sunscreen to her shoulder. |
| context_setting | outdoor_nature | Set outdoors on a sandy beach with ocean waves softly visible in the background. |
| cta_mechanism | button | Rounded orange button graphic reading 'Shop Now' sits on the middle-left. |
| on_screen_text_presence | ≈ 14 % of canvas | Headline, two-line subheadline, 'Shop Now' button text, and non-logo label text cover roughly 14%. |

<sub>CR-0052: Contra Labs – Ad Creative Design Dataset (Preview), CC BY 4.0. Credits for every creative:
[assets/ATTRIBUTION.md](../assets/ATTRIBUTION.md).</sub>

## Where it lands

| Table | Grain | Used by |
|---|---|---|
| `creative_manifest` | one row per creative: file, rights, licence, source | everything; rights are columns, not folder names |
| `creative_fingerprint` | creative × feature (long): applicability, raw and numeric value, confidence, evidence, `is_approximate`, `prompt_version` | evaluation, insights, the app |
| `fingerprint_runs` | one row per extraction attempt: status, latency, tokens | operations |
| `creative_catalog` | one row per creative: metadata, layout (orientation, aspect ratio, platform fit) and the 18 features as columns | Genie ("which vertical ads talk to camera?"), the app |

Notebook [`02_extract_fingerprint.py`](../src/notebooks/02_extract_fingerprint.py) runs the batch (8 concurrent calls);
[`10_creative_catalog.py`](../src/notebooks/10_creative_catalog.py) builds the catalog. Next: how the reading is checked,
in [TRUST](TRUST.md).
