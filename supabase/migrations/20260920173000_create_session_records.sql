-- Revocable, database-backed browser sessions.
CREATE TABLE IF NOT EXISTS public.session_records (
    id                BIGSERIAL    PRIMARY KEY,
    user_id           INTEGER      NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    token_hash        VARCHAR(64)  NOT NULL UNIQUE,
    created_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    last_activity_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    ip_address        VARCHAR(64),
    user_agent        VARCHAR(255),
    is_revoked        BOOLEAN      NOT NULL DEFAULT FALSE,
    revoked_at        TIMESTAMPTZ,
    revocation_reason VARCHAR(80)
);

CREATE INDEX IF NOT EXISTS ix_session_records_user_id
    ON public.session_records (user_id);
CREATE INDEX IF NOT EXISTS ix_session_records_token_hash
    ON public.session_records (token_hash);
CREATE INDEX IF NOT EXISTS ix_session_records_last_activity_at
    ON public.session_records (last_activity_at);
CREATE INDEX IF NOT EXISTS ix_session_records_is_revoked
    ON public.session_records (is_revoked);
CREATE INDEX IF NOT EXISTS ix_session_records_user_active
    ON public.session_records (user_id, is_revoked);

COMMENT ON TABLE public.session_records IS
    'Revocable active login sessions. Stores only a SHA-256 token hash, never the browser token.';
COMMENT ON COLUMN public.session_records.token_hash IS
    'SHA-256 hash of the opaque token held in the signed HttpOnly Flask session cookie.';

-- The application role is used by hosted deployments. Defaults already cover
-- future tables, while these grants also support installations made before
-- those defaults were configured.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'facelogin_app') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON public.session_records TO facelogin_app;
        GRANT USAGE, SELECT ON SEQUENCE public.session_records_id_seq TO facelogin_app;
    END IF;
END $$;
