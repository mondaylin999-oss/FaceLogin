"""Roster-scoped staff authorization and profile-version verification."""

from __future__ import annotations

import hashlib
import hmac

from extensions import db
from models.face_data import FaceData
from models.school import (
    ClassEnrollment,
    SchoolClass,
    SchoolFaceVerification,
    Student,
    Teacher,
)
from models.user import User
from services import school_policy_service
from utils.transactions import transactional


def teacher_for_user(user: User) -> Teacher | None:
    return Teacher.query.filter_by(user_id=user.id, is_active=True).one_or_none()


def student_for_teacher(teacher: Teacher, student_id: int) -> Student | None:
    """Return only an active student on this teacher's active roster."""
    return (
        Student.query.join(ClassEnrollment, ClassEnrollment.student_id == Student.id)
        .join(SchoolClass, SchoolClass.id == ClassEnrollment.class_id)
        .filter(
            Student.id == student_id,
            Student.is_active.is_(True),
            ClassEnrollment.is_active.is_(True),
            SchoolClass.is_active.is_(True),
            SchoolClass.teacher_id == teacher.id,
        )
        .first()
    )


def linked_user(student: Student) -> User | None:
    if student.user_id is None:
        return None
    user = db.session.get(User, student.user_id)
    return user if user is not None and user.is_active else None


def profile_digest(user_id: int) -> str | None:
    """Fingerprint the active *row IDs*, never the biometric vectors."""
    ids = [
        str(row_id)
        for (row_id,) in db.session.query(FaceData.id)
        .filter(FaceData.user_id == user_id, FaceData.is_active.is_(True))
        .order_by(FaceData.id)
        .all()
    ]
    if not ids:
        return None
    return hashlib.sha256(",".join(ids).encode("ascii")).hexdigest()


def latest_verification(student_id: int) -> SchoolFaceVerification | None:
    return (
        SchoolFaceVerification.query.filter_by(student_id=student_id)
        .order_by(
            SchoolFaceVerification.verified_at.desc(),
            SchoolFaceVerification.id.desc(),
        )
        .first()
    )


def is_school_face_verified(student: Student) -> bool:
    """A self-replaced or deleted face can never inherit staff approval."""
    if student.biometric_opted_out or not school_policy_service.policy_ready():
        return False
    user = linked_user(student)
    if user is None:
        return False
    verification = latest_verification(student.id)
    digest = profile_digest(user.id)
    cutoff = school_policy_service.retention_cutoff()
    return bool(
        verification is not None
        and cutoff is not None
        and school_policy_service.as_utc(verification.verified_at) >= cutoff
        and digest is not None
        and verification.user_id == user.id
        and hmac.compare_digest(verification.profile_digest, digest)
    )


def record_verification(
    teacher: Teacher, student_id: int, expected_digest: str
) -> SchoolFaceVerification | None:
    """Append approval only while the same account and face rows remain active."""
    student = student_for_teacher(teacher, student_id)
    if (
        student is None
        or student.biometric_opted_out
        or not school_policy_service.policy_ready()
    ):
        return None
    user = linked_user(student) if student is not None else None
    if user is None:
        return None
    digest = profile_digest(user.id)
    if digest is None or not hmac.compare_digest(digest, expected_digest):
        return None
    verification = SchoolFaceVerification(
        student_id=student.id,
        teacher_id=teacher.id,
        user_id=user.id,
        profile_digest=digest,
    )
    with transactional("recording staff face verification"):
        db.session.add(verification)
    return verification
