-- ===========================================================================
--  FaceLogin -- PostgreSQL schema (fresh install)
--
--  Use this when you are starting from an EMPTY database. If you already have
--  the older face_login database with users / face_data / login_logs, run
--  database/migrate_existing.sql instead -- it upgrades in place and keeps
--  every row.
--
--  How to run it in pgAdmin 4
--  --------------------------
--   1. Right-click "Databases" -> Create -> Database...  name: face_login
--   2. Select the new database, then Tools -> Query Tool
--   3. File -> Open, choose this file, then press F5.
--
--  Or from the command line (psql):
--      psql -U postgres -c "CREATE DATABASE face_login;"
--      psql -U postgres -d face_login -f database/schema.sql
--
--  Everything below is idempotent: running it twice is harmless.
-- ===========================================================================

BEGIN;

-- ---------------------------------------------------------------------------
-- 1. users -- one row per account
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    id            SERIAL       PRIMARY KEY,
    username      VARCHAR(64)  NOT NULL UNIQUE,
    -- A Werkzeug PBKDF2-SHA256 hash. NEVER a plaintext password.
    password_hash VARCHAR(255) NOT NULL,
    created_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    is_active     BOOLEAN      NOT NULL DEFAULT TRUE,
    failed_login_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until  TIMESTAMPTZ
);

COMMENT ON TABLE  users               IS 'FaceLogin accounts.';
COMMENT ON COLUMN users.password_hash IS 'PBKDF2-SHA256 hash produced by Werkzeug. Never a plaintext password.';
COMMENT ON COLUMN users.is_active     IS 'FALSE disables sign-in by face and by password, without deleting history.';

-- Lookups are by username on every single sign-in.
CREATE INDEX IF NOT EXISTS ix_users_username ON users (username);
-- ...and "Alice" must not be able to register alongside "alice".
CREATE UNIQUE INDEX IF NOT EXISTS ix_users_username_lower ON users (LOWER(username));

ALTER TABLE users ADD COLUMN IF NOT EXISTS webauthn_user_handle BYTEA;
CREATE UNIQUE INDEX IF NOT EXISTS ux_users_webauthn_user_handle
    ON users (webauthn_user_handle)
    WHERE webauthn_user_handle IS NOT NULL;

