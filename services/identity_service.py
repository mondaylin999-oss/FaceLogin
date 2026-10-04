"""
Enrolment, identification and deletion of biometric data.

This module is the bridge between the pure computer-vision layer
(:mod:`services.face_service`), the search layer (:mod:`services.face_index`)
and the database.  It owns every transaction that touches ``face_data``.

Enrolment is staged
-------------------
Samples are written immediately with ``is_active = False``.  They only become
usable when :func:`finalise_enrollment` succeeds, and that call swaps the old
set for the new one inside a single transaction.  Three things follow:

* a half-finished enrolment can never lock a user out -- their previous face
  data keeps working until the new set is complete;
* an abandoned enrolment leaves nothing usable behind;
* the staging survives a process restart, so it also works when the app runs
  with several workers.
"""

from __future__ import annotations

import logging
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
from flask import current_app

from extensions import db
from models.face_data import FaceData
from models.user import User
from services.domain_models import EnrollmentProgress
from services.face_index import Candidate, MatchResult, get_index
from services.face_service import FaceError, FaceSample, get_face_service
from utils.transactions import transactional

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------- #
# Enrolment                                                              #
# ---------------------------------------------------------------------- #
def _pending_query(user_id: int):
    return FaceData.query.filter(
        FaceData.user_id == user_id, FaceData.is_active.is_(False)
    ).order_by(FaceData.sample_index.asc())


def _active_query(user_id: int):
    return FaceData.query.filter(
        FaceData.user_id == user_id, FaceData.is_active.is_(True)
    ).order_by(FaceData.sample_index.asc())


def progress(user: User) -> EnrollmentProgress:
    """Current staging progress for *user*."""
    captured = _pending_query(user.id).count()
    required = int(current_app.config["MIN_FACE_SAMPLES"])
    target = int(current_app.config["MAX_FACE_SAMPLES"])
    return EnrollmentProgress(
        captured=captured,
        required=required,
        target=target,
        can_finish=captured >= required,
    )


def start_enrollment(user: User) -> EnrollmentProgress:
    """Throw away any half-finished staging and begin a fresh run."""
    cancel_enrollment(user)
    return progress(user)


def cancel_enrollment(user: User) -> int:
    """Delete staged (inactive) samples. Returns how many were removed."""
    rows = _pending_query(user.id).all()
    if not rows:
        return 0

    with transactional("discarding staged samples"):
        for row in rows:
            _delete_image(row)
            db.session.delete(row)

    logger.info("Discarded %d staged face sample(s) for user_id=%s", len(rows), user.id)
    return len(rows)


def add_sample(
    user: User, payload: str | bytes
) -> tuple[EnrollmentProgress, FaceSample]:
    """Validate one captured frame and stage it for *user*.

    Raises :class:`~services.face_service.FaceError` with a user-safe message
    when the frame is unusable, the face does not match the samples already
    staged in this run, or the face already belongs to somebody else.
    """
    config = current_app.config
    target = int(config["MAX_FACE_SAMPLES"])

    staged = _pending_query(user.id).all()
    if len(staged) >= target:
        raise FaceError(
            "enough_samples",
            f"You already captured {target} samples. Select 'Finish' to save them.",
        )

    service = get_face_service(config)
    image = service.decode_frame(payload)
    sample = service.analyse(image)

    # 1. Every sample in one run must be the same person as the first one.
    consistency_max = float(config["FACE_ENROLL_CONSISTENCY_MAX"])
    for existing in staged:
        try:
            distance = service.cosine_distance(
                sample.embedding, existing.get_embedding()
            )
        except ValueError:
            continue
        if distance > consistency_max:
            raise FaceError(
                "inconsistent_face",
                "This capture does not look like the earlier ones. "
                "Make sure only you are in front of the camera, then try again.",
            )

    # 2. The face must not already belong to a different account.
    if bool(config["FACE_REJECT_DUPLICATE_IDENTITY"]):
        clash = _find_conflicting_owner(sample.embedding, exclude_user_id=user.id)
        if clash is not None:
            logger.warning(
                "Blocked enrolment for user_id=%s: face already enrolled to user_id=%s",
                user.id,
                clash,
            )
            raise FaceError(
                "already_registered",
                "This face is already registered to another account.",
            )

    row = FaceData(
        user_id=user.id,
        model_name=str(config["INSIGHTFACE_MODEL"]),
        det_score=sample.det_score,
        sample_index=len(staged),
        is_active=False,
    )
    row.set_embedding(sample.embedding)
    if bool(config["STORE_FACE_IMAGES"]):
        row.image_path = _store_image(image, sample)

    try:
        with transactional(f"staging a face sample for user_id={user.id}"):
            db.session.add(row)
    except Exception:
        _delete_image(row)
        raise

    logger.info(
        "Staged face sample %d/%d for user_id=%s (quality=%.2f)",
        len(staged) + 1,
        target,
        user.id,
        sample.det_score,
    )
    return progress(user), sample


