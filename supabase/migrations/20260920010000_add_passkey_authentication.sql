-- WebAuthn passkeys: public credential material only. Private keys remain on
-- the user's authenticator and are never sent to FaceLogin.

ALTER TABLE public.users
    ADD COLUMN IF NOT EXISTS webauthn_user_handle BYTEA;

CREATE UNIQUE INDEX IF NOT EXISTS ux_users_webauthn_user_handle
    ON public.users (webauthn_user_handle)
    WHERE webauthn_user_handle IS NOT NULL;

CREATE TABLE IF NOT EXISTS public.passkey_credentials (
    id             SERIAL       PRIMARY KEY,
    user_id        INTEGER      NOT NULL,
    credential_id  BYTEA        NOT NULL UNIQUE,
    public_key     BYTEA        NOT NULL,
    sign_count     BIGINT       NOT NULL DEFAULT 0,
    rp_id          VARCHAR(255) NOT NULL,
    name           VARCHAR(80)  NOT NULL DEFAULT 'Passkey',
    transports     VARCHAR(255),
    device_type    VARCHAR(32),
    backed_up      BOOLEAN      NOT NULL DEFAULT FALSE,
    created_at     TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    last_used_at   TIMESTAMPTZ,
    CONSTRAINT fk_passkey_credentials_user
        FOREIGN KEY (user_id) REFERENCES public.users (id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_passkey_credentials_user_id
    ON public.passkey_credentials (user_id);
CREATE INDEX IF NOT EXISTS ix_passkey_credentials_rp_id
    ON public.passkey_credentials (rp_id);
CREATE INDEX IF NOT EXISTS ix_passkey_credentials_user_rp
    ON public.passkey_credentials (user_id, rp_id);

ALTER TABLE public.login_logs DROP CONSTRAINT IF EXISTS ck_login_logs_method;
ALTER TABLE public.login_logs
    ADD CONSTRAINT ck_login_logs_method
    CHECK (login_method IN ('face', 'password', 'passkey'));

COMMENT ON TABLE public.passkey_credentials IS
    'WebAuthn public credentials. Contains no private key or biometric data.';
COMMENT ON COLUMN public.passkey_credentials.public_key IS
    'COSE-encoded public key verified by the WebAuthn server library.';
