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
present**. The later check-in workflow must verify active enrollment, lesson
window, face/liveness, and staff authorization before writing a row. There is
deliberately no public CRUD or automatic attendance-from-login endpoint yet.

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
does not count as school verification. A future attendance check-in must call
`is_school_face_verified` in addition to checking roster, lesson window, live
face, and liveness; no attendance check-in is implemented yet. Because the
current head-turn challenge is basic, the teacher's in-person observation is
essential and higher-assurance anti-spoofing may be needed for school policy.

Tests use disposable databases and never insert real student information:
`python -m pytest tests/test_school_records.py tests/test_school_face_verification.py`.
PostgreSQL migration tests are
opt-in with an isolated test database; see [PostgreSQL tests](postgres-tests.md).
