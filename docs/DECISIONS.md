# From data to decisions

The creatives are real; their campaign results are not. To show how a planner would use the fingerprint without
inventing claims about real ads, the campaign data is **SIMULATED with planted effects**, and the analysis is first
checked against what was planted. Then every KPI is defined once, as a governed metric view, and served to the
dashboard, Genie and the app.

![How the fingerprint and SIMULATED delivery become answers a planner can check: inputs feed the insights notebook and the metric views; the app asks Genie, which calls the governed functions and metric views at question time](architecture/concepts/decisions.svg)

## SIMULATED campaigns, with an answer key

[Notebook 04](../src/notebooks/04_campaign_data.py) generates the campaign data from the creatives' reference labels:

- **44 campaigns, 12 audience segments, two waves** (2026-Q3 and 2026-Q4; Q4 adds four segments), on display, social
  (feed and story), online video and CTV placements: **553,428 daily delivery rows** in `campaign_performance`.
- **35 planted effects** in `synthetic_truth_effects`: a feature level that moves a KPI, overall or for one segment,
  by a documented multiplier. They are the answer key: does the analysis find what was put in?
- Every table built on it says **SIMULATED** in its comment and carries the tag `ci_data_origin = simulated`.

## A fair comparison

- **Compare each ad with its own channel.** A lift is the creative's KPI against the expected KPI for the same channel
  × placement mix (`creative_performance_base` holds the one definition of "expected"). A CTV ad is never compared with
  a feed ad; CTR, CVR, CPA and ROAS exclude CTV, which has no clicks.
- **Count creatives, not impressions.** A level seen in 40 ads is stronger evidence than one heavy campaign; every lift
  carries the number of creatives behind it and a z-score (|z| ≥ 2 strong, ≥ 1 moderate). Fewer than 5 creatives is
  called weak evidence.
- **Levels, not raw numbers.** Numeric features are banded into levels (fast / medium / slow pace, early / late brand)
  in `creative_feature_levels`, so lifts compare like with like.

[Notebook 05](../src/notebooks/05_insights.py) writes `feature_lift` (which levels go with each KPI, and how sure we
are), `audience_feature_affinity` (which levels go with which audience, against the other audiences),
`feature_importance` (gradient boosting with SHAP) and `campaign_story` (weak patterns and their SIMULATED cost).

## Does the model tell the same story as the reference?

The analysis is run twice: once on the model's fingerprint, once on the reference labels the simulation was built
from. On VCR, over 50 feature levels, **96 % point the same way** (lift correlation 0.99), and **6 of 6 planted effects
checked are recovered** from the model's fingerprint as from the reference. Part of that agreement is circular: the
simulation draws each feature from the best reference available (human > dataset > measured), and where a creative has
none it falls back to a model reading, so 40 of the 50 levels sit exactly on the line. Read it as a check of the method,
not as evidence about real campaigns.

Examples of what the SIMULATED data shows, worded as associations, never as causes:

| KPI | Level | Lift vs channel baseline | Evidence |
|---|---|---|---|
| CPA | no distinct opening hook | 1.34 × (higher, worse CPA) | 6 creatives, z −2.15 |
| CPA | a verbal call to action | 0.81 × (lower CPA) | 20 creatives, z 2.31 |
| CPA | the brand appears late | 1.23 × (higher, worse CPA) | 13 creatives, z −2.27 |

## Defined once: the metric views

`src/metric_views/` holds the KPI layer as Unity Catalog metric views (SQL with YAML), created by
`scripts/create_metric_views.py`, which builds the base views first and checks **every view against plain SQL**. The
app, Genie and SQL read the same numbers:

| Metric view | Answers |
|---|---|
| `campaign_kpis` | spend, impressions, CTR, VCR, CVR, CPA, ROAS, CPM by creative, brand, campaign, channel, placement, segment, week or wave |
| `creative_performance_metrics` | which creatives over- or under-perform for the placements they ran on |
| `feature_performance_metrics` | a trait's KPI and lift for a slice, against the channel or the audience's own baseline |
| `creative_library_metrics` | counts and shares of the library by format, orientation, platform fit, trait |
| `fingerprint_quality_metrics` | the fingerprint's accuracy per feature, reference source and media type |
| `audience_fit_metrics` | what the audience-fit model (`@champion`) predicts, per creative × audience × KPI |

The one comparison that depends on the selection, an audience against all the other audiences, is not a metric view:
it stays in `audience_feature_affinity` and the governed function `top_features_for_segment`.

## Ask and answer

- **AI/BI dashboard** (three pages: performance, what works, traits × audiences): the questions you already know, as
  code, on the same metric views.
- **Genie space** "Creative Intelligence": the next question, in plain words, over curated tables, the six
  metric views, three governed functions (`creative_profile`, `top_features_for_segment`, `segments_for_creative`) and
  the creatives volume, with 27 example queries and instructions that require the word "simulated" next to every
  performance number. "What creative do we have for Wonder Bread?" finds CR-0011 in `creative_catalog`.
- **Ask about this ad** (the Analyze page): the same Genie space, with the ad's profile (its feature levels and top
  audiences) in front of the question, so a new upload that is not in the tables gets an answer about itself. Genie
  calls the governed functions for the planning questions and **recommends only**: it never changes a campaign. (An
  Agent Bricks supervisor around this space and the two functions was removed: it added a deployment and a Beta
  dependency without a capability Genie lacked.)
- **The app** (Databricks App) runs the same modules under its own service principal: the User persona's Overview,
  Analyze and Dashboard pages, and the Engineer view of the wiring.

## What this does not prove yet

- That any of these creative traits change real campaign results: the data is SIMULATED.
- That the patterns hold at scale: about 120 creatives and 44 campaigns are a demo, not a market.
- That a model trained here transfers: the audience-fit model learns the planted effects ([AUDIENCE_FIT](AUDIENCE_FIT.md)).

To run this on your own data, five inputs change and the contracts stay the same: your creatives with their rights,
your taxonomy, your delivery data instead of the simulated table, your audience segments, and your KPIs.
