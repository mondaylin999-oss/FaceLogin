-- ===========================================================================
--  FaceLogin -- upgrade an EXISTING face_login database in place
--
--  Run this if your database already has these tables:
--
--      users       (id, username, password_hash, created_at)
--      face_data   (id, user_id, face_encoding, created_at)
--      login_logs  (id, user_id, login_time, login_method)
--
--  It ADDS the new columns, indexes and constraints this version needs.
--  It does NOT drop a table, does NOT drop a column, and does NOT delete a
--  single row. Every existing account, embedding and log entry survives.
--
--  How to run it in pgAdmin 4
--  --------------------------
--   1. Select the face_login database -> Tools -> Query Tool
--   2. File -> Open -> database/migrate_existing.sql -> F5
--
--  Or:  psql -U postgres -d face_login -f database/migrate_existing.sql
--
--  Safe to run more than once: every statement is guarded.
--
--  Back up first anyway -- it takes ten seconds:
--      pg_dump -U postgres face_login > face_login_backup.sql
-- ===========================================================================

BEGIN;

-- ---------------------------------------------------------------------------
-- 1. users
-- ---------------------------------------------------------------------------
ALTER TABLE users ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ;
ALTER TABLE users ADD COLUMN IF NOT EXISTS is_active  BOOLEAN;
ALTER TABLE users ADD COLUMN IF NOT EXISTS failed_login_attempts INTEGER;
ALTER TABLE users ADD COLUMN IF NOT EXISTS locked_until TIMESTAMPTZ;

UPDATE users SET updated_at = COALESCE(updated_at, created_at, NOW()) WHERE updated_at IS NULL;
UPDATE users SET is_active  = TRUE WHERE is_active IS NULL;
UPDATE users SET failed_login_attempts = 0 WHERE failed_login_attempts IS NULL;

ALTER TABLE users ALTER COLUMN updated_at SET DEFAULT NOW();
ALTER TABLE users ALTER COLUMN updated_at SET NOT NULL;
ALTER TABLE users ALTER COLUMN is_active  SET DEFAULT TRUE;
ALTER TABLE users ALTER COLUMN is_active  SET NOT NULL;
ALTER TABLE users ALTER COLUMN failed_login_attempts SET DEFAULT 0;
ALTER TABLE users ALTER COLUMN failed_login_attempts SET NOT NULL;

CREATE INDEX IF NOT EXISTS ix_users_username ON users (username);

-- The case-insensitive unique index can only be created if no two existing
-- usernames differ only by case. The DO block reports the clash instead of
-- failing the whole migration with a bare error.
DO $$
DECLARE
    clash TEXT;
BEGIN
    SELECT string_agg(username, ', ')
      INTO clash
      FROM (SELECT LOWER(username) AS username FROM users GROUP BY LOWER(username) HAVING COUNT(*) > 1) AS d;

    IF clash IS NULL THEN
        CREATE UNIQUE INDEX IF NOT EXISTS ix_users_username_lower ON users (LOWER(username));
    ELSE
        RAISE WARNING
            'Skipped ix_users_username_lower: these usernames differ only by letter case: %. '
            'Rename or remove the duplicates, then run: '
            'CREATE UNIQUE INDEX ix_users_username_lower ON users (LOWER(username));', clash;
    END IF;
END $$;


-- ---------------------------------------------------------------------------
-- 2. face_data
-- ---------------------------------------------------------------------------
ALTER TABLE face_data ADD COLUMN IF NOT EXISTS embedding_dim INTEGER;
ALTER TABLE face_data ADD COLUMN IF NOT EXISTS model_name    VARCHAR(64);
ALTER TABLE face_data ADD COLUMN IF NOT EXISTS det_score     DOUBLE PRECISION;
ALTER TABLE face_data ADD COLUMN IF NOT EXISTS sample_index  INTEGER;
ALTER TABLE face_data ADD COLUMN IF NOT EXISTS is_active     BOOLEAN;
ALTER TABLE face_data ADD COLUMN IF NOT EXISTS image_path    VARCHAR(255);
ALTER TABLE face_data ADD COLUMN IF NOT EXISTS updated_at    TIMESTAMPTZ;

