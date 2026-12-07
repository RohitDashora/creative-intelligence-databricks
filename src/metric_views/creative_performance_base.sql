-- Base view for the metric view creative_performance_metrics, and the source of feature_performance_base: one row
-- per creative x channel x placement x audience segment x week x quarter with the actual KPI counts and the counts
-- EXPECTED at the channel x placement baseline, exactly as creative_intel.insights.feature_lift defines them:
--   expected = KPI denominator x the channel x placement pooled rate (over every creative, rows with a denominator);
--   CTR, CVR, CPA and ROAS exclude CTV (not a click channel); VCR counts video placements only;
--   CVR, CPA and ROAS are also scaled by the product category's own over/under-performance vs the baseline,
--   computed leaving the creative out and clipped to [0.2, 5] (so a creative is never compared with itself).
-- The baseline is computed over ALL delivery (both waves, every audience), so a filtered slice still compares with the
-- all-audience channel x placement rate. The *_exp_seg columns are the same expectation at the AUDIENCE's own channel
-- x placement rate (audience_feature_affinity.lift). One row per delivery cell: no fan-out, every measure adds up.
-- Applied by scripts/create_metric_views.py before the metric views; {catalog} and {schema} are filled in there.
CREATE OR REPLACE VIEW {catalog}.{schema}.creative_performance_base
COMMENT 'SIMULATED data (not real campaign results). Companion view of the metric views creative_performance_metrics and feature_performance_metrics.'
AS
WITH perf AS (
  SELECT creative_id, channel, placement, product_category, segment_id,
         CAST(DATE_TRUNC('WEEK', date) AS DATE) AS week,
         CONCAT(CAST(YEAR(date) AS STRING), '-Q', CAST(QUARTER(date) AS STRING)) AS quarter,  -- = the delivery wave
         SUM(impressions) AS impressions, SUM(clicks) AS clicks, SUM(video_starts) AS video_starts,
         SUM(video_completes) AS video_completes, SUM(conversions) AS conversions, SUM(spend) AS spend,
         SUM(revenue) AS revenue
  FROM {catalog}.{schema}.campaign_performance
  GROUP BY ALL
),
cc AS (  -- creative x channel x placement: the grain at which insights.kpi_frame keeps rows with a denominator
  SELECT creative_id, channel, placement, product_category,
         SUM(impressions) AS impressions, SUM(clicks) AS clicks, SUM(video_starts) AS video_starts,
         SUM(video_completes) AS video_completes, SUM(conversions) AS conversions, SUM(spend) AS spend,
         SUM(revenue) AS revenue
  FROM perf
  GROUP BY ALL
),
cell AS (  -- pooled channel x placement rates
  SELECT channel, placement,
         SUM(clicks) FILTER (WHERE channel <> 'ctv' AND impressions > 0)
           / SUM(impressions) FILTER (WHERE channel <> 'ctv' AND impressions > 0) AS r_ctr,
         SUM(video_completes) FILTER (WHERE video_starts > 0) / SUM(video_starts) FILTER (WHERE video_starts > 0) AS r_vcr,
         SUM(conversions) FILTER (WHERE channel <> 'ctv' AND clicks > 0)
           / SUM(clicks) FILTER (WHERE channel <> 'ctv' AND clicks > 0) AS r_cvr,
         SUM(conversions) FILTER (WHERE channel <> 'ctv' AND spend > 0)
           / SUM(spend) FILTER (WHERE channel <> 'ctv' AND spend > 0) AS r_cpa,
         SUM(revenue) FILTER (WHERE channel <> 'ctv' AND spend > 0)
           / SUM(spend) FILTER (WHERE channel <> 'ctv' AND spend > 0) AS r_roas
  FROM cc
  GROUP BY channel, placement
),
cr AS (  -- per creative: actual and unadjusted expected counts of the category-adjusted KPIs
  SELECT cc.creative_id, cc.product_category,
         SUM(CASE WHEN cc.channel <> 'ctv' AND cc.clicks > 0 THEN cc.conversions END) AS o_cvr,
         SUM(CASE WHEN cc.channel <> 'ctv' AND cc.clicks > 0 THEN cc.clicks * cell.r_cvr END) AS e_cvr,
         SUM(CASE WHEN cc.channel <> 'ctv' AND cc.spend > 0 THEN cc.conversions END) AS o_cpa,
         SUM(CASE WHEN cc.channel <> 'ctv' AND cc.spend > 0 THEN cc.spend * cell.r_cpa END) AS e_cpa,
         SUM(CASE WHEN cc.channel <> 'ctv' AND cc.spend > 0 THEN cc.revenue END) AS o_roas,
         SUM(CASE WHEN cc.channel <> 'ctv' AND cc.spend > 0 THEN cc.spend * cell.r_roas END) AS e_roas
  FROM cc JOIN cell ON cell.channel = cc.channel AND cell.placement = cc.placement
  GROUP BY cc.creative_id, cc.product_category
),
-- The category totals are window sums over cr, not a GROUP BY joined back to cr. With the aggregate-and-join form the
-- result depended on the query plan: when a query filtered this view through a join (feature_performance_base x
-- creative_feature_levels, grouped by audience x feature level), the engine sometimes returned different CPA / ROAS
-- expectations for identical queries (2026-12-01, Azure: 120 of 624 audience cells off by 2-5% on one run, 0 on the
-- next). A filter on creative_id cannot move below a window partitioned by product_category, so every creative's
-- category index is always computed over the whole category.
cat AS (
  SELECT cr.*,
         SUM(o_cvr) OVER w AS c_o_cvr, SUM(e_cvr) OVER w AS c_e_cvr, SUM(o_cpa) OVER w AS c_o_cpa,
         SUM(e_cpa) OVER w AS c_e_cpa, SUM(o_roas) OVER w AS c_o_roas, SUM(e_roas) OVER w AS c_e_roas
  FROM cr
  WINDOW w AS (PARTITION BY product_category)
),
adj AS (  -- the category's ratio leaving this creative out, 1 when nothing is left, clipped to [0.2, 5]
  SELECT creative_id,
         LEAST(5.0, GREATEST(0.2, COALESCE(CASE WHEN c_e_cvr - e_cvr > 0
           THEN (c_o_cvr - o_cvr) / (c_e_cvr - e_cvr) END, 1.0))) AS i_cvr,
         LEAST(5.0, GREATEST(0.2, COALESCE(CASE WHEN c_e_cpa - e_cpa > 0
           THEN (c_o_cpa - o_cpa) / (c_e_cpa - e_cpa) END, 1.0))) AS i_cpa,
         LEAST(5.0, GREATEST(0.2, COALESCE(CASE WHEN c_e_roas - e_roas > 0
           THEN (c_o_roas - o_roas) / (c_e_roas - e_roas) END, 1.0))) AS i_roas
  FROM cat
)
,
-- the same expectation at the audience x channel x placement grain (insights.feature_lift(by="segment_id"), i.e. the
-- audience_feature_affinity table's lift vs the audience's own baseline): rates pooled per audience x channel x
-- placement, and the category index recomputed with those expectations
ccs AS (
  SELECT creative_id, channel, placement, segment_id, product_category,
         SUM(impressions) AS impressions, SUM(clicks) AS clicks, SUM(video_starts) AS video_starts,
         SUM(video_completes) AS video_completes, SUM(conversions) AS conversions, SUM(spend) AS spend,
         SUM(revenue) AS revenue
  FROM perf
  GROUP BY ALL
),
cells AS (
  SELECT channel, placement, segment_id,
         SUM(clicks) FILTER (WHERE channel <> 'ctv' AND impressions > 0)
           / SUM(impressions) FILTER (WHERE channel <> 'ctv' AND impressions > 0) AS r_ctr,
         SUM(video_completes) FILTER (WHERE video_starts > 0) / SUM(video_starts) FILTER (WHERE video_starts > 0) AS r_vcr,
         SUM(conversions) FILTER (WHERE channel <> 'ctv' AND clicks > 0)
           / SUM(clicks) FILTER (WHERE channel <> 'ctv' AND clicks > 0) AS r_cvr,
         SUM(conversions) FILTER (WHERE channel <> 'ctv' AND spend > 0)
           / SUM(spend) FILTER (WHERE channel <> 'ctv' AND spend > 0) AS r_cpa,
         SUM(revenue) FILTER (WHERE channel <> 'ctv' AND spend > 0)
           / SUM(spend) FILTER (WHERE channel <> 'ctv' AND spend > 0) AS r_roas
  FROM ccs
  GROUP BY channel, placement, segment_id
),
crs AS (
  SELECT x.creative_id, x.product_category,
         SUM(CASE WHEN x.channel <> 'ctv' AND x.clicks > 0 THEN x.conversions END) AS o_cvr,
         SUM(CASE WHEN x.channel <> 'ctv' AND x.clicks > 0 THEN x.clicks * cs.r_cvr END) AS e_cvr,
         SUM(CASE WHEN x.channel <> 'ctv' AND x.spend > 0 THEN x.conversions END) AS o_cpa,
         SUM(CASE WHEN x.channel <> 'ctv' AND x.spend > 0 THEN x.spend * cs.r_cpa END) AS e_cpa,
         SUM(CASE WHEN x.channel <> 'ctv' AND x.spend > 0 THEN x.revenue END) AS o_roas,
         SUM(CASE WHEN x.channel <> 'ctv' AND x.spend > 0 THEN x.spend * cs.r_roas END) AS e_roas
  FROM ccs x JOIN cells cs ON cs.channel = x.channel AND cs.placement = x.placement AND cs.segment_id = x.segment_id
  GROUP BY x.creative_id, x.product_category
),
cats AS (  -- window sums, as in cat above
  SELECT crs.*,
         SUM(o_cvr) OVER w AS c_o_cvr, SUM(e_cvr) OVER w AS c_e_cvr, SUM(o_cpa) OVER w AS c_o_cpa,
         SUM(e_cpa) OVER w AS c_e_cpa, SUM(o_roas) OVER w AS c_o_roas, SUM(e_roas) OVER w AS c_e_roas
  FROM crs
  WINDOW w AS (PARTITION BY product_category)
),
adjs AS (
  SELECT creative_id,
         LEAST(5.0, GREATEST(0.2, COALESCE(CASE WHEN c_e_cvr - e_cvr > 0
           THEN (c_o_cvr - o_cvr) / (c_e_cvr - e_cvr) END, 1.0))) AS i_cvr,
         LEAST(5.0, GREATEST(0.2, COALESCE(CASE WHEN c_e_cpa - e_cpa > 0
           THEN (c_o_cpa - o_cpa) / (c_e_cpa - e_cpa) END, 1.0))) AS i_cpa,
         LEAST(5.0, GREATEST(0.2, COALESCE(CASE WHEN c_e_roas - e_roas > 0
           THEN (c_o_roas - o_roas) / (c_e_roas - e_roas) END, 1.0))) AS i_roas
  FROM cats
)
SELECT p.creative_id, p.channel, p.placement, p.product_category, p.segment_id, p.week, p.quarter,
       p.impressions, p.clicks, p.video_starts, p.video_completes, p.conversions, p.spend, p.revenue,
       CASE WHEN p.channel <> 'ctv' AND c.impressions > 0 THEN p.impressions END AS ctr_den,
       CASE WHEN p.channel <> 'ctv' AND c.impressions > 0 THEN p.clicks END AS ctr_obs,
       CASE WHEN p.channel <> 'ctv' AND c.impressions > 0 THEN p.impressions * cell.r_ctr END AS ctr_exp,
       CASE WHEN c.video_starts > 0 THEN p.video_starts END AS vcr_den,
       CASE WHEN c.video_starts > 0 THEN p.video_completes END AS vcr_obs,
       CASE WHEN c.video_starts > 0 THEN p.video_starts * cell.r_vcr END AS vcr_exp,
       CASE WHEN p.channel <> 'ctv' AND c.clicks > 0 THEN p.clicks END AS cvr_den,
       CASE WHEN p.channel <> 'ctv' AND c.clicks > 0 THEN p.conversions END AS cvr_obs,
       CASE WHEN p.channel <> 'ctv' AND c.clicks > 0 THEN p.clicks * cell.r_cvr * a.i_cvr END AS cvr_exp,
       CASE WHEN p.channel <> 'ctv' AND c.spend > 0 THEN p.spend END AS cpa_den,
       CASE WHEN p.channel <> 'ctv' AND c.spend > 0 THEN p.conversions END AS cpa_obs,
       CASE WHEN p.channel <> 'ctv' AND c.spend > 0 THEN p.spend * cell.r_cpa * a.i_cpa END AS cpa_exp,
       CASE WHEN p.channel <> 'ctv' AND c.spend > 0 THEN p.spend END AS roas_den,
       CASE WHEN p.channel <> 'ctv' AND c.spend > 0 THEN p.revenue END AS roas_obs,
       CASE WHEN p.channel <> 'ctv' AND c.spend > 0 THEN p.spend * cell.r_roas * a.i_roas END AS roas_exp,
       -- expected at the audience's own channel x placement baseline (lens "lift vs audience")
       CASE WHEN p.channel <> 'ctv' AND x.impressions > 0 THEN p.impressions * cs.r_ctr END AS ctr_exp_seg,
       CASE WHEN x.video_starts > 0 THEN p.video_starts * cs.r_vcr END AS vcr_exp_seg,
       CASE WHEN p.channel <> 'ctv' AND x.clicks > 0 THEN p.clicks * cs.r_cvr * s.i_cvr END AS cvr_exp_seg,
       CASE WHEN p.channel <> 'ctv' AND x.spend > 0 THEN p.spend * cs.r_cpa * s.i_cpa END AS cpa_exp_seg,
       CASE WHEN p.channel <> 'ctv' AND x.spend > 0 THEN p.spend * cs.r_roas * s.i_roas END AS roas_exp_seg
FROM perf p
JOIN cc c ON c.creative_id = p.creative_id AND c.channel = p.channel AND c.placement = p.placement
JOIN cell ON cell.channel = p.channel AND cell.placement = p.placement
LEFT JOIN adj a ON a.creative_id = p.creative_id
JOIN ccs x ON x.creative_id = p.creative_id AND x.channel = p.channel AND x.placement = p.placement
  AND x.segment_id = p.segment_id
JOIN cells cs ON cs.channel = p.channel AND cs.placement = p.placement AND cs.segment_id = p.segment_id
LEFT JOIN adjs s ON s.creative_id = p.creative_id
