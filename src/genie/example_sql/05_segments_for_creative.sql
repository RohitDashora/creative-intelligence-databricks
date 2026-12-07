-- question: Which segments should we target with creative CR-0011?
-- question: Who is the best audience for CR-0005 on completion rate?
-- usage: Audience recommendations for one creative with the segments_for_creative function, ranked per KPI (ctr, cvr, vcr; NULL = all), with the drivers, their evidence and any weak patterns. SIMULATED; recommend-only.
-- allow-empty: the example names a sample-library creative; a library of only your own creatives has none
SELECT *
FROM {catalog}.{schema}.segments_for_creative('CR-0011', NULL)