def finalise_enrollment(user: User) -> int:
    """Activate the staged samples and retire the previous ones.

    One transaction: either the user ends up with exactly the new set, or with
    exactly the old one.  Returns the number of active samples afterwards.
    """
    config = current_app.config
    minimum = int(config["MIN_FACE_SAMPLES"])
    staged = _pending_query(user.id).all()

    if len(staged) < minimum:
        raise FaceError(
            "not_enough_samples",
            f"Please capture at least {minimum} samples before saving.",
        )

    previous = _active_query(user.id).all()
    now = datetime.now(timezone.utc)
    try:
        with transactional(f"finalising enrolment for user_id={user.id}"):
            for row in previous:
                _delete_image(row)
                db.session.delete(row)
            for index, row in enumerate(staged):
                row.is_active = True
                row.sample_index = index
                row.updated_at = now
    except Exception:
        raise

    get_index().invalidate()
    logger.info(
        "Face enrolment complete for user_id=%s: %d sample(s) active, %d replaced.",
        user.id,
        len(staged),
        len(previous),
    )
    return len(staged)


def delete_face_data(user: User) -> int:
    """Remove **all** of a user's biometric data. Returns rows removed."""
    rows = FaceData.query.filter(FaceData.user_id == user.id).all()
    if not rows:
        return 0
    try:
        with transactional(f"deleting face data for user_id={user.id}"):
            for row in rows:
                _delete_image(row, strict=True)
                db.session.delete(row)
    except Exception:
        raise

    get_index().invalidate()
    logger.info("Deleted %d face record(s) for user_id=%s", len(rows), user.id)
    return len(rows)


# ---------------------------------------------------------------------- #
# Identification                                                         #
# ---------------------------------------------------------------------- #
def identify(probes: list[np.ndarray] | np.ndarray) -> MatchResult:
    """Decide which enrolled user (if any) the probe embedding(s) belong to.

    The search is over **every** enrolled user -- the caller never supplies a
    username, which is what stops "claim a username, then only compare against
    that account" (requirement 17).

    Two conditions must both hold:

    1. the best distance is at or below ``FACE_DISTANCE_THRESHOLD``;
    2. the best distance beats the best distance of any *other* user by at
       least ``FACE_MATCH_MARGIN``.

    Condition 2 is what makes siblings and look-alikes fail closed instead of
    silently authenticating as the wrong person.
    """
    config = current_app.config
    threshold = float(config["FACE_DISTANCE_THRESHOLD"])
    margin = float(config["FACE_MATCH_MARGIN"])

    if isinstance(probes, np.ndarray) and probes.ndim == 1:
        probes = [probes]
    probe_list = [np.asarray(p, dtype=np.float32).ravel() for p in probes]
    if not probe_list:
        return MatchResult(False, None, None, None, "no_match")

    index = get_index()
    best_per_user: dict[int, float] = {}
    for probe in probe_list:
        for candidate in index.search(probe, top_k=10):
            current = best_per_user.get(candidate.user_id)
            if current is None or candidate.distance < current:
                best_per_user[candidate.user_id] = candidate.distance

    if not best_per_user:
        return MatchResult(False, None, None, None, "no_enrolled_faces")

    ranked = sorted(best_per_user.items(), key=lambda item: item[1])
    best_user_id, best_distance = ranked[0]
    runner_up = ranked[1][1] if len(ranked) > 1 else None

    if best_distance > threshold:
        return MatchResult(False, None, best_distance, runner_up, "no_match")

    if runner_up is not None and (runner_up - best_distance) < margin:
        logger.warning(
            "Ambiguous face match rejected: best=%.4f runner_up=%.4f margin=%.4f",
            best_distance,
            runner_up,
            margin,
        )
        return MatchResult(False, None, best_distance, runner_up, "ambiguous")

    # The account must still exist and still be enabled.
    user = db.session.get(User, best_user_id)
    if user is None:
        return MatchResult(False, None, best_distance, runner_up, "no_match")
    if not user.is_active:
        return MatchResult(
            False, best_user_id, best_distance, runner_up, "inactive_account"
        )

    return MatchResult(True, best_user_id, best_distance, runner_up, "matched")


