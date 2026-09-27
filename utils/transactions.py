"""Reusable transaction boundaries for SQLAlchemy-backed services."""

from __future__ import annotations

import logging
import sys
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy.exc import SQLAlchemyError

from extensions import db

logger = logging.getLogger("facelogin.db")


def log_database_error(
    operation: str | None = None, *, logger_obj: logging.Logger | None = None
) -> None:
    """Log SQLAlchemy failures without exposing raw database payloads."""
    from services.metrics import record_database_failure

    record_database_failure(sys.exc_info()[1])
    target = logger_obj or logger
    if operation:
        target.exception("Database error while %s", operation)
    else:
        target.exception("Database error")


@contextmanager
def transactional(
    operation: str | None = None, *, logger_obj: logging.Logger | None = None
) -> Iterator[None]:
    """Commit on success and roll back on any failure.

    The caller can catch the raised SQLAlchemy exception to convert it into
    a user-safe error while the transaction boundary remains centralized.
    """
    target = logger_obj or logger
    try:
        yield
    except SQLAlchemyError:
        db.session.rollback()
        log_database_error(operation, logger_obj=target)
        raise
    except Exception:
        db.session.rollback()
        raise
    else:
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            log_database_error(operation, logger_obj=target)
            raise


transaction = transactional
