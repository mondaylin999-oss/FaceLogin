-- Staff-observed verification is separate from a student's self-enrolled face.
-- A new face-profile version invalidates the old verification automatically.
CREATE TABLE IF NOT EXISTS public.school_face_verifications (
    id SERIAL PRIMARY KEY,
    student_id INTEGER NOT NULL REFERENCES public.students(id),
    teacher_id INTEGER NOT NULL REFERENCES public.teachers(id),
    user_id INTEGER REFERENCES public.users(id) ON DELETE SET NULL,
    profile_digest VARCHAR(64) NOT NULL,
    verified_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_school_face_verifications_student_id
    ON public.school_face_verifications(student_id);
CREATE INDEX IF NOT EXISTS ix_school_face_verifications_teacher_id
    ON public.school_face_verifications(teacher_id);

ALTER TABLE public.school_face_verifications ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.school_face_verifications FROM PUBLIC, anon, authenticated;
REVOKE ALL ON SEQUENCE public.school_face_verifications_id_seq
    FROM PUBLIC, anon, authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'facelogin_app') THEN
        GRANT USAGE ON SCHEMA public TO facelogin_app;
        GRANT SELECT, INSERT, UPDATE, DELETE ON public.school_face_verifications
            TO facelogin_app;
        GRANT USAGE, SELECT ON SEQUENCE public.school_face_verifications_id_seq
            TO facelogin_app;
        IF NOT EXISTS (
            SELECT 1 FROM pg_policies
            WHERE schemaname = 'public'
              AND tablename = 'school_face_verifications'
              AND policyname = 'backend_only'
        ) THEN
            CREATE POLICY backend_only ON public.school_face_verifications
                FOR ALL TO facelogin_app USING (true) WITH CHECK (true);
        END IF;
    END IF;
END $$;