CREATE TABLE IF NOT EXISTS passkey_credentials (
    id             SERIAL       PRIMARY KEY,
    user_id        INTEGER      NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    credential_id  BYTEA        NOT NULL UNIQUE,
    public_key     BYTEA        NOT NULL,
    sign_count     BIGINT       NOT NULL DEFAULT 0,
    rp_id          VARCHAR(255) NOT NULL,
    name           VARCHAR(80)  NOT NULL DEFAULT 'Passkey',
    transports     VARCHAR(255),
    device_type    VARCHAR(32),
    backed_up      BOOLEAN      NOT NULL DEFAULT FALSE,
    created_at     TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    last_used_at   TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_passkey_credentials_user_id ON passkey_credentials (user_id);
CREATE INDEX IF NOT EXISTS ix_passkey_credentials_rp_id ON passkey_credentials (rp_id);
CREATE INDEX IF NOT EXISTS ix_passkey_credentials_user_rp ON passkey_credentials (user_id, rp_id);


-- ---------------------------------------------------------------------------
-- 2. face_data -- one row per enrolled face sample
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS face_data (
    id            SERIAL      PRIMARY KEY,
    user_id       INTEGER     NOT NULL,
    -- A JSON array of 512 float32 values, L2-normalised.
    -- TEXT keeps the application portable and matches the column that already
    -- exists in older FaceLogin databases. See models/face_data.py for the
    -- possible pgvector upgrade path.
    face_encoding TEXT        NOT NULL,
    embedding_dim INTEGER     NOT NULL DEFAULT 512,
    model_name    VARCHAR(64) NOT NULL DEFAULT 'buffalo_l',
    det_score     DOUBLE PRECISION,
    sample_index  INTEGER     NOT NULL DEFAULT 0,
    -- FALSE = staged during an enrolment that has not been saved yet.
    is_active     BOOLEAN     NOT NULL DEFAULT TRUE,
    -- Only used when STORE_FACE_IMAGES=true; a random filename under
    -- uploads/faces/, which is outside static/ and never served.
    image_path    VARCHAR(255),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT fk_face_data_user
        FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
);

COMMENT ON TABLE  face_data               IS 'Biometric face embeddings. Sensitive personal data.';
COMMENT ON COLUMN face_data.face_encoding IS 'JSON array of 512 float32 values, L2-normalised. Read with json.loads, never eval.';
COMMENT ON COLUMN face_data.is_active     IS 'FALSE while an enrolment run is still in progress.';

CREATE INDEX IF NOT EXISTS ix_face_data_user_id     ON face_data (user_id);
CREATE INDEX IF NOT EXISTS ix_face_data_user_active ON face_data (user_id, is_active);
-- The face index reloads itself when this aggregate changes.
CREATE INDEX IF NOT EXISTS ix_face_data_updated_at  ON face_data (updated_at);


-- ---------------------------------------------------------------------------
-- 3. login_logs -- the audit trail
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS login_logs (
    id           SERIAL      PRIMARY KEY,
    -- NULL for a failed attempt that could not be attributed to an account.
    user_id      INTEGER,
    login_time   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    login_method VARCHAR(20) NOT NULL,
    success      BOOLEAN     NOT NULL DEFAULT TRUE,
    ip_address   VARCHAR(64),
    user_agent   VARCHAR(255),
    detail       VARCHAR(120),

    CONSTRAINT fk_login_logs_user
        FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
    CONSTRAINT ck_login_logs_method
        CHECK (login_method IN ('face', 'password', 'passkey'))
);

COMMENT ON TABLE  login_logs        IS 'One row per authentication attempt. Contains no credentials and no biometric data.';
COMMENT ON COLUMN login_logs.detail IS 'Short non-sensitive failure reason, e.g. no_match. Never a password.';

CREATE INDEX IF NOT EXISTS ix_login_logs_user_id    ON login_logs (user_id);
CREATE INDEX IF NOT EXISTS ix_login_logs_login_time ON login_logs (login_time);
CREATE INDEX IF NOT EXISTS ix_login_logs_user_time  ON login_logs (user_id, login_time);

-- ---------------------------------------------------------------------------
-- 4. session_records -- revocable active browser sessions
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS session_records (
    id                BIGSERIAL    PRIMARY KEY,
    user_id           INTEGER      NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash        VARCHAR(64)  NOT NULL UNIQUE,
    created_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    last_activity_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    ip_address        VARCHAR(64),
    user_agent        VARCHAR(255),
    is_revoked        BOOLEAN      NOT NULL DEFAULT FALSE,
    revoked_at        TIMESTAMPTZ,
    revocation_reason VARCHAR(80)
);

COMMENT ON TABLE session_records IS 'Revocable login sessions; token_hash is SHA-256, never the browser token.';
CREATE INDEX IF NOT EXISTS ix_session_records_user_id ON session_records (user_id);
CREATE INDEX IF NOT EXISTS ix_session_records_token_hash ON session_records (token_hash);
CREATE INDEX IF NOT EXISTS ix_session_records_last_activity_at ON session_records (last_activity_at);
CREATE INDEX IF NOT EXISTS ix_session_records_is_revoked ON session_records (is_revoked);
CREATE INDEX IF NOT EXISTS ix_session_records_user_active ON session_records (user_id, is_revoked);

-- ---------------------------------------------------------------------------
-- 5. security_events -- sensitive-action audit trail
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS security_events (
    id         SERIAL       PRIMARY KEY,
    user_id    INTEGER      REFERENCES users(id) ON DELETE CASCADE,
    event_type VARCHAR(50)  NOT NULL,
    details    VARCHAR(255),
    created_at TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    ip_address VARCHAR(64),
    user_agent VARCHAR(255)
);

COMMENT ON TABLE security_events IS 'Coarse-grained audit trail for authentication and account-security actions.';
CREATE INDEX IF NOT EXISTS ix_security_events_user_id ON security_events (user_id);
CREATE INDEX IF NOT EXISTS ix_security_events_event_type ON security_events (event_type);
CREATE INDEX IF NOT EXISTS ix_security_events_created_at ON security_events (created_at);

-- ---------------------------------------------------------------------------
-- School roster and lesson attendance (separate from authentication logs)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS students (
    id SERIAL PRIMARY KEY,
    student_number VARCHAR(64) NOT NULL UNIQUE,
    display_name VARCHAR(120) NOT NULL,
    user_id INTEGER UNIQUE REFERENCES users(id) ON DELETE SET NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    biometric_opted_out BOOLEAN NOT NULL DEFAULT FALSE,
    biometric_opted_out_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS teachers (
    id SERIAL PRIMARY KEY,
    employee_number VARCHAR(64) NOT NULL UNIQUE,
    display_name VARCHAR(120) NOT NULL,
    user_id INTEGER UNIQUE REFERENCES users(id) ON DELETE SET NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS school_classes (
    id SERIAL PRIMARY KEY,
    code VARCHAR(32) NOT NULL,
    title VARCHAR(120) NOT NULL,
    term VARCHAR(64) NOT NULL,
    teacher_id INTEGER NOT NULL REFERENCES teachers(id),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    CONSTRAINT uq_class_code_term UNIQUE (code, term)
);
CREATE INDEX IF NOT EXISTS ix_school_classes_teacher_id ON school_classes(teacher_id);
CREATE TABLE IF NOT EXISTS class_enrollments (
    id SERIAL PRIMARY KEY,
    class_id INTEGER NOT NULL REFERENCES school_classes(id),
    student_id INTEGER NOT NULL REFERENCES students(id),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    enrolled_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_enrollment_student_class UNIQUE (student_id, class_id)
);
CREATE INDEX IF NOT EXISTS ix_class_enrollments_class_id ON class_enrollments(class_id);
CREATE INDEX IF NOT EXISTS ix_class_enrollments_student_id ON class_enrollments(student_id);
CREATE TABLE IF NOT EXISTS scheduled_lessons (
    id SERIAL PRIMARY KEY,
    class_id INTEGER NOT NULL REFERENCES school_classes(id),
    starts_at TIMESTAMPTZ NOT NULL,
    ends_at TIMESTAMPTZ NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'scheduled',
    CONSTRAINT uq_lesson_id_class UNIQUE (id, class_id),
    CONSTRAINT uq_lesson_class_start UNIQUE (class_id, starts_at),
    CONSTRAINT ck_lesson_time_order CHECK (ends_at > starts_at),
    CONSTRAINT ck_lesson_status CHECK (status IN ('scheduled', 'cancelled', 'completed'))
);
CREATE INDEX IF NOT EXISTS ix_scheduled_lessons_class_id ON scheduled_lessons(class_id);
CREATE TABLE IF NOT EXISTS attendance_records (
    id SERIAL PRIMARY KEY,
    class_id INTEGER NOT NULL,
    lesson_id INTEGER NOT NULL,
    student_id INTEGER NOT NULL,
    status VARCHAR(16) NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    recorded_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    CONSTRAINT fk_attendance_lesson_class FOREIGN KEY (lesson_id, class_id)
        REFERENCES scheduled_lessons(id, class_id),
    CONSTRAINT fk_attendance_enrollment FOREIGN KEY (student_id, class_id)
        REFERENCES class_enrollments(student_id, class_id),
    CONSTRAINT uq_attendance_lesson_student UNIQUE (lesson_id, student_id),
    CONSTRAINT ck_attendance_status CHECK (status IN ('present', 'late', 'absent', 'excused', 'needs_review'))
);
CREATE INDEX IF NOT EXISTS ix_attendance_class_lesson ON attendance_records(class_id, lesson_id);

CREATE TABLE IF NOT EXISTS school_face_verifications (
    id SERIAL PRIMARY KEY,
    student_id INTEGER NOT NULL REFERENCES students(id),
    teacher_id INTEGER NOT NULL REFERENCES teachers(id),
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    profile_digest VARCHAR(64) NOT NULL,
    verified_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_school_face_verifications_student_id ON school_face_verifications(student_id);
CREATE INDEX IF NOT EXISTS ix_school_face_verifications_teacher_id ON school_face_verifications(teacher_id);

CREATE TABLE IF NOT EXISTS attendance_windows (
    id SERIAL PRIMARY KEY,
    lesson_id INTEGER NOT NULL UNIQUE REFERENCES scheduled_lessons(id),
    opened_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    opens_at TIMESTAMPTZ NOT NULL,
    closes_at TIMESTAMPTZ NOT NULL,
    closed_at TIMESTAMPTZ,
    CONSTRAINT ck_attendance_window_order CHECK (closes_at > opens_at)
);

CREATE TABLE IF NOT EXISTS attendance_corrections (
    id SERIAL PRIMARY KEY,
    attendance_record_id INTEGER NOT NULL REFERENCES attendance_records(id),
    teacher_id INTEGER REFERENCES teachers(id),
    actor_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    previous_status VARCHAR(16),
    new_status VARCHAR(16) NOT NULL,
    reason VARCHAR(500) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_attendance_correction_status CHECK (new_status IN ('present', 'late', 'absent', 'excused', 'needs_review')),
    CONSTRAINT ck_attendance_correction_reason CHECK (length(trim(reason)) >= 10)
);
CREATE INDEX IF NOT EXISTS ix_attendance_corrections_attendance_record_id ON attendance_corrections(attendance_record_id);
CREATE INDEX IF NOT EXISTS ix_attendance_corrections_teacher_id ON attendance_corrections(teacher_id);

COMMIT;

-- ---------------------------------------------------------------------------
-- Verification -- the output should include the authentication and school tables.
-- ---------------------------------------------------------------------------
SELECT table_name
FROM information_schema.tables
WHERE table_schema = 'public'
  AND table_name IN ('users', 'face_data', 'login_logs', 'passkey_credentials', 'session_records', 'security_events', 'students', 'teachers', 'school_classes', 'class_enrollments', 'scheduled_lessons', 'attendance_records', 'school_face_verifications', 'attendance_windows', 'attendance_corrections')
ORDER BY table_name;

SELECT tablename, indexname
FROM pg_indexes
WHERE schemaname = 'public'
  AND tablename IN ('users', 'face_data', 'login_logs', 'passkey_credentials', 'session_records', 'security_events', 'students', 'teachers', 'school_classes', 'class_enrollments', 'scheduled_lessons', 'attendance_records', 'school_face_verifications', 'attendance_windows', 'attendance_corrections')
ORDER BY tablename, indexname;
