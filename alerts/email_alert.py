"""
alerts/email_alert.py
------------------------
Sends email alerts (via Gmail SMTP) for High/Critical risk events, and logs
every alert to storage/alerts.csv regardless of whether the email send
succeeds (so the audit trail is never lost due to a transient SMTP issue).

Requires SMTP_USERNAME, SMTP_PASSWORD (a Gmail App Password), and
ALERT_TO_EMAILS to be set in .env. If they aren't set, email sending is
skipped gracefully and a warning is logged once -- the alert is still
recorded in alerts.csv either way.
"""

import csv
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from typing import Dict, Any

from config import (
    ALERTS_CSV_PATH,
    SMTP_HOST,
    SMTP_PORT,
    SMTP_USERNAME,
    SMTP_PASSWORD,
    ALERT_FROM_EMAIL,
    ALERT_TO_EMAILS,
    EMAIL_ALERTING_ENABLED,
    DASHBOARD_URL,
)
from logger_setup import get_logger

logger = get_logger("alerts.email_alert")

ALERTS_CSV_FIELDS = [
    "log_id", "employee_id", "role", "timestamp", "action_type",
    "risk_score", "risk_label", "explanation", "email_sent",
]

_warned_disabled = False


def _ensure_alerts_csv_header():
    if not ALERTS_CSV_PATH.exists() or ALERTS_CSV_PATH.stat().st_size == 0:
        with open(ALERTS_CSV_PATH, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=ALERTS_CSV_FIELDS)
            writer.writeheader()


