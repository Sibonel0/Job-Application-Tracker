"""Persistence and business rules for the local job application tracker.

Every operation opens and closes its own database connection. Write
operations own their transactions. Missing records return None on direct
retrieval and raise LookupError for mutations and related-record queries.
Archived records remain readable but cannot be edited or given new events.
"""

from contextlib import closing
from datetime import date, datetime, timezone
from urllib.parse import urlsplit

from database import connect_db


STATUSES = ("Applied", "Interview", "Offer", "Rejected", "Withdrawn")
_UNSET = object()
_NOW = "strftime('%Y-%m-%dT%H:%M:%f','now') || '+00:00'"


def _required_text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} is required.")
    return value.strip()


def _optional_text(value, label):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{label} must be text.")
    return value.strip() or None


def validate_status(status):
    """Require an exact, explicitly selected status."""
    if not isinstance(status, str) or status not in STATUSES:
        raise ValueError("Choose a valid application status.")
    return status


def validate_applied_date(value):
    """Require a real calendar day in YYYY-MM-DD form; never localize it."""
    if not isinstance(value, str):
        raise ValueError("Application date must be YYYY-MM-DD.")
    try:
        if date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except ValueError:
        raise ValueError("Application date must be a valid YYYY-MM-DD date.") from None
    return value


def validate_job_url(value):
    """Allow an optional absolute HTTP/HTTPS URL, never an executable scheme."""
    value = _optional_text(value, "Job URL")
    if value is None:
        return None
    if any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError("Job URL must not contain whitespace or control characters.")
    # Browsers and Python URL parsers treat backslashes differently.
    if "\\" in value:
        raise ValueError("Job URL must not contain backslashes.")
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError
        _ = parsed.port
    except ValueError:
        raise ValueError("Job URL must be an absolute HTTP or HTTPS URL.") from None
    return value


def _aware_datetime(value):
    if not isinstance(value, str):
        raise ValueError("Interview time must be an ISO 8601 datetime with an offset.")
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.utcoffset() is None:
            raise ValueError
    except (ValueError, OverflowError):
        raise ValueError(
            "Interview time must be an ISO 8601 datetime with an explicit offset."
        ) from None
    return parsed


def _application(row):
    if row is None:
        return None
    item = dict(row)
    item["archived"] = bool(item["archived"])
    return item


def _find(connection, application_id):
    return _application(connection.execute(
        "SELECT * FROM applications WHERE id = ?", (application_id,)
    ).fetchone())


def _require_application(connection, application_id, active=False):
    item = _find(connection, application_id)
    if item is None:
        raise LookupError("Application not found.")
    if active and item["archived"]:
        raise ValueError("Archived applications are read-only.")
    return item


def create_application(db_path, company, job_title, applied_date, job_url, status):
    """Insert the application and its initial status history atomically."""
    company = _required_text(company, "Company")
    job_title = _required_text(job_title, "Job title")
    applied_date = validate_applied_date(applied_date)
    job_url = validate_job_url(job_url)
    status = validate_status(status)
    with closing(connect_db(db_path)) as connection, connection:
        cursor = connection.execute(
            "INSERT INTO applications (company, job_title, applied_date, job_url, status) "
            "VALUES (?, ?, ?, ?, ?)",
            (company, job_title, applied_date, job_url, status),
        )
        application_id = cursor.lastrowid
        connection.execute(
            "INSERT INTO status_history (application_id, from_status, to_status) "
            "VALUES (?, NULL, ?)", (application_id, status)
        )
        return application_id


def get_application(db_path, application_id):
    """Retrieve an application, including an archived one, or return None."""
    with closing(connect_db(db_path)) as connection:
        return _find(connection, application_id)


