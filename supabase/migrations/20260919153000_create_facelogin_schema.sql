-- FaceLogin production schema for Supabase.
-- This migration is intentionally idempotent so an empty or partially
-- initialized project can be brought to the expected shape safely.

CREATE TABLE IF NOT EXISTS public.users (
    id            SERIAL       PRIMARY KEY,
    username      VARCHAR(64)  NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    created_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    is_active     BOOLEAN      NOT NULL DEFAULT TRUE
);

COMMENT ON TABLE  public.users               IS 'FaceLogin accounts.';
COMMENT ON COLUMN public.users.password_hash IS 'PBKDF2-SHA256 hash produced by Werkzeug. Never a plaintext password.';
COMMENT ON COLUMN public.users.is_active     IS 'FALSE disables sign-in by face and by password, without deleting history.';

CREATE INDEX IF NOT EXISTS ix_users_username ON public.users (username);
CREATE UNIQUE INDEX IF NOT EXISTS ix_users_username_lower ON public.users (LOWER(username));

CREATE TABLE IF NOT EXISTS public.face_data (
    id            SERIAL      PRIMARY KEY,
    user_id       INTEGER     NOT NULL,
    face_encoding TEXT        NOT NULL,
    embedding_dim INTEGER     NOT NULL DEFAULT 512,
    model_name    VARCHAR(64) NOT NULL DEFAULT 'buffalo_l',
    det_score     DOUBLE PRECISION,
    sample_index  INTEGER     NOT NULL DEFAULT 0,
    is_active     BOOLEAN     NOT NULL DEFAULT TRUE,
    image_path    VARCHAR(255),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT fk_face_data_user
        FOREIGN KEY (user_id) REFERENCES public.users (id) ON DELETE CASCADE
);

COMMENT ON TABLE  public.face_data               IS 'Biometric face embeddings. Sensitive personal data.';
COMMENT ON COLUMN public.face_data.face_encoding IS 'JSON array of 512 float32 values, L2-normalised. Read with json.loads, never eval.';
COMMENT ON COLUMN public.face_data.is_active     IS 'FALSE while an enrolment run is still in progress.';

CREATE INDEX IF NOT EXISTS ix_face_data_user_id     ON public.face_data (user_id);
CREATE INDEX IF NOT EXISTS ix_face_data_user_active ON public.face_data (user_id, is_active);
CREATE INDEX IF NOT EXISTS ix_face_data_updated_at  ON public.face_data (updated_at);

CREATE TABLE IF NOT EXISTS public.login_logs (
    id           SERIAL      PRIMARY KEY,
    user_id      INTEGER,
    login_time   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    login_method VARCHAR(20) NOT NULL,
    success      BOOLEAN     NOT NULL DEFAULT TRUE,
    ip_address   VARCHAR(64),
    user_agent   VARCHAR(255),
    detail       VARCHAR(120),

    CONSTRAINT fk_login_logs_user
        FOREIGN KEY (user_id) REFERENCES public.users (id) ON DELETE CASCADE,
    CONSTRAINT ck_login_logs_method
        CHECK (login_method IN ('face', 'password'))
);

COMMENT ON TABLE  public.login_logs        IS 'One row per authentication attempt. Contains no credentials and no biometric data.';
COMMENT ON COLUMN public.login_logs.detail IS 'Short non-sensitive failure reason. Never a password.';

CREATE INDEX IF NOT EXISTS ix_login_logs_user_id    ON public.login_logs (user_id);
CREATE INDEX IF NOT EXISTS ix_login_logs_login_time ON public.login_logs (login_time);
CREATE INDEX IF NOT EXISTS ix_login_logs_user_time  ON public.login_logs (user_id, login_time);
