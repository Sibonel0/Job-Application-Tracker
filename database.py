"""SQLite schema, connections, and non-destructive backups for the tracker.

Call init_db once at application startup. connect_db returns a Row-based
connection owned by its caller; use contextlib.closing to release it.
The application store owns transactions, validation, and status history.
"""

import sqlite3
from contextlib import closing
from pathlib import Path


SCHEMA_SQL = """
BEGIN;
CREATE TABLE IF NOT EXISTS applications (
    id INTEGER PRIMARY KEY,
    company TEXT NOT NULL CHECK (length(trim(company)) > 0),
    job_title TEXT NOT NULL CHECK (length(trim(job_title)) > 0),
    applied_date TEXT NOT NULL CHECK (
        applied_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
        AND date(applied_date, '+0 days') IS NOT NULL
        AND date(applied_date, '+0 days') = applied_date
        AND substr(applied_date, 1, 4) <> '0000'
    ),
    job_url TEXT,
    status TEXT NOT NULL CHECK (
        status IN ('Applied', 'Interview', 'Offer', 'Rejected', 'Withdrawn')
    ),
    archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f','now') || '+00:00'),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f','now') || '+00:00')
);

CREATE TABLE IF NOT EXISTS status_history (
    id INTEGER PRIMARY KEY,
    application_id INTEGER NOT NULL
        REFERENCES applications(id) ON DELETE RESTRICT,
    from_status TEXT CHECK (
        from_status IN ('Applied', 'Interview', 'Offer', 'Rejected', 'Withdrawn')
    ),
    to_status TEXT NOT NULL CHECK (
        to_status IN ('Applied', 'Interview', 'Offer', 'Rejected', 'Withdrawn')
    ),
    changed_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f','now') || '+00:00')
);

CREATE TABLE IF NOT EXISTS interviews (
    id INTEGER PRIMARY KEY,
    application_id INTEGER NOT NULL
        REFERENCES applications(id) ON DELETE RESTRICT,
    scheduled_at TEXT NOT NULL CHECK (length(trim(scheduled_at)) > 0),
    location TEXT,
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f','now') || '+00:00')
);

CREATE INDEX IF NOT EXISTS idx_applications_archived_status
    ON applications(archived, status);
CREATE INDEX IF NOT EXISTS idx_status_history_application_changed
    ON status_history(application_id, changed_at, id);
CREATE INDEX IF NOT EXISTS idx_interviews_application_scheduled
    ON interviews(application_id, scheduled_at, id);
CREATE INDEX IF NOT EXISTS idx_interviews_scheduled
    ON interviews(scheduled_at);
COMMIT;
"""


def connect_db(db_path: str | Path) -> sqlite3.Connection:
    """Open a caller-owned connection with named rows and foreign keys."""
    connection = sqlite3.connect(db_path, timeout=5.0)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        if connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            raise RuntimeError("Could not enable SQLite foreign keys.")
        return connection
    except BaseException:
        connection.close()
        raise


def init_db(db_path: str | Path) -> None:
    """Create the schema transactionally without clearing existing records."""
    with closing(connect_db(db_path)) as connection:
        try:
            connection.executescript(SCHEMA_SQL)
        except BaseException:
            connection.rollback()
            raise


def backup_db(source_path: str | Path, destination_path: str | Path) -> None:
    """Back up a live file database to a new path without overwriting files.

    The source must already exist. Existing destinations are deliberately
    rejected; choose a new backup filename for every backup.
    """
    source = Path(source_path).resolve(strict=True)
    if not source.is_file():
        raise ValueError("Backup source must be an existing database file.")
    destination = Path(destination_path)
    if source == destination.resolve():
        raise ValueError("Backup destination must differ from the source.")

    # Reserve a new file exclusively; never truncate an existing backup.
    with destination.open("xb"):
        pass

    try:
        # Read-only URI avoids creating or altering the source database.
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as original:
            with closing(connect_db(destination)) as backup:
                original.backup(backup)
                backup.commit()
    except BaseException:
        # Only the newly created destination belongs to this operation.
        destination.unlink(missing_ok=True)
        raise
