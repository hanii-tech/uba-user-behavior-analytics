"""
engine/risk_engine.py
------------------------
Combines three independent signals into a single composite risk score:
  1. ML anomaly score (from Isolation Forest, 0-100)
  2. Behavior deviation score (from per-employee baseline, 0-100)
  3. Business rule points (rule-based, capped at 100)

Each sub-score is already bounded to [0, 100] by its own module (see
engine/anomaly_detector.py and engine/behavior_tracker.py for how that's
guaranteed). This module only combines already-bounded scores using fixed
weights that sum to 1.0, so the final composite score is mathematically
guaranteed to stay within [0, 100] -- no additional rescaling needed here.
"""

from typing import Dict, Any, List, Tuple

from config import (
    RISK_WEIGHTS,
    RISK_THRESHOLDS,
    BUSINESS_RULE_POINTS,
    EXCESSIVE_ACCESS_COUNT_THRESHOLD,
    SENSITIVE_ACTIONS,
    NORMAL_WORK_HOURS,
    ROLE_ALLOWED_SENSITIVE_ACTIONS,
)
from logger_setup import get_logger

logger = get_logger("engine.risk_engine")


def evaluate_business_rules(log: Dict[str, Any]) -> Tuple[float, List[str]]:
    """
    Apply business rules to a log and return (points, reasons).
    Points are summed and then clamped to [0, 100].
    """
    points = 0.0
    reasons = []

    if log["login_hour"] not in NORMAL_WORK_HOURS:
        points += BUSINESS_RULE_POINTS["after_hours_access"]
        reasons.append(f"After-hours access at {log['login_hour']}:00")

    if log["action_type"] in SENSITIVE_ACTIONS:
        points += BUSINESS_RULE_POINTS["sensitive_action"]
        reasons.append(f"Sensitive action performed: '{log['action_type']}'")

    if log["access_count"] > EXCESSIVE_ACCESS_COUNT_THRESHOLD:
        points += BUSINESS_RULE_POINTS["excessive_access"]
        reasons.append(f"Excessive access count: {log['access_count']} (threshold {EXCESSIVE_ACCESS_COUNT_THRESHOLD})")

    allowed = ROLE_ALLOWED_SENSITIVE_ACTIONS.get(log["role"], set())
    if log["action_type"] in SENSITIVE_ACTIONS and log["action_type"] not in allowed:
        points += BUSINESS_RULE_POINTS["privilege_mismatch"]
        reasons.append(f"Privilege mismatch: '{log['role']}' is not authorized for '{log['action_type']}'")

    points = max(0.0, min(100.0, points))
    return points, reasons


def get_risk_label(score: float) -> str:
    """Map a 0-100 composite score to a risk label using configured thresholds."""
    # iterate from highest threshold down so the first match wins
    for label in ("Critical", "High", "Medium", "Low"):
        if score >= RISK_THRESHOLDS[label]:
            return label
    return "Low"


def compute_risk(
    log: Dict[str, Any],
    ml_anomaly_score: float,
    behavior_deviation_score: float,
) -> Dict[str, Any]:
    """
    Combine all three signals into the final risk assessment.

    Returns a dict with:
      - risk_score: float in [0, 100]
      - risk_label: 'Low' | 'Medium' | 'High' | 'Critical'
      - explanation: list of human-readable reasons
      - component scores for transparency/debugging
    """
    business_points, business_reasons = evaluate_business_rules(log)

    composite = (
        RISK_WEIGHTS["ml_anomaly"] * ml_anomaly_score
        + RISK_WEIGHTS["behavior_deviation"] * behavior_deviation_score
        + RISK_WEIGHTS["business_rules"] * business_points
    )
    composite = round(max(0.0, min(100.0, composite)), 2)

    explanation = list(business_reasons)
    if ml_anomaly_score >= 60:
        explanation.append(f"ML model flagged this event as highly anomalous (score {ml_anomaly_score})")
    if behavior_deviation_score >= 50:
        explanation.append(f"Significant deviation from employee's normal behavior baseline (score {behavior_deviation_score})")
    if not explanation:
        explanation.append("No significant risk indicators detected")

    risk_label = get_risk_label(composite)

    return {
        "risk_score": composite,
        "risk_label": risk_label,
        "explanation": explanation,
        "ml_anomaly_score": ml_anomaly_score,
        "behavior_deviation_score": behavior_deviation_score,
        "business_rule_points": business_points,
    }
