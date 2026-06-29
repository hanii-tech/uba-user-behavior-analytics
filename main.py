"""
main.py
---------
Main controller for the UBA system. Handles initial setup (DB + historical
seed data + model training) and provides entry points for streaming and
the dashboard.

Usage:
    python main.py                 Full setup: init DB, seed historical data,
                                    train model, then start the live stream
                                    processor (foreground, runs forever).

    python main.py --setup-only    Init DB, seed historical data, train
                                    model, but do NOT start streaming.
                                    Useful before launching the dashboard
                                    fresh or running --stream separately.

    python main.py --stream        Start ONLY the live stream processor
                                    (assumes setup has already been done).

    python main.py --dashboard     Print instructions for launching the
                                    Streamlit dashboard (Streamlit must be
                                    run via its own CLI, not importable
                                    as a blocking call from here).

    python main.py --generate-live N
                                    Generate N new live-stream-style logs
                                    into the database (simulates new
                                    incoming activity for the stream
                                    processor to pick up). Useful when
                                    --stream is already running in another
                                    terminal.
"""

import argparse
import sys
import time
import threading

from config import (
    NUM_EMPLOYEES,
    NUM_HISTORICAL_LOGS,
    MODEL_PATH,
    DB_PATH,
)
from simulator.database import init_db, insert_logs_bulk, insert_log, count_logs
from simulator.employee_profiles import generate_employee_profiles
from simulator.log_generator import generate_historical_logs, generate_single_log
from engine.preprocessing import get_or_create_encoder, preprocess_logs_dataframe
from engine.anomaly_detector import AnomalyDetector
from engine.stream_processor import StreamProcessor
from alerts.email_alert import send_summary_report_email, log_alert_to_csv
from logger_setup import get_logger

logger = get_logger("main")

# Module-level cache of employee profiles so --generate-live and the initial
# setup use a consistent pool within a single process run.
_profiles = None


def get_profiles():
    global _profiles
    if _profiles is None:
        _profiles = generate_employee_profiles(NUM_EMPLOYEES)
    return _profiles


def run_setup(seed_count: int = NUM_HISTORICAL_LOGS):
    """
    Full setup pipeline:
      1. Initialize SQLite schema
      2. Generate employee profiles + historical logs, insert into DB
      3. Fit encoder + Isolation Forest on historical data
      4. Drain all historical logs through the stream processor so that
         behavior baselines and results.csv reflect the seed history
         (this also means the dashboard has data immediately).
      5. Send ONE end-of-run summary report email covering the whole run
         (instead of one email per flagged event -- see
         alerts/email_alert.py's send_summary_report_email).
    """
    logger.info("=== UBA SYSTEM SETUP STARTING ===")

    init_db()

    profiles = get_profiles()
    logger.info(f"Generated {len(profiles)} employee profiles")

    historical_logs = generate_historical_logs(profiles, seed_count)
    insert_logs_bulk(historical_logs)
    logger.info(f"Seeded {len(historical_logs)} historical logs into {DB_PATH}")

    encoder = get_or_create_encoder()
    training_df = preprocess_logs_dataframe(historical_logs, encoder)

    detector = AnomalyDetector()
    detector.fit(training_df)
    detector.save()
    logger.info(f"Trained and saved Isolation Forest model to {MODEL_PATH}")

    logger.info("Draining historical logs through the pipeline to build baselines...")
    processor = StreamProcessor()
    n, all_rows, alert_rows = processor.drain_all_pending()
    logger.info(f"Setup complete. {n} historical events processed and scored.")

    # Log every alert to the CSV audit trail first (so it's recorded even if
    # the email send below fails), then send the single summary report email.
    email_sent = send_summary_report_email(
        total_logs_processed=n,
        num_employees=len(profiles),
        all_result_rows=all_rows,
        alert_rows=alert_rows,
    )
    for alert_row in alert_rows:
        log_alert_to_csv(alert_row, email_sent=email_sent)
    logger.info(
        f"Summary report email {'sent' if email_sent else 'skipped/failed'} "
        f"({len(alert_rows)} alerts across {n} logs)"
    )

    logger.info("=== UBA SYSTEM SETUP FINISHED ===")
    return processor


def run_stream(interval=None):
    """Start the live stream processor loop (assumes setup already done)."""
    if not MODEL_PATH.exists():
        logger.error(
            "No trained model found. Run `python main.py --setup-only` first, "
            "or just run `python main.py` for full setup + streaming."
        )
        sys.exit(1)

    processor = StreamProcessor()
    if interval:
        processor.run_forever(interval_seconds=interval)
    else:
        processor.run_forever()


def run_generate_live(n: int):
    """Insert N new simulated live logs into the DB (for the stream processor to pick up)."""
    if count_logs() == 0:
        logger.warning("Database is empty; consider running setup first so employee baselines exist.")

    profiles = get_profiles()
    for _ in range(n):
        log = generate_single_log(profiles)
        insert_log(log)
        time.sleep(0.05)  # tiny stagger so timestamps aren't identical
    logger.info(f"Inserted {n} new live-style logs into the database.")


def print_dashboard_instructions():
    print(
        "\nTo launch the live dashboard, run this in a separate terminal:\n\n"
        "    streamlit run dashboard/app.py\n\n"
        "Make sure setup has been run at least once first:\n\n"
        "    python main.py --setup-only\n"
    )


def main():
    parser = argparse.ArgumentParser(description="UBA - User Behavior Analytics insider threat detection system")
    parser.add_argument("--setup-only", action="store_true", help="Run setup (DB + seed + train) without starting the stream")
    parser.add_argument("--stream", action="store_true", help="Start only the live stream processor")
    parser.add_argument("--dashboard", action="store_true", help="Print instructions to launch the Streamlit dashboard")
    parser.add_argument("--generate-live", type=int, metavar="N", help="Insert N new simulated live logs into the DB")
    parser.add_argument("--seed-count", type=int, default=NUM_HISTORICAL_LOGS, help="Number of historical logs to seed during setup")
    args = parser.parse_args()

    if args.dashboard:
        print_dashboard_instructions()
        return

    if args.generate_live is not None:
        run_generate_live(args.generate_live)
        return

    if args.setup_only:
        run_setup(seed_count=args.seed_count)
        return

    if args.stream:
        run_stream()
        return

    # Default (no flags): full setup, then start streaming in the foreground.
    run_setup(seed_count=args.seed_count)
    logger.info("Starting live stream processor (Ctrl+C to stop)...")
    run_stream()


if __name__ == "__main__":
    main()
