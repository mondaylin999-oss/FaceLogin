-- Student opt-out is independent of attendance participation.
ALTER TABLE public.students
    ADD COLUMN IF NOT EXISTS biometric_opted_out BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE public.students
    ADD COLUMN IF NOT EXISTS biometric_opted_out_at TIMESTAMPTZ;

-- The existing students RLS policy and backend-only grants still apply.
