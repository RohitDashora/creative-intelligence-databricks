-- question: Which weak creative patterns cost the most?
-- question: How much simulated spend went to creatives without a call to action, and what was their CPA versus clean creatives?
-- usage: campaign_story_patterns: per weak pattern (hook_style=none, first_brand_mention=late, cta_mechanism=none, visual_complexity=high) the creatives carrying it, their SIMULATED spend and share, like-for-like CPA versus clean creatives (cpa_ratio_vs_clean, 1.3 = 30% higher) and the excess cost. The gap exists because it was planted in the simulation.
SELECT
  sp.pattern,
  sp.label,
  sp.creatives,
  ROUND(sp.spend, 0) AS simulated_spend_usd,
  ROUND(100 * sp.spend_share, 1) AS spend_share_pct,
  ROUND(sp.cpa_ratio_vs_clean, 2) AS cpa_ratio_vs_clean,
  ROUND(sp.excess_cost, 0) AS simulated_excess_cost_usd
FROM {catalog}.{schema}.campaign_story_patterns sp
ORDER BY sp.excess_cost DESC
