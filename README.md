# Job Application Tracker

A local-first Flask and SQLite application for organising job applications and interviews. Developed as a pilot application using a custom multi-agent software development framework with human-approved validation and installation.

## Features

- Create, edit, search and archive applications with status filtering.
- View application status histories and upcoming interviews.
- Monitor application counts by status and export active applications to CSV.
- Preserve history when applications are archived.
- Store information locally in SQLite; no external services or API keys required.

## Getting started

Requires Python 3.10+.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python run.py
```

On macOS/Linux, use `source .venv/bin/activate` instead of the PowerShell activation command.

Open http://127.0.0.1:5000 in your browser. The development server binds to localhost with debug mode disabled. This is a single-user local application, not a hosted multi-user service.

The database is created under `%LOCALAPPDATA%\JobApplicationTracker\tracker.sqlite3` when LOCALAPPDATA is set; otherwise under `~/JobApplicationTracker/tracker.sqlite3`. No database or personal job-search information is distributed in this repository.

## Tests

```powershell
python -m unittest discover -s tests -v
```

Tests use temporary databases and synthetic records.

## Structure

- `database.py` — schema, connections and non-destructive backups
- `application_store.py` — validation, transactions and domain operations
- `web.py` — HTTP API, local dashboard, forms and CSV export
- `run.py` — local development entry point