-- Backfill. Existing rows were enrolled with buffalo_l at 512 dimensions and
-- are, by definition, the user's live profile -- so they become active.
UPDATE face_data SET embedding_dim = COALESCE(embedding_dim, 512)          WHERE embedding_dim IS NULL;
UPDATE face_data SET model_name    = COALESCE(model_name, 'buffalo_l')     WHERE model_name    IS NULL;
UPDATE face_data SET sample_index  = COALESCE(sample_index, 0)             WHERE sample_index  IS NULL;
UPDATE face_data SET is_active     = TRUE                                  WHERE is_active     IS NULL;
UPDATE face_data SET updated_at    = COALESCE(updated_at, created_at, NOW()) WHERE updated_at  IS NULL;

ALTER TABLE face_data ALTER COLUMN embedding_dim SET DEFAULT 512;
ALTER TABLE face_data ALTER COLUMN embedding_dim SET NOT NULL;
ALTER TABLE face_data ALTER COLUMN model_name    SET DEFAULT 'buffalo_l';
ALTER TABLE face_data ALTER COLUMN model_name    SET NOT NULL;
ALTER TABLE face_data ALTER COLUMN sample_index  SET DEFAULT 0;
ALTER TABLE face_data ALTER COLUMN sample_index  SET NOT NULL;
ALTER TABLE face_data ALTER COLUMN is_active     SET DEFAULT TRUE;
ALTER TABLE face_data ALTER COLUMN is_active     SET NOT NULL;
ALTER TABLE face_data ALTER COLUMN updated_at    SET DEFAULT NOW();
ALTER TABLE face_data ALTER COLUMN updated_at    SET NOT NULL;

CREATE INDEX IF NOT EXISTS ix_face_data_user_id     ON face_data (user_id);
CREATE INDEX IF NOT EXISTS ix_face_data_user_active ON face_data (user_id, is_active);
CREATE INDEX IF NOT EXISTS ix_face_data_updated_at  ON face_data (updated_at);


-- ---------------------------------------------------------------------------
-- 3. login_logs
-- ---------------------------------------------------------------------------
ALTER TABLE login_logs ADD COLUMN IF NOT EXISTS success    BOOLEAN;
ALTER TABLE login_logs ADD COLUMN IF NOT EXISTS ip_address VARCHAR(64);
ALTER TABLE login_logs ADD COLUMN IF NOT EXISTS user_agent VARCHAR(255);
ALTER TABLE login_logs ADD COLUMN IF NOT EXISTS detail     VARCHAR(120);

-- Older rows only recorded successful sign-ins.
UPDATE login_logs SET success = TRUE WHERE success IS NULL;
ALTER TABLE login_logs ALTER COLUMN success SET DEFAULT TRUE;
ALTER TABLE login_logs ALTER COLUMN success SET NOT NULL;

-- A failed attempt for an unknown identity has no user_id.
ALTER TABLE login_logs ALTER COLUMN user_id DROP NOT NULL;

-- Normalise any legacy method spellings before adding the CHECK constraint.
UPDATE login_logs SET login_method = LOWER(TRIM(login_method));
UPDATE login_logs SET login_method = 'face'     WHERE login_method IN ('facial', 'face_recognition', 'biometric');
UPDATE login_logs SET login_method = 'password' WHERE login_method IN ('pwd', 'pass', 'manual', 'form');

DO $$
DECLARE
    bad_values TEXT;
BEGIN
    SELECT string_agg(DISTINCT login_method, ', ')
      INTO bad_values
      FROM login_logs
     WHERE login_method NOT IN ('face', 'password', 'passkey');

    IF bad_values IS NULL THEN
        ALTER TABLE login_logs DROP CONSTRAINT IF EXISTS ck_login_logs_method;
        ALTER TABLE login_logs
            ADD CONSTRAINT ck_login_logs_method
            CHECK (login_method IN ('face', 'password', 'passkey'));
    ELSE
        RAISE WARNING
            'Skipped ck_login_logs_method: login_logs still contains these methods: %. '
            'Map them to face/password, then add the constraint by hand.', bad_values;
    END IF;
