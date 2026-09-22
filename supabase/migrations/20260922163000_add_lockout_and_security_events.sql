-- Account lockout state and the security-event audit trail.
ALTER TABLE public.users
    ADD COLUMN IF NOT EXISTS failed_login_attempts INTEGER;
ALTER TABLE public.users
    ADD COLUMN IF NOT EXISTS locked_until TIMESTAMPTZ;

UPDATE public.users
   SET failed_login_attempts = 0
 WHERE failed_login_attempts IS NULL;

ALTER TABLE public.users
    ALTER COLUMN failed_login_attempts SET DEFAULT 0;
ALTER TABLE public.users
    ALTER COLUMN failed_login_attempts SET NOT NULL;

CREATE TABLE IF NOT EXISTS public.security_events (
    id         SERIAL       PRIMARY KEY,
    user_id    INTEGER      REFERENCES public.users(id) ON DELETE CASCADE,
    event_type VARCHAR(50)  NOT NULL,
    details    VARCHAR(255),
    created_at TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    ip_address VARCHAR(64),
    user_agent VARCHAR(255)
);

CREATE INDEX IF NOT EXISTS ix_security_events_user_id
    ON public.security_events (user_id);
CREATE INDEX IF NOT EXISTS ix_security_events_event_type
    ON public.security_events (event_type);
CREATE INDEX IF NOT EXISTS ix_security_events_created_at
    ON public.security_events (created_at);

COMMENT ON TABLE public.security_events IS
    'Coarse-grained audit trail for authentication and account-security actions.';
COMMENT ON COLUMN public.security_events.details IS
    'Short non-sensitive result or reason. Never stores credentials or biometric data.';

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'facelogin_app') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON public.security_events TO facelogin_app;
        GRANT USAGE, SELECT ON SEQUENCE public.security_events_id_seq TO facelogin_app;
    END IF;
END $$;
