"""
engine/behavior_tracker.py
-----------------------------
Maintains a JSON profile per employee (storage/user_profiles.json) tracking:
  - average login hour (EMA)
  - average access count (EMA)
  - frequency count of each action type
  - total events seen
  - last known historical risk score

And computes a Behavior Deviation Score (0-100) for each new event by
comparing it against that employee's historical baseline.

IMPORTANT DESIGN NOTE ON SCALING (this is the piece that caused the
rescaling bug previously, so it's handled carefully here):
  - Every sub-deviation (hour, access count, action rarity) is independently
    normalized to a 0-1 range using a fixed, documented saturation point
    BEFORE being combined. This avoids the trap of combining raw unbounded
    differences and rescaling the *combined* value afterward, which is what
    caused score compression/miscalibration previously.
  - The final behavior_deviation_score returned is always in [0, 100],
    guaranteed by construction (each component clamped before weighting).
"""

import json
import threading
from typing import Dict, Any, Optional

from config import USER_PROFILES_PATH, BEHAVIOR_HISTORY_DECAY, MIN_EVENTS_FOR_BASELINE
from logger_setup import get_logger

logger = get_logger("engine.behavior_tracker")

_lock = threading.Lock()  # profiles are read-modify-written; guard against races in threaded contexts

# Saturation points: a deviation at or beyond this raw distance is treated as
# "maximally deviant" (normalized to 1.0). Chosen from domain reasoning:
#   - login hour: a 6-hour swing from your norm is already extreme for a bank shift
#   - access count: 3x your normal session access count is extreme
HOUR_DEVIATION_SATURATION = 6.0
ACCESS_COUNT_RATIO_SATURATION = 3.0  # current/typical ratio of 3.0+ => fully deviant

# ----------------------------------------------------------------------------
# IN-MEMORY CACHE (performance fix)
# ----------------------------------------------------------------------------
# PERFORMANCE NOTE: the original version of this module called
# json.load()/json.dump() on the FULL profiles file on every single function
# call (get_profile, update_profile, set_last_risk_score each did their own
# load and/or save). That meant 3 full-file reads and 2 full-file rewrites
# PER LOG EVENT, reserializing every employee's baseline from scratch each
# time. Profiled cost: ~18s out of a ~29s drain for 2000 rows, i.e. the
# dominant bottleneck in the entire pipeline.
#
# Fix: keep a single in-process cache of all profiles, loaded from disk once
# (lazily, on first access). Writes still flush to disk on every update
# (json.dump() of ~50 employees costs under 0.5ms once it's not also paying
# for 2-3x redundant reads beforehand) -- so there's no crash-safety gap, but
# the dominant earlier cost (redundant repeated loads) is gone. This is safe
# for this project's single-process design (one StreamProcessor instance owns
# the cache for the process's lifetime); it is NOT safe if multiple processes
# need to share user_profiles.json concurrently, which doesn't happen in this
# system's architecture.
_profiles_cache: Optional[Dict[str, Dict[str, Any]]] = None


def _default_profile(employee_id: str, role: str) -> Dict[str, Any]:
    return {
        "employee_id": employee_id,
        "role": role,
        "avg_login_hour": None,
        "avg_access_count": None,
        "action_counts": {},
        "total_events": 0,
        "last_risk_score": 0.0,
    }


def _load_cache_from_disk() -> Dict[str, Dict[str, Any]]:
    if not USER_PROFILES_PATH.exists():
        return {}
    try:
        with open(USER_PROFILES_PATH, "r") as f:
            return json.load(f)
    except (json.JSONDecodeError, FileNotFoundError):
        logger.warning("user_profiles.json missing or corrupt; starting fresh")
        return {}


def _ensure_cache_loaded():
    global _profiles_cache
    if _profiles_cache is None:
        _profiles_cache = _load_cache_from_disk()


def flush_profiles():
    """
    Force-write the current in-memory cache to disk. Writes already flush
    on every update (see _flush_now below), so this is mostly useful as an
    explicit "make sure everything is on disk" call -- e.g. main.py could
    call it before exiting, though it's a no-op in practice since nothing
    is ever left unflushed.
    """
    with _lock:
        _ensure_cache_loaded()
        _flush_now()


def _flush_now():
    with open(USER_PROFILES_PATH, "w") as f:
        json.dump(_profiles_cache, f, indent=2)


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


