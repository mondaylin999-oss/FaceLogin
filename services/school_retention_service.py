"""Conservative cleanup of school-linked face samples past policy age."""

from __future__ import annotations

from models.face_data import FaceData
from extensions import db
from models.school import Student
from models.user import User
from services import identity_service, school_face_service, school_policy_service


def expired_school_face_user_ids() -> list[int]:
    cutoff = school_policy_service.retention_cutoff()
    if cutoff is None:
        raise ValueError("A valid school biometric retention period is required")
    candidates: list[int] = []
    for student in Student.query.filter(Student.user_id.isnot(None)).all():
        faces = FaceData.query.filter_by(user_id=student.user_id).all()
        if student.biometric_opted_out:
            # Retry failed opt-out cleanup, but preserve any later personal
            # profile the student deliberately enrolled outside school use.
            if (
                student.biometric_opted_out_at
                and faces
                and all(
                    school_policy_service.as_utc(face.created_at)
                    <= school_policy_service.as_utc(student.biometric_opted_out_at)
                    for face in faces
                )
            ):
                candidates.append(student.user_id)
            continue
        verification = school_face_service.latest_verification(student.id)
        if (
            verification is None
            or verification.user_id != student.user_id
            or school_policy_service.as_utc(verification.verified_at) > cutoff
        ):
            continue
        if faces and all(
            school_policy_service.as_utc(face.created_at) <= cutoff for face in faces
        ):
            candidates.append(student.user_id)
    return candidates


def purge_expired_school_faces() -> tuple[int, int]:
    users = expired_school_face_user_ids()
    removed = 0
    for user_id in users:
        user = db.session.get(User, user_id)
        if user is not None:
            removed += identity_service.delete_face_data(user)
    return len(users), removed
