-- A successful face scan is a provisional check-in, not proof of staying.
BEGIN;

ALTER TABLE public.attendance_records DROP CONSTRAINT IF EXISTS ck_attendance_status;
ALTER TABLE public.attendance_records ADD CONSTRAINT ck_attendance_status
    CHECK (status IN ('present', 'late', 'absent', 'excused', 'needs_review'));

CREATE TABLE IF NOT EXISTS public.attendance_corrections (
    id SERIAL PRIMARY KEY,
    attendance_record_id INTEGER NOT NULL REFERENCES public.attendance_records(id),
    teacher_id INTEGER REFERENCES public.teachers(id),
    actor_user_id INTEGER REFERENCES public.users(id) ON DELETE SET NULL,
    previous_status VARCHAR(16),
    new_status VARCHAR(16) NOT NULL,
    reason VARCHAR(500) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_attendance_correction_status CHECK (new_status IN ('present', 'late', 'absent', 'excused', 'needs_review')),
    CONSTRAINT ck_attendance_correction_reason CHECK (length(trim(reason)) >= 10)
);
CREATE INDEX IF NOT EXISTS ix_attendance_corrections_attendance_record_id
    ON public.attendance_corrections(attendance_record_id);
CREATE INDEX IF NOT EXISTS ix_attendance_corrections_teacher_id
    ON public.attendance_corrections(teacher_id);

-- Preserve a trace while converting only clearly scan-origin legacy rows.
INSERT INTO public.attendance_corrections
    (attendance_record_id, previous_status, new_status, reason)
SELECT ar.id, 'present', 'needs_review',
       'System migration: student face check-in needs teacher review.'
FROM public.attendance_records ar
JOIN public.students s ON s.id = ar.student_id
JOIN public.attendance_windows w ON w.lesson_id = ar.lesson_id
WHERE ar.status = 'present' AND ar.recorded_by_user_id = s.user_id;
UPDATE public.attendance_records ar
SET status = 'needs_review'
FROM public.students s, public.attendance_windows w
WHERE s.id = ar.student_id AND w.lesson_id = ar.lesson_id
  AND ar.status = 'present' AND ar.recorded_by_user_id = s.user_id;

ALTER TABLE public.attendance_corrections ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.attendance_corrections FROM PUBLIC, anon, authenticated;
REVOKE ALL ON SEQUENCE public.attendance_corrections_id_seq
    FROM PUBLIC, anon, authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'facelogin_app') THEN
        GRANT USAGE ON SCHEMA public TO facelogin_app;
        GRANT SELECT, INSERT ON public.attendance_corrections
            TO facelogin_app;
        GRANT USAGE, SELECT ON SEQUENCE public.attendance_corrections_id_seq
            TO facelogin_app;
        IF NOT EXISTS (
            SELECT 1 FROM pg_policies
            WHERE schemaname = 'public' AND tablename = 'attendance_corrections'
              AND policyname = 'backend_only'
        ) THEN
            CREATE POLICY backend_only ON public.attendance_corrections
                FOR ALL TO facelogin_app USING (true) WITH CHECK (true);
        END IF;
    END IF;
END $$;

COMMIT;
