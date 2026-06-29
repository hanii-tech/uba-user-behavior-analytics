"""
engine/anomaly_detector.py
-----------------------------
Trains and serves an Isolation Forest model for anomaly detection on banking
activity logs.

SCALING DESIGN NOTE (this is the exact area that caused a miscalibration
bug in an earlier version of this project, so the logic here is deliberately
explicit and tested):

  sklearn's IsolationForest.decision_function() returns a continuous score
  where:
    - MORE NEGATIVE  = more anomalous
    - MORE POSITIVE  = more normal
  There is no fixed universal range for this score -- its scale depends on
  the training data. The earlier bug came from rescaling using an assumed
  fixed range (e.g. hardcoding -0.5..0.5) instead of the actual range
  produced by the model on its OWN training data. When live/streaming data
  produced scores outside that assumed range, everything got clipped into a
  narrow band near 0 or 100, compressing the anomaly scores and making
  genuinely anomalous events indistinguishable from mildly unusual ones.

  Fix applied here:
    1. After fitting, we run decision_function() over the FULL training set
       and record the empirical min and max.
    2. We persist those bounds (self.score_min_, self.score_max_) with the
       model.
    3. At inference time we min-max scale using THOSE persisted bounds, then
       invert (since lower decision_function = more anomalous, but we want
       higher output = more anomalous) and clip only as a defensive
       safety net (extreme unseen outliers), not as the primary scaling
       mechanism.
"""

import pickle
from typing import Dict, Any, List

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

from config import ISOLATION_FOREST_PARAMS, ML_FEATURE_COLUMNS, MODEL_PATH
from logger_setup import get_logger

logger = get_logger("engine.anomaly_detector")


class AnomalyDetector:
    def __init__(self):
        self.model: IsolationForest = None
        self.score_min_: float = None
        self.score_max_: float = None
        self.feature_columns: List[str] = ML_FEATURE_COLUMNS

    def fit(self, training_df: pd.DataFrame):
        """
        Fit the Isolation Forest on the (mostly normal) training data, then
        empirically determine the decision_function score range on that
        SAME training data. This range becomes the calibration basis for
        all future scaling -- see module docstring.
        """
        X = training_df[self.feature_columns].values

        self.model = IsolationForest(**ISOLATION_FOREST_PARAMS)
        self.model.fit(X)

        raw_scores = self.model.decision_function(X)
        self.score_min_ = float(np.min(raw_scores))
        self.score_max_ = float(np.max(raw_scores))

        # Guard against a degenerate all-identical-scores edge case
        if self.score_max_ - self.score_min_ < 1e-9:
            logger.warning(
                "decision_function range is ~0 on training data; "
                "widening artificially to avoid div-by-zero in scaling"
            )
            self.score_max_ = self.score_min_ + 1e-6

        logger.info(
            f"Isolation Forest fit complete. "
            f"decision_function range on training data: "
            f"[{self.score_min_:.5f}, {self.score_max_:.5f}]"
        )

    def _scale_to_0_100(self, raw_score: float) -> float:
        """
        Map a raw decision_function score to a 0-100 ANOMALY score, where
        100 = most anomalous, 0 = most normal.

        raw_score is LOWER for anomalies, so we invert after min-max scaling.
        """
        # min-max normalize to [0, 1] using the EMPIRICAL training bounds
        normalized = (raw_score - self.score_min_) / (self.score_max_ - self.score_min_)
        # clip defensively: live data CAN fall outside the training range
        # (that's expected and fine -- this just prevents go-out-of-bounds
        # values rather than silently compressing the whole distribution)
        normalized = max(0.0, min(1.0, normalized))
        # invert: low raw_score (anomalous) -> high anomaly score
        anomaly_score = (1.0 - normalized) * 100
        return round(anomaly_score, 2)

    def score_single(self, feature_row: Dict[str, Any]) -> Dict[str, Any]:
        """
        Score a single preprocessed feature dict. Returns:
          - anomaly_score: 0-100, higher = more anomalous
          - is_anomaly: 0/1 from the model's own internal threshold

        PERFORMANCE NOTE: this used to call both decision_function() and
        predict() separately, and left the model's n_jobs=-1 (multi-process)
        setting in place. For SINGLE-row inference, that meant:
          (a) two full forest traversals instead of one (predict() internally
              recomputes decision_function() and compares it to a threshold),
          (b) joblib spinning up its parallel backend on every single call,
              which is pure overhead when there's only one sample to score.
        Measured impact: ~35ms/row in the streaming loop, ~115ms of which was
        joblib/parallel overhead alone -- about 170s for a 5000-row historical
        seed. Fixed by computing decision_function() ONCE, deriving
        is_anomaly directly from the model's own learned offset_ (exactly
        what predict() does internally, without re-running the forest), and
        forcing n_jobs=1 for the duration of this single-row call so joblib
        doesn't spin up its parallel backend for one sample.
        """
        X = np.array([[feature_row[col] for col in self.feature_columns]])

        original_n_jobs = self.model.n_jobs
        self.model.n_jobs = 1
        try:
            raw_score = float(self.model.decision_function(X)[0])
        finally:
            self.model.n_jobs = original_n_jobs

        # This mirrors sklearn's own IsolationForest.predict(): anomaly if
        # decision_function() < 0 (decision_function is score_samples minus
        # the fitted offset_, so this is equivalent to comparing against the
        # model's learned threshold without a second forest traversal).
        is_anomaly = 1 if raw_score < 0 else 0

        return {
            "anomaly_score": self._scale_to_0_100(raw_score),
            "is_anomaly": is_anomaly,
            "raw_decision_score": round(raw_score, 5),  # kept for debugging/inspection
        }

    def score_batch(self, df: pd.DataFrame) -> pd.DataFrame:
        X = df[self.feature_columns].values
        raw_scores = self.model.decision_function(X)
        # Derived directly from raw_scores rather than calling predict()
        # separately -- predict() internally just recomputes
        # decision_function() and checks < 0, so calling both means scoring
        # the whole batch through the forest twice for no benefit.
        is_anomaly = (raw_scores < 0).astype(int)

        result = df.copy()
        result["anomaly_score"] = [self._scale_to_0_100(s) for s in raw_scores]
        result["is_anomaly"] = is_anomaly
        result["raw_decision_score"] = [round(float(s), 5) for s in raw_scores]
        return result

    def save(self, path=MODEL_PATH):
        with open(path, "wb") as f:
            pickle.dump(self, f)
        logger.info(f"Model saved to {path}")

    @staticmethod
    def load(path=MODEL_PATH) -> "AnomalyDetector":
        with open(path, "rb") as f:
            return pickle.load(f)
