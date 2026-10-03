# School records foundation

The school tables are intentionally separate from FaceLogin authentication.
`students` and `teachers` carry school identifiers and may optionally link to
existing `users` accounts. They contain no photos, embeddings, or passwords.
Deleting a linked login account sets the school record's `user_id` to null;
whether to retain or remove school history remains a school policy decision.

`school_classes` identifies a class by `(code, term)` and assigns one teacher.
`class_enrollments` records one membership per student and class; disabling a
membership does not delete historical attendance. `scheduled_lessons` belong to
one class, have ordered start/end times, and may be scheduled, completed, or
cancelled. Store schedule times as UTC; convert to the school's timezone in a
future teacher-facing workflow.

`attendance_records` has one row per `(lesson_id, student_id)` and a status of
present, late, absent, or excused. Composite foreign keys ensure the lesson and
student's enrollment belong to the same class. The database rejects duplicate
rows, invalid statuses, impossible lesson times, and cross-class attendance.
These are record-integrity rules, **not proof that a student was physically
present**. The in-class check-in workflow additionally verifies active
enrollment, an open lesson window, a staff-verified face profile, and live
1:1 face matching. There is no attendance-from-login or open attendance CRUD
endpoint.

For a fresh standalone PostgreSQL database use `database/schema.sql`; for an
existing standalone database use the repeatable `database/migrate_existing.sql`.
For Supabase apply `20261003120000_add_school_attendance_records.sql` through
the normal migration workflow before using school records. The new Supabase
tables have RLS enabled and no anon/authenticated access; an optional
`facelogin_app` backend role receives a backend-only policy. Vercel and Render
must use the migrated PostgreSQL database; a GitHub push alone does not apply
the migration to a live Supabase project.

## Staff-verified face profiles

School face verification is an optional, staff-supervised workflow. After
applying `20261003183000_add_school_face_verifications.sql` to Supabase, set
`SCHOOL_ENROLLMENT_ENABLED=true` on the backend and restart it. Keep this flag
off until the migration is complete. An active teacher account linked through
`teachers.user_id` sees only students on its active class rosters. A student's
account must already be linked through `students.user_id` and have an enrolled
face profile. There is no student-controlled endpoint for marking that profile
school-verified.

The teacher must check the student against the school's identity record in
person, confirm that permission for biometric use has been recorded, enter the
student number and their own password, and observe a live face scan. The scan
must pass the liveness challenge and match the student's existing profile.
The confirmation fields are staff attestations, not automatic proof of legal
consent or identity. Keep the underlying permission record in the school's
approved system; this table does not store consent documents or face images.

Each successful check appends a `school_face_verifications` row with the teacher,
student, linked account, timestamp, and a digest of active face *row IDs* (not
embeddings). A replacement/deletion of the face profile or a different linked
account makes the earlier approval invalid. Staff must verify the new profile
again. Student self-registration can still support personal FaceLogin, but it
does not count as school verification. Because the current head-turn challenge
is basic, the teacher's in-person observation is essential and higher-assurance
anti-spoofing may be needed for school policy.

## In-class check-in

Apply `20261003200000_add_attendance_windows.sql` after the earlier school
migrations, then set `SCHOOL_ATTENDANCE_ENABLED=true` on the backend. It also
requires `SCHOOL_ENROLLMENT_ENABLED=true`. The flag stays off by default so
an automatic deployment never queries an unmigrated database. Set
`SCHOOL_CHECKIN_WINDOW_MINUTES` to 1–15 (default 10); the backend clamps values
outside that range. A teacher linked to the class may open its scheduled lesson
once, only between its start and end times. The window closes automatically
after that short period or at lesson end, whichever comes first; the teacher
can close it early. A window cannot be reopened for the same lesson.

A signed-in student linked to an active school record sees only open windows
for their active class enrollments. They claim their school ID number and pass
a fresh head-turn challenge. The final frame is compared **only** against that
student's currently staff-verified face profile (1:1); the code does not search
all student faces. Before writing attendance, the server rechecks the window,
enrollment, linked account, and verified profile version. The unique
`(lesson_id, student_id)` constraint rejects simultaneous duplicate attempts.
This records `present` with the student's account as recorder. It does not
automatically infer absence or guarantee physical presence against sophisticated
presentation attacks; school policy and teacher supervision remain necessary.

Tests use disposable databases and never insert real student information:
`python -m pytest tests/test_school_records.py tests/test_school_face_verification.py tests/test_school_attendance.py`.
PostgreSQL migration tests are
opt-in with an isolated test database; see [PostgreSQL tests](postgres-tests.md).
