"""
config.py
---------
Centralized configuration for the UBA (User Behavior Analytics) system.

Every other module imports settings from here instead of hardcoding values.
This keeps thresholds, paths, and credentials in one place.
"""

import os
from pathlib import Path
from dotenv import load_dotenv

# Load environment variables from a .env file in the project root (if present)
load_dotenv()

# --------------------------------------------------------------------------
# BASE PATHS
# --------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
STORAGE_DIR = BASE_DIR / "storage"
DOCS_DIR = BASE_DIR / "docs"

STORAGE_DIR.mkdir(exist_ok=True)
DOCS_DIR.mkdir(exist_ok=True)

# --------------------------------------------------------------------------
# STORAGE FILE PATHS
# --------------------------------------------------------------------------
DB_PATH = STORAGE_DIR / "uba.db"
USER_PROFILES_PATH = STORAGE_DIR / "user_profiles.json"
MODEL_PATH = STORAGE_DIR / "model.pkl"
SCALER_PATH = STORAGE_DIR / "scaler.pkl"
ENCODER_PATH = STORAGE_DIR / "encoder.pkl"
RESULTS_CSV_PATH = STORAGE_DIR / "results.csv"
ALERTS_CSV_PATH = STORAGE_DIR / "alerts.csv"
LOG_FILE_PATH = STORAGE_DIR / "system.log"

# --------------------------------------------------------------------------
# SIMULATION SETTINGS
# --------------------------------------------------------------------------
NUM_EMPLOYEES = int(os.getenv("NUM_EMPLOYEES", 50))
NUM_HISTORICAL_LOGS = int(os.getenv("NUM_HISTORICAL_LOGS", 5000))   # bulk logs used to pretrain/seed
INSIDER_THREAT_RATIO = float(os.getenv("INSIDER_THREAT_RATIO", 0.04))  # ~4% anomalous behavior

STREAM_INTERVAL_SECONDS = float(os.getenv("STREAM_INTERVAL_SECONDS", 1.0))  # delay between streamed logs

ROLES = ["Teller", "Loan Officer", "Branch Manager", "Auditor", "IT Admin", "Customer Service"]

ACTION_TYPES = [
    "login", "logout", "view_account", "edit_account", "fund_transfer",
    "loan_approval", "report_generation", "password_reset",
    "download_data", "access_admin_panel", "void_transaction"
]

SENSITIVE_ACTIONS = {"access_admin_panel", "download_data", "void_transaction", "loan_approval"}

ACCOUNT_TYPES = ["savings", "current", "loan", "fixed_deposit", "corporate"]

# Role -> action types considered a privilege mismatch if performed
# (e.g. a Teller approving loans, or Customer Service accessing the admin panel)
ROLE_ALLOWED_SENSITIVE_ACTIONS = {
    "Teller": set(),
    "Loan Officer": {"loan_approval"},
    "Branch Manager": {"loan_approval", "void_transaction", "download_data"},
    "Auditor": {"download_data"},
    "IT Admin": {"access_admin_panel", "download_data"},
    "Customer Service": set(),
}

NORMAL_WORK_HOURS = range(9, 19)  # 9 AM - 7 PM considered normal banking hours

# --------------------------------------------------------------------------
# MACHINE LEARNING SETTINGS
# --------------------------------------------------------------------------
ISOLATION_FOREST_PARAMS = {
    "n_estimators": 200,
    "contamination": "auto",
    "random_state": 42,
    "n_jobs": -1,
}

# Features used by the ML model (must exist after preprocessing)
ML_FEATURE_COLUMNS = [
    "login_hour",
    "access_count",
    "action_type_encoded",
    "account_type_encoded",
    "role_encoded",
    "is_after_hours",
    "is_sensitive_action",
]

# --------------------------------------------------------------------------
# RISK ENGINE SETTINGS
# --------------------------------------------------------------------------
# Weights for combining sub-scores into the final composite risk score (0-100)
RISK_WEIGHTS = {
    "ml_anomaly": 0.40,
    "behavior_deviation": 0.35,
    "business_rules": 0.25,
}

# Risk label thresholds (inclusive lower bound)
RISK_THRESHOLDS = {
    "Critical": 80,
    "High": 60,
    "Medium": 35,
    "Low": 0,
}

# Business rule point values (each rule triggered adds points, capped at 100)
BUSINESS_RULE_POINTS = {
    "after_hours_access": 20,
    "sensitive_action": 25,
    "excessive_access": 20,
    "privilege_mismatch": 35,
}

EXCESSIVE_ACCESS_COUNT_THRESHOLD = 15  # access_count above this in one session is excessive

# --------------------------------------------------------------------------
# BEHAVIOR TRACKER SETTINGS
# --------------------------------------------------------------------------
BEHAVIOR_HISTORY_DECAY = 0.9  # weight given to historical average vs new observation (EMA-style)
MIN_EVENTS_FOR_BASELINE = 5    # minimum events before deviation scoring is considered reliable

# --------------------------------------------------------------------------
# ALERTING SETTINGS (SMTP via Gmail)
# --------------------------------------------------------------------------
ALERT_RISK_LEVELS = {"High", "Critical"}

SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.getenv("SMTP_PORT", 587))
SMTP_USERNAME = os.getenv("SMTP_USERNAME", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")  # use a Gmail App Password, not the raw account password
ALERT_FROM_EMAIL = os.getenv("ALERT_FROM_EMAIL", SMTP_USERNAME)
ALERT_TO_EMAILS = [e.strip() for e in os.getenv("ALERT_TO_EMAILS", "").split(",") if e.strip()]

EMAIL_ALERTING_ENABLED = bool(SMTP_USERNAME and SMTP_PASSWORD and ALERT_TO_EMAILS)

# --------------------------------------------------------------------------
# DASHBOARD SETTINGS
# --------------------------------------------------------------------------
DASHBOARD_REFRESH_SECONDS = float(os.getenv("DASHBOARD_REFRESH_SECONDS", 2.0))
DASHBOARD_LIVE_FEED_SIZE = 25
DASHBOARD_TOP_SUSPECTS_COUNT = 10
DASHBOARD_URL = os.getenv("DASHBOARD_URL", "http://localhost:8501")

# --------------------------------------------------------------------------
# LOGGING SETTINGS
# --------------------------------------------------------------------------
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
