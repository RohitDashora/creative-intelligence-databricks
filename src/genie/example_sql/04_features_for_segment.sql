-- question: Which creative features work best for Gen Z Urban Trendsetters on CTR?
-- question: What works especially well for Value Seekers on conversion rate compared with other audiences?
-- question: What should we avoid for Affluent Professionals on completion rate?
-- usage: What works for one audience segment with the top_features_for_segment function: lens works_best (lift vs the segment's own baseline), especially_for_segment (index vs the other segments) or avoid; each row carries lift, z and n_creatives. SIMULATED performance; associations, not causes.
SELECT *
FROM {catalog}.{schema}.top_features_for_segment('Gen Z Urban Trendsetters', 'ctr')
