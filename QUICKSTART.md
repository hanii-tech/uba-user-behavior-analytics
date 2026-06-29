# QUICKSTART

A condensed run-through to get the UBA system working in under 5 minutes.

## Prerequisites

- Python 3.10+
- pip

## Step 1 — Install dependencies

```bash
pip install -r requirements.txt
```

## Step 2 — Configure environment (optional but recommended)

```bash
cp .env.example .env
```

Open `.env` and fill in `SMTP_USERNAME`, `SMTP_PASSWORD` (a
[Gmail App Password](https://myaccount.google.com/apppasswords)), and
`ALERT_TO_EMAILS` if you want real email alerts. **You can skip this entirely**
— the system runs fine without it; alerts just won't be emailed (they're
still logged to `storage/alerts.csv`).

## Step 3 — Run setup

```bash
python main.py --setup-only
```

### Expected output

```
... | INFO | uba.main | === UBA SYSTEM SETUP STARTING ===
... | INFO | uba.simulator.database | Database initialized at .../storage/uba.db
... | INFO | uba.main | Generated 50 employee profiles
... | INFO | uba.simulator.log_generator | Generated 5000 historical logs
... | INFO | uba.simulator.database | Bulk-inserted 5000 historical logs
... | INFO | uba.engine.preprocessing | Encoder saved to .../storage/encoder.pkl
... | INFO | uba.engine.anomaly_detector | Isolation Forest fit complete. decision_function range on training data: [-0.27, 0.09]
... | INFO | uba.engine.anomaly_detector | Model saved to .../storage/model.pkl
... | INFO | uba.main | Draining historical logs through the pipeline to build baselines...
... | INFO | uba.engine.stream_processor | Drained 5000 pending logs (38 High/Critical alerts)
... | INFO | uba.main | Setup complete. 5000 historical events processed and scored.
... | WARNING | uba.alerts.email_alert | Email alerting is disabled (...). Alerts will still be logged to alerts.csv.   <- only if .env not configured
... | INFO | uba.main | Summary report email sent (38 alerts across 5000 logs)
```

If SMTP is configured in `.env`, that last line means a single
**UBA Security Summary Report** email just landed in your inbox — one email
covering the whole run, with total alerts, severity breakdown, average risk
score, and the top 10 highest-risk employees. This is different from
`--stream` mode (see Step 6 below), which sends one email per High/Critical
event as it happens in real time.

This takes roughly 10–15 seconds on a typical machine (5000 historical
logs, fully scored). When it finishes, `storage/` will contain `uba.db`,
`model.pkl`, `encoder.pkl`, `user_profiles.json`, `results.csv`, and
possibly `alerts.csv`.

## Step 4 — Launch the dashboard

In a terminal:

```bash
streamlit run dashboard/app.py
```

This opens a browser tab at `http://localhost:8501`. You should immediately
see metrics, a live feed, top suspects, and charts populated from the
historical data processed in Step 3.

## Step 5 — Start live streaming

In a **second** terminal:

```bash
python main.py --stream
```

### Expected output

```
... | INFO | uba.engine.stream_processor | Loaded existing trained anomaly detector model
... | INFO | uba.engine.stream_processor | Stream processor started. Polling for new logs...
```

It will sit idle (no new output) until there's something to process — that's
expected, move on to Step 6.

## Step 6 — Generate new live activity

In a **third** terminal:

```bash
python main.py --generate-live 50
```

Watch the second terminal (running `--stream`) start logging processed
events, and watch the dashboard (if auto-refresh is on) update with new
rows in the live feed.

### Expected output (stream terminal)

```
... | INFO | uba.engine.stream_processor | Processed log id=5001 employee=EMP0018 risk=34.21 (Low)
... | INFO | uba.engine.stream_processor | Processed log id=5002 employee=EMP0043 risk=17.37 (Low)
... | INFO | uba.engine.stream_processor | Processed log id=5013 employee=EMP0028 risk=79.76 (High)
```

If you configured SMTP, High/Critical events will also trigger a real
email. If not, you'll see a one-time warning the first time it would have
sent.

## Troubleshooting

**`No trained model found at storage/model.pkl`**
Run `python main.py --setup-only` first — `--stream` on its own assumes
setup has already happened.

**`sqlite3.OperationalError: database is locked`**
SQLite handles one writer at a time. This is rare in this project since the
stream processor is the only writer, but if it happens, make sure you don't
have multiple `--stream` processes running simultaneously against the same
database.

**Dashboard shows "No events processed yet"**
You ran `streamlit run dashboard/app.py` before running setup. Run
`python main.py --setup-only` (or the full `python main.py`), then refresh
the dashboard.

**Email alerts aren't sending**
Check that `.env` has `SMTP_USERNAME`, `SMTP_PASSWORD`, and
`ALERT_TO_EMAILS` all set. If using Gmail, you must use an App Password —
your normal Google account password will not work (Google blocks it for
security). Check `storage/system.log` for the specific SMTP error.

**Want to start completely fresh**
Delete everything in `storage/` except `.gitkeep` (or just delete the whole
`storage/` folder — it gets recreated), then run `python main.py --setup-only`
again.

**Port 8501 already in use**
Another Streamlit instance is running. Either stop it, or run
`streamlit run dashboard/app.py --server.port 8502`.
