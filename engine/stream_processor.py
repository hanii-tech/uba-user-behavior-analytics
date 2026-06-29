"""
engine/stream_processor.py
-----------------------------
The orchestration layer that simulates real-time processing. Continuously
polls the SQLite `logs` table for unprocessed rows and, for each one:

  1. Preprocesses it (encoding + derived flags)
  2. Updates the employee's behavior baseline and computes a deviation score
  3. Scores it with the ML anomaly detector
  4. Combines everything into a final risk score via the risk engine
  5. Appends the result to storage/results.csv
  6. Triggers an email alert (and logs to storage/alerts.csv) if High/Critical
  7. Marks the row as processed in SQLite

This module has no UI -- dashboard/app.py reads the CSV/SQLite outputs
independently. That separation keeps the dashboard purely a read-only viewer.
"""

import csv
import time
from pathlib import Path
from typing import Dict, Any, Optional

import pandas as pd

from config import RESULTS_CSV_PATH, STREAM_INTERVAL_SECONDS, ALERT_RISK_LEVELS
from simulator.database import fetch_unprocessed_logs, mark_processed, mark_processed_bulk, init_db
from engine.preprocessing import get_or_create_encoder, preprocess_log
from engine.behavior_tracker import compute_deviation_score, get_profile, update_profile_and_risk, flush_profiles
from engine.anomaly_detector import AnomalyDetector
from engine.risk_engine import compute_risk
from alerts.email_alert import send_alert_email, send_summary_report_email, log_alert_to_csv
from logger_setup import get_logger

logger = get_logger("engine.stream_processor")

RESULTS_CSV_FIELDS = [
    "log_id", "employee_id", "role", "timestamp", "login_hour", "action_type",
    "account_type", "access_count", "ip_address", "session_id",
    "ml_anomaly_score", "is_ml_anomaly", "behavior_deviation_score",
    "business_rule_points", "risk_score", "risk_label", "explanation",
]


def _ensure_results_csv_header():
    if not RESULTS_CSV_PATH.exists() or RESULTS_CSV_PATH.stat().st_size == 0:
        with open(RESULTS_CSV_PATH, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=RESULTS_CSV_FIELDS)
            writer.writeheader()


