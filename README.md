# UBA — User Behavior Analytics for Insider Threat Detection

A real-time, AI-powered User Behavior Analytics (UBA) system that simulates a
banking environment and detects insider threats by combining machine learning
anomaly detection, per-employee behavioral baselines, and business-rule
checks into a single composite risk score.

This is a portfolio-grade backend system designed to demonstrate end-to-end
applied ML engineering: streaming data simulation, feature engineering,
unsupervised anomaly detection, rule-based risk scoring, alerting, and live
monitoring — the kind of system you'd find in a bank's Security Operations
Center (SOC).

---

## Overview

```
Banking simulator → SQLite → Stream processor → Behavior tracker + Isolation Forest
                                                            ↓
                                                       Risk engine
                                                            ↓
                                results.csv ←  Email alerts  →  Live dashboard
```

Every simulated employee action (login, fund transfer, loan approval, admin
panel access, etc.) flows through the pipeline one event at a time. Each
event is scored on three independent signals:

1. **ML anomaly score** — an Isolation Forest trained on historical "mostly
   normal" behavior, scored 0–100 (higher = more anomalous).
2. **Behavior deviation score** — how far this event deviates from that
   specific employee's own historical baseline (login hour, access volume,
   typical actions), scored 0–100.
3. **Business rule points** — explicit rules: after-hours access, sensitive
   actions, excessive access volume, and role/privilege mismatches.

These three signals are combined with fixed weights into a final **0–100
composite risk score**, labeled Low / Medium / High / Critical, with a
human-readable explanation of *why* the event was flagged.

## Architecture

![Architecture diagram](docs/architecture.png)

| Layer | Module | Responsibility |
|---|---|---|
| Simulation | `simulator/` | Generates synthetic employees and banking activity logs, stores them in SQLite |
| Processing | `engine/stream_processor.py` | Polls SQLite for unprocessed logs, orchestrates the pipeline |
| Behavior | `engine/behavior_tracker.py` | Maintains per-employee JSON baselines, computes deviation score |
| ML | `engine/anomaly_detector.py` | Isolation Forest training + inference, calibrated score scaling |
| Risk | `engine/risk_engine.py` | Combines all signals, applies business rules, produces final verdict |
| Alerting | `alerts/email_alert.py` | SMTP email alerts for High/Critical events, CSV audit trail |
| Monitoring | `dashboard/app.py` | Read-only Streamlit live dashboard |

## Features

- **Realistic streaming simulation** — one log event at a time, not a static dataset, with a configurable mix of normal and insider-threat-style behavior.
- **Unsupervised anomaly detection** — Isolation Forest trained only on (mostly) normal historical data; no labeled "this is a threat" data required.
- **Carefully calibrated score scaling** — anomaly scores are min-max scaled using the model's *own* empirical training distribution (not an assumed fixed range), which keeps live scores well-separated and avoids score compression. See the docstring in `engine/anomaly_detector.py` for the full design rationale.
- **Per-employee behavioral baselines** — an exponential moving average of each employee's typical login hour, access volume, and action mix, persisted to JSON and updated after every event.
- **Transparent, explainable risk scoring** — every flagged event comes with a list of plain-English reasons (e.g. "After-hours access at 2:00", "Privilege mismatch: 'Auditor' is not authorized for 'access_admin_panel'").
- **Email alerting with graceful degradation** — sends Gmail SMTP alerts for High/Critical events; if SMTP isn't configured, the system logs a one-time warning and continues recording every alert to `storage/alerts.csv` regardless. Alerting behavior depends on the mode:
  - **`--setup-only`** (batch/historical seeding) sends **one summary report email** at the end of the run, covering the whole batch: total logs processed, employees monitored, alert counts by severity, the average risk score, and a top-10 list of the highest-risk employees with their reasons.
  - **`--stream`** (live mode) sends an **immediate, individual email per event** as it's detected, since that's the point of real-time monitoring.
  Either way, every individual alert is always logged to `storage/alerts.csv`.
- **Live Streamlit dashboard** — metrics, a live event feed, top-10 suspect ranking, and four analytics charts, all read directly from the same CSV/SQLite outputs the pipeline writes (no duplicated state).
- **Modular, config-driven design** — every threshold, weight, and setting lives in `config.py`; no hardcoded magic numbers in the logic modules.

## Setup

### 1. Install dependencies

```bash
pip install -r requirements.txt
```

### 2. Configure environment

```bash
cp .env.example .env
```

