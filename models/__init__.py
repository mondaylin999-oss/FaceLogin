"""SQLAlchemy models for FaceLogin.

Importing this package registers every model with the shared ``db`` metadata,
which is what makes ``db.create_all()`` and Alembic autogeneration see them.
"""

from extensions import db
from models.face_data import FaceData
from models.login_log import LoginLog, LoginMethod
from models.passkey_credential import PasskeyCredential
from models.security_event import SecurityEvent
from models.session_record import SessionRecord
from models.school import (
    AttendanceRecord,
    AttendanceCorrection,
    AttendanceWindow,
    ClassEnrollment,
    ScheduledLesson,
    SchoolClass,
    SchoolFaceVerification,
    Student,
    Teacher,
)
from models.user import User

__all__ = [
    "db",
    "User",
    "FaceData",
    "PasskeyCredential",
    "SessionRecord",
    "LoginLog",
    "LoginMethod",
    "SecurityEvent",
    "Student",
    "Teacher",
    "SchoolClass",
    "ClassEnrollment",
    "ScheduledLesson",
    "AttendanceRecord",
    "AttendanceCorrection",
    "AttendanceWindow",
    "SchoolFaceVerification",
]