def compute_deviation_score(profile: Dict[str, Any], log: Dict[str, Any]) -> float:
    """
    Compare the incoming log against the employee's historical baseline and
    return a deviation score in [0, 100]. If there isn't enough history yet
    (cold start), returns 0.0 -- we simply don't have grounds to call it
    deviant yet, and the ML model + business rules still cover that gap.
    """
    if profile["total_events"] < MIN_EVENTS_FOR_BASELINE or profile["avg_login_hour"] is None:
        return 0.0

    # --- Hour deviation: circular distance on a 24h clock, normalized ---
    hour_diff = abs(log["login_hour"] - profile["avg_login_hour"])
    hour_diff = min(hour_diff, 24 - hour_diff)  # circular wraparound (e.g. 23 vs 1 is a 2h diff, not 22h)
    hour_component = _clamp01(hour_diff / HOUR_DEVIATION_SATURATION)

    # --- Access count deviation: ratio-based, normalized ---
    typical_access = max(profile["avg_access_count"], 1.0)  # avoid div by zero
    access_ratio = log["access_count"] / typical_access
    # only *excess* access counts as deviant (doing less than usual isn't a threat signal)
    access_component = _clamp01(max(0.0, access_ratio - 1.0) / (ACCESS_COUNT_RATIO_SATURATION - 1.0))

    # --- Action rarity: how unusual is this action_type for this employee? ---
    action_counts = profile["action_counts"]
    total_actions = sum(action_counts.values()) or 1
    freq = action_counts.get(log["action_type"], 0) / total_actions
    # an action this employee has never (or almost never) done is fully deviant;
    # a frequently-performed action is not deviant at all
    action_component = _clamp01(1.0 - (freq * 5))  # freq >= 0.2 (i.e. one-in-five actions) => not deviant

    # Combine the three already-normalized [0,1] components with fixed weights,
    # then scale to [0, 100]. Because every input is pre-clamped to [0,1] and
    # the weights sum to 1.0, the output is mathematically guaranteed to fall
    # within [0, 100] -- no post-hoc rescaling needed.
    combined = (0.4 * hour_component) + (0.3 * access_component) + (0.3 * action_component)
    return round(combined * 100, 2)


def update_profile(log: Dict[str, Any]) -> Dict[str, Any]:
    """
    Update (or create) the employee's baseline profile with this new event,
    using an exponential moving average so recent behavior gradually shifts
    the baseline without being thrown off by a single event.

    Returns the UPDATED profile dict (post-update), so callers can inspect
    the new baseline if needed.

    NOTE: if you also need to record a risk score for the same event,
    prefer update_profile_and_risk() over calling this and
    set_last_risk_score() separately -- that combines both updates into a
    single disk flush instead of two.
    """
    with _lock:
        _ensure_cache_loaded()
        profile = _apply_profile_update(log)
        _flush_now()
        return profile


def update_profile_and_risk(log: Dict[str, Any], risk_score: float) -> Dict[str, Any]:
    """
    Combines update_profile() and set_last_risk_score() into a single
    read-modify-write-flush cycle. Used by the stream processor so each
    event triggers exactly one disk flush of user_profiles.json instead of
    two (one from each call if done separately).
    """
    with _lock:
        _ensure_cache_loaded()
        profile = _apply_profile_update(log)
        profile["last_risk_score"] = risk_score
        _flush_now()
        return profile


def _apply_profile_update(log: Dict[str, Any]) -> Dict[str, Any]:
    """Internal: mutate the cached profile for this log's employee. Caller holds _lock and flushes."""
    employee_id = log["employee_id"]

    if employee_id not in _profiles_cache:
        _profiles_cache[employee_id] = _default_profile(employee_id, log["role"])

    profile = _profiles_cache[employee_id]

    if profile["avg_login_hour"] is None:
        profile["avg_login_hour"] = float(log["login_hour"])
        profile["avg_access_count"] = float(log["access_count"])
    else:
        decay = BEHAVIOR_HISTORY_DECAY
        profile["avg_login_hour"] = decay * profile["avg_login_hour"] + (1 - decay) * log["login_hour"]
        profile["avg_access_count"] = decay * profile["avg_access_count"] + (1 - decay) * log["access_count"]

    profile["action_counts"][log["action_type"]] = profile["action_counts"].get(log["action_type"], 0) + 1
    profile["total_events"] += 1

    return profile


def get_profile(employee_id: str) -> Dict[str, Any]:
    """Read-only fetch of a single employee's profile (returns a fresh default if unseen)."""
    with _lock:
        _ensure_cache_loaded()
        if employee_id in _profiles_cache:
            return _profiles_cache[employee_id]
        return _default_profile(employee_id, role="Unknown")


def set_last_risk_score(employee_id: str, risk_score: float):
    with _lock:
        _ensure_cache_loaded()
        if employee_id in _profiles_cache:
            _profiles_cache[employee_id]["last_risk_score"] = risk_score
            _flush_now()