def update_application(
    db_path, application_id, *, company=_UNSET, job_title=_UNSET,
    applied_date=_UNSET, job_url=_UNSET
):
    """Edit selected details. Status changes use update_status instead."""
    values = {}
    if company is not _UNSET:
        values["company"] = _required_text(company, "Company")
    if job_title is not _UNSET:
        values["job_title"] = _required_text(job_title, "Job title")
    if applied_date is not _UNSET:
        values["applied_date"] = validate_applied_date(applied_date)
    if job_url is not _UNSET:
        values["job_url"] = validate_job_url(job_url)

    with closing(connect_db(db_path)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        current = _require_application(connection, application_id, active=True)
        changes = {key: value for key, value in values.items() if current[key] != value}
        if changes:
            # Column names come only from the four fixed keys above.
            assignments = ", ".join(f"{key} = ?" for key in changes)
            connection.execute(
                f"UPDATE applications SET {assignments}, updated_at = {_NOW} WHERE id = ?",
                (*changes.values(), application_id),
            )
        return _find(connection, application_id)


edit_application = update_application


def search_applications(db_path, search_term="", status=None, include_archived=False):
    """Search literally across company, title and URL; active records by default."""
    if not isinstance(search_term, str):
        raise ValueError("Search text must be a string.")
    if not isinstance(include_archived, bool):
        raise ValueError("include_archived must be a boolean.")
    clauses, parameters = [], []
    if not include_archived:
        clauses.append("archived = 0")
    if status is not None:
        clauses.append("status = ?")
        parameters.append(validate_status(status))
    term = search_term.strip()
    if term:
        clauses.append(
            "(instr(lower(company), lower(?)) > 0 "
            "OR instr(lower(job_title), lower(?)) > 0 "
            "OR instr(lower(coalesce(job_url, '')), lower(?)) > 0)"
        )
        parameters.extend((term, term, term))
    query = "SELECT * FROM applications"
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY applied_date DESC, id DESC"
    with closing(connect_db(db_path)) as connection:
        return [_application(row) for row in connection.execute(query, parameters)]


def list_applications(db_path, include_archived=False):
    """Return applications in the same stable order as search."""
    return search_applications(db_path, include_archived=include_archived)


def update_status(db_path, application_id, status):
    """Update status and append history in one transaction; no-op on same status."""
    status = validate_status(status)
    with closing(connect_db(db_path)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        current = _require_application(connection, application_id, active=True)
        if current["status"] != status:
            connection.execute(
                f"UPDATE applications SET status = ?, updated_at = {_NOW} WHERE id = ?",
                (status, application_id),
            )
            connection.execute(
                "INSERT INTO status_history (application_id, from_status, to_status) "
                "VALUES (?, ?, ?)",
                (application_id, current["status"], status),
            )
        return _find(connection, application_id)


def get_status_history(db_path, application_id):
    """Return initial and subsequent statuses in chronological, stable order."""
    with closing(connect_db(db_path)) as connection:
        _require_application(connection, application_id)
        return [dict(row) for row in connection.execute(
            "SELECT * FROM status_history WHERE application_id = ? "
            "ORDER BY changed_at, id", (application_id,)
        )]


def archive_application(db_path, application_id):
    """Archive without deleting the application, interview or history records."""
    with closing(connect_db(db_path)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        current = _require_application(connection, application_id)
        if not current["archived"]:
            connection.execute(
                f"UPDATE applications SET archived = 1, updated_at = {_NOW} WHERE id = ?",
                (application_id,),
            )
        return _find(connection, application_id)


def add_interview(db_path, application_id, scheduled_at, location=None, notes=None):
    """Create an interview with an explicit timezone offset; return its ID."""
    scheduled_at = _aware_datetime(scheduled_at).isoformat()
    location = _optional_text(location, "Interview location")
    notes = _optional_text(notes, "Interview notes")
    with closing(connect_db(db_path)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        _require_application(connection, application_id, active=True)
        cursor = connection.execute(
            "INSERT INTO interviews (application_id, scheduled_at, location, notes) "
            "VALUES (?, ?, ?, ?)", (application_id, scheduled_at, location, notes)
        )
        return cursor.lastrowid


def _interview_sort_key(item):
    return (_aware_datetime(item["scheduled_at"]).astimezone(timezone.utc), item["id"])


def get_interviews(db_path, application_id):
    """Return interviews for an active or archived application."""
    with closing(connect_db(db_path)) as connection:
        _require_application(connection, application_id)
        records = [dict(row) for row in connection.execute(
            "SELECT * FROM interviews WHERE application_id = ?", (application_id,)
        )]
    return sorted(records, key=_interview_sort_key)


def upcoming_interviews(db_path, *, now=None):
    """Return future interviews for active applications, with no time horizon.

    Compare absolute instants across offsets while returning the original
    scheduled offset for display. An optional aware 'now' supports tests.
    """
    if now is None:
        now = datetime.now(timezone.utc)
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError("now must be a timezone-aware datetime.")
    with closing(connect_db(db_path)) as connection:
        records = [dict(row) for row in connection.execute(
            "SELECT i.*, a.company, a.job_title FROM interviews AS i "
            "JOIN applications AS a ON a.id = i.application_id "
            "WHERE a.archived = 0"
        )]
    return sorted(
        (item for item in records if _aware_datetime(item["scheduled_at"]) >= now),
        key=_interview_sort_key,
    )


def statistics_by_status(db_path):
    """Count active applications per approved status, including zero counts."""
    result = dict.fromkeys(STATUSES, 0)
    with closing(connect_db(db_path)) as connection:
        for row in connection.execute(
            "SELECT status, count(*) AS total FROM applications "
            "WHERE archived = 0 GROUP BY status"
        ):
            result[row["status"]] = row["total"]
    return result