def verify_against_user(user: User, probe: np.ndarray) -> tuple[bool, float | None]:
    """1:1 check -- does *probe* belong to *user*?

    Used for profile confirmation and school verification/check-in. It is
    **not** how anonymous face login works; see :func:`identify`.
    """
    service = get_face_service(current_app.config)
    threshold = float(current_app.config["FACE_DISTANCE_THRESHOLD"])
    best: float | None = None
    for row in _active_query(user.id).all():
        try:
            distance = service.cosine_distance(probe, row.get_embedding())
        except ValueError:
            continue
        if best is None or distance < best:
            best = distance
    if best is None:
        return False, None
    return best <= threshold, best


def _find_conflicting_owner(
    embedding: np.ndarray, *, exclude_user_id: int
) -> int | None:
    """Return the id of another user whose enrolled face matches *embedding*."""
    threshold = float(current_app.config["FACE_DISTANCE_THRESHOLD"])
    for candidate in get_index().search(embedding, top_k=5):
        if candidate.user_id == exclude_user_id:
            continue
        if candidate.distance <= threshold:
            return candidate.user_id
    return None


# ---------------------------------------------------------------------- #
# Optional raw-image storage                                             #
# ---------------------------------------------------------------------- #
def _upload_dir() -> Path:
    path = Path(current_app.config["UPLOAD_FOLDER"])
    path.mkdir(parents=True, exist_ok=True)
    return path


def _store_image(image: np.ndarray, sample: FaceSample) -> str | None:
    """Write the face crop to disk with an unguessable name.

    Only called when ``STORE_FACE_IMAGES=true``.  The folder is outside
    ``static/``, so there is no URL that can reach these files; they are never
    served, only used for manual audit.
    """
    import cv2

    try:
        height, width = image.shape[:2]
        pad = 0.2
        x1, y1, x2, y2 = sample.bbox
        bw, bh = x2 - x1, y2 - y1
        x1 = max(int(x1 - bw * pad), 0)
        y1 = max(int(y1 - bh * pad), 0)
        x2 = min(int(x2 + bw * pad), width)
        y2 = min(int(y2 + bh * pad), height)
        crop = image[y1:y2, x1:x2]
        if crop.size == 0:
            return None
        name = f"{datetime.now(timezone.utc):%Y%m%d}_{secrets.token_hex(16)}.jpg"
        cv2.imwrite(
            str(_upload_dir() / name), crop, [int(cv2.IMWRITE_JPEG_QUALITY), 90]
        )
        return name
    except Exception:  # pragma: no cover - disk failure must not block login
        logger.exception("Could not write a face crop; continuing without it.")
        return None


def _delete_image(row: FaceData, *, strict: bool = False) -> None:
    """Remove the crop belonging to *row*, if there is one."""
    if not row.image_path:
        return
    try:
        target = _upload_dir() / os.path.basename(row.image_path)
        if strict:
            target.unlink(missing_ok=True)
        elif target.is_file():
            target.unlink()
    except OSError:  # pragma: no cover - best effort
        if strict:
            raise
        logger.warning("Could not delete face crop %s", row.image_path)


def purge_expired_images() -> int:
    """Delete crops older than ``FACE_IMAGE_RETENTION_DAYS``.

    Wired to the ``flask purge-face-images`` command; schedule it with Task
    Scheduler or cron if you enable image storage.
    """
    days = int(current_app.config["FACE_IMAGE_RETENTION_DAYS"])
    if days <= 0:
        return 0
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    removed = 0
    for row in FaceData.query.filter(FaceData.image_path.isnot(None)).all():
        created = row.created_at
        if created is None:
            continue
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        if created < cutoff:
            _delete_image(row, strict=True)
            row.image_path = None
            removed += 1
    if removed:
        db.session.commit()
        logger.info("Purged %d expired face crop(s).", removed)
    return removed


__all__ = [
    "Candidate",
    "EnrollmentProgress",
    "MatchResult",
    "add_sample",
    "cancel_enrollment",
    "delete_face_data",
    "finalise_enrollment",
    "identify",
    "progress",
    "purge_expired_images",
    "start_enrollment",
    "verify_against_user",
]
