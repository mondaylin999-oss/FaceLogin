-- School roster and lesson attendance. No face templates or images are stored here.
CREATE TABLE IF NOT EXISTS public.students (
    id SERIAL PRIMARY KEY,
    student_number VARCHAR(64) NOT NULL UNIQUE,
    display_name VARCHAR(120) NOT NULL,
    user_id INTEGER UNIQUE REFERENCES public.users(id) ON DELETE SET NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.teachers (
    id SERIAL PRIMARY KEY,
    employee_number VARCHAR(64) NOT NULL UNIQUE,
    display_name VARCHAR(120) NOT NULL,
    user_id INTEGER UNIQUE REFERENCES public.users(id) ON DELETE SET NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.school_classes (
    id SERIAL PRIMARY KEY,
    code VARCHAR(32) NOT NULL,
    title VARCHAR(120) NOT NULL,
    term VARCHAR(64) NOT NULL,
    teacher_id INTEGER NOT NULL REFERENCES public.teachers(id),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    CONSTRAINT uq_class_code_term UNIQUE (code, term)
);
CREATE INDEX IF NOT EXISTS ix_school_classes_teacher_id
    ON public.school_classes(teacher_id);

CREATE TABLE IF NOT EXISTS public.class_enrollments (
    id SERIAL PRIMARY KEY,
    class_id INTEGER NOT NULL REFERENCES public.school_classes(id),
    student_id INTEGER NOT NULL REFERENCES public.students(id),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    enrolled_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_enrollment_student_class UNIQUE (student_id, class_id)
);
CREATE INDEX IF NOT EXISTS ix_class_enrollments_class_id
    ON public.class_enrollments(class_id);
CREATE INDEX IF NOT EXISTS ix_class_enrollments_student_id
    ON public.class_enrollments(student_id);

CREATE TABLE IF NOT EXISTS public.scheduled_lessons (
    id SERIAL PRIMARY KEY,
    class_id INTEGER NOT NULL REFERENCES public.school_classes(id),
    starts_at TIMESTAMPTZ NOT NULL,
    ends_at TIMESTAMPTZ NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'scheduled',
    CONSTRAINT uq_lesson_id_class UNIQUE (id, class_id),
    CONSTRAINT uq_lesson_class_start UNIQUE (class_id, starts_at),
    CONSTRAINT ck_lesson_time_order CHECK (ends_at > starts_at),
    CONSTRAINT ck_lesson_status CHECK (status IN ('scheduled', 'cancelled', 'completed'))
);
CREATE INDEX IF NOT EXISTS ix_scheduled_lessons_class_id
    ON public.scheduled_lessons(class_id);

CREATE TABLE IF NOT EXISTS public.attendance_records (
    id SERIAL PRIMARY KEY,
    class_id INTEGER NOT NULL,
    lesson_id INTEGER NOT NULL,
    student_id INTEGER NOT NULL,
    status VARCHAR(16) NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    recorded_by_user_id INTEGER REFERENCES public.users(id) ON DELETE SET NULL,
    CONSTRAINT fk_attendance_lesson_class FOREIGN KEY (lesson_id, class_id)
        REFERENCES public.scheduled_lessons(id, class_id),
    CONSTRAINT fk_attendance_enrollment FOREIGN KEY (student_id, class_id)
        REFERENCES public.class_enrollments(student_id, class_id),
    CONSTRAINT uq_attendance_lesson_student UNIQUE (lesson_id, student_id),
    CONSTRAINT ck_attendance_status CHECK (status IN ('present', 'late', 'absent', 'excused'))
);
CREATE INDEX IF NOT EXISTS ix_attendance_class_lesson
    ON public.attendance_records(class_id, lesson_id);

-- The Flask backend uses direct PostgreSQL access. Never expose pupil records
-- through Supabase's anon/authenticated Data API roles by default.
ALTER TABLE public.students ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.teachers ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.school_classes ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.class_enrollments ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.scheduled_lessons ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.attendance_records ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.students, public.teachers, public.school_classes,
    public.class_enrollments, public.scheduled_lessons, public.attendance_records
    FROM PUBLIC, anon, authenticated;
REVOKE ALL ON SEQUENCE public.students_id_seq, public.teachers_id_seq,
    public.school_classes_id_seq, public.class_enrollments_id_seq,
    public.scheduled_lessons_id_seq, public.attendance_records_id_seq
    FROM PUBLIC, anon, authenticated;

-- Install a backend-only policy if the deployment uses the optional app role.
DO $$
DECLARE
    table_name TEXT;
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'facelogin_app') THEN
        GRANT USAGE ON SCHEMA public TO facelogin_app;
        FOREACH table_name IN ARRAY ARRAY[
            'students', 'teachers', 'school_classes', 'class_enrollments',
            'scheduled_lessons', 'attendance_records'
        ] LOOP
            EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON public.%I TO facelogin_app', table_name);
            EXECUTE format('GRANT USAGE, SELECT ON SEQUENCE public.%I TO facelogin_app', table_name || '_id_seq');
            IF NOT EXISTS (
                SELECT 1 FROM pg_policies
                WHERE schemaname = 'public' AND tablename = table_name
                  AND policyname = 'backend_only'
            ) THEN
                EXECUTE format(
                    'CREATE POLICY backend_only ON public.%I FOR ALL TO facelogin_app USING (true) WITH CHECK (true)',
                    table_name
                );
            END IF;
        END LOOP;
    END IF;
END $$;
