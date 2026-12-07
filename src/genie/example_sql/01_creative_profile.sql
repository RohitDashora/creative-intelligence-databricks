-- question: What is creative CR-0005 about, and how did its campaign perform?
-- question: What is creative cr 005 about?
-- question: Tell me about CR-0005.
-- question: Describe creative 5 along with its campaign metrics.
-- usage: One creative, answered directly in three parts with the creative_profile function: what the ad is, what it shows and says (fingerprint features with the model's evidence, transcript for videos), and its SIMULATED campaign metrics (ratios of sums, CTV excluded from CTR, CVR, CPA, ROAS). The function accepts any id form (cr 5, CR005, creative 5).
-- allow-empty: the example names a sample-library creative; a library of only your own creatives has none
SELECT *
FROM {catalog}.{schema}.creative_profile('CR-0005')
