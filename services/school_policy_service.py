"""Fail-closed operational gates for children's school biometrics.

Document references are operator attestations, not legal determinations.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from flask import current_app


def policy_ready(config=None) -> bool:
    config = current_app.config if config is None else config
    try:
        retention = int(config.get("SCHOOL_BIOMETRIC_RETENTION_DAYS", 0))
        pilot_review_by = date.fromisoformat(
            str(config.get("SCHOOL_PILOT_REVIEW_BY", ""))
        )
    except (TypeError, ValueError):
        return False
    return bool(
        config.get("SCHOOL_SAFEGUARDS_ENABLED")
        and config.get("SCHOOL_ENROLLMENT_ENABLED")
        and config.get("SCHOOL_ATTENDANCE_ENABLED")
        and config.get("SCHOOL_ATTENDANCE_REVIEW_ENABLED")
        and config.get("SCHOOL_BIOMETRIC_APPROVED")
        and config.get("SCHOOL_PILOT_APPROVED")
        and str(config.get("SCHOOL_PILOT_REPORT_REFERENCE", "")).strip()
        and pilot_review_by >= date.today()
        and config.get("SCHOOL_MANUAL_ATTENDANCE_ENABLED")
        and str(config.get("SCHOOL_BIOMETRIC_APPROVAL_REFERENCE", "")).strip()
        and str(config.get("SCHOOL_PRIVACY_ASSESSMENT_REFERENCE", "")).strip()
        and str(config.get("SCHOOL_BIOMETRIC_JURISDICTION", "")).strip()
        and 1 <= retention <= 3650
    )


def retention_cutoff(config=None) -> datetime | None:
    config = current_app.config if config is None else config
    try:
        days = int(config.get("SCHOOL_BIOMETRIC_RETENTION_DAYS", 0))
    except (TypeError, ValueError):
        return None
    if not 1 <= days <= 3650:
        return None
    return datetime.now(timezone.utc) - timedelta(days=days)


def as_utc(value: datetime) -> datetime:
    return (
        value.replace(tzinfo=timezone.utc)
        if value.tzinfo is None
        else value.astimezone(timezone.utc)
    )
