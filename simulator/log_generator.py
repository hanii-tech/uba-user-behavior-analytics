"""
simulator/log_generator.py
----------------------------
Generates single banking activity log events, either:
  - "normal" events that follow an employee's typical fingerprint, or
  - "anomalous" events that deliberately deviate (after-hours, excessive
    access, sensitive/privilege-mismatched actions, unfamiliar IP) to
    simulate insider-threat behavior.

This module has no knowledge of ML or risk scoring -- it only produces
raw log dicts shaped like the `logs` table schema in simulator/database.py.
"""

import random
import uuid
from datetime import datetime, timedelta
from typing import List, Dict, Any

from config import (
    ACTION_TYPES,
    ACCOUNT_TYPES,
    INSIDER_THREAT_RATIO,
    EXCESSIVE_ACCESS_COUNT_THRESHOLD,
    NORMAL_WORK_HOURS,
)
from simulator.employee_profiles import EmployeeProfile
from logger_setup import get_logger

logger = get_logger("simulator.log_generator")


def _random_session_id() -> str:
    return uuid.uuid4().hex[:12]


def _generate_normal_log(profile: EmployeeProfile, timestamp: datetime) -> Dict[str, Any]:
    """A log that matches the employee's normal fingerprint."""
    # Clamp to NORMAL_WORK_HOURS bounds (not just 0-23). A "normal" log must
    # not accidentally fall outside business hours, or it would falsely
    # trigger the after-hours business rule and contaminate the training
    # distribution with events that look anomalous despite being intended
    # as the baseline normal behavior.
    work_start, work_end = min(NORMAL_WORK_HOURS), max(NORMAL_WORK_HOURS)
    jittered_hour = profile.typical_login_hour + random.randint(-1, 1)
    login_hour = max(work_start, min(work_end, jittered_hour))
    action_type = random.choice(profile.preferred_actions) if profile.preferred_actions else random.choice(ACTION_TYPES)
    access_count = max(1, profile.typical_access_count + random.randint(-2, 2))
    ip_address = f"{profile.home_ip_prefix}.{random.randint(1, 254)}.{random.randint(1, 254)}"

    return {
        "employee_id": profile.employee_id,
        "role": profile.role,
        "login_hour": login_hour,
        "action_type": action_type,
        "account_type": random.choice(ACCOUNT_TYPES),
        "access_count": access_count,
        "ip_address": ip_address,
        "session_id": _random_session_id(),
        "timestamp": timestamp.isoformat(),
    }


def _generate_anomalous_log(profile: EmployeeProfile, timestamp: datetime) -> Dict[str, Any]:
    """
    A log that deliberately deviates from the employee's fingerprint in one
    or more insider-threat-style ways. We randomly pick 1-3 anomaly traits
    to combine so the dataset has varied anomaly "shapes" rather than one
    obvious pattern.
    """
    traits = random.sample(
        ["after_hours", "excessive_access", "sensitive_action", "foreign_ip", "privilege_mismatch"],
        k=random.randint(1, 3),
    )

    login_hour = profile.typical_login_hour
    access_count = profile.typical_access_count
    action_type = random.choice(profile.preferred_actions) if profile.preferred_actions else random.choice(ACTION_TYPES)
    ip_address = f"{profile.home_ip_prefix}.{random.randint(1, 254)}.{random.randint(1, 254)}"

    if "after_hours" in traits:
        login_hour = random.choice([0, 1, 2, 3, 22, 23])

    if "excessive_access" in traits:
        access_count = EXCESSIVE_ACCESS_COUNT_THRESHOLD + random.randint(5, 30)

    if "sensitive_action" in traits or "privilege_mismatch" in traits:
        # pick an action the employee's role normally would NOT perform
        action_type = random.choice(ACTION_TYPES)

    if "foreign_ip" in traits:
        # an IP completely outside their usual subnet
        ip_address = f"203.{random.randint(0, 255)}.{random.randint(0, 255)}.{random.randint(0, 255)}"

    return {
        "employee_id": profile.employee_id,
        "role": profile.role,
        "login_hour": login_hour,
        "action_type": action_type,
        "account_type": random.choice(ACCOUNT_TYPES),
        "access_count": access_count,
        "ip_address": ip_address,
        "session_id": _random_session_id(),
        "timestamp": timestamp.isoformat(),
    }


def generate_single_log(profiles: List[EmployeeProfile], timestamp: datetime = None) -> Dict[str, Any]:
    """
    Generate exactly one log event, picking a random employee and deciding
    (probabilistically) whether it's normal or anomalous.
    """
    timestamp = timestamp or datetime.now()
    profile = random.choice(profiles)

    # Designated insiders have a higher chance of producing an anomaly,
    # but anyone can occasionally trigger one rule (e.g. a genuine late night).
    threat_chance = INSIDER_THREAT_RATIO * (4 if profile.is_designated_insider else 1)
    threat_chance = min(threat_chance, 0.6)

    if random.random() < threat_chance:
        return _generate_anomalous_log(profile, timestamp)
    return _generate_normal_log(profile, timestamp)


def generate_historical_logs(profiles: List[EmployeeProfile], count: int) -> List[Dict[str, Any]]:
    """
    Generate a batch of `count` historical logs spread over the past 30 days,
    used to seed the database and pretrain the ML model / behavior baselines.
    """
    logs = []
    now = datetime.now()
    for _ in range(count):
        # spread timestamps over the past 30 days, weighted toward business hours
        days_back = random.uniform(0, 30)
        ts = now - timedelta(days=days_back)
        logs.append(generate_single_log(profiles, timestamp=ts))

    # sort chronologically so behavior baselines build up in a sensible order
    logs.sort(key=lambda l: l["timestamp"])
    logger.info(f"Generated {len(logs)} historical logs")
    return logs
