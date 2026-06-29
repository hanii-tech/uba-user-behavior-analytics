"""
engine/preprocessing.py
-------------------------
Converts a raw log dict (as stored in SQLite) into a feature dict suitable
for the ML model and risk engine. Handles categorical encoding (role,
action_type, account_type) and derives boolean flags like is_after_hours
and is_sensitive_action.

Encoders are fit once on the historical dataset and persisted to disk
(storage/encoder.pkl) so that streaming logs are encoded consistently with
how the model was trained.
"""

import pickle
from typing import Dict, Any, List

import pandas as pd
from sklearn.preprocessing import LabelEncoder

from config import (
    ENCODER_PATH,
    NORMAL_WORK_HOURS,
    SENSITIVE_ACTIONS,
    ROLES,
    ACTION_TYPES,
    ACCOUNT_TYPES,
)
from logger_setup import get_logger

logger = get_logger("engine.preprocessing")


class FeatureEncoder:
    """
    Wraps three LabelEncoders (role, action_type, account_type) into a single
    object that can be pickled and reloaded. Encoders are fit on the full set
    of known categories from config, NOT just whatever appears in the training
    sample, so an unseen-in-training-but-valid category never breaks at
    inference time.
    """

    def __init__(self):
        self.role_encoder = LabelEncoder().fit(ROLES)
        self.action_encoder = LabelEncoder().fit(ACTION_TYPES)
        self.account_encoder = LabelEncoder().fit(ACCOUNT_TYPES)

    def encode_role(self, role: str) -> int:
        if role not in self.role_encoder.classes_:
            return -1
        return int(self.role_encoder.transform([role])[0])

    def encode_action(self, action_type: str) -> int:
        if action_type not in self.action_encoder.classes_:
            return -1
        return int(self.action_encoder.transform([action_type])[0])

    def encode_account(self, account_type: str) -> int:
        if account_type not in self.account_encoder.classes_:
            return -1
        return int(self.account_encoder.transform([account_type])[0])

    def save(self, path=ENCODER_PATH):
        with open(path, "wb") as f:
            pickle.dump(self, f)
        logger.info(f"Encoder saved to {path}")

    @staticmethod
    def load(path=ENCODER_PATH) -> "FeatureEncoder":
        with open(path, "rb") as f:
            return pickle.load(f)


def get_or_create_encoder() -> FeatureEncoder:
    """Load the persisted encoder if it exists, otherwise create + save a fresh one."""
    if ENCODER_PATH.exists():
        try:
            return FeatureEncoder.load()
        except Exception as e:
            logger.warning(f"Failed to load existing encoder ({e}); creating a new one")

    encoder = FeatureEncoder()
    encoder.save()
    return encoder


def derive_flags(log: Dict[str, Any]) -> Dict[str, int]:
    """Compute rule-based boolean flags (as 0/1 ints) from a raw log."""
    is_after_hours = 0 if log["login_hour"] in NORMAL_WORK_HOURS else 1
    is_sensitive_action = 1 if log["action_type"] in SENSITIVE_ACTIONS else 0
    return {
        "is_after_hours": is_after_hours,
        "is_sensitive_action": is_sensitive_action,
    }


def preprocess_log(log: Dict[str, Any], encoder: FeatureEncoder) -> Dict[str, Any]:
    """
    Transform a single raw log dict into a feature dict ready for ML +
    risk engine consumption. Returns the original fields plus derived ones.
    """
    flags = derive_flags(log)

    features = {
        **log,
        "role_encoded": encoder.encode_role(log["role"]),
        "action_type_encoded": encoder.encode_action(log["action_type"]),
        "account_type_encoded": encoder.encode_account(log["account_type"]),
        **flags,
    }
    return features


def preprocess_logs_dataframe(logs: List[Dict[str, Any]], encoder: FeatureEncoder) -> pd.DataFrame:
    """Vectorized preprocessing for a batch of logs (used for ML training)."""
    processed = [preprocess_log(log, encoder) for log in logs]
    return pd.DataFrame(processed)
