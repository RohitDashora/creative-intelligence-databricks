-- question: Compare CR-0011 and CR-0052.
-- question: How do creatives 11 and 52 differ in what they show and how they performed?
-- usage: Side-by-side comparison of two (or more) creatives: one creative_profile call per creative, unioned, so every column lines up. Campaign metrics are SIMULATED.
-- allow-empty: the example names a sample-library creative; a library of only your own creatives has none
SELECT * FROM {catalog}.{schema}.creative_profile('CR-0011')
UNION ALL
SELECT * FROM {catalog}.{schema}.creative_profile('CR-0052')