END $$;

-- ---------------------------------------------------------------------------
-- 4. WebAuthn passkeys
-- ---------------------------------------------------------------------------
ALTER TABLE users ADD COLUMN IF NOT EXISTS webauthn_user_handle BYTEA;
CREATE UNIQUE INDEX IF NOT EXISTS ux_users_webauthn_user_handle
    ON users (webauthn_user_handle) WHERE webauthn_user_handle IS NOT NULL;

CREATE TABLE IF NOT EXISTS passkey_credentials (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    credential_id BYTEA NOT NULL UNIQUE,
    public_key BYTEA NOT NULL,
    sign_count BIGINT NOT NULL DEFAULT 0,
    rp_id VARCHAR(255) NOT NULL,
    name VARCHAR(80) NOT NULL DEFAULT 'Passkey',
    transports VARCHAR(255),
    device_type VARCHAR(32),
    backed_up BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_used_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_passkey_credentials_user_id ON passkey_credentials (user_id);
CREATE INDEX IF NOT EXISTS ix_passkey_credentials_rp_id ON passkey_credentials (rp_id);
CREATE INDEX IF NOT EXISTS ix_passkey_credentials_user_rp ON passkey_credentials (user_id, rp_id);

-- ---------------------------------------------------------------------------
-- 5. Revocable active sessions
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS session_records (
    id BIGSERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash VARCHAR(64) NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_activity_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ip_address VARCHAR(64),
    user_agent VARCHAR(255),
    is_revoked BOOLEAN NOT NULL DEFAULT FALSE,
    revoked_at TIMESTAMPTZ,
    revocation_reason VARCHAR(80)
);
CREATE INDEX IF NOT EXISTS ix_session_records_user_id ON session_records (user_id);
CREATE INDEX IF NOT EXISTS ix_session_records_token_hash ON session_records (token_hash);
CREATE INDEX IF NOT EXISTS ix_session_records_last_activity_at ON session_records (last_activity_at);
CREATE INDEX IF NOT EXISTS ix_session_records_is_revoked ON session_records (is_revoked);
CREATE INDEX IF NOT EXISTS ix_session_records_user_active ON session_records (user_id, is_revoked);

-- ---------------------------------------------------------------------------
-- 6. Security-event audit trail
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS security_events (
    id SERIAL PRIMARY KEY,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    event_type VARCHAR(50) NOT NULL,
    details VARCHAR(255),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ip_address VARCHAR(64),
    user_agent VARCHAR(255)
);
CREATE INDEX IF NOT EXISTS ix_security_events_user_id ON security_events (user_id);
CREATE INDEX IF NOT EXISTS ix_security_events_event_type ON security_events (event_type);
CREATE INDEX IF NOT EXISTS ix_security_events_created_at ON security_events (created_at);

CREATE INDEX IF NOT EXISTS ix_login_logs_user_id    ON login_logs (user_id);
CREATE INDEX IF NOT EXISTS ix_login_logs_login_time ON login_logs (login_time);
CREATE INDEX IF NOT EXISTS ix_login_logs_user_time  ON login_logs (user_id, login_time);


-- ---------------------------------------------------------------------------
-- 7. Foreign keys -- make deletion cascade
--
--    The original schema very likely declared plain foreign keys with no
--    ON DELETE action, which means deleting a user would fail (or, worse,
--    leave orphaned biometric rows behind). These blocks find whatever the
--    existing constraints are called, drop them, and recreate them with
--    ON DELETE CASCADE.
-- ---------------------------------------------------------------------------
DO $$
DECLARE
    constraint_name TEXT;
BEGIN
    FOR constraint_name IN
        SELECT con.conname
          FROM pg_constraint con
          JOIN pg_class rel ON rel.oid = con.conrelid
         WHERE con.contype = 'f' AND rel.relname = 'face_data'
    LOOP
        EXECUTE format('ALTER TABLE face_data DROP CONSTRAINT %I', constraint_name);
    END LOOP;

    ALTER TABLE face_data
        ADD CONSTRAINT fk_face_data_user
        FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE;
END $$;

DO $$
DECLARE
    constraint_name TEXT;
BEGIN
    FOR constraint_name IN
        SELECT con.conname
          FROM pg_constraint con
          JOIN pg_class rel ON rel.oid = con.conrelid
         WHERE con.contype = 'f' AND rel.relname = 'login_logs'
    LOOP
        EXECUTE format('ALTER TABLE login_logs DROP CONSTRAINT %I', constraint_name);
    END LOOP;

    ALTER TABLE login_logs
        ADD CONSTRAINT fk_login_logs_user
        FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE;
END $$;

-- ---------------------------------------------------------------------------
-- School roster and lesson attendance (safe to run more than once)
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
ALTER TABLE students ADD COLUMN IF NOT EXISTS biometric_opted_out BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE students ADD COLUMN IF NOT EXISTS biometric_opted_out_at TIMESTAMPTZ;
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
ALTER TABLE attendance_records DROP CONSTRAINT IF EXISTS ck_attendance_status;
ALTER TABLE attendance_records ADD CONSTRAINT ck_attendance_status
    CHECK (status IN ('present', 'late', 'absent', 'excused', 'needs_review'));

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

-- Earlier app versions wrote a student's own face scan as final present.
-- Reclassify only identifiable scan-origin rows and leave an explicit trace.
INSERT INTO attendance_corrections
    (attendance_record_id, previous_status, new_status, reason)
SELECT ar.id, 'present', 'needs_review',
       'System migration: student face check-in needs teacher review.'
FROM attendance_records ar
JOIN students s ON s.id = ar.student_id
JOIN attendance_windows w ON w.lesson_id = ar.lesson_id
WHERE ar.status = 'present' AND ar.recorded_by_user_id = s.user_id;
UPDATE attendance_records ar
SET status = 'needs_review'
FROM students s, attendance_windows w
WHERE s.id = ar.student_id AND w.lesson_id = ar.lesson_id
  AND ar.status = 'present' AND ar.recorded_by_user_id = s.user_id;

COMMIT;

-- ---------------------------------------------------------------------------
-- Verification
-- ---------------------------------------------------------------------------
SELECT table_name, column_name, data_type, is_nullable
FROM information_schema.columns
WHERE table_schema = 'public'
  AND table_name IN ('users', 'face_data', 'login_logs', 'passkey_credentials', 'session_records', 'security_events', 'students', 'teachers', 'school_classes', 'class_enrollments', 'scheduled_lessons', 'attendance_records', 'school_face_verifications', 'attendance_windows', 'attendance_corrections')
ORDER BY table_name, ordinal_position;

SELECT 'users' AS table_name, COUNT(*) AS rows FROM users
UNION ALL SELECT 'face_data',  COUNT(*) FROM face_data
UNION ALL SELECT 'login_logs', COUNT(*) FROM login_logs
UNION ALL SELECT 'passkey_credentials', COUNT(*) FROM passkey_credentials
UNION ALL SELECT 'session_records', COUNT(*) FROM session_records
UNION ALL SELECT 'security_events', COUNT(*) FROM security_events
UNION ALL SELECT 'students', COUNT(*) FROM students
UNION ALL SELECT 'teachers', COUNT(*) FROM teachers
UNION ALL SELECT 'school_classes', COUNT(*) FROM school_classes
UNION ALL SELECT 'class_enrollments', COUNT(*) FROM class_enrollments
UNION ALL SELECT 'scheduled_lessons', COUNT(*) FROM scheduled_lessons
UNION ALL SELECT 'attendance_records', COUNT(*) FROM attendance_records
UNION ALL SELECT 'school_face_verifications', COUNT(*) FROM school_face_verifications
UNION ALL SELECT 'attendance_windows', COUNT(*) FROM attendance_windows
UNION ALL SELECT 'attendance_corrections', COUNT(*) FROM attendance_corrections;