Edit `.env` and set your Gmail SMTP credentials (use a
[Gmail App Password](https://myaccount.google.com/apppasswords), not your
normal account password):

```
SMTP_USERNAME=your_email@gmail.com
SMTP_PASSWORD=your_16_char_app_password
ALERT_TO_EMAILS=soc_team@example.com
```

If you skip this step, the system still runs — email sending is simply
skipped, and every alert is still recorded in `storage/alerts.csv`.

### 3. Run setup (seed data + train model)

```bash
python main.py --setup-only
```

This initializes the SQLite database, generates ~50 synthetic employees and
several thousand historical logs, trains the Isolation Forest model, and
processes all historical logs through the full pipeline so the dashboard has
data immediately.

### 4. Start the dashboard

```bash
streamlit run dashboard/app.py
```

### 5. Start the live stream (in a separate terminal)

```bash
python main.py --stream
```

### 6. Generate new simulated activity (optional, in a third terminal)

```bash
python main.py --generate-live 50
```

This inserts 50 new simulated log events for the stream processor to pick
up and score in real time — watch them appear on the dashboard.

See `QUICKSTART.md` for a condensed step-by-step with expected output.

## How the system works

1. **Simulation**: `simulator/employee_profiles.py` creates a pool of
   employees, each with a role and a "normal behavior fingerprint." About 8%
   are designated as occasional insider threats. `simulator/log_generator.py`
   produces individual log events — normal ones that match an employee's
   fingerprint, and anomalous ones that deliberately break it (after-hours
   access, excessive access volume, sensitive/unauthorized actions, unusual
   IPs).

2. **Storage**: Logs are written to a SQLite `logs` table with a `processed`
   flag, acting as a simple event queue.

3. **Stream processing**: `engine/stream_processor.py` polls for unprocessed
   rows and, one at a time: preprocesses the log, scores it against the
   employee's behavior baseline, scores it with the ML model, computes the
   composite risk, persists the result, and triggers an alert if warranted.

4. **Risk scoring**: `engine/risk_engine.py` combines the ML score,
   behavior deviation score, and business rule points with fixed weights.
   Each input is already bounded to [0, 100] by its own module, so the
   composite score is mathematically guaranteed to stay within [0, 100].

5. **Dashboard**: `dashboard/app.py` is a pure read-only viewer over
   `storage/results.csv`, refreshing on an interval to show live metrics,
   the latest events, top suspects, and analytics charts.

## Screenshots

> _Add your own screenshot of the running dashboard here:_
> `docs/dashboard.png`
>
> Suggested: run through steps 3–6 above, let a few High/Critical events
> appear, then capture the dashboard for your report.

## Performance notes

A few deliberate design choices keep this system fast enough to seed and
process thousands of historical logs in seconds rather than minutes:

- **ML scoring is batched during historical seeding.** `drain_all_pending()`
  scores many pending rows in one `IsolationForest.decision_function()` call
  instead of one call per row — sklearn routes tree traversal through
  joblib internally regardless of `n_jobs`, so a fixed per-call overhead
  exists even for a single row; batching amortizes that cost. Live
  streaming (`--stream`) still scores one row at a time as it arrives,
  since that's the realistic case for true real-time processing.
- **`storage/user_profiles.json` is cached in memory** rather than fully
  reloaded and rewritten on every event (it's still flushed to disk on
  every update — just without redundant repeated reads beforehand).
- **SQLite uses WAL mode** with a single persistent connection reused for
  the lifetime of a process, rather than opening and closing a fresh
  connection per call (closing a SQLite connection forces a WAL
  checkpoint, which is the single most expensive operation if done on
  every row). Each write still commits immediately, so no durability is
  traded away — only the unnecessary close/reopen churn is removed.
  **Note for anyone extending this**: the persistent-connection design
  assumes one writer process per connection (true for this project's
  architecture — `main.py --stream`, `--generate-live`, and `--setup-only`
  each run as separate processes). It is not designed for multiple threads
  or processes sharing a single `sqlite3.Connection` object concurrently.

## Future scope

- **IP-based anomaly detection**: the simulator already generates a
  `foreign_ip` trait for some anomalous events, but there is currently no
  business rule or ML feature that scores on IP/subnet. A known scope
  limitation — events where an unfamiliar IP is the *only* injected anomaly
  trait will score Low. A natural next step is a per-employee "known
  subnet" check added as a business rule.
- **REST API integration**: expose the risk engine via FastAPI so external
  systems (a real SIEM, a ticketing system) can query risk scores directly.
- **Kafka / message-queue streaming**: replace the SQLite polling loop with
  a proper Kafka topic for true production-style streaming at scale.
- **Cloud deployment**: containerize and deploy to a managed service
  (Cloud Run, ECS) with a managed Postgres database instead of SQLite.
- **Supervised model**: once enough analyst-confirmed labels exist, add a
  supervised classifier alongside the unsupervised Isolation Forest for a
  blended detection approach.
