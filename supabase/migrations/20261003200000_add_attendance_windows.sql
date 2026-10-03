-- One teacher-opened, short-lived check-in window per scheduled lesson.
CREATE TABLE IF NOT EXISTS public.attendance_windows (
    id SERIAL PRIMARY KEY,
    lesson_id INTEGER NOT NULL UNIQUE REFERENCES public.scheduled_lessons(id),
    opened_by_user_id INTEGER REFERENCES public.users(id) ON DELETE SET NULL,
    opens_at TIMESTAMPTZ NOT NULL,
    closes_at TIMESTAMPTZ NOT NULL,
    closed_at TIMESTAMPTZ,
    CONSTRAINT ck_attendance_window_order CHECK (closes_at > opens_at)
);

ALTER TABLE public.attendance_windows ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.attendance_windows FROM PUBLIC, anon, authenticated;
REVOKE ALL ON SEQUENCE public.attendance_windows_id_seq
    FROM PUBLIC, anon, authenticated;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'facelogin_app') THEN
        GRANT USAGE ON SCHEMA public TO facelogin_app;
        GRANT SELECT, INSERT, UPDATE, DELETE ON public.attendance_windows
            TO facelogin_app;
        GRANT USAGE, SELECT ON SEQUENCE public.attendance_windows_id_seq
            TO facelogin_app;
        IF NOT EXISTS (
            SELECT 1 FROM pg_policies
            WHERE schemaname = 'public' AND tablename = 'attendance_windows'
              AND policyname = 'backend_only'
        ) THEN
            CREATE POLICY backend_only ON public.attendance_windows
                FOR ALL TO facelogin_app USING (true) WITH CHECK (true);
        END IF;
    END IF;
END $$;