def _append_result_to_csv(row: Dict[str, Any]):
    _ensure_results_csv_header()
    with open(RESULTS_CSV_PATH, "a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=RESULTS_CSV_FIELDS)
        writer.writerow(row)


class StreamProcessor:
    """
    Holds the loaded ML model/encoder so they aren't reloaded from disk on
    every single event (expensive at scale, unnecessary always).
    """

    def __init__(self):
        self.encoder = get_or_create_encoder()
        self.detector: Optional[AnomalyDetector] = None
        self._load_detector()

    def _load_detector(self):
        try:
            self.detector = AnomalyDetector.load()
            logger.info("Loaded existing trained anomaly detector model")
        except FileNotFoundError:
            logger.error(
                "No trained model found at storage/model.pkl. "
                "Run training first (see main.py --train or README setup steps)."
            )
            raise

    def _finish_processing(
        self,
        log_id: int,
        log: Dict[str, Any],
        ml_result: Dict[str, Any],
        collect_alerts_into: Optional[list] = None,
        collect_all_into: Optional[list] = None,
    ) -> Dict[str, Any]:
        """
        Shared tail-end of processing a single log, given its ML result has
        ALREADY been computed (either individually or as part of a batch).
        Handles behavior baseline update, risk scoring, CSV persistence,
        alerting, and marking the row processed in SQLite.

        IMPORTANT: behavior baselines are still read/updated one row at a
        time, in order, regardless of whether ML scoring was batched. Each
        row's deviation score must reflect that employee's baseline as it
        stood immediately before THIS row -- batching the ML step doesn't
        change that, since the ML model has no dependency on baseline state.

        mark_processed() is called per-row (not batched) since it's now
        cheap: simulator/database.py reuses one persistent SQLite connection
        per process (in WAL mode) instead of opening/closing a fresh
        connection per call, which was the actual dominant cost previously
        (closing a connection forces an expensive WAL checkpoint).

        collect_alerts_into: if a list is passed, a High/Critical event is
        appended to it INSTEAD OF sending an individual email immediately.
        The caller (drain_all_pending) is then responsible for sending one
        combined summary report email and logging each alert to CSV once
        the whole batch is done. If None (the default, used by the live
        --stream path), behavior is unchanged: send immediately, one email
        per event.

        collect_all_into: if a list is passed, EVERY row (flagged or not)
        is appended to it. Used by drain_all_pending so the end-of-run
        summary report can compute an average risk score across all
        processed events, not just the flagged ones.
        """
        profile_before = get_profile(log["employee_id"])
        deviation_score = compute_deviation_score(profile_before, log)

        risk = compute_risk(log, ml_result["anomaly_score"], deviation_score)

        update_profile_and_risk(log, risk["risk_score"])

        result_row = {
            "log_id": log_id,
            "employee_id": log["employee_id"],
            "role": log["role"],
            "timestamp": log["timestamp"],
            "login_hour": log["login_hour"],
            "action_type": log["action_type"],
            "account_type": log["account_type"],
            "access_count": log["access_count"],
            "ip_address": log["ip_address"],
            "session_id": log["session_id"],
            "ml_anomaly_score": ml_result["anomaly_score"],
            "is_ml_anomaly": ml_result["is_anomaly"],
            "behavior_deviation_score": deviation_score,
            "business_rule_points": risk["business_rule_points"],
            "risk_score": risk["risk_score"],
            "risk_label": risk["risk_label"],
            "explanation": " | ".join(risk["explanation"]),
        }

        _append_result_to_csv(result_row)

        if collect_all_into is not None:
            collect_all_into.append(result_row)

        if risk["risk_label"] in ALERT_RISK_LEVELS:
            if collect_alerts_into is not None:
                collect_alerts_into.append(result_row)
            else:
                email_sent = send_alert_email(result_row)
                log_alert_to_csv(result_row, email_sent=email_sent)

        mark_processed(log_id)

        return result_row

    def process_one_log(self, raw_row) -> Dict[str, Any]:
        """Process a single sqlite3.Row from the logs table end-to-end."""
        log = dict(raw_row)
        log_id = log.pop("id")
        log.pop("processed", None)

        features = preprocess_log(log, self.encoder)
        ml_result = self.detector.score_single(features)

        return self._finish_processing(log_id, log, ml_result)

    def run_forever(self, interval_seconds: float = STREAM_INTERVAL_SECONDS):
        """Continuously poll for unprocessed logs and process them one at a time."""
        logger.info("Stream processor started. Polling for new logs...")
        try:
            while True:
                rows = fetch_unprocessed_logs(limit=1)
                if not rows:
                    time.sleep(interval_seconds)
                    continue
                for row in rows:
                    result = self.process_one_log(row)
                    logger.info(
                        f"Processed log id={result['log_id']} "
                        f"employee={result['employee_id']} "
                        f"risk={result['risk_score']} ({result['risk_label']})"
                    )
                time.sleep(interval_seconds)
        except KeyboardInterrupt:
            logger.info("Stream processor stopped by user (KeyboardInterrupt)")
        finally:
            # The behavior profile cache only auto-flushes every N writes
            # (see engine/behavior_tracker.py) -- always flush on the way
            # out so a Ctrl+C doesn't silently drop the last few baseline
            # updates since the previous periodic flush.
            flush_profiles()

    def drain_all_pending(self, batch_size: int = 200):
        """
        Process ALL currently unprocessed logs (not an infinite loop). Useful
        for catching up on a backlog (e.g. right after seeding historical
        data) without waiting for the streaming loop's polling interval.

        Returns (total_processed, all_result_rows, alert_rows):
          - total_processed: count of logs processed
          - all_result_rows: every row processed, in order (used by the
            caller to compute an end-of-run average risk score)
          - alert_rows: just the High/Critical rows (used by the caller to
            build the end-of-run summary report email)

        PERFORMANCE NOTE: ML scoring is batched here via detector.score_batch()
        instead of calling score_single() once per row. sklearn's
        IsolationForest always routes tree traversal through joblib
        internally, so even a single-row decision_function() call pays a
        fixed per-call overhead (~10-14ms, independent of n_jobs). Calling
        decision_function() ONCE per batch of `batch_size` rows amortizes
        that fixed cost across all of them instead of paying it per row --
        this is what makes seeding several thousand historical logs
        practical (it cut the dominant cost roughly 10x in testing).

        Everything else (behavior baseline read/update, risk scoring,
        alerting, CSV writes) still happens strictly one row at a time, in
        original order, because the behavior tracker's deviation score for
        row N depends on the baseline state left by row N-1 for that same
        employee -- that dependency chain can't be batched.

        ALERTING: unlike the live --stream path (which emails immediately,
        one per event, since that's the point of "real-time"), this method
        does NOT send any email itself -- it just collects every row and
        every High/Critical alert and hands them back to the caller
        (main.py's run_setup), which sends ONE summary report email at the
        very end covering the whole run. This matters when seeding
        thousands of historical logs at once: without this, every flagged
        historical event would generate a separate email, which is both
        noisy and not how a one-time backlog catch-up should behave.
        """
        total = 0
        collected_alerts = []
        all_rows = []
        while True:
            rows = fetch_unprocessed_logs(limit=batch_size)
            if not rows:
                break

            logs = []
            log_ids = []
            for raw_row in rows:
                log = dict(raw_row)
                log_ids.append(log.pop("id"))
                log.pop("processed", None)
                logs.append(log)

            features_df = pd.DataFrame([preprocess_log(log, self.encoder) for log in logs])
            scored_df = self.detector.score_batch(features_df)

            for i, log in enumerate(logs):
                ml_result = {
                    "anomaly_score": scored_df.iloc[i]["anomaly_score"],
                    "is_anomaly": scored_df.iloc[i]["is_anomaly"],
                }
                self._finish_processing(
                    log_ids[i], log, ml_result,
                    collect_alerts_into=collected_alerts,
                    collect_all_into=all_rows,
                )
                total += 1

        flush_profiles()  # guarantee durability -- the cache only auto-flushes every N writes

        logger.info(f"Drained {total} pending logs ({len(collected_alerts)} High/Critical alerts)")
        return total, all_rows, collected_alerts
