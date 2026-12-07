-- question: Which of the 18 features have reference labels and which are not yet evaluated?
-- question: For which features do we have human labels?
-- usage: Evaluation coverage per feature from fingerprint_eval_coverage: creatives with a measured, human or dataset reference label, and status evaluated / not_yet_evaluated.
SELECT
  c.feature_name,
  c.status,
  c.n_measured,
  c.n_human,
  c.n_dataset
FROM {catalog}.{schema}.fingerprint_eval_coverage c
ORDER BY c.status, c.feature_name
