-- question: Which features matter most for CPA according to the gradient-boosting model?
-- question: What drives simulated CTR overall?
-- usage: feature_importance (gradient boosting with SHAP on the model fingerprint) for one KPI: importance_share and direction per feature level. Importance is association in SIMULATED data, not cause.
SELECT
  fi.feature_name,
  fi.feature_value,
  ROUND(100 * fi.importance_share, 1) AS importance_share_pct,
  fi.direction,
  fi.effect,
  fi.method
FROM {catalog}.{schema}.feature_importance fi
WHERE fi.kpi = 'cpa'
  AND fi.fingerprint_source = 'model'
ORDER BY fi.importance DESC
LIMIT 10
