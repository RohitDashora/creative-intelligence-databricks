"""MLflow pyfunc for the audience-fit model ("models from code": notebook 11 logs this file, the serving endpoint and
``mlflow.pyfunc.load_model`` run it). Self-contained on purpose: the serving container has numpy, pandas, xgboost and
mlflow, not this repo. The encoding mirrors ``creative_intel.audience_fit.encode`` / ``to_prediction``; notebook 11
checks that the logged model and the module agree on a sample before it registers the version.

Input: a DataFrame in ``meta["input_columns"]`` (all strings: kpi, channel, placement, media_type, product_category,
segment_id, age_bracket, income_tier and the 18 ``f_<feature>`` fingerprint levels). Output per row: ``log_lift``,
``lift`` (vs the channel x placement baseline), ``baseline_value`` and ``predicted_value`` (= baseline x lift).
Unseen values encode as all zeros. Predictions are on SIMULATED performance: they show the method.
"""

import json

import mlflow
import numpy as np
import pandas as pd
from mlflow.pyfunc import PythonModel


class AudienceFitModel(PythonModel):
    def load_context(self, context):
        import xgboost as xgb

        with open(context.artifacts["meta"], encoding="utf-8") as fh:
            self.meta = json.load(fh)
        self.pos = {c: i for i, c in enumerate(self.meta["columns"])}
        self.booster = xgb.Booster()
        self.booster.load_model(context.artifacts["booster"])

    def _encode(self, df: pd.DataFrame) -> np.ndarray:
        X = np.zeros((len(df), len(self.pos)), dtype=np.float32)
        for c in self.meta["input_columns"]:
            vals = df[c].astype(str).to_numpy() if c in df.columns else np.array(["unknown"] * len(df))
            idx = np.array([self.pos.get(f"{c}={v}", -1) for v in vals])
            hit = idx >= 0
            X[np.nonzero(hit)[0], idx[hit]] = 1.0
        return X

    def predict(self, context, model_input, params=None):
        import xgboost as xgb

        df = model_input if isinstance(model_input, pd.DataFrame) else pd.DataFrame(model_input)
        df = df.reset_index(drop=True)
        X = self._encode(df)
        log_lift = self.booster.predict(xgb.DMatrix(X, feature_names=[f"x{i}" for i in range(X.shape[1])]))
        b = self.meta["baselines"]
        base = np.array([b.get(f"{k}|{c}|{p}", np.nan) for k, c, p in
                         zip(df["kpi"].astype(str), df["channel"].astype(str), df["placement"].astype(str))], dtype=float)
        lift = np.exp(log_lift.astype(float))
        return pd.DataFrame({"log_lift": log_lift.astype(float), "lift": lift, "baseline_value": base,
                             "predicted_value": base * lift})


mlflow.models.set_model(AudienceFitModel())