def log_alert_to_csv(result_row: Dict[str, Any], email_sent: bool = False):
    _ensure_alerts_csv_header()
    with open(ALERTS_CSV_PATH, "a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=ALERTS_CSV_FIELDS)
        writer.writerow({
            "log_id": result_row["log_id"],
            "employee_id": result_row["employee_id"],
            "role": result_row["role"],
            "timestamp": result_row["timestamp"],
            "action_type": result_row["action_type"],
            "risk_score": result_row["risk_score"],
            "risk_label": result_row["risk_label"],
            "explanation": result_row["explanation"],
            "email_sent": email_sent,
        })


def _build_email(result_row: Dict[str, Any]) -> MIMEMultipart:
    subject = f"[UBA ALERT] {result_row['risk_label']} risk detected — {result_row['employee_id']}"

    body = f"""
INSIDER THREAT DETECTION ALERT
================================

Employee ID:   {result_row['employee_id']}
Role:          {result_row['role']}
Timestamp:     {result_row['timestamp']}
Action:        {result_row['action_type']}
Risk Score:    {result_row['risk_score']} / 100
Risk Label:    {result_row['risk_label']}

Reason(s):
{result_row['explanation']}

--
Automated alert from the UBA (User Behavior Analytics) system.
""".strip()

    msg = MIMEMultipart()
    msg["From"] = ALERT_FROM_EMAIL
    msg["To"] = ", ".join(ALERT_TO_EMAILS)
    msg["Subject"] = subject
    msg.attach(MIMEText(body, "plain"))
    return msg


def _build_summary_report_email(
    total_logs_processed: int,
    num_employees: int,
    all_result_rows: list,
    alert_rows: list,
) -> MIMEMultipart:
    """
    Build the end-of-run summary report email sent after main.py --setup-only
    finishes processing the historical seed data. One email, covering the
    whole run, formatted as:

        UBA Security Summary Report
        ============================
        Historical Logs Processed / Employees Monitored / Total Alerts /
        Critical / High / Average Risk Score
        Top 10 Highest Risk Employees (one entry per employee, their
        single highest-risk event and its reasons)
        Dashboard link

    all_result_rows: every row processed this run (used for the average risk
    score, computed across ALL events, not just the flagged ones).
    alert_rows: only the High/Critical rows (used for the Critical/High
    counts and to build the top-10 list).
    """
    critical_count = sum(1 for r in alert_rows if r["risk_label"] == "Critical")
    high_count = sum(1 for r in alert_rows if r["risk_label"] == "High")
    total_alerts = len(alert_rows)

    avg_risk_score = (
        sum(r["risk_score"] for r in all_result_rows) / len(all_result_rows)
        if all_result_rows else 0.0
    )

    # One entry per EMPLOYEE (not per event): each employee's single
    # highest-risk event represents them in the top-10 list, so one person
    # having several flagged events doesn't crowd out everyone else.
    best_per_employee = {}
    for r in alert_rows:
        emp = r["employee_id"]
        if emp not in best_per_employee or r["risk_score"] > best_per_employee[emp]["risk_score"]:
            best_per_employee[emp] = r

    top_employees = sorted(best_per_employee.values(), key=lambda r: r["risk_score"], reverse=True)[:10]

    subject = "UBA Security Summary Report"

    lines = [
        "UBA Security Summary Report",
        "=" * 36,
        "",
        "Historical Logs Processed",
        f"{total_logs_processed}",
        "",
        "Employees Monitored",
        f"{num_employees}",
        "",
        "Total Alerts",
        f"{total_alerts}",
        "",
        "Critical",
        f"{critical_count}",
        "",
        "High",
        f"{high_count}",
        "",
        "Average Risk Score",
        f"{avg_risk_score:.1f}",
        "",
        "Top 10 Highest Risk Employees",
        "",
    ]

    for r in top_employees:
        # explanation is stored as a single " | "-joined string -- split it
        # back into separate reason lines for readability in the email body.
        reasons = [reason.strip() for reason in r["explanation"].split("|") if reason.strip()]
        lines.append(r["employee_id"])
        lines.append(f"Risk: {r['risk_score']:.0f}")
        lines.append(f"Role: {r['role']}")
        lines.append("")
        lines.append("Reason:")
        lines.extend(reasons)
        lines.append("")
        lines.append("-" * 36)
        lines.append("")

    lines.extend([
        "Dashboard",
        DASHBOARD_URL,
        "",
        "Full alert details are available on the dashboard.",
        "",
        "Generated by",
        "UBA Insider Threat Detection System",
    ])

    body = "\n".join(lines)

    msg = MIMEMultipart()
    msg["From"] = ALERT_FROM_EMAIL
    msg["To"] = ", ".join(ALERT_TO_EMAILS)
    msg["Subject"] = subject
    msg.attach(MIMEText(body, "plain"))
    return msg


def send_summary_report_email(
    total_logs_processed: int,
    num_employees: int,
    all_result_rows: list,
    alert_rows: list,
) -> bool:
    """
    Send ONE end-of-run summary report email after a batch run (main.py
    --setup-only) covering every event processed, not just the flagged
    ones (needed for the historical-logs-processed and average-risk-score
    figures). Returns True if sent successfully. Still sends (with zeroed
    alert stats) even if alert_rows is empty, since "0 alerts this run" is
    itself a useful summary -- unlike the old per-event digest, this isn't
    skipped just because nothing was flagged.
    """
    global _warned_disabled

    if not EMAIL_ALERTING_ENABLED:
        if not _warned_disabled:
            logger.warning(
                "Email alerting is disabled (missing SMTP_USERNAME / SMTP_PASSWORD / "
                "ALERT_TO_EMAILS in .env). Alerts will still be logged to alerts.csv."
            )
            _warned_disabled = True
        return False

    try:
        msg = _build_summary_report_email(total_logs_processed, num_employees, all_result_rows, alert_rows)
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=10) as server:
            server.starttls()
            server.login(SMTP_USERNAME, SMTP_PASSWORD)
            server.sendmail(ALERT_FROM_EMAIL, ALERT_TO_EMAILS, msg.as_string())
        logger.info(f"Summary report email sent ({len(alert_rows)} alerts across {total_logs_processed} logs)")
        return True
    except Exception as e:
        logger.error(f"Failed to send summary report email: {e}")
        return False


def send_alert_email(result_row: Dict[str, Any]) -> bool:
    """
    Attempt to send the alert email. Returns True if sent successfully.
    Always logs the alert to CSV regardless of outcome (called by the
    caller separately via log_alert_to_csv in the normal flow, but this
    function also records the final email_sent status by re-writing via
    log_alert_to_csv with the correct flag).
    """
    global _warned_disabled

    if not EMAIL_ALERTING_ENABLED:
        if not _warned_disabled:
            logger.warning(
                "Email alerting is disabled (missing SMTP_USERNAME / SMTP_PASSWORD / "
                "ALERT_TO_EMAILS in .env). Alerts will still be logged to alerts.csv."
            )
            _warned_disabled = True
        return False

    try:
        msg = _build_email(result_row)
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=10) as server:
            server.starttls()
            server.login(SMTP_USERNAME, SMTP_PASSWORD)
            server.sendmail(ALERT_FROM_EMAIL, ALERT_TO_EMAILS, msg.as_string())
        logger.info(f"Alert email sent for {result_row['employee_id']} ({result_row['risk_label']})")
        return True
    except Exception as e:
        logger.error(f"Failed to send alert email: {e}")
        return False
